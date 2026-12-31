# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Shadows, highlights and a free curve: the last tone adjustments, on display values.

All three act on the picture's display value (0 = black, 1 = white, the sRGB-encoded scale the eye reads as even
steps), one channel at a time, after the engine's tone and before the output colour:

- **Shadows** bends the lower tones up or down and leaves black and white where they are;
- **Highlights** does the same for the upper tones;
- the **curve** goes through the points you place: a smooth line that never turns back on itself (monotone), so
  tones never reverse.

``light_lut`` gives the three as one look-up table on linear light, which is what the engines hold at that point
(CPU and GPU use the same table); ``display_lut`` gives it on display values (the Classic engine, 8-bit pictures).

**Colour by tone range.** After those, the colour of the shadows, of the midtones and of the highlights can each
be moved on its own, with the printer lights' three directions (cyan, magenta, yellow): +C takes red out of that
range, as +C does for the whole picture. Each range is a bump on the display scale (shadows around a quarter,
midtones around the half, highlights around three quarters) that leaves pure black and pure white alone. The
tables then differ per channel (``Tone``).

**Skin protection.** Skin has a narrow range of colour whatever its tone, and a balance that suits a scene's
shadows can turn a face green or magenta. ``skin`` (0 to 100) holds the colour balance back where the picture
has skin's colour (``skin_mask``, measured before the balance): at 100 skin keeps the colour it had.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

LIMIT = 100                    # the sliders run from -LIMIT to +LIMIT
LIGHT_STEPS = 16384            # entries of the table on linear light (fine enough near black)
MAX_POINTS = 16
IDENTITY = ((0.0, 0.0), (1.0, 1.0))
RANGES = ("Shadows", "Midtones", "Highlights")
BALANCE_STRENGTH = 0.08        # display value moved by 100 points at a range's centre (about 20 levels of 255)
NO_BALANCE = (0,) * 9          # shadows C M Y, midtones C M Y, highlights C M Y
NO_BLACK = (0.0,) * 3          # the black point: red, green, blue display values that become black
BLACK_LIMIT = 0.6              # a black point is a dark tone: never above this display value


def _srgb(linear):
    return np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.power(np.maximum(linear, 0.0), 1 / 2.4) - 0.055)


def _linear(value):
    return np.where(value <= 0.04045, value / 12.92, np.power((value + 0.055) / 1.055, 2.4))


def bend(v, shadows: int = 0, highlights: int = 0):
    """Shadows and highlights on display values. Each is a bend anchored at black and white whose slope stays
    positive at the sliders' ends: +100 lifts strongly, -100 darkens without ever reversing tones."""
    v = np.asarray(v, np.float64)
    s, h = np.clip(shadows, -LIMIT, LIMIT) / LIMIT, np.clip(highlights, -LIMIT, LIMIT) / LIMIT
    v = v + (1.5 * s if s > 0 else 0.9 * s) * v * (1 - v) ** 2          # strongest at a third of the scale
    v = v + (0.9 * h if h > 0 else 1.5 * h) * (1 - v) * v ** 2          # strongest at two thirds
    return np.clip(v, 0.0, 1.0)


def clean_points(points) -> tuple:
    """Control points as a sorted tuple of (x, y) in 0..1 with distinct x; the identity when there are none.
    The curve is held flat before its first point and after its last."""
    if not points:
        return IDENTITY
    pairs = sorted((min(max(float(x), 0.0), 1.0), min(max(float(y), 0.0), 1.0)) for x, y in points)
    out = []
    for x, y in pairs[:MAX_POINTS]:
        if out and x - out[-1][0] < 1e-4:
            continue
        out.append((x, y))
    return tuple(out) if len(out) >= 2 else IDENTITY


def spline(points, v):
    """The curve through ``points`` at ``v``: a monotone cubic (Fritsch-Carlson), so it has no overshoot between
    points and never decreases where the points do not."""
    points = clean_points(points)
    x = np.array([p[0] for p in points])
    y = np.array([p[1] for p in points])
    v = np.asarray(v, np.float64)
    width = np.diff(x)
    slope = np.diff(y) / width
    tangent = np.empty(len(x))
    tangent[0], tangent[-1] = slope[0], slope[-1]
    for k in range(1, len(x) - 1):
        if slope[k - 1] * slope[k] <= 0:
            tangent[k] = 0.0                                  # a turning point: flat
        else:                                                 # weighted harmonic mean of the two slopes
            a, b = 2 * width[k] + width[k - 1], width[k] + 2 * width[k - 1]
            tangent[k] = (a + b) / (a / slope[k - 1] + b / slope[k])
    index = np.clip(np.searchsorted(x, v, side="right") - 1, 0, len(x) - 2)
    t = (np.clip(v, x[0], x[-1]) - x[index]) / width[index]
    h00, h10 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t
    h01, h11 = -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
    out = h00 * y[index] + h10 * width[index] * tangent[index] + h01 * y[index + 1] + h11 * width[index] * tangent[index + 1]
    return np.clip(out, 0.0, 1.0)


