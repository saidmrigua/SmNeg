# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
import cv2
import numpy as np

from smneg import live_positive
from smneg.live_positive import LivePositive


def _srgb(linear):
    v = np.clip(linear, 0.0, 1.0)
    return np.round(255 * np.where(v <= 0.0031308, 12.92 * v, 1.055 * v ** (1 / 2.4) - 0.055)).astype(np.uint8)


def masked_negative(width=400, height=120):
    """A grey ramp (scene light from 1 % to 100 %) shot on film with an orange mask and a different contrast per
    layer, as the camera's live view would show it (sRGB, 8 bit)."""
    scene = np.geomspace(0.01, 1.0, width)
    base = np.array([0.85, 0.45, 0.22])               # orange film base: red clear, blue dense
    gamma = np.array([0.55, 0.62, 0.70])              # each layer builds density at its own rate
    transmittance = base * (scene[:, None] / 0.01) ** -gamma      # brighter scene -> denser film
    row = _srgb(transmittance)
    return np.repeat(row[None], height, axis=0)


def test_masked_negative_becomes_a_neutral_rising_positive():
    out = LivePositive()(masked_negative())
    assert out.dtype == np.uint8 and out.shape == (120, 400, 3)
    row = out[60].astype(int)
    # brighter scene -> brighter positive, in every channel
    assert np.all(np.diff(row, axis=0) >= 0)
    assert row[5].max() < 40 and row[-5].min() > 215
    # the orange mask and the layers' different contrasts are gone: the ramp is grey
    middle = row[60:340]
    assert np.abs(middle - middle.mean(axis=1, keepdims=True)).max() <= 12


def test_tables_follow_the_formula_on_their_own_codes():
    stats = live_positive.measure(masked_negative())
    lut = live_positive.tables(stats)
    assert lut.shape == (3, 256) and lut.dtype == np.uint8
    # clearer film (higher code) is less dense: never brighter in the positive
    assert np.all(np.diff(lut.astype(int), axis=1) <= 0)


def test_measurement_is_smoothed_between_frames():
    pos = LivePositive()
    pos(masked_negative())
    first = pos.stats.copy()
    darker = (masked_negative().astype(np.float32) * 0.5).astype(np.uint8)
    pos(darker)
    alone = live_positive.measure(darker)
    # the base moved toward the new frame's but not all the way
    assert np.all(pos.stats[:, 0] < first[:, 0]) and np.all(pos.stats[:, 0] > alone[:, 0])


def test_frozen_keeps_the_measurement_and_reset_clears_it():
    pos = LivePositive()
    whole = masked_negative()
    expected = pos(whole)
    stats = pos.stats.copy()
    pos.frozen = True
    region = np.ascontiguousarray(whole[:, 300:])          # a magnified, dense corner
    shown = pos(region)
    assert np.array_equal(pos.stats, stats)
    assert np.array_equal(shown, expected[:, 300:])        # the same tones as in the whole frame
    pos.reset()
    assert pos.stats is None and not pos.frozen
    pos(region)
    assert not np.array_equal(pos.stats, stats)


def test_four_channel_frames_and_flat_frames_do_not_fail():
    pos = LivePositive()
    rgba = np.dstack([masked_negative(), np.full((120, 400), 255, np.uint8)])
    assert pos(rgba).shape == (120, 400, 3)
    flat = LivePositive()(np.full((40, 60, 3), 128, np.uint8))
    assert flat.shape == (40, 60, 3)


# ----------------------------------------------------------------------------- as the editor shows it
def _negative(seed=0, shape=(120, 180)):
    """A film frame as linear RAW values: an orange base with a picture's densities on it."""
    rng = np.random.default_rng(seed)
    coarse = rng.uniform(0.05, 1.3, (shape[0] // 12, shape[1] // 12)).astype(np.float32)      # patches of tone
    density = cv2.GaussianBlur(cv2.resize(coarse, shape[::-1], interpolation=cv2.INTER_NEAREST), (0, 0), 2)[..., None]
    base = np.array([0.42, 0.30, 0.14], np.float32)
    return (base * 10 ** (-density * np.array([1.0, 1.15, 1.3], np.float32))).astype(np.float32)


def _as_camera_shows(raw):
    """The same picture as a live view: white-balanced, a little channel mixing, more contrast, sRGB, 8 bits."""
    mix = np.array([[0.9, 0.1, 0.0], [0.05, 0.9, 0.05], [0.0, 0.1, 0.9]], np.float32)
    linear = np.clip((raw * np.array([1.6, 1.9, 3.4], np.float32)) @ mix.T, 1e-5, 1.0) ** 1.1
    encoded = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    return np.clip(np.rint(encoded * 255), 0, 255).astype(np.uint8)


def test_the_live_view_is_matched_to_its_raw():
    from smneg.live_positive import fit_live_to_raw, to_raw
    raw = _negative()
    relation = fit_live_to_raw(_as_camera_shows(raw), raw)
    assert relation is not None and relation["error"] < 0.02
    other = _negative(seed=5)                                   # another frame through the same relation
    back = to_raw(_as_camera_shows(other), relation)
    centre = (slice(20, 100), slice(30, 150))
    assert np.abs(np.log10(back[centre]) - np.log10(other[centre])).mean() < 0.02
    assert back.dtype == np.float32
    turned = fit_live_to_raw(_as_camera_shows(raw), np.rot90(raw))            # the RAW decoded a quarter turned
    assert turned is not None and turned["error"] < 0.02
    assert fit_live_to_raw(_as_camera_shows(raw), _negative(seed=9)) is None  # not the same picture
    assert fit_live_to_raw(np.full((120, 180, 3), 255, np.uint8), raw) is None  # a clipped live view
    blank = np.full((120, 180, 3), 0.2, np.float32)
    assert fit_live_to_raw(_as_camera_shows(blank), blank) is None             # no picture to compare


def test_positive_is_drawn_by_the_editor_once_matched():
    from smneg.live_positive import fit_live_to_raw
    raw = _negative()
    live = _as_camera_shows(raw)
    seen = []

    def look(values, frozen):
        seen.append((values, frozen))
        return None if len(seen) == 3 else np.full(values.shape, 9, np.uint8)

    positive = LivePositive()
    positive.look = look
    quick = positive(live)
    assert seen == [] and not positive.matched                  # no relation yet: the quick inversion
    positive.relation = fit_live_to_raw(live, raw)
    assert (positive(live) == 9).all() and positive.matched
    assert np.abs(np.log10(seen[0][0][30:90, 40:140]) - np.log10(raw[30:90, 40:140])).mean() < 0.02
    positive.frozen = True
    positive(live)
    assert seen[1][1] is True
    again = positive(live)                                      # the editor has nothing to draw: quick again
    assert not positive.matched and again.shape == quick.shape and again.dtype == np.uint8
