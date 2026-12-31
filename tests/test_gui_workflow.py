# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Real Qt workflow tests with private settings and synthetic scans."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from smneg import orientation, scientific, session, window
from smneg.export import save_image
from smneg.models import FrameItem


@pytest.fixture
def gui(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])

    def private_settings():
        return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)

    monkeypatch.setattr(window, "app_settings", private_settings)
    monkeypatch.setattr(session, "app_settings", private_settings)
    monkeypatch.setattr(window.SMnegWindow, "restore_startup", lambda self: None)
    widget = window.SMnegWindow()
    widget.show()
    app.processEvents()
    yield widget
    widget.session_timer.stop()
    widget.hot_timer.stop()
    widget.close()
    app.processEvents()


@pytest.mark.parametrize("clockwise", [True, False])
def test_crop_rotation_undo_redo_session(gui, tmp_path, clockwise):
    base = np.random.default_rng(3).random((80, 120, 3), dtype=np.float32)
    crop = (0.125, 0.25, 0.625, 0.875)
    item = FrameItem(0, str(tmp_path / "negative.tif"), base, manual_crop=crop)
    gui.items = [item]
    gui.session_folder = tmp_path
    gui.refresh_current_view()
    before = gui.render_item(item)
    (gui.rotate_cw if clockwise else gui.rotate_ccw)()
    expected = np.rot90(before, -1 if clockwise else 1)
    np.testing.assert_array_equal(gui.render_item(item), expected)
    gui.undo()
    assert item.rotation == 0 and item.manual_crop == crop
    gui.redo()
    np.testing.assert_array_equal(gui.render_item(item), expected)
    assert gui.persist_project()
    saved = session.read_project(tmp_path)["frames"][0]
    assert saved["rotation"] == item.rotation
    assert saved["manual_crop"] == list(item.manual_crop)
    gui.toggle_mirror()
    gui.undo()
    np.testing.assert_array_equal(gui.render_item(item), expected)


def test_crop_tiff_export(gui, tmp_path):
    tifffile = pytest.importorskip("tifffile")
    base = np.random.default_rng(4).random((80, 120, 3), dtype=np.float32)
    item = FrameItem(0, "negative.tif", base, manual_crop=(0.125, 0.25, 0.625, 0.875))
    gui.items = [item]
    gui.rotate_ccw()
    pixels = gui.render_frame(item, base, output_16bit=True)
    output = tmp_path / "positive.tif"
    save_image(output, pixels, {"photographer": "Said Mrigua", "film": "test"}, file_format="tiff")
    np.testing.assert_array_equal(tifffile.imread(output), pixels)
    with tifffile.TiffFile(output) as image:
        assert image.pages[0].dtype == np.uint16
        assert b"Said Mrigua" in image.pages[0].tags["XMP"].value


def test_auto_crop_key_keeps_a_manual_crop(gui, tmp_path):
    base = np.random.default_rng(4).random((80, 120, 3), dtype=np.float32)
    crop = (0.125, 0.25, 0.625, 0.875)
    item = FrameItem(0, str(tmp_path / "negative.tif"), base, manual_crop=crop)
    gui.items = [item]
    gui.refresh_current_view()
    before = gui.render_item(item)
    gui.toggle_auto_crop()
    assert item.manual_crop == crop and not item.auto_crop
    np.testing.assert_array_equal(gui.render_item(item), before)
    assert "manual crop" in gui.statusBar().currentMessage()
    item.manual_crop = None
    gui.engine = "classic"                       # no film base to go by: a plain trim, as before
    gui.toggle_auto_crop()
    assert item.auto_crop


def test_c_crops_the_frame_to_its_picture_and_shift_c_every_frame(gui, tmp_path):
    """C took 5 % off each side, whatever the scan showed. It finds the picture now, as Auto Crop does."""
    from test_auto_crop import BASE, scan
    gui.engine = "scientific"
    gui.items = [FrameItem(n, str(tmp_path / f"{n}.tif"), scan(seed=n), stats=scientific.frame_stats(scan(seed=n), base=BASE))
                 for n in range(3)]
    gui.current_idx = 1
    gui.switch_to_large_view()
    first, item, last = gui.items
    QTest.keyClick(gui, Qt.Key.Key_C)
    np.testing.assert_allclose(item.manual_crop, (0.25, 0.20, 0.85, 0.80), atol=0.012)
    assert not item.auto_crop and first.manual_crop is None and last.manual_crop is None
    assert gui.large_preview.lbl_crop.text() == "CROP:ON"
    QTest.keyClick(gui, Qt.Key.Key_C)                                   # again: the whole scan
    assert item.manual_crop is None and gui.large_preview.lbl_crop.text() == "CROP:OFF"
    gui.undo()
    assert item.manual_crop is not None
    item.manual_crop = mine = [0.3, 0.3, 0.7, 0.7]                      # drawn by hand: never replaced
    QTest.keyClick(gui, Qt.Key.Key_C)
    assert item.manual_crop == mine and "manual crop" in gui.statusBar().currentMessage()
    QTest.keyClick(gui, Qt.Key.Key_C, Qt.KeyboardModifier.ShiftModifier)
    assert item.manual_crop == mine
    for other in (first, last):
        np.testing.assert_allclose(other.manual_crop, (0.25, 0.20, 0.85, 0.80), atol=0.012)
    item.manual_crop, item.auto_crop = None, True                       # trimmed by an earlier version: C takes it off
    QTest.keyClick(gui, Qt.Key.Key_C)
    assert not item.auto_crop and item.manual_crop is None
    item.base_positive, item.stats = np.tile(BASE, (400, 600, 1)), None # nothing on the film: said, not guessed
    gui.__dict__.pop("found_boxes", None)
    gui.items = [item]
    gui.current_idx = 0
    QTest.keyClick(gui, Qt.Key.Key_C)
    assert item.manual_crop is None and not item.auto_crop and "left whole" in gui.statusBar().currentMessage()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_mirror_flips_left_to_right_as_seen(gui, tmp_path, rotation):
    base = np.random.default_rng(6).random((80, 120, 3), dtype=np.float32)
    item = FrameItem(0, str(tmp_path / "negative.tif"), base, manual_crop=(0.125, 0.25, 0.625, 0.875))
    gui.items = [item]
    gui.refresh_current_view()
    gui.set_orientation(item, rotation, False)
    before = gui.render_item(item)
    gui.toggle_mirror()
    np.testing.assert_array_equal(gui.render_item(item), np.fliplr(before))
    gui.toggle_mirror()
    np.testing.assert_array_equal(gui.render_item(item), before)
    gui.undo()
    gui.undo()
    assert (item.rotation, item.mirror) == (rotation, False)