def apply(v, shadows: int = 0, highlights: int = 0, points=None):
    """Display value(s) through shadows, highlights and the curve."""
    return spline(points, bend(v, shadows, highlights))


def range_weights(v):
    """How much a display value belongs to the shadows, the midtones and the highlights: three bumps that are 1
    at a quarter, the half and three quarters of the scale, and 0 at black and at white."""
    v = np.asarray(v, np.float64)
    return (256 / 27) * v * (1 - v) ** 3, (4 * v * (1 - v)) ** 2, (256 / 27) * v ** 3 * (1 - v)


def clean_balance(balance) -> tuple:
    """Nine whole numbers between -LIMIT and LIMIT (shadows C M Y, midtones C M Y, highlights C M Y)."""
    if not balance:
        return NO_BALANCE
    values = tuple(int(np.clip(round(float(v)), -LIMIT, LIMIT)) for v in list(balance)[:9])
    return values + (0,) * (9 - len(values))


def clean_black(black) -> tuple:
    """The black point as three display values (red, green, blue) between 0 and BLACK_LIMIT; none: zeros."""
    if not black:
        return NO_BLACK
    values = tuple(round(float(np.clip(v, 0.0, BLACK_LIMIT)), 5) for v in list(black)[:3])
    return values if len(values) == 3 and any(values) else NO_BLACK


def from_black(v, black: float):
    """Display value(s) with ``black`` moved to 0 and white kept: a straight line between them, as the black
    eyedropper of a curves tool does. Each channel has its own, so a tinted shadow becomes a neutral black."""
    v = np.asarray(v, np.float64)
    return np.clip((v - black) / (1.0 - black), 0.0, 1.0) if black else v


def balance_channels(v, balance):
    """Display value(s) with the colour of each tone range moved: (3, ...) red, green, blue. +C lowers red,
    +M lowers green, +Y lowers blue, as the printer lights do."""
    v = np.asarray(v, np.float64)
    weights = range_weights(v)
    amounts = np.array(clean_balance(balance), np.float64).reshape(3, 3) / LIMIT * BALANCE_STRENGTH
    return np.stack([np.clip(v - sum(amounts[tone, channel] * weights[tone] for tone in range(3)), 0.0, 1.0)
                     for channel in range(3)])


def _ramp(x, low, high):
    t = np.clip((x - low) / (high - low), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)                       # GLSL's smoothstep


def skin_mask(display: np.ndarray) -> np.ndarray:
    """How much each pixel of a picture (display values 0..1, (..., 3)) has the colour of skin, 0 to 1.

    Skin of every tone falls in a small region of the red-difference / blue-difference plane (BT.601): some red
    above its brightness, blue below it, and the two in a steady proportion (its hue). The proportion is what
    tells skin from pink and red (less blue missing) and from beige stone, sand and wood (more). It is a mask of
    colour, not of faces: things with skin's colour are held back too."""
    r, g, b = display[..., 0], display[..., 1], display[..., 2]
    light = 0.299 * r + 0.587 * g + 0.114 * b
    red, blue = 0.713 * (r - light), 0.564 * (light - b)                 # both positive for skin
    hue = blue / np.maximum(red, 1e-4)
    return (_ramp(red, 0.02, 0.05) * (1 - _ramp(red, 0.15, 0.20)) * _ramp(hue, 0.45, 0.60) * (1 - _ramp(hue, 0.95, 1.15))
            * _ramp(light, 0.12, 0.20) * (1 - _ramp(light, 0.92, 0.98))).astype(np.float32)


@dataclass(frozen=True, eq=False)
class Tone:
    """The tone adjustments with a colour balance: tables on linear light per channel, the one without the
    balance (what skin goes back to) and how much skin is held back."""
    tables: np.ndarray          # (3, LIGHT_STEPS + 1) float32: red, green, blue
    plain: np.ndarray           # (LIGHT_STEPS + 1,) float32: without the colour balance
    plain_display: np.ndarray   # the same as display values (for the skin mask)
    protect: float              # 0..1

    def __len__(self):
        return self.tables.shape[1]


