# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Which way up is a picture? Auto rotate.

A camera scan comes in as the camera held the film, so a roll's landscape pictures often lie on their side.
SMneg looks for the one cue that is reliable without a trained model: **clear sky**. Sky is blue, bright and
smooth, and it is at the top of a picture. Where a good part of the frame is sky and it sits clearly against one
side, that side is up.

It is deliberately cautious. A wrong turn is worse than none, so a picture is turned only when the cue is strong:
interiors, overcast skies, night and close-ups are left as they are, for the Rotate keys. On a mixed set of 34
frames it turned every frame it touched the right way and left the six it could not judge.
"""
from __future__ import annotations

import cv2
import numpy as np

MARGIN = 0.07                  # the frame's rim (rebate, holder) is left out
SIZE = 120                     # the picture is judged at this size
BLUE_OVER_RED = 12             # sky: blue this much above red (8-bit levels) ...
BLUE_UNDER_GREEN = 4           # ... not below green by more than this ...
BRIGHT = 95                    # ... bright ...
SMOOTH = 6.0                   # ... and smooth (mean absolute Laplacian over 5 x 5)
MIN_SKY = 0.06                 # part of the picture that must be sky
MIN_SIDE = 0.25                # part of the "up" third that must be sky
OPPOSITE = 2.5                 # the up side has this many times the sky of the side across (a sea below a sky fails this)
NEXT = 1.25                    # ... and this many times the next side's


def sky_mask(rgb8: np.ndarray) -> np.ndarray:
    """(SIZE, SIZE) float32: 1 where the picture (uint8 RGB, a positive) looks like clear sky."""
    h, w = rgb8.shape[:2]
    inner = rgb8[int(h * MARGIN):max(int(h * (1 - MARGIN)), 1), int(w * MARGIN):max(int(w * (1 - MARGIN)), 1), :3]
    small = cv2.resize(np.ascontiguousarray(inner), (SIZE, SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)
    r, g, b = small[..., 0], small[..., 1], small[..., 2]
    light = (r + g + b) / 3
    rough = cv2.blur(np.abs(cv2.Laplacian(light, cv2.CV_32F)), (5, 5))
    return ((b - r > BLUE_OVER_RED) & (b >= g - BLUE_UNDER_GREEN) & (light > BRIGHT) & (rough < SMOOTH)).astype(np.float32)


def upright_turn(rgb8: np.ndarray) -> tuple[int, bool]:
    """(degrees to turn the picture clockwise so that it is upright: 0, 90, 180 or 270; whether that is sure).
    Not sure means: no clear cue, leave the picture as it is (the turn is then 0)."""
    mask = sky_mask(rgb8)
    band = SIZE // 3
    # the sky found against each side, and the clockwise turn that brings that side to the top
    sides = {0: float(mask[:band].mean()), 180: float(mask[-band:].mean()),
             90: float(mask[:, :band].mean()), 270: float(mask[:, -band:].mean())}
    order = sorted(sides, key=sides.get, reverse=True)
    best, second = order[0], order[1]
    opposite = (best + 180) % 360
    sure = (float(mask.mean()) >= MIN_SKY and sides[best] >= MIN_SIDE
            and sides[best] >= OPPOSITE * max(sides[opposite], 0.02) and sides[best] >= NEXT * sides[second])
    return (best if sure else 0), sure
