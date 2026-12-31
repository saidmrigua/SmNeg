# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Crop on import: the picture is found inside the clear film around it, or the frame is left whole."""
import numpy as np

from smneg import auto_crop

BASE = np.array([0.72, 0.80, 0.74], np.float32)


def scan(height=400, width=600, picture=(0.25, 0.20, 0.85, 0.80), density=(0.3, 1.2), holder=0.06, seed=0):
    """A strip of film in a holder, as linear values: the opaque holder at top and bottom, clear film with
    perforations and edge printing, and a picture of the given density range at ``picture`` (l, t, r, b)."""
    rng = np.random.default_rng(seed)
    values = np.tile(BASE, (height, width, 1)).astype(np.float32)               # clear film everywhere
    values *= rng.normal(1.0, 0.01, (height, width, 1)).astype(np.float32)
    edge = int(height * holder)
    values[:edge] = values[-edge:] = 0.0005                                     # the holder: opaque
    for x in range(20, width - 20, 48):                                         # perforations: bare light
        values[edge + 12:edge + 34, x:x + 28] = 1.0
        values[-edge - 34:-edge - 12, x:x + 28] = 1.0
    values[edge + 38:edge + 46, 60:200] *= 0.3                                  # edge printing: dense, thin
    left, top, right, bottom = picture
    box = (slice(int(top * height), int(bottom * height)), slice(int(left * width), int(right * width)))
    shape = values[box].shape[:2]
    dens = rng.uniform(density[0], density[1], shape).astype(np.float32)
    values[box] = BASE * (10.0 ** -dens)[..., None]
    return values


def test_the_picture_is_found_inside_the_rebate_the_perforations_and_the_holder():
    found = auto_crop.find_picture(scan(), BASE)
    assert found is not None
    np.testing.assert_allclose(found, (0.25, 0.20, 0.85, 0.80), atol=0.012)
    # the crop stays just inside the picture: none of the clear film around it
    left, top, right, bottom = found
    assert left >= 0.25 and top >= 0.20 and right <= 0.85 and bottom <= 0.80


def test_a_picture_that_runs_to_the_edge_of_the_scan_is_cropped_on_the_other_sides():
    found = auto_crop.find_picture(scan(picture=(0.0, 0.20, 1.0, 0.80)), BASE)
    assert found is not None
    assert found[0] < 0.01 and found[2] > 0.99
    np.testing.assert_allclose(found[1::2], (0.20, 0.80), atol=0.012)


def test_a_scan_that_shows_the_picture_alone_is_left_whole():
    rng = np.random.default_rng(1)
    picture = BASE * (10.0 ** -rng.uniform(0.3, 1.2, (300, 450, 1))).astype(np.float32)
    assert auto_crop.find_picture(picture, BASE) is None


def test_a_picture_too_thin_to_tell_from_the_film_is_left_whole():
    """A night shot or a blank frame: its density is the rebate's, so there is no edge to be sure of."""
    assert auto_crop.find_picture(scan(density=(0.0, 0.02)), BASE) is None


def test_clear_film_alone_is_left_whole():
    assert auto_crop.find_picture(scan(picture=(0.4, 0.4, 0.41, 0.41)), BASE) is None


def test_a_scratch_across_the_picture_does_not_cut_it():
    values = scan()
    values[200:202, :] = BASE                                                   # a clear line right across
    found = auto_crop.find_picture(values, BASE)
    np.testing.assert_allclose(found, (0.25, 0.20, 0.85, 0.80), atol=0.012)


def test_a_frame_that_comes_in_is_cropped_when_the_switch_is_on():
    from types import SimpleNamespace
    from smneg import scientific as sc
    from smneg.window import SMnegWindow
    values = scan()

    def window(on, engine="scientific"):
        made = SimpleNamespace(chk_auto_crop=SimpleNamespace(isChecked=lambda: on), engine=engine, items=[],
                               USUAL_NEAR=SMnegWindow.USUAL_NEAR, USUAL_TAKEN=SMnegWindow.USUAL_TAKEN,
                               ensure_stats=lambda item: sc.frame_stats(item.base_positive, base=BASE))
        made.picture_crop = SMnegWindow.picture_crop.__get__(made)
        made.found_picture = SMnegWindow.found_picture.__get__(made)
        made.usual_picture = SMnegWindow.usual_picture.__get__(made)
        made.auto_crop_new = SMnegWindow.auto_crop_new.__get__(made)
        return made

    def frame(**settings):
        return SimpleNamespace(base_positive=values, manual_crop=None, rotation=0, mirror=False, **settings)

    item = frame()
    window(True).auto_crop_new(item)
    np.testing.assert_allclose(item.manual_crop, (0.25, 0.20, 0.85, 0.80), atol=0.012)
    # the crop follows the frame as it is shown: turned a quarter clockwise, left becomes top
    turned = frame()
    turned.rotation = 90
    window(True).auto_crop_new(turned)
    np.testing.assert_allclose(turned.manual_crop, (0.20, 0.25, 0.80, 0.85), atol=0.012)
    # off, the Classic engine, or a crop made by hand: nothing is touched
    for made, item in ((window(False), frame()), (window(True, "classic"), frame())):
        made.auto_crop_new(item)
        assert item.manual_crop is None
    mine = frame()
    mine.manual_crop = [0.1, 0.1, 0.9, 0.9]
    window(True).auto_crop_new(mine)
    assert mine.manual_crop == [0.1, 0.1, 0.9, 0.9]


