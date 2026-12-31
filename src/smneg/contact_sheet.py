# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Contact sheet: the frames of a roll as small pictures on one page (several pages for a long roll).

The pictures are the frames as they are graded now (colour, tone, crop, rotation). The page is laid out here
with Pillow only, so it is tested without a window; ``ContactSheetDialog`` asks for the page and saves it.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# pixels at 300 dpi for the paper sizes
PAGES = {
    "A4 landscape": (3508, 2480),
    "A4 portrait": (2480, 3508),
    "A3 landscape": (4961, 3508),
    "Screen 16:9 (3840 × 2160)": (3840, 2160),
}
DPI = 300
BOX_RATIO = 2 / 3                    # each frame gets a 3:2 box; an upright frame is fitted inside it
THEMES = {"Dark": ((22, 24, 26), (232, 236, 238), (140, 150, 156)),      # page, text, quiet text
          "White": ((255, 255, 255), (20, 20, 20), (110, 110, 110))}
FONTS = ("Helvetica.ttc", "HelveticaNeue.ttc", "Arial.ttf", "arial.ttf", "DejaVuSans.ttf")


def font(size: int):
    for name in FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def layout(page: tuple, columns: int, labels: bool, header: bool) -> dict:
    """Where everything goes on a page of ``page`` pixels: margins, the cells' size, how many rows fit."""
    width, height = page
    margin = round(min(width, height) * 0.035)
    gap = round(margin * 0.45)
    head = round(margin * 2.1) if header else 0
    foot = round(margin * 0.9)
    cell_w = (width - 2 * margin - (columns - 1) * gap) // columns
    box_h = round(cell_w * BOX_RATIO)
    label_h = round(cell_w * 0.085) + 6 if labels else 0
    cell_h = box_h + label_h
    room = height - 2 * margin - head - foot
    rows = int(max(1, (room + gap) // (cell_h + gap)))
    # the rows share the room left under the last one (up to three gaps each), so the page is not empty at its foot
    row_gap = gap if rows == 1 else int(min(3 * gap, (room - rows * cell_h) // (rows - 1)))
    return {"margin": margin, "gap": gap, "row_gap": max(row_gap, gap), "head": head, "cell_w": cell_w,
            "box_h": box_h, "label_h": label_h, "cell_h": cell_h, "rows": rows, "per_page": rows * columns}


def compose(pictures, labels=None, *, page=PAGES["A4 landscape"], columns=6, title="", subtitle="",
            theme="Dark") -> list:
    """The pages (PIL images, RGB). ``pictures``: uint8 RGB arrays in order; ``labels``: a text under each
    (None: no labels). ``title`` and ``subtitle`` head every page; the page number stands at its foot."""
    pictures = list(pictures)
    if not pictures:
        raise ValueError("No frames for a contact sheet.")
    columns = int(min(max(columns, 1), 12))
    paper, ink, quiet = THEMES.get(theme, THEMES["Dark"])
    place = layout(page, columns, labels is not None, bool(title or subtitle))
    title_font, small, label_font = font(round(place["margin"] * 0.62)), font(round(place["margin"] * 0.34)), \
        font(max(round(place["label_h"] * 0.62), 10))
    count = -(-len(pictures) // place["per_page"])
    pages = []
    for number in range(count):
        sheet = Image.new("RGB", page, paper)
        draw = ImageDraw.Draw(sheet)
        m = place["margin"]
        if title:
            draw.text((m, m * 0.75), title, font=title_font, fill=ink)
        if subtitle:
            draw.text((m, m * 0.75 + round(m * 0.82)), subtitle, font=small, fill=quiet)
        foot = f"{len(pictures)} frames" + (f"   ·   page {number + 1} of {count}" if count > 1 else "")
        draw.text((page[0] - m, page[1] - m * 0.95), foot, font=small, fill=quiet, anchor="ra")
        start = number * place["per_page"]
        for index, picture in enumerate(pictures[start:start + place["per_page"]]):
            row, column = divmod(index, columns)
            x = m + column * (place["cell_w"] + place["gap"])
            y = m + place["head"] + row * (place["cell_h"] + place["row_gap"])
            image = Image.fromarray(np.ascontiguousarray(picture[..., :3], np.uint8), "RGB")
            scale = min(place["cell_w"] / image.width, place["box_h"] / image.height)
            size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
            image = image.resize(size, Image.Resampling.LANCZOS)
            sheet.paste(image, (x + (place["cell_w"] - size[0]) // 2, y + (place["box_h"] - size[1]) // 2))
            if labels is not None:
                text = str(labels[start + index])
                while text and draw.textlength(text, font=label_font) > place["cell_w"]:      # a long name: cut
                    text = text[:-2].rstrip() + "…" if len(text) > 2 else ""
                draw.text((x + place["cell_w"] / 2, y + place["box_h"] + 5), text, font=label_font, fill=quiet,
                          anchor="ma")
        pages.append(sheet)
    return pages


def save(pages, path, icc: bytes | None = None, quality: int = 92) -> list:
    """Write the pages: one PDF with all of them, or one JPEG / PNG a page (``name-2.jpg`` from the second on).
    Returns the files written."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    kind = path.suffix.lower()
    if kind == ".pdf":
        pages[0].save(path, "PDF", resolution=DPI, save_all=True, append_images=pages[1:])
        return [path]
    if kind not in (".jpg", ".jpeg", ".png"):
        raise ValueError("A contact sheet is saved as PDF, JPEG or PNG.")
    written = []
    for number, sheet in enumerate(pages, start=1):
        target = path if number == 1 else path.with_name(f"{path.stem}-{number}{path.suffix}")
        options = {"dpi": (DPI, DPI)}
        if icc:
            options["icc_profile"] = icc
        if kind == ".png":
            sheet.save(target, "PNG", **options)
        else:
            sheet.save(target, "JPEG", quality=quality, subsampling=0, **options)
        written.append(target)
    return written