def is_identity(shadows: int = 0, highlights: int = 0, points=None) -> bool:
    return not shadows and not highlights and clean_points(points) == IDENTITY


def _key(shadows, highlights, points):
    return int(shadows), int(highlights), clean_points(points)


@lru_cache(maxsize=32)
def _light(shadows, highlights, points):
    light = np.arange(LIGHT_STEPS + 1, dtype=np.float64) / LIGHT_STEPS
    out = _linear(apply(_srgb(light), shadows, highlights, points))
    return np.maximum.accumulate(out).astype(np.float32)


@lru_cache(maxsize=32)
def _display8(shadows, highlights, points):
    return np.rint(apply(np.arange(256) / 255.0, shadows, highlights, points) * 255).astype(np.uint8)


@lru_cache(maxsize=32)
def _tone(shadows, highlights, points, balance, skin, black=NO_BLACK):
    light = np.arange(LIGHT_STEPS + 1, dtype=np.float64) / LIGHT_STEPS
    encoded = _srgb(light)
    # what skin goes back to: the tone without any change of colour (the black point's brightness alone)
    display = apply(from_black(encoded, float(np.mean(black))), shadows, highlights, points)
    plain = np.maximum.accumulate(_linear(display)).astype(np.float32)
    channels = np.stack([balance_channels(apply(from_black(encoded, black[c]), shadows, highlights, points), balance)[c]
                         for c in range(3)])
    tables = np.maximum.accumulate(_linear(channels), axis=1).astype(np.float32)
    protect = skin / LIMIT if balance != NO_BALANCE else 0.0
    return Tone(tables, plain, np.maximum.accumulate(display).astype(np.float32), protect)


def light_lut(shadows: int = 0, highlights: int = 0, points=None, balance=None, skin: int = 0, black=None):
    """The adjustments on linear light: one table (LIGHT_STEPS + 1 entries, float32), a ``Tone`` when the colour
    of the tone ranges is moved or a black point is set (each channel its own table), or None when nothing is
    changed."""
    balance, black = clean_balance(balance), clean_black(black)
    if balance != NO_BALANCE or black != NO_BLACK:
        return _tone(*_key(shadows, highlights, points), balance, int(np.clip(skin, 0, LIMIT)), black)
    return None if is_identity(shadows, highlights, points) else _light(*_key(shadows, highlights, points))


def through_light(light: np.ndarray, lut) -> np.ndarray:
    """Linear light 0..1 (rows of red, green, blue) through a ``light_lut``."""
    index = np.clip(light, 0.0, 1.0) * (len(lut) - 1)
    index += 0.5
    index = index.astype(np.int32)
    if not isinstance(lut, Tone):
        return lut[index]
    out = np.empty(light.shape, np.float32)
    for channel in range(3):
        out[..., channel] = lut.tables[channel][index[..., channel]]
    if lut.protect > 0:
        keep = skin_mask(lut.plain_display[index]) * np.float32(lut.protect)
        out += (lut.plain[index] - out) * keep[..., None]
    return out


def through_display(image: np.ndarray, shadows: int = 0, highlights: int = 0, points=None, balance=None,
                    skin: int = 0) -> np.ndarray:
    """An encoded picture (uint8, uint16 or float 0..1) through the adjustments, same type (the Classic engine)."""
    balance = clean_balance(balance)
    if balance == NO_BALANCE:
        if is_identity(shadows, highlights, points):
            return image
        key = _key(shadows, highlights, points)
        if image.dtype == np.uint8:
            return _display8(*key)[image]
        scale = 65535.0 if image.dtype == np.uint16 else 1.0
        out = apply(image.astype(np.float32) / scale, *key) * scale
        return np.rint(out).astype(np.uint16) if image.dtype == np.uint16 else out.astype(np.float32)
    scale = {np.dtype(np.uint8): 255.0, np.dtype(np.uint16): 65535.0}.get(image.dtype, 1.0)
    plain = apply(image[..., :3].astype(np.float32) / scale, *_key(shadows, highlights, points)).astype(np.float32)
    out = np.empty_like(plain)
    for channel in range(3):
        out[..., channel] = balance_channels(plain[..., channel], balance)[channel]
    protect = float(np.clip(skin, 0, LIMIT)) / LIMIT
    if protect > 0:
        out += (plain - out) * (skin_mask(plain) * np.float32(protect))[..., None]
    out *= scale
    return out.astype(np.float32) if scale == 1.0 else np.rint(out).astype(image.dtype)
