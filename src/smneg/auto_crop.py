# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Find the picture in a scan of a negative, to crop a new frame to it by itself.

A scan shows more than the picture: the clear film around it (the rebate, with its perforations and edge
printing), the gap to the next frame, the holder. All of that is told from the picture by its density above
the film base: the rebate and the gaps are clear film (about no density), a perforation is bare light (clipped),
the holder is opaque.

``find_picture`` gives the picture as (left, top, right, bottom), parts of the scan, or None when it is not sure.
It looks for it in two ways:

1. Four straight lines (``_four_lines``) where film with nothing on it, or the holder, stops and something a little
   denser begins, that together have the shape of a film frame (``SHAPES``). A line needs only a part of its length
   to be told: a picture that is dark along one side, nearly as clear as the rebate, still ends on that line.
2. The block of rows and columns where little is found that is not picture (``_block``), for a scan the picture runs
   out of on a side. There must be clear film or the holder to end it against on the others.

A picture so thin (a night shot, a blank frame) that it cannot be told from the film around it is left whole, never
cropped on a guess. It can still be placed by the frames beside it: by their size (``usual_size``), when a part of
its own lines is seen, or by their box (``usual_box``), when those agree and the holder does not run across that box
in this scan (``box_fits``).
"""
from __future__ import annotations

import cv2
import numpy as np

CLEAR = 0.10                # density above the base below this: clear film (rebate, the gap between two frames)
OPAQUE = 1.9                # density above this: the holder or a mask (light flares over its edge, so it is
                            # never as dark as it could be)
SATURATED = 0.95            # linear value from which a pixel is bare light (a perforation)
OUTSIDE_ROW = 0.75          # a row or column with this share of non-picture pixels is outside the picture
MIN_SIDE = 0.35             # the picture is at least this part of the scan, each way
EDGE_BAND = 0.012           # how far each side of an edge is looked at to confirm it (part of that side's length)
EDGE_OUTSIDE = 0.7          # just outside a real edge at least this share is non-picture ...
EDGE_INSIDE = 0.6           # ... and just inside at most this
INSET = 0.003               # the crop stays this far inside the edge found (its soft border)
SHAPES = (1.5, 1.25, 1.0)   # long side over short side of a film frame: 35 mm and 6x9, 6x7 and 4x5, 6x6
SHAPE_SLACK = 0.035         # how far from one of those the box found may be
USUAL_FRAMES = 3            # frames beside it that must agree before their crop is given to a frame
USUAL_SPREAD = 0.015        # ... each side within this of their middle (part of the scan)
SMOOTH = 5                  # rows or columns averaged in a profile, so a scratch or a hair is not an edge

# the four lines, looked for in a scan made this small (the long side, pixels): grain and dust are averaged out
WORK_SIZE = 800
LINE_STRIP = 3              # pixels averaged on each side of a line ...
LINE_GAP = 2                # ... and left out next to it: the soft border, and a line that is not quite level
LINE_RISE = 0.03            # density a picture has at least above the clear film just outside it
LINE_CLEAR = 0.12           # density of that film at most (light flares into it beside the holder)
LINE_OUTSIDE = 0.75         # part of a line's length that must have clear film, bare light or the holder outside it
LINE_FAINT = 0.12           # part of its length along which a picture begins there, for a line to be looked at ...
LINE_SEEN = 0.3             # ... for it to be a side of the box ...
LINE_SURE = 0.5             # ... and for it to be sure whatever the other sides are
LINES_TRIED = 6             # the strongest lines looked at for each side
LINES_APART = 0.008         # nearer than this (part of the scan) they are the same line
GAP_WIDTH = 0.08            # clear film this wide at most, from one sure line to another, is the gap between frames
PICTURE_NEAR = 0.06         # density above the clear film from which a pixel counts as picture
TILT_REACH = 0.012          # how far a line can be off level (part of the scan)
TILT_PARTS = 8              # parts of a side looked at one by one for that
TILT_LEAST = 3              # pixels (of the small scan) a line must be off for the crop to be moved in
SIZE_SLACK = 0.012          # how far from the usual size a box placed by it may be (part of the scan)


def _density(values, base):
    v = np.asarray(values, np.float32)
    return v, -np.log10(np.clip(v / np.asarray(base, np.float32), 1e-5, None)).mean(-1)


def _outside(values, base) -> np.ndarray:
    """Pixels that are not picture: clear film, bare light or the opaque holder."""
    v, density = _density(values, base)
    return (density < CLEAR) | (v.max(-1) >= SATURATED) | (density > OPAQUE)


def _smooth(profile):
    kernel = np.ones(SMOOTH, np.float32) / SMOOTH
    return np.convolve(np.pad(profile, SMOOTH // 2, mode="edge"), kernel, mode="valid")


def _longest_run(inside) -> tuple[int, int]:
    """(start, end) of the longest run of True (end exclusive); (0, 0) when there is none."""
    padded = np.concatenate(([False], inside, [False])).astype(np.int8)
    changes = np.flatnonzero(np.diff(padded))
    starts, ends = changes[::2], changes[1::2]
    if not len(starts):
        return 0, 0
    longest = int(np.argmax(ends - starts))
    return int(starts[longest]), int(ends[longest])


def _edge_is_real(profile, at, outward) -> bool:
    """The picture really ends at index ``at`` of a profile (the share of non-picture pixels along one axis):
    beyond it that share is high, before it low. An edge at the scan's own border is taken as it is."""
    size = len(profile)
    band = max(3, round(EDGE_BAND * size))
    if outward < 0:
        if at <= 1:
            return True
        beyond, before = profile[max(0, at - band):at], profile[at:at + band]
    else:
        if at >= size - 1:
            return True
        beyond, before = profile[at:at + band], profile[max(0, at - band):at]
    return len(beyond) > 0 and len(before) > 0 and float(beyond.mean()) >= EDGE_OUTSIDE \
        and float(before.mean()) <= EDGE_INSIDE


