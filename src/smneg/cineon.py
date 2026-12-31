# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Cineon: the negative as a film scanner's log values, shown through a 3D look-up table (a .cube file).

**Cineon log.** Kodak's Cineon scanners described a negative by its density above the film base, in steps of
0.002 on a 10-bit scale: the base at code 95, an 18 % grey near 445, a 90 % white at 685. A negative's contrast
(gamma 0.6) puts one decade of scene exposure on 300 codes. That is exactly what SMneg measures (density above
base, balanced over the roll), so the frame is written on that scale directly:

- with Auto print, the frame's own range is used: its mid grey goes to code 445 and its highlight end to 685;
- without it (the flat master), scene exposure goes on the scale at 300 codes a decade around 445.

**The 3D LUT.** Print-film emulations and grading looks are published as .cube files that take such log values
(red, green, blue, each 0 to 1 for codes 0 to 1023) to the picture on a display. All three channels go in
together, so a LUT can do what curves cannot: a print stock's colour crossovers, its saturation falling in the
shadows. SMneg reads the file, sends the Cineon values through it (trilinear interpolation, on the CPU and as a
3D texture on the GPU) and takes the result as sRGB display values.

Without a LUT the profile shows the standard Cineon-to-linear conversion: the scene's own light, black at code
95 and white at 685, which is a soft, low-contrast picture meant for grading.

