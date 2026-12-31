# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""RA-4 paper primaries, the Rec.2020 working space and the output colour spaces."""
import io

import numpy as np
import pytest
from PIL import Image, ImageCms

from smneg import colour, paper
from smneg import scientific as sc
from smneg.export import save_image


def test_paper_primaries_fit_in_rec2020_and_keep_greys_neutral():
    m = colour.PAPER_TO_WORKING
    assert m.min() > 0                                             # every paper colour is inside Rec.2020
    assert m.sum(1) == pytest.approx([1, 1, 1], abs=1e-9)          # paper white -> white: greys stay grey
    to_srgb = colour.output_matrix("sRGB", paper=True)
    assert to_srgb.sum(1) == pytest.approx([1, 1, 1], abs=1e-6)
    assert to_srgb.min() < 0                                       # the paper's green lies outside sRGB


def test_standard_spaces():
    assert colour.matrix("sRGB", "Rec. 2020") == pytest.approx(
        np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.0880, 0.8956]]), abs=5e-4)
    assert colour.matrix("Rec. 2020", "sRGB") @ colour.matrix("sRGB", "Rec. 2020") == pytest.approx(np.eye(3), abs=1e-9)
    assert colour.output_matrix("sRGB") is None                    # nothing to do for sRGB
    x = np.linspace(0, 1, 101)
    for space in colour.SPACES:
        assert colour.decode(colour.encode(x, space), space) == pytest.approx(x, abs=1e-6)
    assert colour.encode(np.array([0.18]), "Rec. 2020")[0] == pytest.approx(0.4090, abs=1e-3)   # BT.2020 curve
    assert colour.encode(np.array([0.18]), "Display P3")[0] == pytest.approx(0.4614, abs=1e-3)  # the sRGB curve


@pytest.mark.parametrize("dtype, top", [(np.uint8, 255), (np.uint16, 65535), (np.float32, 1.0)])
def test_classic_pictures_change_space_and_keep_their_type(dtype, top):
    grey = np.full((4, 4, 3), top * 0.5, dtype)
    red = np.zeros((4, 4, 3), dtype)
    red[..., 0] = top
    for space in ("Display P3", "Rec. 2020"):
        out = colour.convert_encoded(grey, space)
        assert out.dtype == dtype and np.ptp(out.astype(float), axis=-1).max() <= top * 0.004     # grey stays grey
        wide = colour.convert_encoded(red, space).astype(float)
        assert wide[0, 0, 0] < top and wide[0, 0, 1] > 0           # sRGB red is not the wider space's red
    assert colour.convert_encoded(grey, "sRGB") is grey
    printed = colour.convert_encoded(red, "sRGB", paper=True).astype(float)
    assert printed[0, 0, 1] > 0                                    # the paper's red: a little green in it


def _negative(neutral=False, seed=0):
    rng = np.random.default_rng(seed)
    base = np.array([0.60, 0.35, 0.18], np.float32)
    density = rng.uniform(0.05, 1.5, (120, 180, 1)) + (0 if neutral else rng.normal(0, 0.12, (120, 180, 3)))
    values = (base * 10 ** -np.clip(density, 0, None)).astype(np.float32)
    values[:8] = base
    return values


def _params(values):
    stats = sc.frame_stats(values)
    return sc.frame_params(stats, sc.roll_model([stats]), None, auto_print=True, meter=1.0)


def test_print_profile_keeps_a_grey_negative_grey():
    values = _negative(neutral=True)
    params = _params(values)
    natural = sc.render(values, params).astype(int)
    printed = sc.render(values, params, profile=paper.NAME).astype(int)
    assert np.ptp(printed, axis=-1).max() <= np.ptp(natural, axis=-1).max() + 2


@pytest.mark.parametrize("profile, space", [("Print", "Rec. 2020"), ("Print", "Display P3"), ("Natural", "Rec. 2020")])
def test_a_wider_space_holds_the_same_colours(profile, space):
    values = _negative()
    params = _params(values)
    srgb = colour.decode(sc.render(values, params, profile=profile, output_float=True))
    wide = colour.decode(sc.render(values, params, profile=profile, output_float=True, space=space), space)
    back = wide @ colour.matrix(space, "sRGB").T
    inside = np.all((srgb > 0.002) & (srgb < 0.998), axis=-1)       # colours sRGB holds without clipping
    assert inside.mean() > 0.5
    assert np.abs(back[inside] - srgb[inside]).max() < 2e-3
    eight = sc.render(values, params, profile=profile, space=space)
    assert eight.dtype == np.uint8 and eight.shape == srgb.shape


@pytest.mark.parametrize("file_format, space, name", [("jpeg", "Display P3", "Display P3"), ("tiff", "Rec. 2020", "BT.2020"),
                                                       ("jpeg", "sRGB", "sRGB")])
def test_exports_carry_the_profile_of_their_space(tmp_path, file_format, space, name):
    pixels = np.full((20, 30, 3), 30000 if file_format == "tiff" else 120, np.uint16 if file_format == "tiff" else np.uint8)
    path = tmp_path / ("a.tif" if file_format == "tiff" else "a.jpg")
    save_image(path, pixels, None, file_format=file_format, space=space)
    with Image.open(path) as image:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(image.info["icc_profile"]))
        assert name in ImageCms.getProfileDescription(profile)
        if file_format == "jpeg":
            assert image.getexif().get_ifd(0x8769)[0xA001] == (1 if space == "sRGB" else 0xFFFF)