def _film_shape(width, height) -> bool:
    """A box of that size (pixels) has the shape of a film frame, either way up."""
    ratio = max(width, height) / max(1.0, min(width, height))
    return any(abs(ratio / shape - 1.0) <= SHAPE_SLACK for shape in SHAPES)


def _lines(density, light, level):
    """Where a picture can begin or end along the first axis. For every boundary between two rows, and in every
    column: is there no picture just outside it, and does one begin just inside? ((outside, edge) for a picture
    that begins at the boundary, the same for one that ends there.)"""
    closed = light | (density > OPAQUE)
    clear = (density < level + LINE_CLEAR) & ~light
    size = len(density)
    at = np.arange(size + 1)

    def strips(plane, first, last):
        first, last = np.clip(first, 0, size), np.clip(last, 0, size)
        rows = (last - first)[:, None]
        total = np.pad(np.cumsum(plane, 0, dtype=np.float32), ((1, 0), (0, 0)))
        return np.where(rows > 0, (total[last] - total[first]) / np.maximum(rows, 1), 0.0)

    planes = (np.clip(density, -0.2, 3.0), clear, closed)
    before = [strips(plane, at - LINE_GAP - LINE_STRIP, at - LINE_GAP) for plane in planes]
    after = [strips(plane, at + LINE_GAP, at + LINE_GAP + LINE_STRIP) for plane in planes]
    found = []
    for (density_out, clear_out, closed_out), (density_in, _, closed_in) in ((before, after), (after, before)):
        outside = clear_out + closed_out > 0.8
        beside = np.where(clear_out > 0.8, density_out, level)        # next to the holder: the scan's clear film
        found.append((outside, outside & (closed_in < 0.3) & (density_in - beside > LINE_RISE)))
    return found


def _strongest(outside, edge) -> list[tuple[int, float]]:
    """The strongest lines of one kind: (boundary, part of its length that is seen)."""
    share = np.where(outside.mean(1) >= LINE_OUTSIDE, edge.mean(1), 0.0)
    apart = max(3, round(LINES_APART * len(share)))
    found = []
    while len(found) < LINES_TRIED and share.max() >= LINE_FAINT:
        at = int(share.argmax())
        found.append((at, float(share[at])))
        share[max(0, at - apart):at + apart + 1] = 0.0
    return found


def _placed(begins, ends, length):
    """The lines, and those that the others give when the picture's length is known (seen nowhere: 0)."""
    if length is None:
        return begins, ends
    return (begins + [(round(at - length), 0.0) for at, seen in ends if seen >= LINE_SURE and at >= length],
            ends + [(round(at + length), 0.0) for at, seen in begins if seen >= LINE_SURE])


def _two_frames(first, last, begins, ends, size) -> bool:
    """Between ``first`` and ``last`` one picture ends and another begins: a gap between two frames."""
    return any(first < end < begin < last and begin - end < GAP_WIDTH * size and min(one, other) >= LINE_SURE
               for end, one in ends for begin, other in begins)


