# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Shadows, highlights and the free curve."""
import numpy as np
import pytest

from smneg import scientific as sc
from smneg import session, tone_curve, tone_curve as tc

FINE = np.linspace(0, 1, 2001)


@pytest.mark.parametrize("shadows, highlights", [(100, 0), (-100, 0), (0, 100), (0, -100), (100, -100), (-100, 100)])
def test_sliders_never_reverse_tones_and_keep_black_and_white(shadows, highlights):
    out = tc.bend(FINE, shadows, highlights)
    assert np.all(np.diff(out) >= 0) and out[0] == 0 and out[-1] == pytest.approx(1)


def test_shadows_act_low_and_highlights_high():
    assert tc.bend(0.25, 60) > 0.25 + 0.1 and tc.bend(0.9, 60) < 0.9 + 0.02
    assert tc.bend(0.75, 0, -60) < 0.75 - 0.1 and tc.bend(0.1, 0, -60) > 0.1 - 0.02
    assert tc.bend(0.4, 0, 0) == pytest.approx(0.4)


def test_the_curve_goes_through_its_points_without_turning_back():
    points = [(0, 0), (0.25, 0.12), (0.5, 0.55), (0.8, 0.9), (1, 1)]
    assert tc.spline(points, [p[0] for p in points]) == pytest.approx([p[1] for p in points], abs=1e-9)
    assert np.all(np.diff(tc.spline(points, FINE)) >= 0)
    lifted = tc.spline([(0.1, 0.0), (0.9, 1.0)], [0.0, 0.05, 0.5, 0.95, 1.0])       # a black and a white point
    assert lifted == pytest.approx([0, 0, 0.5, 1, 1], abs=1e-9)
    assert tc.spline(None, FINE) == pytest.approx(FINE)
    assert tc.clean_points([(0.5, 0.5)]) == tc.IDENTITY and len(tc.clean_points([(i / 40, i / 40) for i in range(41)])) == 16


def test_tables():
    assert tc.is_identity() and tc.light_lut() is None and tc.light_lut(0, 0, [(0, 0), (1, 1)]) is None
    lut = tc.light_lut(30, -20, [(0, 0), (0.4, 0.5), (1, 1)])
    assert lut is tc.light_lut(30, -20, [[0, 0], [0.4, 0.5], [1, 1]])                 # kept: one table per setting
    light = np.linspace(0, 1, 500).astype(np.float32)
    expected = tc._linear(tc.apply(tc._srgb(light), 30, -20, [(0, 0), (0.4, 0.5), (1, 1)]))
    assert tc.through_light(light, lut) == pytest.approx(expected, abs=2e-4)
    eight = np.arange(256, dtype=np.uint8).reshape(16, 16, 1).repeat(3, 2)
    assert tc.through_display(eight, 0, 0, None) is eight
    out = tc.through_display(eight, 50, 0, None)
    assert out.dtype == np.uint8 and out[4, 0, 0] > eight[4, 0, 0] and out[0, 0, 0] == 0 and out[15, 15, 0] == 255
    sixteen = tc.through_display((eight.astype(np.uint16) * 257), 50, 0, None)
    assert sixteen.dtype == np.uint16 and abs(int(sixteen[4, 0, 0]) / 257 - int(out[4, 0, 0])) <= 1


def test_the_render_applies_the_curve_to_the_display_values():
    rng = np.random.default_rng(1)
    base = np.array([0.60, 0.35, 0.18], np.float32)
    values = (base * 10 ** -(rng.uniform(0.05, 1.5, (60, 90, 1)) + rng.normal(0, 0.05, (60, 90, 3)))).astype(np.float32)
    values[:6] = base
    stats = sc.frame_stats(values)
    params = sc.frame_params(stats, sc.roll_model([stats]), None, auto_print=True, meter=1.0)
    plain = sc.render(values, params, output_float=True)
    setting = (40, -30, [(0, 0), (0.3, 0.2), (1, 1)])
    curved = sc.render(values, params, output_float=True, curve=tc.light_lut(*setting))
    assert curved == pytest.approx(tc.apply(plain, *setting), abs=2 / 255)
    preview = sc.render(values, params, curve=tc.light_lut(*setting))
    assert np.abs(preview.astype(int) - np.rint(curved * 255)).max() <= 1


