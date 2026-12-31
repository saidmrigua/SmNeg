# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Contact sheet: every frame on the page, in order, whole; long rolls on more pages."""
import numpy as np
import pytest
from PIL import Image

from smneg import contact_sheet as cs


def frames(count, upright=()):
    out = []
    for i in range(count):
        shape = (300, 200, 3) if i in upright else (200, 300, 3)
        out.append(np.full(shape, (40 + 5 * i, 200 - 3 * i, 90), np.uint8))
    return out


def test_every_frame_is_on_the_page_in_order_and_whole():
    pictures = frames(8, upright=(2,))
    page = cs.compose(pictures, [f"{i + 1:02d}" for i in range(8)], columns=4, title="Roll", subtitle="Kodak")[0]
    assert page.size == cs.PAGES["A4 landscape"]
    place = cs.layout(page.size, 4, True, True)
    pixels = np.asarray(page)
    for index, picture in enumerate(pictures):
        row, column = divmod(index, 4)
        x = place["margin"] + column * (place["cell_w"] + place["gap"]) + place["cell_w"] // 2
        y = place["margin"] + place["head"] + row * (place["cell_h"] + place["row_gap"]) + place["box_h"] // 2
        assert tuple(pixels[y, x]) == tuple(picture[0, 0]), index            # its colour at the middle of its cell
    # the upright frame is fitted inside its box, not stretched over it: page colour beside it
    x0 = place["margin"] + 2 * (place["cell_w"] + place["gap"])
    y = place["margin"] + place["head"] + place["box_h"] // 2
    assert tuple(pixels[y, x0 + 4]) == cs.THEMES["Dark"][0]


def test_a_long_roll_goes_on_more_pages():
    place = cs.layout(cs.PAGES["A4 landscape"], 6, True, False)
    pages = cs.compose(frames(place["per_page"] + 3), None, columns=6)
    assert len(pages) == 2
    white = cs.compose(frames(2), ["a", "b" * 300], columns=3, theme="White")[0]     # a name too long is cut
    assert tuple(np.asarray(white)[5, 5]) == (255, 255, 255)
    with pytest.raises(ValueError):
        cs.compose([], None)


def test_pages_are_saved_as_one_pdf_or_one_picture_each(tmp_path):
    place = cs.layout(cs.PAGES["A4 portrait"], 5, False, False)
    pages = cs.compose(frames(place["per_page"] + 1), None, page=cs.PAGES["A4 portrait"], columns=5)
    assert cs.save(pages, tmp_path / "sheet.pdf") == [tmp_path / "sheet.pdf"]
    assert (tmp_path / "sheet.pdf").read_bytes().startswith(b"%PDF")
    written = cs.save(pages, tmp_path / "sheet.jpg", icc=b"profile")
    assert [p.name for p in written] == ["sheet.jpg", "sheet-2.jpg"]
    with Image.open(written[0]) as image:
        assert image.size == cs.PAGES["A4 portrait"] and image.info.get("icc_profile") == b"profile"
    with pytest.raises(ValueError):
        cs.save(pages, tmp_path / "sheet.tif")
