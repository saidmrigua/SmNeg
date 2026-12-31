# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The precision level: how square the camera is to the film, read off the holder's opening in the picture."""
import cv2
import numpy as np
import pytest

from smneg import frame_finder


def opening(corners, size=(1024, 683), noise=3.0, seed=0):
    """A live-view picture: a lit opening with these corners (pixels, clockwise from the top left) in a dark
    holder, soft edges and sensor noise."""
    w, h = size
    big = np.zeros((h * 4, w * 4), np.uint8)
    cv2.fillConvexPoly(big, (np.asarray(corners) * 4 * 16).astype(np.int32), 200, lineType=cv2.LINE_AA, shift=4)
    grey = cv2.resize(big, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) + 12
    grey = cv2.GaussianBlur(grey, (0, 0), 1.2)
    grey += np.random.default_rng(seed).normal(0, noise, grey.shape)
    picture = np.clip(grey, 0, 255).astype(np.uint8)
    return np.dstack([picture, (picture * 0.6).astype(np.uint8), (picture * 0.35).astype(np.uint8)])   # orange film


def expected(corners):
    c = np.asarray(corners, float)
    top, right, bottom, left = (np.linalg.norm(c[(i + 1) % 4] - c[i]) for i in range(4))
    return (np.degrees(np.arctan2(left - right, (top + bottom) / 2)),
            np.degrees(np.arctan2(top - bottom, (left + right) / 2)))


def measure(corners, **kwargs):
    picture = opening(corners, **kwargs)
    frame = frame_finder.find(picture)
    assert frame is not None
    return frame_finder.measure_level(picture, frame)


def test_a_square_opening_reads_level():
    level = measure([(212, 141), (812, 141), (812, 541), (212, 541)])
    assert abs(level.across) < 0.02 and abs(level.along) < 0.02 and abs(level.turn) < 0.02
    assert level.level and frame_finder.describe_level(level) == "square to the film"


@pytest.mark.parametrize("corners, words", [
    ([(212, 139.5), (812, 142.5), (812, 539.5), (212, 542.5)], "left side nearer"),      # left edge 6 px longer
    ([(212, 142), (812, 140), (812, 542), (212, 540)], "right side nearer"),
    ([(210, 141), (814, 141), (811, 541), (213, 541)], "top side nearer"),
    ([(213, 141), (811, 141), (814.5, 541), (209.5, 541)], "bottom side nearer"),
])
def test_the_nearer_side_and_its_angle_are_read_to_a_few_hundredths_of_a_degree(corners, words):
    level = measure(corners)
    across, along = expected(corners)
    assert level.across == pytest.approx(across, abs=0.03) and level.along == pytest.approx(along, abs=0.03)
    assert not level.level and words in frame_finder.describe_level(level)


def test_a_turned_opening_is_still_level_when_its_sides_are_equal():
    angle = np.radians(1.5)
    turn = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    square = np.array([(-300, -200), (300, -200), (300, 200), (-300, 200)], float)
    level = measure((square @ turn.T + (512, 341)).tolist())
    assert level.turn == pytest.approx(1.5, abs=0.03) and level.level


def test_half_a_tenth_of_a_degree_is_told_from_level():
    tilted = [(212, 140.75), (812, 141.25), (812, 540.75), (212, 541.25)]      # the left edge 1 px longer in 600
    readings = [measure(tilted, seed=seed).across for seed in range(6)]
    assert np.mean(readings) == pytest.approx(expected(tilted)[0], abs=0.02)
    assert np.std(readings) < 0.02


def test_the_running_mean_holds_the_last_frames_and_starts_again_when_the_frame_is_lost():
    steady = frame_finder.SteadyLevel(frames=3)

    def one(longer):                          # the left edge this much longer than the right one
        return frame_finder.Level(((0.2, 0.2 - longer / 2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8 + longer / 2)), 1.5)
    first = one(0.03).across
    assert first > 0 and steady(one(0.03)).across == pytest.approx(first)
    assert steady(one(0.01)).across == pytest.approx(one(0.02).across, rel=0.01)
    steady(one(0.02))
    assert steady(one(0.0)).across == pytest.approx(one(0.01).across, rel=0.01)   # the first has left
    assert steady(None) is None and steady(one(0.03)).across == pytest.approx(first)


def test_a_turned_live_view_names_the_side_as_it_is_shown():
    from smneg.engine import flip_point
    level = measure([(212, 139.5), (812, 142.5), (812, 539.5), (212, 542.5)])     # left side nearer
    assert "left side nearer" in frame_finder.describe_level(level)
    turned = level.shown(6, flip_point)                                           # live view turned 90° clockwise
    assert turned.aspect == pytest.approx(1 / level.aspect)
    assert "top side nearer" in frame_finder.describe_level(turned)               # the camera's left is shown on top
    assert abs(turned.along) == pytest.approx(abs(level.across), abs=0.01)
    assert "right side nearer" in frame_finder.describe_level(level.shown(3, flip_point))      # upside down
    assert level.shown(0, flip_point) is level


def test_no_level_without_clear_edges():
    picture = opening([(212, 141), (812, 141), (812, 541), (212, 541)])
    frame = frame_finder.find(picture)
    flat = np.full_like(picture, 90)
    assert frame_finder.measure_level(flat, frame) is None
