# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Auto exposure: the shutter speed that puts the clearest film high in the sensor's range."""
import numpy as np
import pytest

from smneg import auto_exposure as ae

SPEEDS = ["1/8000", "1/250", "1/125", "1/60", "1/30", "1/15", "1/8", "1/4", "1/2", "1", "2", "Bulb", "x 1/200"]


def test_shutter_speeds_are_read_as_times():
    assert ae.parse_shutter("1/60") == pytest.approx(1 / 60)
    assert ae.parse_shutter("1/2.5") == pytest.approx(0.4)
    assert ae.parse_shutter('1.3"') == pytest.approx(1.3)
    assert ae.parse_shutter("0.0166s") == pytest.approx(0.0166)
    assert ae.parse_shutter("30 s") == 30 and ae.parse_shutter("2") == 2
    assert ae.parse_shutter("Bulb") is None and ae.parse_shutter("x 1/200") is None and ae.parse_shutter("") is None
    assert ae.stops("1/60", "1/15") == pytest.approx(2.0)


def test_the_clearest_film_and_clipping_are_read_from_the_sensor():
    rng = np.random.default_rng(0)
    sensor = (600 + rng.uniform(0, 0.3, (400, 600)) * 15000).astype(np.uint16)       # film: up to 30 % of the range
    sensor[150:250, 200:400] = 600 + int(0.35 * 15000)                               # its clear part
    sensor[:20] = 16000                                                              # bare light at the edge: outside
    level, clipped = ae.level_of(sensor, 600, 15600)
    assert level == pytest.approx(0.35, abs=0.01) and clipped < 0.001
    sensor[100:300, 100:500] = 15600                                                 # over
    level, clipped = ae.level_of(sensor, 600, 15600)
    assert level >= ae.CLIPPED and clipped > 0.2


def test_the_speed_follows_the_sensor_and_never_overshoots():
    # at 35 % the target (70 %) is one stop away: 1/60 -> 1/30
    assert ae.next_shutter("1/60", SPEEDS, 0.35, 0.0) == ("1/30", False)
    # 1.6 stops wanted: 1/15 would be 2 stops (93 %), so the longest that stays under: 1/30
    assert ae.next_shutter("1/60", SPEEDS, 0.23, 0.0) == ("1/30", False)
    assert ae.next_shutter("1/60", SPEEDS, 0.70, 0.0) == ("1/60", False)             # already right
    assert ae.next_shutter("1/60", SPEEDS, 0.90, 0.0) == ("1/125", False)            # too high: down
    assert ae.next_shutter("1/60", SPEEDS, 1.0, 0.3) == ("1/250", True)              # clipped: two stops less, again
    assert ae.next_shutter("1/8000", SPEEDS, 1.0, 0.3) == ("1/8000", False)          # nothing shorter
    assert ae.next_shutter("1/60", SPEEDS, 0.01, 0.0) == ("1", True)                 # very dark: checked again
    assert ae.next_shutter("1", SPEEDS, 0.05, 0.0) == ("2", True)                    # the longest there is
    assert ae.next_shutter("1/60", ["Bulb"], 0.3, 0.0) == ("1/60", False)


def test_a_picked_place_is_read_on_its_own_colour_and_not_on_the_bare_light_beside_it():
    from smneg import auto_exposure
    black, white = 600.0, 16000.0
    colours = np.zeros((40, 60), np.uint8)
    colours[0::2, 1::2] = 1
    colours[1::2, 0::2] = 3
    colours[1::2, 1::2] = 2                                   # RGGB
    sensor = np.full((40, 60), black, np.float32)
    film = {0: 0.70, 1: 0.20, 3: 0.20, 2: 0.05}               # under red light, through the film
    for kind, level in film.items():
        sensor[colours == kind] = black + level * (white - black)
    sensor[:, 50:] = white                                    # a sprocket hole: bare light, clipped
    level, clipped = auto_exposure.region_level(sensor, colours, [black] * 4, white, (0.1, 0.2, 0.6, 0.8), 0)
    assert level == pytest.approx(0.70, abs=0.005) and clipped == 0.0
    assert auto_exposure.region_level(sensor, colours, [black] * 4, white, (0.1, 0.2, 0.6, 0.8), 1)[0] == \
        pytest.approx(0.20, abs=0.005)                        # both greens
    assert auto_exposure.level_of(sensor, black, white)[0] > 0.98      # the whole frame sees the hole
    level, clipped = auto_exposure.region_level(sensor, colours, [black] * 4, white, (0.9, 0.2, 0.99, 0.8), 0)
    assert level > 0.98 and clipped == 1.0                    # picked on the hole: said to be clipped
    with pytest.raises(ValueError):
        auto_exposure.region_level(sensor[:2, :2], colours[:2, :2], [black] * 4, white, (0, 0, 1, 1), 2)


def test_a_sprocket_hole_in_the_place_does_not_read_as_the_film():
    """The film is at 0.6 of the range, a hole (bare light) takes 3 % of the place: the film's level is told
    without it, and the clipped part still says the hole is there."""
    black, white = 600.0, 16383.0
    sensor = np.full((200, 300), black + 0.6 * (white - black), np.float32)
    sensor[90:110, 100:190] = white
    colours = np.zeros((200, 300), np.uint8)
    level, clipped = ae.region_level(sensor, colours, [black] * 4, white, (0, 0, 1, 1), 0,
                                                ae.CLEAREST, film_only=True)
    assert abs(level - 0.6) < 0.01 and 0.02 < clipped < 0.04
    assert ae.region_level(sensor, colours, [black] * 4, white, (0, 0, 1, 1), 0,
                                      ae.CLEAREST)[0] > 0.98
