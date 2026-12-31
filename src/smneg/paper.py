# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Printing paper as a tone model: the "Print" profile.

A negative is printed by shining light through it onto paper. Where the film is dense (the scene's highlights)
little light arrives and the paper stays light; where it is thin (the shadows) the paper goes dark. A paper's
characteristic curve gives its reflection density against log exposure: a straight middle part (its slope is the
paper's grade) between two soft ends, a toe into paper white and a shoulder into paper black. The print's
brightness is the paper's reflectance, 10 ** -density.

Here the exposure axis is the film's density, normalised by Auto print between the frame's shadow and highlight
ends (0 and 1), which is what choosing a paper grade for a negative does: its density range is fitted onto the
paper's exposure range. Mid grey (18 %, paper density 0.74) is printed from the film density at ``PIVOT``.

Compared with the Natural profile (the normalised density shown through a 1/1.4 power): highlights roll off into
paper white instead of clipping, mid-tones have a paper's contrast, and shadows keep the deep black of the print.
"""
from __future__ import annotations

import numpy as np

NAME = "Print"
DMIN, DMAX = 0.05, 2.00        # reflection density of paper white and of paper black
MID = 0.74                     # paper density of an 18 % grey (10 ** -0.74 = 0.18)
PIVOT = 0.44                   # normalised film density printed as mid grey
SLOPE = 2.3                    # paper density per unit of normalised film density (the grade)
SCENE_SLOPE = 1.4              # the same on scene log exposure (flat master): the system's contrast
TOE, SHOULDER = 4.0, 10.0      # sharpness of the knees into paper white (long, soft) and paper black (short)
POWER = 1.4                    # Auto print shows normalised density through a 1/1.4 power (see scientific.py)
MID_GREY = 0.18
_WHITE, _BLACK = 10.0 ** -DMIN, 10.0 ** -DMAX


def _softplus(z, sharpness):
    """A smooth max(z, 0)."""
    return np.logaddexp(0.0, sharpness * z) / sharpness


def _print(density):
    """Paper density -> light of the print, 0 (paper black) .. 1 (paper white)."""
    density = DMIN + _softplus(density - DMIN, TOE)             # highlights: a long toe into paper white
    density = DMAX - _softplus(DMAX - density, SHOULDER)        # shadows: a short shoulder into paper black
    return np.clip((np.power(10.0, -density) - _BLACK) / (_WHITE - _BLACK), 0.0, 1.0)


def from_density(n, contrast: float = 1.0):
    """Normalised film density (0 = the frame's shadow end, 1 = its highlight end) -> print light 0..1."""
    return _print(MID - SLOPE * contrast * (np.asarray(n, np.float64) - PIVOT))


def from_scene(x, contrast: float = 1.0):
    """Scene log10 exposure relative to mid grey (the flat master) -> print light 0..1."""
    return _print(MID - SCENE_SLOPE * contrast * np.asarray(x, np.float64))


def density_of_display(x):
    """Auto print's log exposure (a display value: log10 of its linear light over mid grey) -> the normalised
    film density it came from."""
    linear = MID_GREY * np.power(10.0, np.clip(np.asarray(x, np.float64), -12.0, 12.0))
    value = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.power(linear, 1 / 2.4) - 0.055)
    return np.power(np.maximum(value, 0.0), POWER)


def tone(linear, contrast: float = 1.0, auto: bool = True):
    """Linear light as the engine has it before its tone (Auto print: display light; flat master: scene light)
    -> print light 0..1."""
    x = np.log10(np.maximum(np.asarray(linear, np.float64), 1e-12) / MID_GREY)
    return from_density(density_of_display(x), contrast) if auto else from_scene(x, contrast)


def classic_curve(levels):
    """The Classic engine's display levels (0..1, already density ** (1 / 1.4)) through the paper."""
    v = from_density(np.power(np.clip(levels, 0.0, 1.0), POWER))
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * np.power(v, 1 / 2.4) - 0.055)