def test_a_holder_that_light_flares_over_still_ends_the_picture():
    """Beside bright film a holder is not black: about 2 of density above the base, less than a real mask."""
    values = scan(picture=(0.25, 0.20, 1.0, 0.80))
    values[:, 510:] = BASE * 10.0 ** -2.05                                      # the holder covers the right end
    found = auto_crop.find_picture(values, BASE)
    np.testing.assert_allclose(found, (0.25, 0.20, 0.85, 0.80), atol=0.012)


def test_a_picture_with_an_unexposed_part_is_left_whole():
    """Half the picture is as clear as the rebate: the block found is not a film frame, so nothing is cut."""
    values = scan()
    values[80:320, 330:510] = BASE
    assert auto_crop.find_picture(values, BASE) is None


def test_frames_that_agree_give_their_box_and_frames_that_do_not_give_none():
    box = (0.25, 0.20, 0.85, 0.80)
    near = [tuple(value + shift for value in box) for shift in (0.0, 0.004, -0.004)]
    np.testing.assert_allclose(auto_crop.usual_box(near), box, atol=1e-9)
    assert auto_crop.usual_box(near[:2]) is None                                # too few to be sure
    assert auto_crop.usual_box(near[:2] + [(0.25, 0.26, 0.85, 0.86)]) is None   # the film sat elsewhere


def test_a_dark_frame_takes_the_box_of_the_frames_beside_it_unless_the_holder_crosses_it():
    from types import SimpleNamespace
    from smneg import scientific as sc
    from smneg.window import SMnegWindow
    made = SimpleNamespace(engine="scientific", USUAL_NEAR=SMnegWindow.USUAL_NEAR, USUAL_TAKEN=SMnegWindow.USUAL_TAKEN,
                           ensure_stats=lambda item: sc.frame_stats(item.base_positive, base=BASE))
    for name in ("picture_crop", "found_picture", "usual_picture"):
        setattr(made, name, getattr(SMnegWindow, name).__get__(made))

    def frame(values):
        return SimpleNamespace(base_positive=values, manual_crop=None, rotation=0, mirror=False, roll=0)

    dark = frame(scan(density=(0.0, 0.02)))                                     # a night shot: not found by itself
    made.items = [frame(scan(seed=1)), frame(scan(seed=2)), dark, frame(scan(seed=3))]
    assert made.found_picture(dark) is None
    np.testing.assert_allclose(made.picture_crop(dark), (0.25, 0.20, 0.85, 0.80), atol=0.012)
    # another roll's frames say nothing about this one
    alone = frame(scan(density=(0.0, 0.02)))
    alone.roll = 1
    made.items.append(alone)
    assert made.picture_crop(alone) is None
    # the holder across the box: the film sits elsewhere in this scan
    moved = scan(density=(0.0, 0.02))
    moved[:, 300:340] = 0.0005
    masked = frame(moved)
    made.items.insert(2, masked)
    assert made.picture_crop(masked) is None


