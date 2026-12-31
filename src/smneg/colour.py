# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Colour spaces: the RA-4 paper's primaries, the Rec.2020 working space and the output spaces.

The Print profile gives the light of each of the paper's three layers (paper.py). A chromogenic (RA-4) paper
makes its colours with three dyes, and its red, green and blue are not a display's: the three values are read
as RGB in the paper's own primaries and taken into linear **Rec.2020**, a space wide enough to hold every colour
the paper can make (all coefficients below are positive), and from there to the output space: sRGB for the
screen, and sRGB, Display P3 or Rec.2020 for exported files.

``PAPER_PRIMARIES`` come from a spectral model of the paper's dyes (tools/ra4_primaries.py): the chromaticity,
under D50, of the paper's red (magenta + yellow dye at full density), green (cyan + yellow) and blue (cyan +
magenta). They are a model of a modern RA-4 dye set, not a measurement of one product. Paper white is taken to
the output's white (media-relative), so greys stay exactly neutral.
"""
from __future__ import annotations

import numpy as np

D65 = (0.3127, 0.3290)
PAPER_PRIMARIES = ((0.6236, 0.3379), (0.2663, 0.6128), (0.1703, 0.1063))      # tools/ra4_primaries.py
SPACES = {
    # name: (primaries xy: R, G, B; transfer curve)
    "sRGB": (((0.640, 0.330), (0.300, 0.600), (0.150, 0.060)), "srgb"),
    "Display P3": (((0.680, 0.320), (0.265, 0.690), (0.150, 0.060)), "srgb"),
    "Rec. 2020": (((0.708, 0.292), (0.170, 0.797), (0.131, 0.046)), "bt2020"),
}
WORKING = "Rec. 2020"


def rgb_to_xyz(primaries, white=D65) -> np.ndarray:
    """Linear RGB with these primaries (xy) and white point -> XYZ, with Y = 1 for white."""
    columns = np.array([[x / y, 1.0, (1.0 - x - y) / y] for x, y in primaries]).T
    w = np.array([white[0] / white[1], 1.0, (1.0 - white[0] - white[1]) / white[1]])
    return columns * np.linalg.solve(columns, w)


def matrix(source: str, target: str) -> np.ndarray:
    """Linear RGB of one space -> linear RGB of another ("paper" is the RA-4 paper's own)."""
    def to_xyz(name):
        return rgb_to_xyz(PAPER_PRIMARIES if name == "paper" else SPACES[name][0])
    return np.linalg.solve(to_xyz(target), to_xyz(source))


PAPER_TO_WORKING = matrix("paper", WORKING)


def output_matrix(space: str = "sRGB", paper: bool = False) -> np.ndarray | None:
    """What takes the engine's display light to ``space``: from the paper's primaries through Rec.2020 (the
    Print profile), or from sRGB primaries (the other profiles; None when nothing changes)."""
    if paper:
        return (matrix(WORKING, space) @ PAPER_TO_WORKING).astype(np.float32)
    return None if space == "sRGB" else matrix("sRGB", space).astype(np.float32)


_BT2020_ALPHA, _BT2020_BETA = 1.09929682680944, 0.018053968510807


def encode(linear: np.ndarray, space: str = "sRGB") -> np.ndarray:
    """Linear light 0..1 -> the space's encoded values (float32)."""
    x = np.clip(linear, 0.0, 1.0)
    if SPACES[space][1] == "bt2020":
        return np.where(x < _BT2020_BETA, 4.5 * x, _BT2020_ALPHA * np.power(x, 0.45) - (_BT2020_ALPHA - 1)).astype(np.float32)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055).astype(np.float32)


def decode(encoded: np.ndarray, space: str = "sRGB") -> np.ndarray:
    v = np.clip(encoded, 0.0, 1.0)
    if SPACES[space][1] == "bt2020":
        return np.where(v < 4.5 * _BT2020_BETA, v / 4.5, np.power((v + (_BT2020_ALPHA - 1)) / _BT2020_ALPHA, 1 / 0.45))
    return np.where(v <= 0.04045, v / 12.92, np.power((v + 0.055) / 1.055, 2.4))


def convert_encoded(image: np.ndarray, space: str, paper: bool = False) -> np.ndarray:
    """An sRGB-encoded picture (uint8, uint16 or float 0..1) in another space, same type (the Classic engine,
    which has no linear output of its own). ``paper``: its channels are the paper's light (the Print profile)."""
    change = output_matrix(space, paper)
    if change is None:
        return image
    scale = {np.dtype(np.uint8): 255.0, np.dtype(np.uint16): 65535.0}.get(image.dtype, 1.0)
    linear = decode(image.astype(np.float32) / scale) @ change.T
    out = encode(linear, space) * scale
    return out.astype(np.float32) if scale == 1.0 else np.rint(out).astype(image.dtype)


_ICC: dict = {}


def icc_profile(space: str) -> bytes:
    """The ICC profile that says a file is in ``space`` (made by Qt: no profile files are shipped)."""
    if space not in _ICC:
        from PySide6.QtGui import QColorSpace
        named = {"sRGB": QColorSpace.NamedColorSpace.SRgb, "Display P3": QColorSpace.NamedColorSpace.DisplayP3,
                 "Rec. 2020": QColorSpace.NamedColorSpace.Bt2020}[space]
        _ICC[space] = bytes(QColorSpace(named).iccProfile())
    return _ICC[space]