**The display a LUT was made for.** A LUT's numbers are meant for one kind of screen, and film-look LUTs say
which in a comment (DaVinci Resolve's: ``# Display: ITU-Rec.709, Gamma 2.4`` or ``DCI-P3, Gamma 2.6``). SMneg
reads that line: the values are decoded with that gamma, and a DCI-P3 LUT's colours are taken from the cinema
projector's primaries and white to sRGB's, so the picture has the light the LUT's author saw. A file that says
nothing is taken as sRGB.

**Strength.** The LUT's picture can be mixed with the standard conversion (in linear light): 100 % is the LUT
alone.

**SMneg looks.** The .cube files in ``assets/looks`` come with SMneg and are listed first in the LUT menu.
``Warm Print`` is a warm print with deep blacks and a strong contrast: a smooth fit (a tone curve for each
colour, then a quadratic colour correction held near the identity) of SMneg's own Cineon values, with Auto
print on, to a reference conversion of one roll of colour negative film. It is a look, not a film model: made on
one film under one light, and past the brightest film of that roll it runs to a neutral white.

Otherwise use your own LUT, or a film-emulation LUT you have the right to use.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import re

import numpy as np

from . import paper

NAME = "Cineon"
CODES = 1023.0
BLACK, GREY, WHITE = 95.0, 445.0, 685.0        # film base, an 18 % grey, a 90 % white
DENSITY_STEP = 0.002                           # density per code
GAMMA = 0.6                                    # the negative's contrast: density per decade of exposure
PER_DECADE = GAMMA / DENSITY_STEP              # 300 codes
SPAN = (WHITE - GREY) / (1.0 - paper.PIVOT)    # codes per unit of Auto print's normalised density
MID_GREY = 0.18
MAX_SIZE = 129                                 # largest 3D LUT read (129 ** 3 entries)


def code(linear, contrast: float = 1.0, auto: bool = True):
    """Linear light as the engine has it before its tone (Auto print: display light; flat master: scene light)
    -> Cineon log, 0..1 for codes 0..1023."""
    x = np.log10(np.maximum(np.asarray(linear, np.float64), 1e-12) / MID_GREY)
    if auto:
        value = GREY + SPAN * contrast * (paper.density_of_display(x) - paper.PIVOT)
    else:
        value = GREY + PER_DECADE * contrast * x
    return np.clip(value / CODES, 0.0, 1.0)


_BLACK_LIGHT = 10.0 ** ((BLACK - WHITE) * DENSITY_STEP / GAMMA)


def to_light(codes: np.ndarray) -> np.ndarray:
    """Cineon log (0..1) -> linear light, black at code 95 and white at 685: the standard conversion, used when
    no LUT is chosen."""
    light = np.power(10.0, (np.asarray(codes, np.float32) * np.float32(CODES) - np.float32(WHITE))
                     * np.float32(DENSITY_STEP / GAMMA))
    return np.clip((light - _BLACK_LIGHT) / (1.0 - _BLACK_LIGHT), 0.0, 1.0).astype(np.float32)


@dataclass(frozen=True, eq=False)
class Cube:
    """A 3D look-up table. ``table[blue, green, red]`` is the output colour at that grid point."""
    table: np.ndarray           # (n, n, n, 3) float32
    low: np.ndarray             # (3,) input value of the first grid point (DOMAIN_MIN)
    high: np.ndarray            # (3,) input value of the last one (DOMAIN_MAX)
    title: str = ""
    path: str = ""
    gamma: float = 0.0          # the display the table was made for: its gamma (0: the sRGB curve) ...
    to_srgb: np.ndarray | None = None      # ... and what takes its linear colours to linear sRGB (None: the same)
    display: str = "sRGB"       # ... in words

    @property
    def size(self) -> int:
        return self.table.shape[0]

    def apply(self, values: np.ndarray) -> np.ndarray:
        """Values (..., 3) through the table, trilinear interpolation; float32, as the table gives them."""
        n = self.size
        at = (np.asarray(values, np.float32) - self.low) / (self.high - self.low) * (n - 1)
        np.clip(at, 0.0, n - 1, out=at)
        base = np.minimum(at.astype(np.int32), n - 2)
        part = at - base
        r0, g0, b0 = base[..., 0], base[..., 1], base[..., 2]
        fr, fg, fb = part[..., 0:1], part[..., 1:2], part[..., 2:3]
        t = self.table
        low_blue = ((t[b0, g0, r0] * (1 - fr) + t[b0, g0, r0 + 1] * fr) * (1 - fg)
                    + (t[b0, g0 + 1, r0] * (1 - fr) + t[b0, g0 + 1, r0 + 1] * fr) * fg)
        high_blue = ((t[b0 + 1, g0, r0] * (1 - fr) + t[b0 + 1, g0, r0 + 1] * fr) * (1 - fg)
                     + (t[b0 + 1, g0 + 1, r0] * (1 - fr) + t[b0 + 1, g0 + 1, r0 + 1] * fr) * fg)
        return low_blue * (1 - fb) + high_blue * fb


class CubeError(ValueError):
    pass


def read_cube(path) -> Cube:
    """A .cube file (the Adobe / Resolve format) with a 3D table. CubeError says what is wrong with it."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise CubeError(f"{path.name} cannot be read: {error}") from error
    size, title, low, high, rows = None, "", [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], []
    gamma, to_srgb, display = 0.0, None, "sRGB"
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#") and not rows:
            said = re.search(r"display\s*:\s*(.+)", line, re.I)
            if said:
                gamma, to_srgb, display = display_of(said.group(1))
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        head = line.split(None, 1)
        key = head[0].upper()
        try:
            if key == "TITLE":
                title = head[1].strip().strip('"') if len(head) > 1 else ""
            elif key == "LUT_3D_SIZE":
                size = int(head[1])
            elif key == "LUT_1D_SIZE":
                raise CubeError(f"{path.name} is a 1D LUT: SMneg needs a 3D one (LUT_3D_SIZE)")
            elif key in ("DOMAIN_MIN", "DOMAIN_MAX"):
                numbers = [float(v) for v in head[1].split()]
                if len(numbers) != 3:
                    raise ValueError
                (low if key == "DOMAIN_MIN" else high)[:] = numbers
            elif key[0].isalpha():
                continue                               # other keywords (LUT_3D_INPUT_RANGE …): not needed here
            else:
                numbers = [float(v) for v in line.split()]
                if len(numbers) != 3:
                    raise ValueError
                rows.append(numbers)
        except CubeError:
            raise
        except (ValueError, IndexError) as error:
            raise CubeError(f"{path.name}, line {number}: not understood ({line[:40]})") from error
    if size is None:
        raise CubeError(f"{path.name} has no LUT_3D_SIZE: it is not a 3D .cube file")
    if not 2 <= size <= MAX_SIZE:
        raise CubeError(f"{path.name}: a table of {size} points a side is not supported (2 to {MAX_SIZE})")
    if len(rows) != size ** 3:
        raise CubeError(f"{path.name}: {len(rows)} entries, {size ** 3} expected for size {size}")
    table = np.asarray(rows, np.float32).reshape(size, size, size, 3)          # red changes fastest: [b][g][r]
    if not np.isfinite(table).all():
        raise CubeError(f"{path.name} has values that are not numbers")
    low, high = np.asarray(low, np.float32), np.asarray(high, np.float32)
    if not (high > low).all():
        raise CubeError(f"{path.name}: DOMAIN_MAX must be above DOMAIN_MIN")
    return Cube(np.ascontiguousarray(table), low, high, title, str(path), gamma, to_srgb, display)


DCI_WHITE = (0.314, 0.351)                     # the cinema projector's white
P3 = ((0.680, 0.320), (0.265, 0.690), (0.150, 0.060))


def display_of(text: str):
    """(gamma, matrix to linear sRGB or None, name) from what a LUT says of its display, e.g. "ITU-Rec.709,
    Gamma 2.4" or "DCI-P3, Gamma 2.6". What is not said is sRGB's."""
    from . import colour
    found = re.search(r"gamma\s*([0-9]+(?:\.[0-9]+)?)", text, re.I)
    gamma = float(found.group(1)) if found and 1.0 <= float(found.group(1)) <= 3.0 else 0.0
    matrix, name = None, "sRGB"
    if re.search(r"p3", text, re.I):
        d65 = bool(re.search(r"d65|display\s*p3", text, re.I))
        white = colour.D65 if d65 else DCI_WHITE
        # colours as they are on that screen, taken as they are to sRGB's (no adaptation: a look made for D65 on a
        # DCI projector is neutral again on a D65 screen)
        matrix = np.linalg.solve(colour.rgb_to_xyz(colour.SPACES["sRGB"][0]), colour.rgb_to_xyz(P3, white)).astype(np.float32)
        name = "P3 (D65)" if d65 else "DCI-P3"
    elif re.search(r"709", text):
        name = "Rec.709"
    return gamma, matrix, name + (f", gamma {gamma:g}" if gamma else "")


def decode_display(values: np.ndarray, gamma: float = 0.0) -> np.ndarray:
    """What a LUT gives (display values) as linear light 0..1: by that display's gamma, or the sRGB curve."""
    v = np.clip(values, 0.0, 1.0)
    if gamma:
        return np.power(v, np.float32(gamma)).astype(np.float32)
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4)).astype(np.float32)


