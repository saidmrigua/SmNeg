# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The Print profile: tone through a printing paper's curve."""
import numpy as np
import pytest

from smneg import paper
from smneg import scientific as sc
from smneg.engine import tone_curve


def test_paper_prints_thin_film_dark_and_dense_film_light():
    n = np.linspace(-0.3, 1.4, 200)
    light = paper.from_density(n)
    assert np.all(np.diff(light) >= 0) and light.min() >= 0 and light.max() <= 1
    assert paper.from_density(paper.PIVOT) == pytest.approx(0.18, abs=0.02)      # mid grey prints as mid grey
    assert paper.from_density(0.0) < 0.02                                         # the shadow end: near paper black
    assert 0.85 < paper.from_density(1.0) < 1.0                                   # the highlight end: not clipped
    assert paper.from_density(1.4) > paper.from_density(1.0)                      # beyond it: still rising, softly
    assert paper.from_density(-0.3) == pytest.approx(0.0, abs=0.004)


def test_contrast_is_the_papers_grade_about_mid_grey():
    assert paper.from_density(0.7, 1.3) > paper.from_density(0.7, 1.0)
    assert paper.from_density(0.2, 1.3) < paper.from_density(0.2, 1.0)
    assert paper.from_density(paper.PIVOT, 1.3) == pytest.approx(paper.from_density(paper.PIVOT, 1.0))


def test_tone_takes_the_engines_light_back_to_film_density():
    n = np.array([0.1, 0.3, 0.5, 0.8])
    display = n ** (1 / paper.POWER)                                             # as Auto print shows it
    linear = np.where(display <= 0.04045, display / 12.92, ((display + 0.055) / 1.055) ** 2.4)
    assert paper.tone(linear, auto=True) == pytest.approx(paper.from_density(n), abs=1e-6)
    x = np.array([-1.0, 0.0, 0.5])                                                # flat master: scene exposure
    assert paper.tone(paper.MID_GREY * 10 ** x, auto=False) == pytest.approx(paper.from_scene(x), abs=1e-6)
    assert paper.from_scene(0.0) == pytest.approx(0.18, abs=0.02)


def _negative(seed=0):
    rng = np.random.default_rng(seed)
    base = np.array([0.60, 0.35, 0.18], np.float32)
    density = rng.uniform(0.05, 1.5, (120, 180, 1)) + rng.normal(0, 0.02, (120, 180, 3))
    values = (base * 10 ** -np.clip(density, 0, None)).astype(np.float32)
    values[:8] = base
    return values


@pytest.mark.parametrize("auto", [True, False])
def test_print_profile_in_the_scientific_engine(auto):
    values = _negative()
    stats = sc.frame_stats(values)
    params = sc.frame_params(stats, sc.roll_model([stats]), None, auto_print=auto, meter=1.0)
    natural = sc.render(values, params)
    printed = sc.render(values, params, profile=paper.NAME)
    assert printed.shape == natural.shape and printed.dtype == np.uint8
    assert not np.array_equal(printed, natural)
    exact = np.rint(sc.render(values, params, profile=paper.NAME, output_float=True) * 255)
    assert np.abs(printed.astype(int) - exact).max() <= 1                         # preview tables = exact path
    harder = sc.render(values, params, profile=paper.NAME, contrast=1.3)
    assert harder.std() > printed.std()                                           # the contrast key is the grade
    if auto:
        assert (printed >= 254).mean() <= (natural >= 254).mean()                 # highlights roll off, not clip


def test_print_profile_in_the_classic_engine_and_the_menu():
    levels = np.linspace(0, 1, 256)
    curve = tone_curve(levels, paper.NAME)
    assert np.all(np.diff(curve) >= 0) and 0 <= curve.min() and curve.max() <= 1
    assert curve[0] < 0.2 and curve[-1] > 0.95
    assert list(sc.PROFILES) == ["Natural", "Flat", "S Curve", "Print", "Cineon"]
