# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Film profile: density crosstalk + dye slopes + contrast fitted on a colour chart shot on film."""
import numpy as np
import pytest

from film_chart import chart_negative
from audit_color import LIGHTS, STOCKS, expose, scene

from smneg import film_profile as fp
from smneg import scientific as sc

CORNERS = [0, 5, 23, 18]        # dark skin, bluish green, black, white: the corner patches of both charts


@pytest.mark.parametrize("stock, light", [("Portra-like", "D65"), ("Ektar-like", "LED")])
def test_fit_reduces_chart_error_and_finds_the_film(stock, light):
    raw, centres, base, pitch = chart_negative(stock, light)
    profile = fp.fit_film_profile(fp.sample_patches(raw, centres, pitch * 0.25), base)
    assert profile.delta_e_after < 0.6 * profile.delta_e_before       # measured 4.9 -> 2.3, 7.8 -> 3.7
    assert profile.delta_e_after < 4.0
    assert profile.grey_chroma_after < 1.5
    true_gamma = {"Portra-like": 0.60, "Ektar-like": 0.74}[stock]
    assert abs(profile.gamma - true_gamma) < 0.08
    np.testing.assert_allclose(np.asarray(profile.matrix).sum(1), 1, atol=1e-6)


def test_orientation_is_found_from_corners_in_any_order():
    raw, centres, base, pitch = chart_negative()
    for order in ([0, 5, 23, 18], [23, 0, 18, 5], [18, 23, 5, 0]):
        found, _, chart = fp.best_layout(raw, centres[order], base, pitch * 0.25)
        np.testing.assert_allclose(found, centres, atol=1)
        assert chart is fp.COLORCHECKER


def views(raw, centres):
    """The scan and its patch centres as they are, upside down, mirrored (the film seen from its other side) and
    on its side."""
    h, w = raw.shape[:2]
    x, y = centres[:, 0], centres[:, 1]
    yield raw, centres
    yield raw[::-1, ::-1], np.stack([w - 1 - x, h - 1 - y], 1)
    yield raw[:, ::-1], np.stack([w - 1 - x, y], 1)
    yield np.rot90(raw), np.stack([y, w - 1 - x], 1)


@pytest.mark.parametrize("chart", fp.CHARTS, ids=lambda chart: chart.name)
def test_each_chart_is_told_from_the_other_whichever_way_it_lies(chart):
    """The same four colours are in the corners of both charts: what tells them apart is where the other twenty are."""
    raw, centres, base, pitch = chart_negative("Portra-like", "LED", chart=chart)
    for scan, places in views(raw, centres):
        found, _, read = fp.best_layout(np.ascontiguousarray(scan), places[[23, 0, 18, 5]], base, pitch * 0.25)
        assert read is chart
        np.testing.assert_allclose(found, places, atol=1)


def test_a_spyder_checkr_is_fitted_against_its_own_colours():
    raw, centres, base, pitch = chart_negative("Portra-like", "LED", chart=fp.SPYDER_CHECKR)
    assert not np.allclose(centres, chart_negative("Portra-like", "LED")[1])     # its rows 1 and 3 run the other way
    patches = fp.sample_patches(raw, centres, pitch * 0.25)
    own = fp.fit_film_profile(patches, base, chart=fp.SPYDER_CHECKR)
    other = fp.fit_film_profile(patches, base)          # the same patches, held against the ColorChecker's colours
    assert own.chart == "Spyder Checkr 24" and other.chart == "ColorChecker Classic 24"
    assert own.delta_e_after < 0.6 * own.delta_e_before and own.delta_e_after < other.delta_e_after
    assert own.grey_chroma_after < 1.5 and fp.read_well(own)