def _level_sides(density, light, level, box):
    """The box, with each side that is not level moved in until none of the film outside it is left in."""
    left, top, right, bottom = box
    moved = []
    for side, (plane, bare, at, first, last) in enumerate((
            (density.T, light.T, left, top, bottom), (density, light, top, left, right),
            (density.T, light.T, right, top, bottom), (density, light, bottom, left, right))):
        reach = max(6, round(TILT_REACH * len(plane)))
        low, high = max(0, at - reach), min(len(plane), at + reach)
        edge = _lines(plane[low:high, first:last], bare[low:high, first:last], level)[side // 2][1]
        parts = np.array_split(np.arange(last - first), TILT_PARTS)
        share = np.stack([edge[:, part].mean(1) for part in parts], 1)
        seen = share.max(0) >= LINE_SURE
        moved.append(float(at))
        if seen.sum() <= TILT_PARTS // 2:
            continue
        best = share >= share.max(0) - LINE_RISE                       # the line is in the middle of its best rows
        where = (low + (best * np.arange(len(share))[:, None]).sum(0) / best.sum(0))[seen]
        along = np.array([part.mean() for part in parts])[seen]
        one, other = np.triu_indices(len(along), 1)
        slope = float(np.median((where[other] - where[one]) / (along[other] - along[one])))
        start = float(np.median(where - slope * along))
        if np.abs(where - slope * along - start).max() > 2 * LINE_GAP or abs(slope) * (last - first) < TILT_LEAST:
            continue
        at_ends = (start, start + slope * (last - first))
        moved[-1] = max(at_ends) if side < 2 else min(at_ends)
    return moved


def _four_lines(values, base, size=None):
    """The picture as four lines that have the shape of a film frame, or the ``size`` given (parts of the scan):
    (left, top, right, bottom) as parts of the scan, or None."""
    scale = WORK_SIZE / max(values.shape[:2])
    small = np.asarray(values, np.float32)
    if scale < 1.0:
        small = cv2.resize(small, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    small, density = _density(small, base)
    light = small.max(-1) >= SATURATED
    height, width = density.shape
    film = density[(np.abs(density) < CLEAR) & ~light]
    level = float(np.median(film)) if film.size else 0.0
    picture = (density >= level + PICTURE_NEAR) & (density <= OPAQUE) & ~light
    count = np.pad(np.where(picture, 1.0, -1.0).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    usual_width, usual_height = (None, None) if size is None else (size[0] * width, size[1] * height)

    def shape_error(across, down):
        if size is not None:
            error = max(abs(across - usual_width) / width, abs(down - usual_height) / height)
            return error if error <= SIZE_SLACK else None
        ratio = max(across, down) / min(across, down)
        error = min(abs(ratio / shape - 1.0) for shape in SHAPES)
        return error if error <= SHAPE_SLACK else None

    row_begins, row_ends = _lines(density, light, level)
    tops, bottoms = _placed(_strongest(*row_begins), _strongest(*row_ends), usual_height)
    best = None
    for top, _ in tops:
        for bottom, _ in bottoms:
            if bottom - top < MIN_SIDE * height or bottom > height or _two_frames(top, bottom, tops, bottoms, height):
                continue
            begins, ends = _lines(density[top:bottom].T, light[top:bottom].T, level)
            lefts, rights = _placed(_strongest(*begins), _strongest(*ends), usual_width)
            for left, _ in lefts:
                for right, _ in rights:
                    if right - left < MIN_SIDE * width or right > width:
                        continue
                    error = shape_error(right - left, bottom - top)
                    if error is None or _two_frames(left, right, lefts, rights, width):
                        continue
                    sides = [(begins, left, slice(None)), (row_begins, top, slice(left, right)),
                             (ends, right, slice(None)), (row_ends, bottom, slice(left, right))]
                    if any(outside[at, part].mean() < LINE_OUTSIDE for (outside, _), at, part in sides):
                        continue
                    seen = [float(edge[at, part].mean()) for (_, edge), at, part in sides]
                    if size is None and min(seen) < LINE_SEEN:
                        continue
                    if max(seen[0], seen[2]) < LINE_SURE or max(seen[1], seen[3]) < LINE_SURE:
                        continue
                    inside = count[bottom, right] - count[top, right] - count[bottom, left] + count[top, left]
                    # how well its sides are seen, how much picture and how little clear film it holds, its shape
                    score = sum(min(part, 0.6) for part in seen) + 3.0 * inside / count[1:, 1:].size - 10.0 * error
                    if best is None or score > best[0]:
                        best = score, (left, top, right, bottom)
    if best is None:
        return None
    left, top, right, bottom = _level_sides(density, light, level, best[1])
    return left / width, top / height, right / width, bottom / height


def find_picture(values, base, size=None):
    """The picture in a scan (linear values, (h, w, 3)) whose film base is ``base`` (linear RGB of the clear
    film): (left, top, right, bottom) as parts of the scan, or None when it cannot be found for sure. ``size``:
    (width, height) the picture has in the scans beside this one, to place a side that cannot be seen here."""
    box = _four_lines(values, base, size)
    if box is None and size is None:
        box = _block(values, base)
    if box is None:
        return None
    left, top, right, bottom = box
    box = (left + INSET, top + INSET, right - INSET, bottom - INSET)
    return tuple(float(min(max(value, 0.0), 1.0)) for value in box)


def _block(values, base):
    """The picture as the block of rows and columns where little is found that is not picture, or None."""
    outside = _outside(values, base)
    height, width = outside.shape
    # rows first (over the whole width), then columns within those rows, then rows again within those columns:
    # each pass sees less of what is not picture
    top, bottom = _longest_run(_smooth(outside.mean(1)) < OUTSIDE_ROW)
    if bottom - top < MIN_SIDE * height:
        return None
    left, right = _longest_run(_smooth(outside[top:bottom].mean(0)) < OUTSIDE_ROW)
    if right - left < MIN_SIDE * width:
        return None
    rows = _smooth(outside[:, left:right].mean(1))
    top, bottom = _longest_run(rows < OUTSIDE_ROW)
    if bottom - top < MIN_SIDE * height:
        return None
    columns = _smooth(outside[top:bottom].mean(0))
    left, right = _longest_run(columns < OUTSIDE_ROW)
    if right - left < MIN_SIDE * width:
        return None
    if not (_edge_is_real(rows, top, -1) and _edge_is_real(rows, bottom, 1)
            and _edge_is_real(columns, left, -1) and _edge_is_real(columns, right, 1)):
        return None
    if top <= 1 and bottom >= height - 1 and left <= 1 and right >= width - 1:
        return None                                  # the whole scan: nothing to crop
    whole = top > 1 and bottom < height - 1 and left > 1 and right < width - 1
    if whole and not _film_shape(right - left, bottom - top):
        return None                                  # part of the picture is as clear as the film around it
    return left / width, top / height, right / width, bottom / height


def usual_size(boxes):
    """(width, height) of the picture in the frames around one: the camera's gate does not change, even where the
    film moved along a little. None when they are too few or do not agree."""
    if len(boxes) < USUAL_FRAMES:
        return None
    found = np.asarray(boxes, np.float64)
    sizes = found[:, 2:] - found[:, :2]
    middle = np.median(sizes, axis=0)
    if float(np.abs(sizes - middle).max()) > SIZE_SLACK:
        return None
    return tuple(float(value) + 2 * INSET for value in middle)


def usual_box(boxes):
    """The box that the frames around one share (a transport or a holder puts every frame at the same place):
    the middle of ``boxes``, or None when they are too few or do not agree."""
    if len(boxes) < USUAL_FRAMES:
        return None
    found = np.asarray(boxes, np.float64)
    middle = np.median(found, axis=0)
    if float(np.abs(found - middle).max()) > USUAL_SPREAD:
        return None
    return tuple(float(value) for value in middle)


def box_fits(values, base, box) -> bool:
    """A box taken from other frames can be this scan's picture: the holder does not run across it. (Clear film
    inside it says nothing: that is what kept the picture from being found here.)"""
    v, density = _density(values, base)
    height, width = density.shape
    left, top = round((box[0] + 2 * EDGE_BAND) * width), round((box[1] + 2 * EDGE_BAND) * height)
    right, bottom = round((box[2] - 2 * EDGE_BAND) * width), round((box[3] - 2 * EDGE_BAND) * height)
    if right - left < 8 or bottom - top < 8:
        return False
    opaque = density[top:bottom, left:right] > OPAQUE
    return float(_smooth(opaque.mean(1)).max()) < OUTSIDE_ROW and float(_smooth(opaque.mean(0)).max()) < OUTSIDE_ROW
