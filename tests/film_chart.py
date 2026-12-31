# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""A chart of 24 patches 'photographed on film' with the synthetic film + camera model (shared by tests)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent / "audit"))
from audit_color import LIGHTS, STOCKS, expose  # noqa: E402

from smneg import film_profile as fp  # noqa: E402


def reflectance(chart):
    """Linear sRGB reflectance of a chart's 24 colours, in the ColorChecker's order."""
    xyz = fp.lab_to_xyz(fp.reference_lab_d65(chart.lab_d50), fp._D65)
    return np.clip(xyz @ np.linalg.inv(fp._SRGB_TO_XYZ_D65).T, 0.003, 1.0)


CHART_REFLECTANCE = reflectance(fp.COLORCHECKER)


def chart_negative(stock="Portra-like", light="D65", ev=0.0, h=400, w=600, chart=fp.COLORCHECKER):
    """Returns (raw linear scan, 24 patch centres (x, y), true film base, patch pitch). The patches lie where
    ``chart`` puts them; the centres are in the ColorChecker's order of colours whatever the chart."""
    colours = reflectance(chart)
    refl = np.full((h, w, 3), 0.18)
    ph, pw = h // 6, w // 8
    centres = np.zeros((24, 2))
    for cell, patch in enumerate(chart.places):
        r, c = divmod(cell, 6)
        y0, x0 = h // 6 + r * ph, w // 8 + c * pw
        refl[y0 + 3:y0 + ph - 3, x0 + 3:x0 + pw - 3] = colours[patch]
        centres[patch] = (x0 + pw / 2, y0 + ph / 2)
    rebate = np.zeros((h, w), bool)
    rebate[:12] = rebate[-12:] = True
    raw = expose(refl, rebate, STOCKS[stock], LIGHTS[light], ev)
    return raw, centres, np.median(raw[rebate], axis=0), pw