def strip(picture=(0.10, 0.12, 0.90, 0.92), height=600, width=900, neighbours=True, tilt=0.0, seed=0):
    """A 35 mm frame as a copy stand sees it: a thin rebate, the holder close above and below, and a sliver of the
    next frame on either side. The picture is as ordinary pictures are: bright in parts, nearly clear in others."""
    import cv2
    rng = np.random.default_rng(seed)
    density = rng.normal(0.0, 0.012, (height, width)).astype(np.float32)
    left, top, right, bottom = (round(value * size) for value, size in zip(picture, (width, height, width, height)))
    scene = cv2.resize(rng.uniform(0.25, 1.2, (9, 13)).astype(np.float32), (right - left, bottom - top))
    density[top:bottom, left:right] += scene
    if neighbours:                                                              # a gap, then the next frame
        gap = round(0.03 * width)
        density[top:bottom, :max(0, left - gap)] += 0.6
        density[top:bottom, right + gap:] += 0.6
    if tilt:
        turn = cv2.getRotationMatrix2D((width / 2, height / 2), tilt, 1.0)
        density = cv2.warpAffine(density, turn, (width, height), borderMode=cv2.BORDER_REPLICATE)
    density[:top - 22] = density[bottom + 22:] = 3.0                            # the holder
    return density, (left, top, right, bottom)


def linear(density):
    return (BASE * (10.0 ** -density)[..., None]).astype(np.float32)


def test_a_picture_that_is_dark_along_its_edges_is_found():
    """A night garden, a shaded wall: along a side two thirds of the picture are nearly as clear as the rebate.
    The box was found and then refused, because that side looked like film."""
    density, (left, top, right, bottom) = strip()
    rng = np.random.default_rng(4)
    dark = (slice(top, bottom), slice(right - 90, right))
    density[dark] = rng.normal(0.05, 0.012, density[dark].shape)                # a thin shadow all along the right side
    density[top + 40:top + 200, right - 90:right] += 0.5                        # ... but for a third of it
    dark = (slice(bottom - 60, bottom), slice(left, right - 300))
    density[dark] = rng.normal(0.05, 0.012, density[dark].shape)
    found = auto_crop.find_picture(linear(density), BASE)
    assert found is not None
    np.testing.assert_allclose(found, (0.10, 0.12, 0.90, 0.92), atol=0.008)


def test_an_unexposed_band_inside_the_picture_does_not_end_it():
    """A door open on a dark room: columns of the picture with nothing on them. The box ended there."""
    density, (left, top, right, bottom) = strip()
    density[top:bottom, 560:640] = np.random.default_rng(5).normal(0.01, 0.012, (bottom - top, 80))
    density[top + 60:top + 140, 560:640] += 0.4
    found = auto_crop.find_picture(linear(density), BASE)
    assert found is not None
    np.testing.assert_allclose(found, (0.10, 0.12, 0.90, 0.92), atol=0.008)


def test_two_frames_with_a_gap_between_them_are_never_taken_for_one():
    """6x6: a frame, the gap and a part of the next one have the shape of a 6x7."""
    density, _ = strip(picture=(0.30, 0.10, 0.834, 0.90))                       # square, a wide neighbour at its left
    found = auto_crop.find_picture(linear(density), BASE)
    assert found is not None
    np.testing.assert_allclose(found, (0.30, 0.10, 0.834, 0.90), atol=0.008)


def test_the_crop_of_a_frame_that_sits_askew_leaves_the_film_around_it_out():
    density, _ = strip(tilt=0.8, neighbours=False)
    marked, _ = strip(tilt=0.8, neighbours=False)
    found = auto_crop.find_picture(linear(density), BASE)
    assert found is not None
    height, width = density.shape
    left, top, right, bottom = (round(value * size) for value, size in zip(found, (width, height, width, height)))
    inside = marked[top:bottom, left:right]
    assert (inside < 0.12).mean() < 0.001                                       # no wedge of rebate along a side
    assert (right - left) * (bottom - top) > 0.93 * (0.80 * width) * (0.80 * height)      # and little is lost


def test_a_side_that_cannot_be_seen_is_placed_by_the_size_of_the_frames_beside_it():
    """A sunset over water: the right end is unexposed, its edge is nowhere. The film also sat a little further along
    than for the frames beside it, so their box would be off: their size is not."""
    density, (left, top, right, bottom) = strip(neighbours=False)
    density[top:bottom, right - 300:right] *= np.linspace(1.0, 0.0, 300, dtype=np.float32)       # fades to nothing
    values = linear(density)
    assert auto_crop.find_picture(values, BASE) is None                         # not sure by itself
    found = auto_crop.find_picture(values, BASE, size=(0.80, 0.80))
    assert found is not None
    np.testing.assert_allclose(found, (0.10, 0.12, 0.90, 0.92), atol=0.008)
    blank = linear(np.random.default_rng(7).normal(0.0, 0.012, density.shape).astype(np.float32))
    assert auto_crop.find_picture(blank, BASE, size=(0.80, 0.80)) is None       # nothing to place it by
