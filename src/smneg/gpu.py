# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The Scientific engine on the GPU: previews in a few milliseconds instead of a quarter of a second.

``GpuRenderer.render`` gives the same picture as ``scientific.render`` (its exact path, 8-bit output) for the
previews the window draws while you edit: the inversion (density above the film base, dye balance, Auto print),
the colour-noise smoothing and the tone (profiles, printer lights, contrast, saturation, camera profile, the
Print paper) run as three OpenGL 4.1 fragment shaders through Qt's own OpenGL classes (no extra dependency).

The CPU code in scientific.py stays the reference: the shaders mirror it step by step, ``self_check`` compares
the two on a test frame before the GPU is used, and anything that goes wrong (no OpenGL, a driver error, a
mismatch) switches SMneg back to the CPU for the rest of the session. Full-resolution renders (zoom, export)
and 16-bit output stay on the CPU, on their worker threads: an OpenGL context belongs to one thread, here the
window's.
"""
from __future__ import annotations

from collections import OrderedDict

import cv2
import numpy as np

from . import cineon, colour, paper, tone_curve
from . import scientific as sc

MAX_PIXELS = 130_000_000         # up to a 100 MP class frame at full resolution
LARGE = 8_000_000                # above this a frame is not kept on the GPU with the previews: one at a time
BYTES_PER_PIXEL = 70             # GPU memory a frame needs while it is rendered (float buffers), for the RAM check
MAX_RADIUS = 96                  # blur taps on each side (a 1600 px preview needs 6)
CURVE_STEPS = 4096               # entries of the tone table on the GPU (read with linear interpolation)
TEXTURES = 24                    # previews kept on the GPU (20 MB each at 1600 px)
TOLERANCE = 2                    # 8-bit levels the GPU may differ from the CPU's exact path in the self-check

GL_FLOAT, GL_TRIANGLE_STRIP, GL_TEXTURE_2D, GL_TEXTURE0 = 0x1406, 0x0005, 0x0DE1, 0x84C0
GL_TEXTURE_3D = 0x806F
GL_RGBA8, GL_RGBA16, GL_RGBA32F, GL_RENDERER = 0x8058, 0x805B, 0x8814, 0x1F01

VERTEX = """#version 410 core
layout(location = 0) in vec2 position;
void main() { gl_Position = vec4(position, 0.0, 1.0); }
"""

COMMON = """#version 410 core
const float LN10 = 2.302585092994046;
const vec3 PRINT_LUMA = vec3(0.25, 0.5, 0.25);
const float MID_GREY = 0.18;
vec3 log10v(vec3 v) { return log(v) / LN10; }
vec3 srgb_decode(vec3 v) {       // encoded -> linear, the curve's own formula beyond 0..1 as numpy does
    return mix(pow((v + 0.055) / 1.055, vec3(2.4)), v / 12.92, vec3(lessThanEqual(v, vec3(0.04045))));
}
vec3 srgb_curve(vec3 l) {        // linear -> encoded, not clipped
    return mix(1.055 * pow(max(l, 0.0), vec3(1.0 / 2.4)) - 0.055, l * 12.92, vec3(lessThanEqual(l, vec3(0.0031308))));
}
"""

# scientific.balanced_density + scene_log_exposure
INVERT = COMMON + """
uniform sampler2D source;
uniform vec3 base;
uniform vec3 slopes;
uniform bool use_crosstalk;
uniform mat3 crosstalk;
uniform bool use_bounds;
uniform vec3 low;
uniform vec3 span;
uniform bool use_balance;
uniform vec4 balance;
uniform bool mono;
uniform float anchor;
uniform float gamma;
uniform vec2 beyond;
out vec4 colour;
void main() {
    vec3 v = texelFetch(source, ivec2(gl_FragCoord.xy), 0).rgb;
    vec3 o = log10v(max(v / base, 1e-5));                 // minus the density above the film base
    if (use_crosstalk) o = crosstalk * o;                 // film profile: the dye densities unmixed
    o *= -slopes;                                         // green-equivalent density
    if (use_bounds) o = (o - low) / span;                 // Auto print: 0 = shadow end, 1 = highlight end
    if (use_balance) { o.r = o.r * balance.x + balance.y; o.b = o.b * balance.z + balance.w; }
    if (mono) o = vec3((o.r + o.g + o.b) / 3.0);
    if (use_bounds) {
        o = pow(clamp(o, 1e-4, 4.0), vec3(1.0 / 1.4));    // shown through a 1/1.4 power, as a display value
        o = log10v(srgb_decode(o) / MID_GREY);
    } else {
        o = (o - anchor) / gamma;                         // flat master: scene log exposure
    }
    float luma = dot(o, PRINT_LUMA);                      // far beyond white: no picture, colour fades out
    float keep = clamp((beyond.y - luma) / (beyond.y - beyond.x), 0.0, 1.0);
    colour = vec4(luma + keep * (o - luma), 1.0);
}
"""

# one direction of cv2.GaussianBlur (BORDER_REFLECT_101) on the colour part of the log exposure
BLUR = COMMON + """
uniform sampler2D image;
uniform ivec2 direction;
uniform int radius;
uniform float weights[%d];
uniform bool from_log;
out vec4 colour;
int mirror(int i, int n) { if (i < 0) i = -i; if (i >= n) i = 2 * n - 2 - i; return clamp(i, 0, n - 1); }
void main() {
    ivec2 size = textureSize(image, 0);
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec3 sum = vec3(0.0);
    for (int k = -radius; k <= radius; k++) {
        ivec2 q = p + k * direction;
        vec3 t = texelFetch(image, ivec2(mirror(q.x, size.x), mirror(q.y, size.y)), 0).rgb;
        if (from_log) t -= dot(t, PRINT_LUMA);            // colour = log exposure minus its brightness
        sum += weights[abs(k)] * t;
    }
    colour = vec4(sum, 1.0);
}
""" % (MAX_RADIUS + 1)

# scientific.chroma_denoise + _map_rows (exact path) + the tone
FINISH = COMMON + """
uniform sampler2D exposure;
uniform sampler2D smooth_colour;
uniform bool denoise;
uniform float sigma;
uniform vec2 edge;
uniform vec3 offsets;
uniform float light_gain;
uniform float gain;
uniform float saturation;
uniform float shoulder;
uniform float toe;
uniform bool auto_print;
uniform bool model;
uniform bool use_matrix;
uniform mat3 matrix;
uniform float scene;
uniform vec4 paper_density;      // DMIN, DMAX, MID, PIVOT
uniform vec4 paper_curve;        // SLOPE, SCENE_SLOPE, TOE, SHOULDER
uniform bool use_colour;         // an output colour matrix: the Print profile's paper, or another space than sRGB
uniform mat3 out_colour;         // colour.output_matrix(space, paper)
uniform int transfer;            // the output's curve: 0 sRGB (also Display P3), 1 BT.2020
uniform bool use_curve;          // shadows, highlights and the free curve: a table on linear light
uniform sampler2D curve_lut;      // red, green, blue: each channel's table; alpha: the table without colour balance
uniform float skin_protect;      // how much skin keeps the colour it had before the balance (tone_curve.skin_mask)
uniform bool cineon;             // the Cineon profile: the tone stage makes film-scanner log values (cineon.code)
uniform vec4 cineon_scale;       // GREY, SPAN, PER_DECADE, CODES
uniform bool use_cube;           // ... shown through a 3D LUT (else the standard conversion, cineon.to_light)
uniform sampler3D cube;
uniform vec3 cube_low;
uniform vec3 cube_high;
uniform float cube_gamma;        // the display the LUT was made for: its gamma (0: the sRGB curve)
uniform bool cube_convert;       // ... and its colours to sRGB's
uniform mat3 cube_to_srgb;
uniform float cube_strength;     // 1: the LUT alone; below, mixed with the standard conversion
out vec4 colour;
int mirror(int i, int n) { if (i < 0) i = -i; if (i >= n) i = 2 * n - 2 - i; return clamp(i, 0, n - 1); }
vec3 low_at(ivec2 p, ivec2 size) { return texelFetch(smooth_colour, ivec2(mirror(p.x, size.x), mirror(p.y, size.y)), 0).rgb; }
float softplus(float z, float k) { float a = k * z; return (max(a, 0.0) + log(1.0 + exp(-abs(a)))) / k; }
vec3 print_to_scene(vec3 x) {
    vec3 value = srgb_curve(MID_GREY * pow(vec3(10.0), clamp(x, -12.0, 12.0)));
    return (clamp(pow(max(value, 0.0), vec3(1.4)), 1e-4, 4.0) - 1.0) * scene;
}
vec3 scene_to_print(vec3 y) {
    vec3 value = pow(clamp(1.0 + y / scene, 1e-4, 4.0), vec3(1.0 / 1.4));
    return log10v(srgb_decode(value) / MID_GREY);
}
float paper_light(float linear) {                         // paper.tone
    float x = log(max(linear, 1e-12) / MID_GREY) / LN10;
    float density;
    if (auto_print) {
        float l = MID_GREY * pow(10.0, clamp(x, -12.0, 12.0));
        float value = l <= 0.0031308 ? l * 12.92 : 1.055 * pow(l, 1.0 / 2.4) - 0.055;
        density = paper_density.z - paper_curve.x * gain * (pow(max(value, 0.0), 1.4) - paper_density.w);
    } else {
        density = paper_density.z - paper_curve.y * gain * x;
    }
    density = paper_density.x + softplus(density - paper_density.x, paper_curve.z);
    density = paper_density.y - softplus(paper_density.y - density, paper_curve.w);
    float white = pow(10.0, -paper_density.x), black = pow(10.0, -paper_density.y);
    return clamp((pow(10.0, -density) - black) / (white - black), 0.0, 1.0);
}
float cineon_code(float linear) {                         // cineon.code
    float x = log(max(linear, 1e-12) / MID_GREY) / LN10;
    float value;
    if (auto_print) {
        float l = MID_GREY * pow(10.0, clamp(x, -12.0, 12.0));
        float shown = l <= 0.0031308 ? l * 12.92 : 1.055 * pow(l, 1.0 / 2.4) - 0.055;
        value = cineon_scale.x + cineon_scale.y * gain * (pow(max(shown, 0.0), 1.4) - paper_density.w);
    } else {
        value = cineon_scale.x + cineon_scale.z * gain * x;
    }
    return clamp(value / cineon_scale.w, 0.0, 1.0);
}
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec3 x = texelFetch(exposure, p, 0).rgb;
    if (denoise) {                                        // colour noise smoothed where the colour is flat
        ivec2 size = textureSize(smooth_colour, 0);
        float luma = dot(x, PRINT_LUMA);
        vec3 chroma = x - luma;
        vec3 low = low_at(p, size);
        vec3 a = low_at(p + ivec2(-1, -1), size), b = low_at(p + ivec2(0, -1), size), c = low_at(p + ivec2(1, -1), size);
        vec3 d = low_at(p + ivec2(-1, 0), size), f = low_at(p + ivec2(1, 0), size);
        vec3 g = low_at(p + ivec2(-1, 1), size), h = low_at(p + ivec2(0, 1), size), i = low_at(p + ivec2(1, 1), size);
        vec3 gx = (c - a) + 2.0 * (f - d) + (i - g);       // Sobel, 3 x 3
        vec3 gy = (g - a) + 2.0 * (h - b) + (i - c);
        float step_ = sqrt(dot(gx, gx) + dot(gy, gy)) * sigma / 4.0;
        float keep = clamp((step_ - edge.x) / (edge.y - edge.x), 0.0, 1.0);
        keep = keep * keep * (3.0 - 2.0 * keep);
        x = luma + low + keep * (chroma - low);
    }
    x += offsets;                                         // printer lights
    if (scene > 0.0) {                                    // Auto print with a camera profile: matrix on scene light
        vec3 mixed = matrix * pow(vec3(10.0), print_to_scene(x));
        x = scene_to_print(log10v(max(mixed, 1e-6)));
    }
    x = clamp(x * light_gain, -12.0, 12.0);
    vec3 lin = MID_GREY * pow(vec3(10.0), x);
    if (use_matrix && scene == 0.0) {
        float luma = dot(lin, vec3(0.2126, 0.7152, 0.0722));
        float keep = clamp((4.0 - luma) / 3.0, 0.0, 1.0);  // colour fades to neutral above white
        lin = max(matrix * (luma + keep * (lin - luma)), 0.0);
    }
    if (saturation != 1.0) {
        float luma = dot(lin, vec3(0.2126, 0.7152, 0.0722));
        lin = luma + saturation * (lin - luma);
    }
    vec3 tone;
    if (cineon) {
        vec3 codes = vec3(cineon_code(lin.r), cineon_code(lin.g), cineon_code(lin.b));
        float black = pow(10.0, (95.0 - 685.0) * 0.002 / 0.6);                       // cineon.to_light
        vec3 plain = clamp((pow(vec3(10.0), (codes * cineon_scale.w - 685.0) * (0.002 / 0.6)) - black) / (1.0 - black),
                           0.0, 1.0);
        if (use_cube) {                                   // cineon.light: the texture filter is trilinear
            float n = float(textureSize(cube, 0).x);
            vec3 at = clamp((codes - cube_low) / (cube_high - cube_low), 0.0, 1.0);
            vec3 shown = clamp(texture(cube, (at * (n - 1.0) + 0.5) / n).rgb, 0.0, 1.0);
            shown = cube_gamma > 0.0 ? pow(shown, vec3(cube_gamma)) : srgb_decode(shown);
            if (cube_convert) shown = clamp(cube_to_srgb * shown, 0.0, 1.0);
            tone = mix(plain, shown, cube_strength);
        } else {
            tone = plain;
        }
    } else if (model) {
        tone = vec3(paper_light(lin.r), paper_light(lin.g), paper_light(lin.b));
    } else {
        lin = max(lin, 0.0);
        if (auto_print) {
            tone = min(lin, 1.0);
        } else {
            if (toe != 0.0) lin = lin + toe * (1.0 - lin);
            float room = 1.0 - shoulder;
            vec3 over = max(lin - shoulder, 0.0);
            tone = mix(shoulder + room * (1.0 - exp(-over / room)), lin, vec3(lessThanEqual(lin, vec3(shoulder))));
        }
    }
    tone = clamp(tone, 0.0, 1.0);
    if (use_curve) {                                      // tone_curve.through_light
        float steps = float(textureSize(curve_lut, 0).x);
        vec3 at = (tone * (steps - 1.0) + 0.5) / steps;
        vec4 red = texture(curve_lut, vec2(at.r, 0.5)), green = texture(curve_lut, vec2(at.g, 0.5)),
             blue = texture(curve_lut, vec2(at.b, 0.5));
        tone = vec3(red.r, green.g, blue.b);
        if (skin_protect > 0.0) {
            vec3 plain = vec3(red.a, green.a, blue.a);
            vec3 shown = srgb_curve(plain);
            float light = dot(shown, vec3(0.299, 0.587, 0.114));
            float cr = 0.713 * (shown.r - light), cb = 0.564 * (light - shown.b);
            float hue = cb / max(cr, 1e-4);
            float skin = smoothstep(0.02, 0.05, cr) * (1.0 - smoothstep(0.15, 0.20, cr))
                       * smoothstep(0.45, 0.60, hue) * (1.0 - smoothstep(0.95, 1.15, hue))
                       * smoothstep(0.12, 0.20, light) * (1.0 - smoothstep(0.92, 0.98, light));
            tone = mix(tone, plain, skin_protect * skin);
        }
    }
    if (use_colour) tone = clamp(out_colour * tone, 0.0, 1.0);
    if (transfer == 1) {
        tone = mix(1.09929682680944 * pow(tone, vec3(0.45)) - 0.09929682680944, 4.5 * tone,
                   vec3(lessThan(tone, vec3(0.018053968510807))));
    } else {
        tone = srgb_curve(tone);
    }
    colour = vec4(tone, 1.0);
}
"""


_NO_CUBE = cineon.identity_cube(2)


class GpuError(RuntimeError):
    pass


class GpuRenderer:
    """One OpenGL context for the window's thread. ``render`` returns None when the GPU cannot be used."""

    def __init__(self, surface=None):
        # ``surface``: an offscreen surface made on the window's thread, for a renderer used on another thread
        # (an OpenGL context belongs to the thread that made it; the surface must come from the GUI thread)
        self._given_surface = surface
        self._large = None                    # (values, texture): the one full-resolution frame kept
        self.failed: str | None = None        # why the GPU is off for this session
        self.name = ""                        # the graphics processor, once it is in use
        self.checked = False
        self._context = None
        self._surface = None
        self._programs = {}
        self._textures = OrderedDict()        # id(values) -> (values, texture): the reference keeps the id unique
        self._targets = {}                    # (w, h, format) -> framebuffer
        self._curves = OrderedDict()          # id(table) -> (table, texture) for shadows / highlights / curve
        self._cubes = OrderedDict()           # id(cube) -> (cube, 3D texture) for the Cineon profile's LUT
        self._vao = self._vbo = None

    # ------------------------------------------------------------------ set-up
    def _start(self):
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat
        from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
        wanted = QSurfaceFormat()
        wanted.setVersion(4, 1)
        wanted.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        context = QOpenGLContext()
        context.setFormat(wanted)
        if not context.create():
            raise GpuError("no OpenGL 4.1 here")
        surface = self._given_surface
        if surface is None:
            surface = QOffscreenSurface()
            surface.setFormat(context.format())
            surface.create()
        if not surface.isValid() or not context.makeCurrent(surface):
            raise GpuError("the OpenGL context cannot be used")
        self._context, self._surface = context, surface
        functions = context.functions()
        self.name = str(functions.glGetString(GL_RENDERER) or "GPU")
        for key, source in (("invert", INVERT), ("blur", BLUR), ("finish", FINISH)):
            program = QOpenGLShaderProgram()
            if not (program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX)
                    and program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, source)
                    and program.link()):
                raise GpuError(f"shader {key}: {program.log()}")
            self._programs[key] = program
        self._vao = QOpenGLVertexArrayObject()
        self._vao.create()
        self._vao.bind()
        quad = np.array([-1, -1, 1, -1, -1, 1, 1, 1], np.float32)
        self._vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        self._vbo.create()
        self._vbo.bind()
        self._vbo.allocate(quad.tobytes(), quad.nbytes)
        for program in self._programs.values():
            program.bind()
            program.enableAttributeArray(0)
            program.setAttributeBuffer(0, GL_FLOAT, 0, 2)

    def _current(self):
        if self._context is None:
            self._start()
        elif not self._context.makeCurrent(self._surface):
            raise GpuError("the OpenGL context was lost")
        self._vao.bind()
        return self._context.functions()

    def close(self):
        """Free what lives on the GPU (when SMneg quits)."""
        if self._context is None:
            return
        try:
            if self._context.makeCurrent(self._surface):
                for _values, texture in (list(self._textures.values()) + list(self._curves.values())
                                         + list(self._cubes.values())):
                    texture.destroy()
                self._targets.clear()
                self._programs.clear()
                self._context.doneCurrent()
        except RuntimeError:
            pass
        self._textures.clear()
        self._curves.clear()
        self._cubes.clear()
        self._context = self._surface = None

    # ------------------------------------------------------------------ GPU objects
    def _texture(self, values: np.ndarray):
        from PySide6.QtOpenGL import QOpenGLTexture
        hit = self._textures.get(id(values))
        if hit is not None and hit[0] is values:
            self._textures.move_to_end(id(values))
            return hit[1]
        if self._large is not None and self._large[0] is values:
            return self._large[1]
        height, width = values.shape[:2]
        data = np.ascontiguousarray(values[:, :, :3], np.float32)
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
        texture.setFormat(QOpenGLTexture.TextureFormat.RGB32F)
        texture.setSize(width, height)
        texture.setMipLevels(1)
        texture.allocateStorage(QOpenGLTexture.PixelFormat.RGB, QOpenGLTexture.PixelType.Float32)
        texture.setMinMagFilters(QOpenGLTexture.Filter.Nearest, QOpenGLTexture.Filter.Nearest)
        texture.setData(QOpenGLTexture.PixelFormat.RGB, QOpenGLTexture.PixelType.Float32, data.tobytes())
        if height * width > LARGE:            # full resolution (zoom, export): the last one only
            self.release_large()
            self._large = (values, texture)
            return texture
        self._textures[id(values)] = (values, texture)
        while len(self._textures) > TEXTURES:
            _old, (_kept, stale) = self._textures.popitem(last=False)
            stale.destroy()
        return texture

    def _cube(self, cube):
        """A cineon.Cube as a 3D texture, read with (trilinear) interpolation."""
        from PySide6.QtOpenGL import QOpenGLTexture
        hit = self._cubes.get(id(cube))
        if hit is not None and hit[0] is cube:
            self._cubes.move_to_end(id(cube))
            return hit[1]
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target3D)
        texture.setFormat(QOpenGLTexture.TextureFormat.RGB32F)
        texture.setSize(cube.size, cube.size, cube.size)
        texture.setMipLevels(1)
        texture.allocateStorage(QOpenGLTexture.PixelFormat.RGB, QOpenGLTexture.PixelType.Float32)
        texture.setMinMagFilters(QOpenGLTexture.Filter.Linear, QOpenGLTexture.Filter.Linear)
        texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        texture.setData(QOpenGLTexture.PixelFormat.RGB, QOpenGLTexture.PixelType.Float32,
                        np.ascontiguousarray(cube.table, np.float32).tobytes())      # [blue][green][red]: red fastest
        self._cubes[id(cube)] = (cube, texture)
        while len(self._cubes) > 4:
            _old, (_kept, stale) = self._cubes.popitem(last=False)
            stale.destroy()
        return texture

    def _curve(self, table):
        """The tone table (tone_curve.light_lut: one table, or a Tone with a table per channel) as a texture of
        CURVE_STEPS entries read with interpolation: red, green, blue, and in alpha the table without the colour
        balance."""
        from PySide6.QtOpenGL import QOpenGLTexture
        hit = self._curves.get(id(table))
        if hit is not None and hit[0] is table:
            self._curves.move_to_end(id(table))
            return hit[1]
        rows = (list(table.tables) + [table.plain]) if isinstance(table, tone_curve.Tone) else [table] * 4
        at, steps = np.linspace(0, 1, CURVE_STEPS), np.linspace(0, 1, len(table))
        data = np.ascontiguousarray(np.stack([np.interp(at, steps, row) for row in rows], axis=1), np.float32)
        texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
        texture.setFormat(QOpenGLTexture.TextureFormat.RGBA32F)
        texture.setSize(CURVE_STEPS, 1)
        texture.setMipLevels(1)
        texture.allocateStorage(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.Float32)
        texture.setMinMagFilters(QOpenGLTexture.Filter.Linear, QOpenGLTexture.Filter.Linear)
        texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
        texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.Float32, data.tobytes())
        self._curves[id(table)] = (table, texture)
        while len(self._curves) > 8:
            _old, (_kept, stale) = self._curves.popitem(last=False)
            stale.destroy()
        return texture

    def release_large(self):
        """Free the full-resolution frame and its buffers (gigabytes for a 45 MP frame)."""
        if self._context is None or (self._large is None and not self._targets):
            return
        try:
            self._current()
        except Exception:
            return
        if self._large is not None:
            self._large[1].destroy()
            self._large = None
        for key in [key for key in self._targets if key[0] * key[1] > LARGE]:
            del self._targets[key]

    def _target(self, width, height, internal, slot):
        from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat
        key = (width, height, internal, slot)
        target = self._targets.get(key)
        if target is None:
            if len(self._targets) > 24:
                self._targets.clear()
            wanted = QOpenGLFramebufferObjectFormat()
            wanted.setInternalTextureFormat(internal)
            target = QOpenGLFramebufferObject(width, height, wanted)
            if not target.isValid():
                raise GpuError("the GPU refused a frame buffer")
            self._targets[key] = target
        return target

    def _scalars(self, program, **values):
        """Set float, bool and int uniforms through glUniform itself: PySide's setUniformValue resolves a plain
        Python float to the wrong overload and the uniform stays 0."""
        functions = self._context.functions()
        for name, value in values.items():
            where = program.uniformLocation(name)
            if isinstance(value, (bool, int, np.integer)):
                functions.glUniform1i(where, int(value))
            else:
                functions.glUniform1f(where, float(value))

    @staticmethod
    def _matrix(values):
        from PySide6.QtGui import QMatrix3x3
        return QMatrix3x3([float(v) for v in np.asarray(values, np.float64).reshape(9)])

    @staticmethod
    def _draw(functions, target, width, height, *textures, volume=None):
        """Draw into ``target`` with ``textures`` (GL names) on units 0, 1 …. They are bound here, last: making
        a frame buffer binds its own texture on the active unit and would replace them. ``volume``: a 3D texture
        (the Cineon LUT), on unit 3."""
        target.bind()
        for unit, name in enumerate(textures):
            functions.glActiveTexture(GL_TEXTURE0 + unit)
            functions.glBindTexture(GL_TEXTURE_2D, name)
        if volume is not None:
            functions.glActiveTexture(GL_TEXTURE0 + 3)
            functions.glBindTexture(GL_TEXTURE_3D, volume)
        functions.glActiveTexture(GL_TEXTURE0)
        functions.glViewport(0, 0, width, height)
        functions.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)

    # ------------------------------------------------------------------ rendering
    def render(self, values: np.ndarray, params, *, cyan: int = 0, magenta: int = 0, yellow: int = 0,
               density: int = 0, contrast: float = 1.0, saturation: float = 1.0, profile: str = "Natural",
               rotation: int = 0, mirror: bool = False, auto_crop: bool = False, show_clipping: bool = False,
               camera_matrix=None, denoise: bool = True, curve=None, space: str = "sRGB",
               output_float: bool = False, cube=None, cube_strength: float = 1.0):
        """The picture ``scientific.render(values, params, ...)`` gives (uint8, or float32 0..1 from a 16-bit
        buffer with ``output_float``), or None: use the CPU."""
        if self.failed or params is None or values is None:
            return None
        height, width = values.shape[:2]
        pixels = height * width
        if pixels > MAX_PIXELS or values.ndim != 3 or values.shape[2] < 3:
            return None
        if pixels > LARGE and pixels * BYTES_PER_PIXEL > physical_memory() // 4:
            return None                        # not enough memory to share with the GPU: the CPU, strip by strip
        try:
            plane = self._render(values, params, cyan, magenta, yellow, density, contrast, saturation, profile,
                                 camera_matrix, denoise, curve, space, output_float, cube, cube_strength)
        except Exception as error:             # no GPU, a driver problem: the CPU from now on
            self.failed = f"{type(error).__name__}: {error}"
            return None
        return sc.finish_plane(plane, rotation, mirror, auto_crop, show_clipping and not output_float, output_float)

    def _render(self, values, params, cyan, magenta, yellow, density, contrast, saturation, profile,
                camera_matrix, denoise, curve=None, space="sRGB", output_float=False, cube=None, cube_strength=1.0):
        from PySide6.QtGui import QImage, QVector2D, QVector3D, QVector4D
        functions = self._current()
        height, width = values.shape[:2]
        tone_contrast, shoulder, toe = sc.PROFILES.get(profile, sc.PROFILES["Natural"])
        gain = contrast * tone_contrast
        offsets = np.array([-cyan, -magenta, -yellow], np.float32) * sc.POINT + density * sc.POINT
        auto_print = bool(params.print_paper)
        model = profile == paper.NAME
        log_look = profile == cineon.NAME          # Cineon: log values through ``cube`` (or the standard conversion)
        matrix = None if camera_matrix is None or params.mono else camera_matrix
        scene = sc.print_scene_range(params) if auto_print and matrix is not None else 0.0
        sigma = sc.CHROMA_SIGMA * max(height, width) / 1600 if auto_print and denoise and not params.mono else 0.0

        source = self._texture(values).textureId()
        tone_table = self._curve(curve).textureId() if curve is not None else None
        exposure = self._target(width, height, GL_RGBA32F, "exposure")
        across = self._target(width, height, GL_RGBA32F, "across") if sigma else None
        smooth = self._target(width, height, GL_RGBA32F, "smooth") if sigma else None
        picture = self._target(width, height, GL_RGBA16 if output_float else GL_RGBA8, "picture")

        # 1. inversion: linear scan -> log exposure
        program = self._programs["invert"]
        program.bind()
        self._scalars(program, source=0)
        program.setUniformValue("base", QVector3D(*map(float, params.base)))
        program.setUniformValue("slopes", QVector3D(*map(float, params.slopes)))
        self._scalars(program, use_crosstalk=params.crosstalk is not None)
        if params.crosstalk is not None:
            program.setUniformValue("crosstalk", self._matrix(params.crosstalk))
        bounds = None if params.bounds is None else np.asarray(params.bounds, np.float64)
        self._scalars(program, use_bounds=bounds is not None)
        if bounds is not None:
            program.setUniformValue("low", QVector3D(*map(float, np.float32(bounds[0]))))
            program.setUniformValue("span", QVector3D(*[float(np.float32(max(b - a, 1e-3))) for a, b in zip(*bounds)]))
        self._scalars(program, use_balance=params.balance is not None)
        if params.balance is not None:
            program.setUniformValue("balance", QVector4D(*map(float, params.balance)))
        self._scalars(program, mono=bool(params.mono), anchor=float(params.anchor), gamma=float(params.gamma))
        program.setUniformValue("beyond", QVector2D(*map(float, sc.BEYOND_WHITE)))
        self._draw(functions, exposure, width, height, source)

        # 2. the colour part, blurred (only what the colour-noise smoothing needs)
        if sigma:
            size = int(round(sigma * 8 + 1)) | 1                        # cv2.GaussianBlur's size for float images
            radius = (size - 1) // 2
            if radius > MAX_RADIUS:
                raise GpuError("frame too large for the GPU blur")
            kernel = cv2.getGaussianKernel(size, sigma, cv2.CV_32F).ravel()[radius:]
            program = self._programs["blur"]
            program.bind()
            self._scalars(program, image=0, radius=radius)
            for index, weight in enumerate(kernel):          # one by one: PySide's array setter refuses floats
                self._scalars(program, **{f"weights[{index}]": float(weight)})
            from PySide6.QtCore import QPoint
            for image, target, direction, from_log in ((exposure, across, QPoint(1, 0), True),
                                                        (across, smooth, QPoint(0, 1), False)):
                functions.glUniform2i(program.uniformLocation("direction"), direction.x(), direction.y())
                self._scalars(program, from_log=from_log)
                self._draw(functions, target, width, height, image.texture())

        # 3. smoothing, printer lights, camera profile, saturation, tone
        program = self._programs["finish"]
        program.bind()
        self._scalars(program, exposure=0, smooth_colour=1, denoise=smooth is not None, sigma=float(sigma),
                      curve_lut=2, use_curve=tone_table is not None,
                      skin_protect=float(getattr(curve, "protect", 0.0)))
        program.setUniformValue("edge", QVector2D(*map(float, sc.CHROMA_EDGE)))
        program.setUniformValue("offsets", QVector3D(*map(float, offsets)))
        self._scalars(program, light_gain=1.0 if model or log_look else float(gain), gain=float(gain), saturation=float(saturation),
                      shoulder=float(shoulder), toe=float(toe), auto_print=auto_print, model=model,
                      use_matrix=matrix is not None)
        if matrix is not None:
            program.setUniformValue("matrix", self._matrix(matrix))
        self._scalars(program, scene=float(scene))
        program.setUniformValue("paper_density", QVector4D(paper.DMIN, paper.DMAX, paper.MID, paper.PIVOT))
        program.setUniformValue("paper_curve", QVector4D(paper.SLOPE, paper.SCENE_SLOPE, paper.TOE, paper.SHOULDER))
        # a 3D texture is always bound for the shader's sampler (a small one when no LUT is in use)
        use_cube = log_look and cube is not None and cube_strength > 0
        volume = self._cube(cube if use_cube else _NO_CUBE).textureId()
        self._scalars(program, cineon=log_look, use_cube=use_cube, cube=3)
        program.setUniformValue("cineon_scale", QVector4D(cineon.GREY, cineon.SPAN, cineon.PER_DECADE, cineon.CODES))
        if use_cube:
            self._scalars(program, cube_gamma=float(cube.gamma), cube_convert=cube.to_srgb is not None,
                          cube_strength=float(min(cube_strength, 1.0)))
            if cube.to_srgb is not None:
                program.setUniformValue("cube_to_srgb", self._matrix(cube.to_srgb))
            program.setUniformValue("cube_low", QVector3D(*map(float, cube.low)))
            program.setUniformValue("cube_high", QVector3D(*map(float, cube.high)))
        out_matrix = colour.output_matrix(space, paper=model)
        self._scalars(program, use_colour=out_matrix is not None, transfer=1 if colour.SPACES[space][1] == "bt2020" else 0)
        if out_matrix is not None:
            program.setUniformValue("out_colour", self._matrix(out_matrix))
        self._draw(functions, picture, width, height, exposure.texture(), (smooth or exposure).texture(),
                   tone_table if tone_table is not None else exposure.texture(), volume=volume)

        image = picture.toImage(False)
        picture.release()
        if output_float:                       # 16 bits a channel, for TIFF
            image = image.convertToFormat(QImage.Format.Format_RGBA64)
            rows = np.frombuffer(image.constBits(), np.uint16).reshape(image.height(), image.bytesPerLine() // 2)
            return rows[:, :width * 4].reshape(height, width, 4)[:, :, :3].astype(np.float32) / np.float32(65535.0)
        image = image.convertToFormat(QImage.Format.Format_RGB888)
        rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
        return rows[:, :width * 3].reshape(height, width, 3).copy()

    # ------------------------------------------------------------------ proof
    def self_check(self) -> bool:
        """Render a test frame on the GPU and on the CPU's exact path with every kind of setting; the GPU is
        used only if they agree (within ``TOLERANCE`` levels). The outcome is kept for the session."""
        if self.checked:
            return self.failed is None
        self.checked = True
        try:
            worst = 0.0
            for values, params, options in check_cases():
                gpu = self._render(values, params, options.get("cyan", 0), options.get("magenta", 0),
                                   options.get("yellow", 0), options.get("density", 0), options.get("contrast", 1.0),
                                   options.get("saturation", 1.0), options.get("profile", "Natural"),
                                   options.get("camera_matrix"), True, options.get("curve"),
                                   options.get("space", "sRGB"), cube=options.get("cube"),
                                   cube_strength=options.get("cube_strength", 1.0))
                cpu = np.rint(sc.render(values, params, output_float=True, **options) * 255.0)
                worst = max(worst, float(np.abs(gpu.astype(np.float32) - cpu).max()))
            if worst > TOLERANCE:
                self.failed = f"the GPU's picture differs from the CPU's by {worst:.0f} levels"
        except Exception as error:
            self.failed = f"{type(error).__name__}: {error}"
        return self.failed is None


def physical_memory() -> int:
    import os
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return 8 << 30


def check_cases():
    """(scan, parameters, render options) covering every branch of the render."""
    rng = np.random.default_rng(7)
    base = np.array([0.60, 0.35, 0.18], np.float32)
    # 240 x 360: large enough for the colour-noise blur to have a radius, small enough to check in a blink
    density = rng.uniform(0.05, 1.5, (240, 360, 1)) + rng.normal(0, 0.03, (240, 360, 3))
    values = (base * 10 ** -np.clip(density, 0, None)).astype(np.float32)
    values[:16] = base                         # a rebate
    values[-12:, :40] = 0.002                  # the holder
    stats = sc.frame_stats(values)
    roll = sc.roll_model([stats])
    auto = sc.frame_params(stats, roll, None, auto_print=True, meter=1.0)
    flat = sc.frame_params(stats, roll, None, auto_print=False)
    matrix = np.array([[1.20, -0.15, -0.05], [-0.10, 1.25, -0.15], [-0.02, -0.28, 1.30]])
    picked = sc.frame_params(stats, roll, None, auto_print=True, meter=1.0)
    picked.balance = (1.05, 0.02, 0.95, -0.03)
    mono = sc.frame_params(stats, roll, None, auto_print=True, meter=1.0)
    mono.mono = True
    bent = tone_curve.light_lut(40, -30, [(0, 0.02), (0.3, 0.22), (0.7, 0.8), (1, 0.97)])
    warm = tone_curve.light_lut(0, 0, None, (60, -20, -80, 0, 30, 0, -50, 0, 70))            # colour by tone range
    kept = tone_curve.light_lut(20, 0, None, (-90, 40, 80, 30, 0, -30, 0, -60, 0), 80)       # ... with skin held back
    # a film-print look as a 3D LUT: an S-shaped tone with the channels leaning on one another
    plain = cineon.identity_cube(17)
    grid = plain.table.astype(np.float64)
    mixed = grid @ np.array([[0.86, 0.10, 0.04], [0.06, 0.88, 0.06], [0.02, 0.12, 0.86]]).T
    look = cineon.Cube((1 / (1 + np.exp(-9.0 * (mixed - 0.45)))).astype(np.float32), plain.low, plain.high, "check")
    cinema = cineon.Cube(look.table, look.low, look.high, "cinema", "", *cineon.display_of("DCI-P3, Gamma 2.6"))
    cases = [(auto, {"profile": "Cineon"}), (auto, {"profile": "Cineon", "cube": look}),
             (flat, {"profile": "Cineon", "cube": look, "contrast": 1.2}),
             (auto, {"profile": "Cineon", "cube": cinema, "cube_strength": 0.6}),
             (auto, {"profile": "Cineon", "cube": look, "curve": kept, "space": "Display P3", "saturation": 1.2}),
             (auto, {}), (auto, {"profile": "Print"}), (auto, {"profile": "S Curve", "cyan": 6, "density": -8}),
             (auto, {"curve": bent}), (auto, {"profile": "Print", "curve": bent}), (flat, {"curve": bent}),
             (auto, {"curve": warm}), (auto, {"profile": "Print", "curve": kept}), (flat, {"curve": kept}),
             (auto, {"space": "Rec. 2020"}), (auto, {"profile": "Print", "space": "Display P3"}),
             (auto, {"saturation": 1.3, "contrast": 1.2}), (auto, {"camera_matrix": matrix}),
             (auto, {"camera_matrix": matrix, "profile": "Print", "saturation": 0.8}),
             (flat, {}), (flat, {"profile": "Flat"}), (flat, {"profile": "Print"}), (flat, {"camera_matrix": matrix}),
             (picked, {"yellow": 4}), (mono, {})]
    return [(values, params, options) for params, options in cases]