def light(codes: np.ndarray, cube: Cube | None, strength: float = 1.0) -> np.ndarray:
    """Cineon log -> display light (linear sRGB): through the LUT, or the standard conversion without one;
    ``strength`` below 1 mixes the two."""
    if cube is None or strength <= 0:
        return to_light(codes)
    shown = decode_display(cube.apply(codes), cube.gamma)
    if cube.to_srgb is not None:
        shown = np.clip(shown @ cube.to_srgb.T, 0.0, 1.0)
    if strength < 1:
        plain = to_light(codes)
        shown = plain + np.float32(strength) * (shown - plain)
    return shown


def identity_cube(size: int = 17) -> Cube:
    """A table that changes nothing (tests, and a check of a reader of .cube files)."""
    axis = np.linspace(0.0, 1.0, size, dtype=np.float32)
    blue, green, red = np.meshgrid(axis, axis, axis, indexing="ij")
    return Cube(np.stack([red, green, blue], axis=-1), np.zeros(3, np.float32), np.ones(3, np.float32), "identity")


def write_cube(cube: Cube, path) -> None:
    lines = [f'TITLE "{cube.title}"', f"LUT_3D_SIZE {cube.size}",
             "DOMAIN_MIN " + " ".join(f"{v:g}" for v in cube.low), "DOMAIN_MAX " + " ".join(f"{v:g}" for v in cube.high)]
    lines += [" ".join(f"{v:.6f}" for v in row) for row in cube.table.reshape(-1, 3)]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