def test_tone_settings_are_saved_with_the_frame():
    frame = {"path": "a.nef", "shadows": 20, "highlights": -35, "curve": [[0, 0], [0.5, 0.6], [1, 1]]}
    assert session.validate_session({"frames": [frame]})["frames"][0]["curve"][1] == [0.5, 0.6]
    for bad in ({"shadows": 150}, {"curve": [[0, 0]]}, {"curve": [[0, 0], [2, 1]]}):
        with pytest.raises(ValueError):
            session.validate_session({"frames": [{"path": "a.nef", **bad}]})
    assert {"shadows", "highlights", "curve"} <= set(session.FRAME_FIELDS) & set(session.EDIT_FIELDS)


# ----------------------------------------------------------------------------- colour by tone range, skin
def test_each_tone_range_moves_its_own_part_of_the_scale():
    v = np.linspace(0, 1, 1001)
    shadows, mids, highlights = tone_curve.range_weights(v)
    assert v[shadows.argmax()] == pytest.approx(0.25, abs=0.01) and shadows.max() == pytest.approx(1, abs=1e-3)
    assert v[mids.argmax()] == pytest.approx(0.5, abs=0.01) and v[highlights.argmax()] == pytest.approx(0.75, abs=0.01)
    assert shadows[0] == shadows[-1] == mids[0] == highlights[-1] == 0          # black and white are not touched
    red, green, blue = tone_curve.balance_channels(v, (100, 0, 0, 0, 0, 0, 0, 0, 0))     # + cyan in the shadows
    assert np.array_equal(green, v) and np.array_equal(blue, v)                 # only red moves ...
    assert (red <= v + 1e-12).all() and (v - red).max() == pytest.approx(tone_curve.BALANCE_STRENGTH, abs=1e-4)
    assert v[(v - red).argmax()] == pytest.approx(0.25, abs=0.01)               # ... down, most at a quarter
    assert (v - red)[v > 0.9].max() < 0.005                                     # the highlights hardly at all
    for balance in ((100,) * 9, (-100,) * 9, (100, -100, 100, -100, 100, -100, 100, -100, 100)):
        channels = tone_curve.balance_channels(v, balance)
        assert (np.diff(channels, axis=1) > 0).all()                            # tones never reverse
        assert np.allclose(channels[:, 0], 0) and np.allclose(channels[:, -1], 1)


def test_the_table_carries_the_balance_per_channel():
    assert tone_curve.light_lut(0, 0, None, None, 80) is None                   # skin alone changes nothing
    assert isinstance(tone_curve.light_lut(10, 0, None, [0] * 9), np.ndarray)   # no balance: one table as before
    tone = tone_curve.light_lut(10, 0, None, [0, 0, 0, 0, 60, 0, 0, 0, 0], 50)
    assert isinstance(tone, tone_curve.Tone) and tone.tables.shape == (3, tone_curve.LIGHT_STEPS + 1)
    assert tone is tone_curve.light_lut(10, 0, None, [0, 0, 0, 0, 60, 0, 0, 0, 0], 50)        # kept: one GPU texture
    assert np.array_equal(tone.tables[0], tone.plain) and np.array_equal(tone.tables[2], tone.plain)
    assert (tone.tables[1] <= tone.plain).all() and (tone.tables[1] < tone.plain).any()      # + magenta: less green
    assert tone.protect == 0.5


def test_skin_is_found_by_its_colour_and_keeps_it():
    skin = np.array([[0.85, 0.62, 0.50], [0.55, 0.36, 0.27], [0.30, 0.20, 0.16]])           # light, mid, dark
    other = np.array([[0.5, 0.5, 0.5], [0.3, 0.5, 0.8], [0.2, 0.6, 0.2], [0.9, 0.2, 0.2], [0.95, 0.85, 0.3],
                      [0.02, 0.01, 0.01], [1.0, 0.97, 0.95]])                                  # grey, sky, leaf, red …
    assert (tone_curve.skin_mask(skin) > 0.95).all() and (tone_curve.skin_mask(other) < 0.05).all()
    light = tone_curve._linear(np.vstack([skin, other[:3]])).astype(np.float32)
    balance = [0, 0, 0, 80, -60, 40, 0, 0, 0]
    free = tone_curve.through_light(light, tone_curve.light_lut(0, 0, None, balance, 0))
    held = tone_curve.through_light(light, tone_curve.light_lut(0, 0, None, balance, 100))
    half = tone_curve.through_light(light, tone_curve.light_lut(0, 0, None, balance, 50))
    assert np.abs(free[:3] - light[:3]).max() > 0.01                            # the balance moves skin ...
    assert np.abs(held[:3] - light[:3]).max() < 2e-4                            # ... unless it is protected
    assert np.allclose(half[:3], (free[:3] + light[:3]) / 2, atol=2e-4)
    assert np.allclose(held[3:], free[3:], atol=1e-6)                           # the rest follows the balance


