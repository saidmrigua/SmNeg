# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The analysis area: a frame's exposure and contrast are read from one part of it; nothing is cropped."""
from types import SimpleNamespace

import numpy as np

from smneg import scientific as sc
from smneg.session import FRAME_FIELDS, validate_session
from smneg.window import SMnegWindow

BASE = np.array([0.60, 0.35, 0.18], np.float32)          # an orange film base


def scan(height=300, width=450, seed=0):
    """A negative: the left half thin (a dark subject), the right half dense (a bright sky)."""
    rng = np.random.default_rng(seed)
    density = np.empty((height, width, 1), np.float32)
    density[:, :width // 2] = rng.uniform(0.15, 0.55, (height, width // 2, 1))
    density[:, width // 2:] = rng.uniform(1.0, 1.5, (height, width - width // 2, 1))
    return (BASE * 10.0 ** -density).astype(np.float32)


def test_the_window_read_is_the_area_or_the_centre():
    rows, columns = sc.area_window(None, 100, 200)
    assert (rows, columns) == (slice(20, 80), slice(40, 160))
    rows, columns = sc.area_window([0.5, 0.9, 0.1, 0.2], 100, 200)        # corners in any order
    assert (rows, columns) == (slice(20, 90), slice(20, 100))
    rows, columns = sc.area_window([0.5, 0.5, 0.5, 0.5], 100, 200)        # a point: still something to read
    assert rows.stop - rows.start >= 2 and columns.stop - columns.start >= 4
    rows, columns = sc.area_window([-1, -1, 9, 9], 7, 13)                 # an unusual size, an area beyond it
    assert (rows, columns) == (slice(0, 7), slice(0, 13))


def test_the_tones_come_from_the_area_and_the_film_base_from_the_whole_scan():
    values = scan()
    whole = sc.frame_stats(values, base=BASE)
    subject = sc.frame_stats(values, base=BASE, area=[0.05, 0.1, 0.45, 0.9])
    sky = sc.frame_stats(values, base=BASE, area=[0.55, 0.1, 0.95, 0.9])
    np.testing.assert_allclose(subject.base, whole.base)
    median = lambda stats: float(np.median(stats.samples[:, 1]))          # green density
    assert median(subject) < median(whole) < median(sky)
    assert subject.hist.shape == whole.hist.shape == (3, sc.N_BINS)


def test_an_area_on_the_subject_prints_it_brighter_and_does_not_crop_the_picture():
    values = scan()
    whole = sc.frame_stats(values, base=BASE)
    subject = sc.frame_stats(values, base=BASE, area=[0.05, 0.1, 0.45, 0.9])
    roll = sc.roll_model([whole])
    shown = [sc.render(values, sc.frame_params(stats, roll, auto_print=True)) for stats in (whole, subject)]
    assert shown[0].shape == shown[1].shape == values.shape               # the whole picture, both times
    left = [float(picture[:, :200].mean()) for picture in shown]
    assert left[1] > left[0] + 5                                          # the subject fills the tones now


def window(items):
    made = SimpleNamespace(items=items, engine="scientific")
    made.ensure_stats = lambda item: item.stats
    for name in ("area_stats", "stats_for"):
        setattr(made, name, getattr(SMnegWindow, name).__get__(made))
    return made


def test_the_window_reads_a_frame_from_its_area_and_again_when_the_area_changes():
    values = scan()
    item = SimpleNamespace(base_positive=values, stats=sc.frame_stats(values, base=BASE), analysis=None,
                           base_pick=None)
    made = window([item])
    assert made.stats_for(item) is item.stats                             # no area: the frame's own statistics
    item.analysis = [0.05, 0.1, 0.45, 0.9]
    first = made.stats_for(item)
    assert first is not item.stats and made.stats_for(item) is first      # read once, then kept
    assert first.source == item.stats.source
    item.analysis = [0.55, 0.1, 0.95, 0.9]
    assert float(np.median(made.stats_for(item).samples[:, 1])) > float(np.median(first.samples[:, 1]))
    # the film base picked by hand still replaces the scan's
    item.base_pick = [0.5, 0.3, 0.2]
    np.testing.assert_allclose(made.stats_for(item).base, item.base_pick)
    item.analysis = None
    assert made.stats_for(item).source == "picked"


def test_the_area_is_saved_with_the_frame_and_checked_when_read():
    import pytest
    assert "analysis" in FRAME_FIELDS
    validate_session({"frames": [{"path": "a.nef", "analysis": [0.1, 0.2, 0.6, 0.7]}]})
    for bad in ([0.1, 0.2, 3], "x", [0.1, 0.2, 0.3, 1.5]):
        with pytest.raises(ValueError, match="analysis"):
            validate_session({"frames": [{"path": "a.nef", "analysis": bad}]})