def test_windows_are_srgb():
    from PySide6.QtGui import QColorSpace, QSurfaceFormat
    from smneg.app import use_srgb_windows
    saved = QSurfaceFormat.defaultFormat()
    try:
        use_srgb_windows()
        assert QSurfaceFormat.defaultFormat().colorSpace() == QColorSpace(QColorSpace.NamedColorSpace.SRgb)
    finally:
        QSurfaceFormat.setDefaultFormat(saved)


def test_jpeg_export_says_srgb_in_exif_and_icc(tmp_path):
    from PIL import Image
    from smneg.export import SRGB_ICC
    path = tmp_path / "out.jpg"
    save_image(path, np.full((20, 30, 3), 128, np.uint8))
    with Image.open(path) as image:
        assert image.getexif().get_ifd(0x8769).get(0xA001) == 1
        assert image.info["icc_profile"] == SRGB_ICC


def test_auto_rotate_turns_the_frames_it_is_sure_of_in_one_undo_step(gui, tmp_path, monkeypatch):
    rng = np.random.default_rng(4)
    items = [FrameItem(i, str(tmp_path / f"n{i}.tif"), rng.random((80, 120, 3), dtype=np.float32)) for i in range(4)]
    items[3].rotation = 180                                   # turned by hand: not touched
    gui.items = items
    gui.session_folder = tmp_path
    gui.refresh_current_view()
    answers = iter([(90, True), (0, False), (0, True)])       # a lying landscape, an interior, an upright picture
    seen = []

    def judge(picture):
        seen.append(picture.shape)
        return next(answers)
    monkeypatch.setattr(orientation, "upright_turn", judge)
    gui.auto_rotate_frames()
    assert [item.rotation for item in items] == [90, 0, 0, 180]
    assert seen == [(80, 120, 3)] * 3                         # judged on the picture before any turn
    message = gui.statusBar().currentMessage()
    assert "1 frame turned upright" in message and "1 left as they are" in message
    gui.undo()
    assert [item.rotation for item in items] == [0, 0, 0, 180]
    gui.redo()
    assert items[0].rotation == 90

    # frames that come in are turned too, unless Auto rotate is switched off
    monkeypatch.setattr(orientation, "upright_turn", lambda picture: (270, True))
    new = FrameItem(4, str(tmp_path / "n4.tif"), rng.random((80, 120, 3), dtype=np.float32))
    gui.auto_rotate_new(new)
    assert new.rotation == 270
    gui.chk_auto_rotate.setChecked(False)
    other = FrameItem(5, str(tmp_path / "n5.tif"), rng.random((80, 120, 3), dtype=np.float32))
    gui.auto_rotate_new(other)
    assert other.rotation == 0
    gui.chk_auto_rotate.setChecked(True)


def _restore(gui, data):
    gui.restore_frames(data)
    for _ in range(400):
        QApplication.instance().processEvents()
        if not gui.restoring_frames:
            return
        QTest.qWait(10)
    pytest.fail("the frames were not restored in time")


@pytest.mark.parametrize("in_project", [False, True])
def test_a_frame_this_version_cannot_read_stays_in_the_session(gui, tmp_path, in_project):
    """A session made with another version of SMneg can hold files this one cannot read. They were left out of the
    next save, with their crop and colour; the file is still on the disk."""
    rng = np.random.default_rng(5)
    for name in ("a.tif", "c.tif"):
        save_image(tmp_path / name, (rng.random((60, 90, 3)) * 65535).astype(np.uint16), file_format="tiff")
    (tmp_path / "b.other").write_text("{}")
    frames = [{key: getattr(FrameItem(0, str(tmp_path / name), None), key) for key in session.FRAME_FIELDS}
              for name in ("a.tif", "b.other", "gone.tif", "c.tif")]
    frames[1].update(cyan=7, rotation=90)
    if in_project:
        gui.session_folder = tmp_path
    _restore(gui, {"frames": frames, "current_idx": 3, "view": 0})
    assert [os.path.basename(item.path) for item in gui.items] == ["a.tif", "c.tif"] and gui.current_idx == 1
    assert gui.persist_project()
    saved = session.read_project(tmp_path) if in_project else session.load_session()
    assert [os.path.basename(frame["path"]) for frame in saved["frames"]] == ["a.tif", "b.other", "c.tif"]
    assert saved["frames"][1]["cyan"] == 7 and saved["frames"][1]["rotation"] == 90
    assert saved["current_idx"] == 2                                 # c.tif is still the selected one
    _restore(gui, {"frames": []})                                    # another session: nothing is carried over
    gui.items = []
    assert gui.persist_project()
    saved = session.read_project(tmp_path) if in_project else session.load_session()
    assert saved["frames"] == []
