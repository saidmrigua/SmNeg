# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The GPU renderer gives the CPU's picture. Skipped where there is no OpenGL (the headless test platform)."""
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from smneg import gpu
from smneg import scientific as sc


@pytest.fixture(scope="module")
def renderer():
    QApplication.instance() or QApplication([])
    r = gpu.GpuRenderer()
    if not r.self_check():
        if "OpenGL" in (r.failed or "") or "context" in (r.failed or ""):
            pytest.skip(f"no GPU here: {r.failed}")
        pytest.fail(f"the GPU does not match the CPU: {r.failed}")
    yield r
    r.close()


def test_every_setting_matches_the_cpu(renderer):
    assert renderer.name
    for values, params, options in gpu.check_cases():
        picture = renderer.render(values, params, **options)
        exact = np.rint(sc.render(values, params, output_float=True, **options) * 255.0)
        assert np.abs(picture.astype(np.float32) - exact).max() <= 1, options


def test_rotation_crop_and_clipping_marks_are_the_cpus(renderer):
    values, params, _ = gpu.check_cases()[0]
    options = dict(rotation=90, mirror=True, auto_crop=True, show_clipping=True)
    picture = renderer.render(values, params, **options)
    cpu = sc.render(values, params, **options)
    assert picture.shape == cpu.shape
    assert (np.abs(picture.astype(int) - cpu.astype(int)) > 1).mean() < 0.01     # marks sit on the same pixels


def test_full_resolution_sixteen_bits_and_wide_spaces(renderer):
    values, params, _ = gpu.check_cases()[0]
    large = np.tile(values, (14, 14, 1))                           # 3360 x 5040: kept apart from the previews
    assert large.shape[0] * large.shape[1] > gpu.LARGE
    for options in ({}, {"profile": "Print", "space": "Rec. 2020"}):
        picture = renderer.render(large, params, output_float=True, **options)
        exact = sc.render(large, params, output_float=True, **options)
        assert picture.dtype == np.float32 and np.abs(picture - exact).max() * 255 <= 2.5, options
    assert renderer._large is not None and renderer._large[0] is large
    renderer.release_large()
    assert renderer._large is None


def test_what_the_gpu_does_not_do_goes_to_the_cpu(renderer, monkeypatch):
    values, params, _ = gpu.check_cases()[0]
    monkeypatch.setattr(gpu, "MAX_PIXELS", 1000)
    assert renderer.render(values, params) is None                 # larger than it takes
    monkeypatch.setattr(gpu, "MAX_PIXELS", 130_000_000)
    assert renderer.render(values, None) is None
    broken = gpu.GpuRenderer()
    broken.failed = "test"
    assert broken.render(values, params) is None


def test_self_check_refuses_a_gpu_that_differs(monkeypatch):
    QApplication.instance() or QApplication([])
    r = gpu.GpuRenderer()
    monkeypatch.setattr(r, "_render", lambda values, *a: np.zeros(values.shape, np.uint8))
    assert not r.self_check() and "differs" in r.failed
    assert not r.self_check()                                    # the outcome is kept
