# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Auto rotate: which way up a picture is."""
import numpy as np
import pytest

from smneg import orientation


def scene(shape=(300, 450), sky=0.4):
    """A landscape picture, upright: a clear blue sky over a rough, darker ground."""
    rng = np.random.default_rng(3)
    h, w = shape
    img = np.empty((h, w, 3), np.uint8)
    split = int(h * sky)
    img[:split] = np.array([120, 160, 225], np.uint8) + rng.integers(-2, 3, (split, w, 3)).astype(np.int16).astype(np.uint8)
    img[split:] = rng.integers(40, 150, (h - split, w, 3), dtype=np.uint8)           # earth, stones, people
    return img


@pytest.mark.parametrize("quarter_turns", [0, 1, 2, 3])
def test_the_sky_goes_to_the_top(quarter_turns):
    lying = np.ascontiguousarray(np.rot90(scene(), quarter_turns))       # turned counter-clockwise that many times
    turn, sure = orientation.upright_turn(lying)
    assert sure and turn == quarter_turns * 90                            # the same number of clockwise turns back
    upright = np.ascontiguousarray(np.rot90(lying, -turn // 90))
    assert orientation.upright_turn(upright) == (0, True)                 # and it stays there


def test_pictures_without_a_clear_sky_are_left_alone():
    rng = np.random.default_rng(5)
    assert orientation.upright_turn(rng.integers(30, 200, (300, 450, 3), dtype=np.uint8)) == (0, False)   # an interior
    assert orientation.upright_turn(np.full((300, 450, 3), 190, np.uint8)) == (0, False)                  # a grey sky
    assert orientation.upright_turn(np.full((300, 450, 3), (120, 160, 225), np.uint8)) == (0, False)      # blue all over
    sea = scene()
    sea[200:] = (110, 150, 215)                                           # sky above, a calm sea below, land between
    assert orientation.upright_turn(np.ascontiguousarray(np.rot90(sea))) == (0, False)                    # which is up?
    night = (scene().astype(np.float32) * 0.25).astype(np.uint8)
    assert orientation.upright_turn(np.ascontiguousarray(np.rot90(night))) == (0, False)
