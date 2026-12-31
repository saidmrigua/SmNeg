# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Focus peaking for the Camera window's live view: the sharpest edges painted in a colour.

Works on the live-view JPEG as the camera sends it (8-bit RGB). The edge strength is the Sobel gradient of the
lightly smoothed luminance (the smoothing keeps sensor noise and film grain from lighting up everywhere when
nothing is in focus); an edge is painted when it is among the strongest of the frame AND above an absolute
floor, so a blurred frame shows little or nothing instead of its "least blurred" pixels.
"""
from __future__ import annotations

import cv2
import numpy as np

COLOURS = {
    "Red": (255, 40, 40),
    "Green": (40, 255, 80),
    "Yellow": (255, 230, 0),
    "Cyan": (0, 230, 255),
    "White": (255, 255, 255),
}
# level: (share of the frame's pixels that may light up, absolute gradient floor on a 0-255 scale)
LEVELS = {
    "Low": (0.03, 60.0),
    "Medium": (0.06, 40.0),
    "High": (0.12, 25.0),
}


def peaking_mask(rgb: np.ndarray, level: str = "Medium") -> np.ndarray:
    """Boolean (h, w) mask of the edges in focus."""
    share, floor = LEVELS.get(level, LEVELS["Medium"])
    gray = cv2.cvtColor(np.ascontiguousarray(rgb[:, :, :3]), cv2.COLOR_RGB2GRAY).astype(np.float32)
    gray = cv2.GaussianBlur(gray, (0, 0), 0.8)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    magnitude = cv2.magnitude(gx, gy) / 4.0          # Sobel 3x3 gain: back to roughly 0-255
    threshold = max(float(np.percentile(magnitude, 100.0 * (1.0 - share))), floor)
    mask = (magnitude >= threshold).astype(np.uint8)
    mask = cv2.dilate(mask, np.ones((2, 2), np.uint8))   # thin edges stay visible once the frame is scaled down
    return mask.astype(bool)


def apply_peaking(rgb: np.ndarray, colour: str = "Red", level: str = "Medium") -> np.ndarray:
    """A copy of ``rgb`` with the in-focus edges painted in ``colour``."""
    out = np.array(rgb[:, :, :3], dtype=np.uint8, copy=True)
    out[peaking_mask(out, level)] = COLOURS.get(colour, COLOURS["Red"])
    return out
