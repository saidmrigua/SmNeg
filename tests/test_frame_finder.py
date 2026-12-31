# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Finding the film frame in a live-view picture."""
import cv2
import numpy as np
import pytest

from smneg import frame_finder


def picture(centre=(0.5, 0.5), size=(0.7, 0.62), angle=0.0, shape=(424, 640), noise=4.0, surround=6):
    """A lit orange film frame (with a darker picture inside) in a dark holder, as the live view shows it."""
    h, w = shape
    img = np.full((h, w, 3), surround, np.float32)
    box = cv2.boxPoints(((centre[0] * w, centre[1] * h), (size[0] * w, size[1] * h), angle))
    cv2.fillPoly(img, [np.round(box).astype(np.int32)], (215, 140, 80), lineType=cv2.LINE_AA)
    inner = cv2.boxPoints(((centre[0] * w, centre[1] * h), (size[0] * w * 0.9, size[1] * h * 0.8), angle))
    cv2.fillPoly(img, [np.round(inner).astype(np.int32)], (120, 70, 45), lineType=cv2.LINE_AA)
    img += np.random.default_rng(1).normal(0, noise, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


@pytest.mark.parametrize("angle", [0.0, 0.5, -1.2, 3.0, -7.5])
def test_finds_the_frame_its_tilt_and_its_place(angle):
    frame = frame_finder.find(picture(centre=(0.53, 0.47), angle=angle))
    assert frame is not None
    assert frame.tilt == pytest.approx(angle, abs=0.25)
    assert frame.offset == pytest.approx((0.03, -0.03), abs=0.006)
    assert frame.fill == pytest.approx(0.7 * 0.62, abs=0.02)
    assert not frame.level and not frame.cut()
    top_left = frame.corners[0]
    assert top_left[0] < 0.5 and top_left[1] < 0.5                     # clockwise from the top left


def test_a_square_centred_frame_is_level():
    frame = frame_finder.find(picture())
    assert frame.level and "tilt" in frame_finder.describe(frame) and "fills 43 %" in frame_finder.describe(frame)
    assert "right" in frame_finder.describe(frame_finder.find(picture(centre=(0.56, 0.5))))


def test_a_frame_running_out_of_the_picture_is_marked_cut():
    assert frame_finder.find(picture(centre=(0.7, 0.5))).cut()


def test_nothing_is_found_without_a_dark_surround_or_a_rectangle():
    assert frame_finder.find(np.full((200, 300, 3), 180, np.uint8)) is None            # the film fills the picture
    assert frame_finder.find(np.zeros((200, 300, 3), np.uint8)) is None                # the light is off
    assert frame_finder.find(picture(size=(0.2, 0.2))) is None                         # too small
    round_light = np.zeros((300, 300, 3), np.uint8)
    cv2.circle(round_light, (150, 150), 110, (220, 220, 220), -1)
    assert frame_finder.find(round_light) is None                                      # not a rectangle
    grey = np.full((200, 300, 3), 90, np.uint8)
    grey[50:150, 80:220] = 130
    assert frame_finder.find(grey) is None                                             # no real contrast


def test_the_box_is_steady_and_follows_a_real_move():
    steady = frame_finder.Steady()
    first = steady(frame_finder.find(picture(angle=1.0)))
    second = steady(frame_finder.find(picture(angle=1.4)))
    assert first.tilt < second.tilt < 1.3                                              # averaged, not jumped
    moved = steady(frame_finder.find(picture(centre=(0.6, 0.5))))
    assert moved.offset[0] == pytest.approx(0.1, abs=0.01)                             # a real move: at once
    assert steady(None) is None and steady.frame is None
