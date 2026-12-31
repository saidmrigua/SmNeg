# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Cineon log and 3D LUTs (.cube files)."""
import numpy as np
import pytest

from smneg import cineon, paper
from smneg import scientific as sc


def frame(auto=True, seed=1):
    rng = np.random.default_rng(seed)
    base = np.array([0.42, 0.30, 0.14], np.float32)
    density = rng.uniform(0.05, 1.4, (60, 90, 1)) + rng.normal(0, 0.05, (60, 90, 3))
    values = (base * 10 ** -np.clip(density, 0, None)).astype(np.float32)
    stats = sc.frame_stats(values)
    return values, sc.frame_params(stats, sc.roll_model([stats]), None, auto_print=auto)


def film_look(size=9):
    """A look with what curves cannot do: the channels lean on one another."""
    plain = cineon.identity_cube(size)
    mixed = plain.table.astype(np.float64) @ np.array([[0.8, 0.15, 0.05], [0.1, 0.8, 0.1], [0.0, 0.2, 0.8]]).T
    return cineon.Cube((mixed ** 1.5).astype(np.float32), plain.low, plain.high, "look")


def test_the_scale_is_cineons():
    # the flat master: scene exposure at 300 codes a decade around an 18 % grey at 445
    codes = cineon.code(np.array([0.18, 1.8, 0.018]), auto=False) * cineon.CODES
    assert codes == pytest.approx([445, 745, 145], abs=0.01)
    assert cineon.code(np.array([0.18 * 10 ** 0.5]), contrast=1.2, auto=False)[0] * cineon.CODES == pytest.approx(625, abs=0.01)
    # Auto print: the frame's mid grey at 445, its highlight end at 685
    x = np.linspace(-6, 2, 40001)
    density = paper.density_of_display(x)
    for wanted, code in ((paper.PIVOT, 445), (1.0, 685)):
        at = x[np.argmin(np.abs(density - wanted))]
        assert float(cineon.code(0.18 * 10 ** at)) * cineon.CODES == pytest.approx(code, abs=0.5)
    assert cineon.code(np.array([0.0, 1e9])).tolist() == pytest.approx([cineon.code(np.array([1e-12]))[0], 1.0])
    # without a LUT: black at code 95, white at 685
    light = cineon.to_light(np.array([0, 95, 445, 685, 1023]) / cineon.CODES)
    assert light[:2].tolist() == [0, 0] and light[3:].tolist() == [1, 1] and 0.1 < light[2] < 0.2


def test_cube_files_are_read_and_checked(tmp_path):
    look = film_look(5)
    path = tmp_path / "look.cube"
    cineon.write_cube(look, path)
    read = cineon.read_cube(path)
    assert read.size == 5 and read.title == "look" and np.allclose(read.table, look.table, atol=1e-6)
    path.write_text("# a comment\nTITLE \"two\"\nLUT_3D_INPUT_RANGE 0 1\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 2 2 2\nLUT_3D_SIZE 2\n"
                    "0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n")
    two = cineon.read_cube(path)
    assert two.high.tolist() == [2, 2, 2]
    assert two.table[0, 0, 1].tolist() == [1, 0, 0] and two.table[1, 0, 0].tolist() == [0, 0, 1]     # red runs fastest
    assert two.apply(np.array([[1.0, 0.5, 2.0]], np.float32)).tolist() == [[0.5, 0.25, 1.0]]          # its own domain
    for text, problem in (("LUT_1D_SIZE 4\n0 0 0\n", "1D LUT"), ("0 0 0\n", "no LUT_3D_SIZE"),
                          ("LUT_3D_SIZE 2\n0 0 0\n", "8 expected"), ("LUT_3D_SIZE 2\n0 0\n", "line 2"),
                          ("LUT_3D_SIZE 900\n", "not supported"), ("LUT_3D_SIZE two\n", "line 1")):
        path.write_text(text)
        with pytest.raises(cineon.CubeError, match=problem):
            cineon.read_cube(path)
    with pytest.raises(cineon.CubeError, match="cannot be read"):
        cineon.read_cube(tmp_path / "missing.cube")


def test_a_table_is_read_between_its_points():
    plain = cineon.identity_cube(17)
    values = np.random.default_rng(0).random((50, 70, 3), dtype=np.float32)
    assert np.abs(plain.apply(values) - values).max() < 1e-6
    assert plain.apply(np.array([[-1.0, 0.5, 9.0]], np.float32)).tolist() == [[0.0, 0.5, 1.0]]       # held at the ends
    look = film_look(9)
    grid = np.array([[0.25, 0.5, 0.75]], np.float32)                     # on grid points: the table's own values
    assert look.apply(grid)[0] == pytest.approx(look.table[6, 4, 2], abs=1e-6)
    between = look.apply(np.array([[0.3125, 0.5, 0.75]], np.float32))[0]
    assert between == pytest.approx((look.table[6, 4, 2] + look.table[6, 4, 3]) / 2, abs=1e-6)


