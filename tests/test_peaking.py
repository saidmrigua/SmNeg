# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
import cv2
import numpy as np

from smneg import peaking


def chart(blur=0.0):
    img = np.full((200, 300, 3), 200, np.uint8)
    for x in range(10, 300, 12):
        img[:, x:x + 2] = 30
    return cv2.GaussianBlur(img, (0, 0), blur) if blur else img


def test_sharp_edges_are_marked_and_blurred_ones_are_not():
    assert peaking.peaking_mask(chart(), "Medium").mean() > 0.05
    assert peaking.peaking_mask(chart(blur=4), "Medium").mean() < 0.01


def test_flat_frame_shows_nothing():
    flat = np.full((120, 160, 3), 128, np.uint8)
    flat += np.random.default_rng(0).integers(0, 3, flat.shape, dtype=np.uint8)   # a little sensor noise
    assert peaking.peaking_mask(flat, "High").mean() == 0


def test_higher_sensitivity_marks_at_least_as_much():
    img = chart(blur=1.2)
    low, medium, high = (peaking.peaking_mask(img, lvl).mean() for lvl in ("Low", "Medium", "High"))
    assert low <= medium <= high


def test_apply_paints_the_colour_and_keeps_the_rest(monkeypatch):
    img = chart()
    mask = peaking.peaking_mask(img, "Medium")
    # one mask for both: the chart's edges are all equally strong, and two runs can differ in the last digit
    monkeypatch.setattr(peaking, "peaking_mask", lambda rgb, level: mask)
    out = peaking.apply_peaking(img, "Green", "Medium")
    assert (out[mask] == peaking.COLOURS["Green"]).all()
    assert (out[~mask] == img[~mask]).all()
    assert out is not img