def test_classic_pictures_get_the_same_balance():
    rng = np.random.default_rng(2)
    picture = rng.integers(0, 256, (40, 60, 3), dtype=np.uint8)
    picture[:10] = (217, 158, 128)                                              # a face
    balance = [50, 0, -40, 0, 30, 0, -20, 0, 60]
    out = tone_curve.through_display(picture, 0, 0, None, balance, 0)
    assert out.dtype == np.uint8 and out.shape == picture.shape and not np.array_equal(out, picture)
    wanted = np.stack([tone_curve.balance_channels(picture[..., c] / 255.0, balance)[c] for c in range(3)], axis=-1)
    assert np.abs(out / 255.0 - wanted).max() < 0.003
    kept = tone_curve.through_display(picture, 0, 0, None, balance, 100)
    assert np.array_equal(kept[:10], picture[:10]) and not np.array_equal(kept[10:], picture[10:])
    sixteen = (picture.astype(np.uint16) * 257)
    assert np.abs(tone_curve.through_display(sixteen, 0, 0, None, balance, 0) / 65535.0 - wanted).max() < 1e-4
    assert tone_curve.through_display(picture, 0, 0, None, [0] * 9, 100) is picture


def test_the_engine_renders_the_balance():
    from smneg import scientific as sc
    rng = np.random.default_rng(1)
    base = np.array([0.42, 0.30, 0.14], np.float32)
    values = (base * 10 ** -rng.uniform(0.05, 1.4, (60, 90, 1))).astype(np.float32) * np.ones(3, np.float32)
    stats = sc.frame_stats(values)
    params = sc.frame_params(stats, sc.roll_model([stats]), None, auto_print=True)
    plain = sc.render(values, params).astype(int)
    cyan_shadows = sc.render(values, params, curve=tone_curve.light_lut(0, 0, None, [100, 0, 0, 0, 0, 0, 0, 0, 0])).astype(int)
    assert np.abs(cyan_shadows[..., 1:] - plain[..., 1:]).max() <= 1            # green and blue as they were
    dark, bright = plain[..., 0] < 90, plain[..., 0] > 235
    assert (plain[..., 0] - cyan_shadows[..., 0])[(plain[..., 0] > 40) & dark].mean() > 8      # red down in the shadows
    assert np.abs(plain[..., 0] - cyan_shadows[..., 0])[bright].max() <= 4      # the highlights nearly untouched
    master = sc.render(values, params, output_float=True, space="Rec. 2020",
                       curve=tone_curve.light_lut(0, 0, None, [0, 0, 0, 0, 0, 0, 0, 0, 90], 60))
    assert master.dtype == np.float32 and np.isfinite(master).all()


def test_a_black_point_makes_the_picked_tone_a_neutral_black_and_keeps_white():
    """The black eyedropper: each channel's picked value goes to 0 on a straight line that keeps white."""
    black = (25 / 255, 25 / 255, 38 / 255)                    # a bluish shadow
    lut = tc.light_lut(black=black)
    assert isinstance(lut, tc.Tone)
    picked = tc._linear(np.array(black))[None]                # the table works on linear light
    np.testing.assert_allclose(tc.through_light(picked.astype(np.float32), lut), 0.0, atol=2e-4)
    np.testing.assert_allclose(tc.through_light(np.ones((1, 3), np.float32), lut), 1.0, atol=1e-6)
    # in between, the line of a curves tool: (v - black) / (1 - black) on display values
    grey = np.full((1, 3), 0.5)
    out = tc._srgb(tc.through_light(tc._linear(grey).astype(np.float32), lut))
    np.testing.assert_allclose(out[0], (0.5 - np.array(black)) / (1 - np.array(black)), atol=2e-3)
    # nothing picked: nothing changes, and no table is made
    assert tc.light_lut(black=None) is None and tc.light_lut(black=[0, 0, 0]) is None
    # skin protection belongs to the colour by tone range: a black point alone is never held back
    assert tc.light_lut(skin=100, black=black).protect == 0.0