@pytest.mark.parametrize("auto", [True, False])
def test_the_engine_shows_cineon_through_the_lut(auto):
    values, params = frame(auto)
    look = film_look()
    # what the profile is defined as: Cineon log of the frame, through the LUT, taken as sRGB
    codes = sc.render(values, params, profile=cineon.NAME, cube=cineon.identity_cube(33), output_float=True)
    wanted = np.clip(look.apply(codes), 0, 1)
    got = sc.render(values, params, profile=cineon.NAME, cube=look, output_float=True)
    assert np.abs(got - wanted).max() < 0.01
    eight = sc.render(values, params, profile=cineon.NAME, cube=look)
    assert eight.dtype == np.uint8 and np.abs(eight / 255.0 - got).max() < 0.006
    # without a LUT: the standard conversion of the same log values
    plain = sc.render(values, params, profile=cineon.NAME, output_float=True)
    light = cineon.to_light(codes)
    encoded = np.where(light <= 0.0031308, light * 12.92, 1.055 * light ** (1 / 2.4) - 0.055)
    assert np.abs(plain - encoded).max() < 0.01
    # the other tools still act on it: printer lights, the tone curve, the output space
    from smneg import tone_curve
    warm = sc.render(values, params, profile=cineon.NAME, cube=look, yellow=10).astype(int)
    assert (warm[..., 2] <= eight[..., 2].astype(int) + 1).all() and warm[..., 2].mean() < eight[..., 2].mean() - 2
    bent = sc.render(values, params, profile=cineon.NAME, cube=look, curve=tone_curve.light_lut(60, 0))
    assert bent.mean() > eight.mean() + 2
    wide = sc.render(values, params, profile=cineon.NAME, cube=look, space="Rec. 2020", output_float=True)
    assert wide.shape == got.shape and np.isfinite(wide).all() and not np.allclose(wide, got)


def test_a_lut_says_which_display_it_was_made_for(tmp_path):
    assert cineon.display_of("ITU-Rec.709, Gamma 2.4")[::2] == (2.4, "Rec.709, gamma 2.4")
    gamma, matrix, name = cineon.display_of("DCI-P3, Gamma 2.6")
    assert gamma == 2.6 and name == "DCI-P3, gamma 2.6" and matrix.shape == (3, 3)
    # the projector's white is greener than D65: its (1, 1, 1) is not sRGB's white, a D65 colour on it is
    assert not np.allclose(matrix.sum(axis=1), 1, atol=0.02)
    assert cineon.display_of("P3-D65")[1].sum(axis=1) == pytest.approx([1, 1, 1], abs=1e-4)
    assert cineon.display_of("something else") == (0.0, None, "sRGB") and cineon.display_of("Gamma 9")[0] == 0.0
    look = film_look(5)
    path = tmp_path / "cinema.cube"
    cineon.write_cube(look, path)
    path.write_text("# Resolve Film Look LUT\n#   Input: Cineon Log\n# Display: DCI-P3, Gamma 2.6\n\n" + path.read_text())
    cinema = cineon.read_cube(path)
    assert cinema.gamma == 2.6 and cinema.display == "DCI-P3, gamma 2.6" and cinema.to_srgb is not None
    plain = cineon.read_cube(path.with_name("plain.cube")) if False else look
    codes = np.random.default_rng(3).random((20, 30, 3), dtype=np.float32)
    shown = cineon.light(codes, cinema)
    by_hand = np.clip(np.power(np.clip(look.apply(codes), 0, 1), 2.6) @ cinema.to_srgb.T, 0, 1)
    assert np.abs(shown - by_hand).max() < 1e-5
    assert not np.allclose(shown, cineon.light(codes, plain), atol=0.02)          # read as sRGB it is another picture


def test_strength_mixes_the_lut_with_the_standard_conversion():
    look, codes = film_look(), np.random.default_rng(4).random((20, 30, 3), dtype=np.float32)
    full, none = cineon.light(codes, look), cineon.to_light(codes)
    assert np.array_equal(cineon.light(codes, look, 1.0), full) and np.array_equal(cineon.light(codes, look, 0.0), none)
    assert np.allclose(cineon.light(codes, look, 0.5), (full + none) / 2, atol=1e-6)
    values, params = frame()
    half = sc.render(values, params, profile=cineon.NAME, cube=look, cube_strength=0.5).astype(int)
    whole = sc.render(values, params, profile=cineon.NAME, cube=look).astype(int)
    soft = sc.render(values, params, profile=cineon.NAME).astype(int)
    assert np.abs(half - whole).mean() > 1 and np.abs(half - soft).mean() > 1
    assert np.array_equal(sc.render(values, params, profile=cineon.NAME, cube=look, cube_strength=0.0), soft.astype(np.uint8))


def test_the_looks_that_come_with_smneg_read_and_are_sane():
    """Warm Print: a full 3D table for sRGB, black stays dark, bare light ends in a neutral white, a grey scale
    gets brighter all the way, and no value leaves 0..1."""
    from smneg.window import SMnegWindow
    looks = SMnegWindow.smneg_looks()
    assert [look.stem for look in looks] == ["Warm Print"]
    cube = cineon.read_cube(looks[0])
    assert cube.size == 33 and cube.display == "sRGB" and cube.title == "Warm Print"
    assert float(cube.table.min()) >= 0.0 and float(cube.table.max()) <= 1.0
    assert float(cube.table[0, 0, 0].max()) < 0.05
    np.testing.assert_allclose(cube.table[-1, -1, -1], 1.0, atol=1e-4)
    greys = np.linspace(cineon.BLACK / cineon.CODES, 1.0, 40, dtype=np.float32)
    shown = cube.apply(np.stack([greys] * 3, -1))
    assert (np.diff(shown.mean(-1)) >= -1e-4).all()
    # a mid grey of the film (code 445) is a mid tone on the screen, and close to neutral
    grey = cube.apply(np.full((1, 3), cineon.GREY / cineon.CODES, np.float32))[0]
    assert 0.2 < float(grey.mean()) < 0.6 and float(grey.max() - grey.min()) < 0.12
