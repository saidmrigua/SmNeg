# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Film base picked at one point (the Camera window's live view): the measurement and what uses it."""
import numpy as np
import pytest

from smneg import scientific as sc
from smneg.engine import flip_point
from smneg.live_positive import LINEAR, LivePositive

BASE = np.array([0.60, 0.35, 0.18], np.float32)          # orange mask: red clear, blue dense


def strip_of_film(seed=0):
    """A scan of two frames and the clear rebate between them, in a black holder, with a sprocket hole (clipped)
    and a scratch of bare light (bright, no orange mask) in the rebate."""
    rng = np.random.default_rng(seed)
    v = np.full((200, 300, 3), 0.002, np.float32)                       # holder
    density = rng.uniform(0.3, 1.5, (160, 260, 1)).astype(np.float32)
    v[20:180, 20:280] = BASE * 10 ** -density                            # the pictures: denser than the base
    v[20:180, 140:160] = BASE * rng.normal(1.0, 0.01, (160, 20, 3))      # the rebate between the frames
    v[24:36, 144:156] = 1.0                                              # a sprocket hole: bare light, clipped
    v[58:62, 147:153] = 0.8                                              # a scratch: bare light, not clipped
    return v


def test_the_base_is_the_clear_film_at_the_point():
    base, share, orange = sc.measure_base_spot(strip_of_film(), 0.5, 0.5)
    assert base == pytest.approx(BASE, rel=0.02)
    assert share > 0.6 and orange < sc.ORANGE_MASK


def test_next_to_the_picture_the_clearest_film_is_still_the_base():
    base, share, _ = sc.measure_base_spot(strip_of_film(), 141 / 299, 0.5)   # half rebate, half picture
    assert base == pytest.approx(BASE, rel=0.03)
    assert share < 0.75                                                    # but less of the box is base


def test_bare_light_is_not_taken_for_the_base():
    base, _, _ = sc.measure_base_spot(strip_of_film(), 150 / 299, 60 / 199)  # the scratch is in the box
    assert base == pytest.approx(BASE, rel=0.03)


def test_a_large_box_over_the_rebate_and_the_pictures_finds_the_base():
    base, share, _ = sc.measure_base_region(strip_of_film(), (0.2, 0.2, 0.8, 0.8))
    assert base == pytest.approx(BASE, rel=0.03)
    assert share < 0.3                                    # most of the box is picture: the window asks first


def test_a_box_along_the_rebate_is_all_base():
    base, share, _ = sc.measure_base_region(strip_of_film(), (145 / 299, 70 / 199, 155 / 299, 170 / 199))
    assert base == pytest.approx(BASE, rel=0.02) and share > 0.6


def test_a_tiny_box_still_measures_a_few_pixels():
    base, _, _ = sc.measure_base_region(strip_of_film(), (0.5, 0.5, 0.5, 0.5))
    assert base == pytest.approx(BASE, rel=0.02)


def test_a_clipped_point_is_refused():
    v = strip_of_film()
    v[10:50, 135:165] = 1.0                                                # a big hole: the whole box clipped
    with pytest.raises(ValueError, match="clipped"):
        sc.measure_base_spot(v, 150 / 299, 30 / 199)


def test_points_follow_the_raw_orientation():
    assert flip_point(0.2, 0.3, 0) == (0.2, 0.3)
    assert flip_point(0.2, 0.3, 3) == pytest.approx((0.8, 0.7))
    assert flip_point(0.0, 0.0, 6) == pytest.approx((1.0, 0.0))            # 90 clockwise: top-left -> top-right
    assert flip_point(0.0, 0.0, 5) == pytest.approx((0.0, 1.0))            # 90 counter-clockwise: -> bottom-left


def test_a_picked_base_prints_black_on_the_live_positive():
    frame = np.empty((120, 200, 3), np.uint8)
    frame[:, :100] = (200, 120, 70)                    # the base, as the live view shows it
    frame[:, 100:] = (120, 60, 30)                     # denser film
    pos = LivePositive()
    pos.set_base(LINEAR[np.array([200, 120, 70])])
    out = pos(frame)
    assert out[:, :100].max() <= 1                     # the base: black
    assert out[:, 100:].min() >= 250                   # the densest film of the frame: white
    pos.reset()                                        # live view restarted: the roll's base stays
    assert pos.base is not None
    pos.set_base(None)
    assert pos.base is None and pos.stats is None