def test_a_chart_that_was_not_read_is_told_from_one_that_was():
    raw, centres, base, pitch = chart_negative("Portra-like", "LED")

    def made(scan, points, scan_base, **more):
        _, patches, chart = fp.best_layout(scan, points, scan_base, pitch * 0.22, **more)
        return fp.fit_film_profile(patches, scan_base, chart=chart)

    off = centres[CORNERS] + 0.3 * pitch * np.array([(1, 0), (0, -1), (-0.7, 0.7), (0.7, 0.7)])
    assert fp.read_well(made(raw, centres[CORNERS], base))
    assert fp.read_well(made(raw, off, base))                              # clicks a third of a patch off
    inner = made(raw, centres[[7, 10, 16, 13]], base)                      # four inner patches
    assert not fp.read_well(inner) and not fp.is_usable(inner)             # ... and values no profile can hold
    assert fp.is_usable(made(raw, centres[CORNERS], base))
    assert not fp.read_well(made(raw, centres[[0, 4, 22, 18]], base))      # one column short
    other, places, other_base, _ = chart_negative("Portra-like", "LED", chart=fp.SPYDER_CHECKR)
    assert not fp.read_well(made(other, places[CORNERS], other_base, charts=(fp.COLORCHECKER,)))   # an unknown chart
    reflectances, _, rebate = scene("balanced", np.random.default_rng(3), small_wedge=True)
    photo = expose(reflectances, rebate, STOCKS["Portra-like"], LIGHTS["LED"])        # an ordinary picture
    h, w = photo.shape[:2]
    clicks = np.array([(0.2 * w, 0.2 * h), (0.7 * w, 0.2 * h), (0.7 * w, 0.7 * h), (0.2 * w, 0.7 * h)])
    assert not fp.read_well(made(photo, clicks, np.median(photo[rebate], axis=0)))


def test_unmix_keeps_greys_and_identity_is_neutral():
    grey = np.full((4, 4, 3), 0.3, np.float32)
    matrix = np.array([[1.2, -0.1, -0.1], [-0.2, 1.3, -0.1], [-0.3, -0.2, 1.5]], np.float32)
    np.testing.assert_allclose(fp.unmix(grey, matrix), grey, rtol=1e-5)
    colour = np.random.default_rng(1).uniform(0.05, 0.9, (8, 8, 3)).astype(np.float32)
    np.testing.assert_allclose(fp.unmix(colour, np.eye(3)), colour, rtol=1e-5)


def test_profile_round_trip_and_validation(tmp_path):
    raw, centres, base, pitch = chart_negative()
    profile = fp.fit_film_profile(fp.sample_patches(raw, centres, pitch * 0.25), base, name="Portra test")
    loaded = fp.load_film_profile(profile.save(tmp_path / "p.json"))
    assert loaded.name == "Portra test" and loaded.matrix == profile.matrix and loaded.gamma == profile.gamma
    bad = tmp_path / "bad.json"
    bad.write_text('{"kind": "smneg-film-profile", "matrix": [[1,0,0],[0,1,0],[0,0,0]], "slopes": [1,1,1], "gamma": 0.6}')
    with pytest.raises(ValueError):
        fp.load_film_profile(bad)


def test_engine_with_film_profile_renders_the_chart_more_accurately():
    raw, centres, base, pitch = chart_negative("Portra-like", "LED")
    profile = fp.fit_film_profile(fp.sample_patches(raw, centres, pitch * 0.25), base)
    reference = fp.reference_lab_d65()

    def chart_error(values, film):
        stats = sc.frame_stats(values)
        params = sc.frame_params(stats, sc.roll_model([stats], film), film)
        out = sc.render(values, params, output_float=True).astype(np.float64)
        rgb = fp.sample_patches(out, centres, pitch * 0.25)
        linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
        lab = fp.linear_srgb_to_lab(linear)
        best = min(np.mean(fp.delta_e2000(lab + [d, 0, 0], reference, k_l=2.0)) for d in range(-30, 31))
        return best, np.hypot(lab[fp.GREYS, 1], lab[fp.GREYS, 2]).mean()

    auto_de, auto_grey = chart_error(raw, None)
    film_de, film_grey = chart_error(raw, profile)
    assert film_de < auto_de
    assert film_grey < 1.5
