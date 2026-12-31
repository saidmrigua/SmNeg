# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The flat field: accurate (dust left out, centre kept, colour evened) and turned like each scan."""
import numpy as np
import pytest

from smneg.engine import flip_point
from smneg.flat_field import apply_flat_field, build_flat_field, flat_field_report, orient_gain, sensor_gain
from smneg.live_positive import LivePositive


def light(h=400, w=600, falloff=(0.35, 0.30, 0.45)):
    """The light source through the lens: brightest in the centre, each colour falling off at its own rate."""
    y, x = np.mgrid[0:h, 0:w]
    r2 = (((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2) / 2
    return np.dstack([0.6 * (1 - f * r2) for f in falloff]).astype(np.float32)


def test_the_centre_keeps_its_values():
    gain = build_flat_field(light())
    h, w = gain.shape[:2]
    assert gain[h // 2, w // 2] == pytest.approx([1, 1, 1], abs=0.005)
    assert gain[0, 0].min() > 1.2                              # the corners are brought up to it


def test_light_and_colour_fall_off_are_evened_out():
    reference = light()
    flat = apply_flat_field(reference.copy(), build_flat_field(reference))
    inner = flat[10:-10, 10:-10]
    assert inner.std(axis=(0, 1)).max() < 0.004                 # even light
    colour = np.log10(inner[..., 2] / inner[..., 0])
    assert colour.max() - colour.min() < 0.01                   # even colour


def test_dust_on_the_diffuser_is_not_printed_into_the_frames():
    reference = light()
    for y, x in ((120, 200), (300, 450), (200, 80)):
        reference[y - 3:y + 3, x - 3:x + 3] *= 0.7               # dust specks, 30 % darker
    clean = build_flat_field(light())
    gain = build_flat_field(reference)
    assert np.abs(gain / clean - 1).max() < 0.01                # no trace of the specks in the gain


def test_report_says_how_much_it_corrects():
    lift, colour = flat_field_report(build_flat_field(light()))
    assert 0.3 < lift < 0.6 and 0.05 < colour < 0.3           # blue falls off 45 %, red 35 %, green 30 %


@pytest.mark.parametrize("flip", [0, 3, 5, 6])
def test_the_gain_turns_like_the_scan(flip):
    sensor = np.ones((40, 60, 3), np.float32)
    sensor[2, 3] = 5.0                                          # a marker near the sensor's top-left
    turned = orient_gain(sensor, flip)
    y, x = np.argwhere(turned[..., 0] == 5.0)[0]
    h, w = turned.shape[:2]
    ex, ey = flip_point(3.5 / 60, 2.5 / 40, flip)              # where the scan has that pixel
    assert abs((x + 0.5) / w - ex) < 0.02 and abs((y + 0.5) / h - ey) < 0.03
    assert np.array_equal(sensor_gain(turned, flip), sensor)    # and back


def test_live_view_goes_through_the_flat_field():
    frame = np.empty((200, 300, 3), np.uint8)
    reference = light(200, 300)
    from smneg.live_positive import ENCODE
    frame[:] = ENCODE[np.clip(reference * 4095, 0, 4095).astype(int)]   # the light as live view shows it
    pos = LivePositive()
    pos.set_gain(build_flat_field(reference))
    even = pos.flatten(frame).astype(int)
    assert np.abs(even[5:-5, 5:-5] - even[100, 150]).max() <= 5    # corners up to the centre (8-bit: ±2 %)
    assert np.abs(frame[5:-5, 5:-5].astype(int) - frame[100, 150]).max() > 40   # they were far below
    pos.set_gain(None)
    assert pos.flatten(frame) is frame


# ---------------------------------------------------------------- the film holder left in place
def through_a_holder(reference, x=(0.10, 0.92), y=(0.09, 0.89), black=0.004):
    """The same light seen through an empty film holder: black around its window."""
    h, w = reference.shape[:2]
    seen = np.full_like(reference, black)
    window = (slice(round(y[0] * h), round(y[1] * h)), slice(round(x[0] * w), round(x[1] * w)))
    seen[window] = reference[window]
    return seen, window


def test_a_reference_shot_through_the_film_holder_is_read():
    reference = light()
    seen, window = through_a_holder(reference)
    flat = apply_flat_field(seen.copy(), build_flat_field(seen))[window]
    assert flat[8:-8, 8:-8].std(axis=(0, 1)).max() < 0.004      # the light in the window is evened out as without a holder


def test_the_holder_itself_is_not_corrected_beyond_its_window():
    seen, window = through_a_holder(light())
    gain = build_flat_field(seen)
    full = apply_flat_field(np.ones_like(seen), gain)
    assert full.max() <= full[window].max() * 1.01 and full.min() >= full[window].min() * 0.99


def test_light_past_the_holder_does_not_count():
    reference = light()
    seen, window = through_a_holder(reference)
    seen[:, -25:] = reference[:, -25:] * 1.4                    # the bare panel shows beside the holder, brighter
    flat = apply_flat_field(seen.copy(), build_flat_field(seen))[window]
    assert flat[8:-8, 8:-8].std(axis=(0, 1)).max() < 0.004


@pytest.mark.parametrize("holder", [False, True])
def test_something_lying_across_the_light_is_refused(holder):
    seen = through_a_holder(light())[0] if holder else light()
    seen[150:330, :380] = 0.004                                 # a hand, a card
    with pytest.raises(ValueError, match="obstructed"):
        build_flat_field(seen)
