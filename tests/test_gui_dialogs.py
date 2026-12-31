# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The small windows: Projects, Manual Crop, the update notice and its download, Keys, and Zoom 100 %."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import time

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QLabel, QMainWindow, QMessageBox,
                               QProgressDialog, QPushButton, QWidget)

from smneg import help as keys_help
from smneg import project_library, projects, update_ui, updater
from smneg.crop import ManualCropDialog
from smneg.session import PROJECT_FILE
from smneg.zoom import ZoomDialog


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Settings of the test's own, for the project library and for updates."""
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(projects, "app_settings", lambda: settings)
    monkeypatch.setattr(update_ui, "app_settings", lambda: settings)
    return settings


def make_project(folder, title, film="", frames=1):
    folder.mkdir(parents=True)
    data = {"frames": [{"path": str(folder / f"{n}.nef"), "is_passed": False} for n in range(frames)],
            "session_info": {"shoot_title": title, "film": film}}
    (folder / PROJECT_FILE).write_text(json.dumps(data), encoding="utf-8")
    return folder


def titles(dialog):
    return [dialog.grid.item(row).text().splitlines()[0] for row in range(dialog.grid.count())]


def button(widget, text):
    return next(b for b in widget.findChildren(QPushButton) if b.text() == text)


# ----------------------------------------------------------------------------- Projects
@pytest.fixture
def library(tmp_path, store, monkeypatch):
    clock = iter(range(100, 1000, 100))
    monkeypatch.setattr(projects.time, "time", lambda: float(next(clock)))
    harbour = make_project(tmp_path / "2026-11-05_Session-001", "Harbour", "ColorPlus 200", frames=3)
    wedding = make_project(tmp_path / "2026-11-20_Session-001", "Wedding", "Portra 400", frames=1)
    projects.remember(harbour)
    projects.remember(wedding)                     # opened last: first in "Recently opened"
    return harbour, wedding


def test_projects_lists_searches_and_sorts(app, library):
    dialog = project_library.ProjectsDialog()
    assert titles(dialog) == ["Wedding", "Harbour"] and dialog.empty.isHidden()
    assert "3 frames" in dialog.grid.item(1).text() and "1 frame" in dialog.grid.item(0).text()
    assert "ColorPlus 200 · 2026-11-05" in dialog.grid.item(1).text()
    dialog.sort.setCurrentText("Title")
    assert titles(dialog) == ["Harbour", "Wedding"]
    dialog.sort.setCurrentText("Newest")
    assert titles(dialog) == ["Wedding", "Harbour"]
    dialog.search.setText("colorplus")
    assert titles(dialog) == ["Harbour"]
    dialog.search.setText("nothing like it")
    assert titles(dialog) == [] and not dialog.btn_open.isEnabled() and not dialog.btn_forget.isEnabled()


def test_projects_opens_the_selected_one_or_starts_a_new_one(app, library):
    harbour, _wedding = library
    dialog = project_library.ProjectsDialog(current=harbour)
    assert "(the project open now)" in dialog.grid.item(1).toolTip()
    dialog.grid.setCurrentRow(1)
    dialog.btn_open.click()
    assert dialog.choice == ("open", harbour) and dialog.result() == QDialog.DialogCode.Accepted
    again = project_library.ProjectsDialog()
    button(again, "New project…").click()
    assert again.choice == ("new", None)


def test_projects_does_not_open_a_folder_that_is_gone_or_unreadable(app, library, tmp_path, monkeypatch):
    harbour, wedding = library
    (wedding / PROJECT_FILE).write_text("{not json", encoding="utf-8")
    gone = make_project(tmp_path / "gone", "Gone")
    projects.remember(gone)
    (gone / PROJECT_FILE).unlink()
    gone.rmdir()
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a[2])))
    dialog = project_library.ProjectsDialog()
    captions = {dialog.grid.item(row).text().splitlines()[-1]: row for row in range(dialog.grid.count())}
    assert set(captions) == {"folder not found", "unreadable project file", "3 frames"}
    for caption in ("folder not found", "unreadable project file"):
        dialog.grid.setCurrentRow(captions[caption])
        assert not dialog.btn_open.isEnabled() and dialog.btn_forget.isEnabled()
        dialog.open_selected()                       # a double click still asks for it
        assert dialog.choice is None
    assert len(warned) == 2 and "Folder not found" in warned[0]
    dialog.grid.setCurrentRow(captions["folder not found"])
    assert not dialog.btn_reveal.isEnabled()


def test_projects_adds_every_session_under_a_folder(app, store, tmp_path, monkeypatch):
    make_project(tmp_path / "rolls" / "A", "Roll A")
    make_project(tmp_path / "rolls" / "B", "Roll B")
    (tmp_path / "empty").mkdir()
    dialog = project_library.ProjectsDialog()
    assert titles(dialog) == [] and not dialog.empty.isHidden()
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[2])))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: ""))
    dialog.add_existing()                            # cancelled: nothing
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(tmp_path / "empty")))
    dialog.add_existing()
    assert told == ["No SMneg session was found in this folder."] and titles(dialog) == []
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(tmp_path / "rolls")))
    dialog.add_existing()
    assert sorted(titles(dialog)) == ["Roll A", "Roll B"] and dialog.empty.isHidden()
    assert dialog.selected() is not None and dialog.btn_open.isEnabled()


def test_projects_removes_from_the_list_only_on_yes_and_never_the_files(app, library, monkeypatch):
    harbour, _wedding = library
    dialog = project_library.ProjectsDialog()
    dialog.grid.setCurrentRow(1)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.No))
    dialog.btn_forget.click()
    assert titles(dialog) == ["Wedding", "Harbour"]
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    dialog.btn_forget.click()
    assert titles(dialog) == ["Wedding"] and (harbour / PROJECT_FILE).is_file()


def test_projects_shows_the_folder_and_a_cover(app, library, monkeypatch):
    harbour, _wedding = library
    projects.write_cover(harbour, np.full((40, 60, 3), 180, np.uint8))
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toLocalFile())))
    dialog = project_library.ProjectsDialog()
    dialog.grid.setCurrentRow(1)
    dialog.btn_reveal.click()
    assert [os.path.realpath(p) for p in opened] == [os.path.realpath(harbour)]
    with_cover = dialog.grid.item(1).icon().pixmap(project_library.CARD).toImage()
    without = dialog.grid.item(0).icon().pixmap(project_library.CARD).toImage()
    centre = QPoint(with_cover.width() // 2, with_cover.height() // 2)
    assert with_cover.pixelColor(centre).red() > 150 > without.pixelColor(centre).red()


# ----------------------------------------------------------------------------- Manual Crop
@pytest.fixture
def picture():
    return np.full((200, 300, 3), 120, np.uint8)           # shown at 750 x 500


def test_crop_drawn_with_the_mouse_then_moved(app, picture):
    dialog = ManualCropDialog(picture, None, None)
    preview = dialog.preview
    assert (preview.width(), preview.height()) == (750, 500)
    assert preview.bounds() == (0.0, 0.0, 1.0, 1.0)         # nothing drawn: the whole picture
    QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=QPoint(75, 50))
    QTest.mouseMove(preview, QPoint(375, 300))
    QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=QPoint(375, 300))
    assert preview.bounds() == pytest.approx((0.1, 0.1, 0.5, 0.6), abs=0.005)
    QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))      # inside: it moves
    QTest.mouseMove(preview, QPoint(250, 150))
    QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=QPoint(250, 150))
    assert preview.bounds() == pytest.approx((0.3, 0.2, 0.7, 0.7), abs=0.005)
    QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=QPoint(300, 200))
    QTest.mouseMove(preview, QPoint(5000, 5000))            # dragged past the corner: it stops at the edge
    QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=QPoint(5000, 5000))
    left, top, right, bottom = preview.bounds()
    assert right == pytest.approx(1.0) and bottom == pytest.approx(1.0) and right - left == pytest.approx(0.4, abs=0.005)
    dialog.apply_selection()
    assert dialog.crop == preview.bounds() and dialog.result() == QDialog.DialogCode.Accepted


def test_crop_left_as_it_was_comes_back_exactly(app, picture):
    """Screen pixels round: a crop that was only looked at must not drift by a fraction each time."""
    bounds = (0.1234, 0.2345, 0.6789, 0.7891)
    dialog = ManualCropDialog(picture, bounds, None, angle=1.5)
    assert dialog.angle.value() == 1.5
    dialog.apply_selection()
    assert dialog.crop == bounds


def test_crop_ratio_redraw_and_remove(app, picture):
    dialog = ManualCropDialog(picture, (0.2, 0.2, 0.8, 0.8), None)
    formats = dialog.findChild(QComboBox)
    formats.setCurrentIndex(formats.findText("1:1"))
    assert dialog.preview.bounds() == pytest.approx((125 / 750, 0.0, 625 / 750, 1.0))
    formats.setCurrentIndex(formats.findText("16:9"))
    left, top, right, bottom = dialog.preview.bounds()
    assert (right - left) * 750 / ((bottom - top) * 500) == pytest.approx(16 / 9, abs=0.01)
    button(dialog, "Redraw frame").click()
    assert dialog.preview.bounds() == (0.0, 0.0, 1.0, 1.0)
    button(dialog, "Remove crop").click()
    assert dialog.crop is None and dialog.result() == QDialog.DialogCode.Accepted


def test_crop_straightens_along_a_drawn_line(app, picture):
    dialog = ManualCropDialog(picture, None, None)
    dialog.line_button.setChecked(True)
    assert dialog.preview.band.isHidden()
    QTest.mouseClick(dialog.preview, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
    assert dialog.preview.point_a == QPoint(100, 100)
    QTest.mouseClick(dialog.preview, Qt.MouseButton.LeftButton, pos=QPoint(102, 101))      # too close: not a line
    assert dialog.angle.value() == 0 and dialog.line_button.isChecked()
    QTest.mouseClick(dialog.preview, Qt.MouseButton.LeftButton, pos=QPoint(300, 110))
    assert dialog.angle.value() == pytest.approx(2.86, abs=0.01)       # a horizon 10 px up over 200 px
    assert not dialog.line_button.isChecked() and dialog.preview.point_a is None


# ----------------------------------------------------------------------------- updates: the notice and the download
NEW = updater.Update("0.3.0", "https://example.invalid/releases/v0.3.0", notes="n" * 700,
                     url="https://example.invalid/SMneg-macOS-arm64.dmg", size=285_000_000)


@pytest.fixture
def notice(app, store, monkeypatch):
    """An UpdateFlow on a real main window, with the notice answered by the test: answers["button"] is pressed."""
    window = QMainWindow()
    answers, seen = {"button": "Later"}, {}

    def answer(box):
        seen["text"], seen["more"] = box.text(), box.informativeText()
        seen["buttons"] = [b.text() for b in box.buttons()]
        next(b for b in box.buttons() if b.text() == answers["button"]).click()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", answer)
    return window, update_ui.UpdateFlow(window, current="0.2.1"), answers, seen


def test_update_notice_says_what_it_will_do_and_can_be_skipped(notice, store, monkeypatch):
    _window, flow, answers, seen = notice
    monkeypatch.setattr(updater, "can_install", lambda: True)
    installs = []
    monkeypatch.setattr(flow, "install", installs.append)
    flow.announce(NEW)                                       # Later: nothing happens, nothing is remembered
    assert "0.3.0 is available (you have 0.2.1)" in seen["text"] and "about 285 MB" in seen["more"]
    assert seen["more"].startswith("n" * update_ui.NOTES_SHOWN + "…")
    assert seen["buttons"][0] == "Download and install" and installs == []
    assert store.value(update_ui.SKIP_KEY, "", type=str) == ""
    answers["button"] = "Skip this version"
    flow.announce(NEW)
    assert store.value(update_ui.SKIP_KEY, "", type=str) == "0.3.0" and installs == []
    answers["button"] = "Download and install"
    flow.announce(NEW)
    assert installs == [NEW]


def test_update_notice_opens_the_page_where_smneg_cannot_replace_itself(notice, monkeypatch):
    _window, flow, answers, seen = notice
    monkeypatch.setattr(updater, "can_install", lambda: False)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toString())))
    answers["button"] = "Open the download page"
    flow.announce(NEW)
    assert "cannot replace itself" in seen["more"] and opened == [NEW.page]


def settle(app, flow, seconds=10.0):
    deadline = time.time() + seconds
    while flow.dialog is not None and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert flow.dialog is None


@pytest.fixture
def download(notice, tmp_path, monkeypatch):
    """The download and the unpacking replaced by stand-ins: what the window does around them is the test."""
    window, flow, _answers, _seen = notice
    staged, bundle = tmp_path / "SMneg.new.app", tmp_path / "SMneg.app"
    swaps, warned, asked = [], [], {"answer": QMessageBox.StandardButton.No}
    labels = []

    def fetch(update, folder, progress, cancelled):
        progress(50, 100)
        return folder / "SMneg.dmg"
    monkeypatch.setattr(updater, "download", fetch)
    monkeypatch.setattr(updater, "stage", lambda image, target: staged)
    monkeypatch.setattr(updater, "app_bundle", lambda: bundle)
    monkeypatch.setattr(updater, "swap_when_closed", lambda new, old: swaps.append((new, old)))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a[2])))

    def question(*a, **k):
        labels.append(a[2])
        return asked["answer"]
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return window, flow, swaps, warned, asked, labels, (staged, bundle)


def test_update_installed_at_the_next_quit_or_at_once(app, download):
    window, flow, swaps, warned, asked, labels, (staged, bundle) = download
    flow.install(NEW)
    assert flow.dialog is not None and "Downloading SMneg 0.3.0" in flow.dialog.labelText()
    settle(app, flow)
    assert swaps == [(staged, bundle)] and warned == [] and "Close SMneg now?" in labels[0]
    assert "installed when you quit" in window.statusBar().currentMessage()       # answered No: SMneg stays open
    window.show()
    asked["answer"] = QMessageBox.StandardButton.Yes
    flow.install(NEW)
    settle(app, flow)
    assert len(swaps) == 2 and not window.isVisible()        # answered Yes: SMneg closes, the swap follows


def test_update_that_fails_or_is_cancelled_changes_nothing(app, download, monkeypatch):
    _window, flow, swaps, warned, _asked, labels, _paths = download

    def broken(*a, **k):
        raise updater.UpdateError("The download does not match the published checksum.")
    monkeypatch.setattr(updater, "download", broken)
    flow.install(NEW)
    settle(app, flow)
    assert warned == ["SMneg was not updated. The download does not match the published checksum."]

    def cancelled(*a, **k):
        raise updater.UpdateError("Cancelled.")
    monkeypatch.setattr(updater, "download", cancelled)
    flow.install(NEW)
    settle(app, flow)
    assert len(warned) == 1                                   # the user's own cancel is not an error to report

    def crash(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(updater, "stage", crash)
    monkeypatch.setattr(updater, "download", lambda update, folder, progress, cancelled: folder / "x.dmg")
    flow.install(NEW)
    settle(app, flow)
    assert warned[-1] == "SMneg was not updated. OSError: disk full" and swaps == [] and labels == []


def test_update_progress_and_cancel(app, notice):
    _window, flow, _answers, _seen = notice
    flow._progress(10, 100)                                   # no download running: ignored
    flow.dialog = QProgressDialog("Downloading…", "Cancel", 0, 100)
    flow.dialog.setAutoClose(False)
    flow.dialog.canceled.connect(flow.cancel.set)
    flow._progress(25, 100)
    assert flow.dialog.value() == 25
    flow._progress(100, 100)
    assert flow.dialog.value() == 99                          # whole only once it is unpacked
    flow._progress(-1, 0)
    assert flow.dialog.labelText() == "Checking and unpacking…" and flow.dialog.maximum() == 0
    flow.dialog.findChild(QPushButton).click()               # Cancel
    assert flow.cancel.is_set()
    flow._fetched(None, "Cancelled.")
    assert flow.dialog is None


# ----------------------------------------------------------------------------- Keys
def test_keys_lists_every_shortcut_and_holds_the_update_switch(app, store):
    class Updates:
        asked = []

        def check(self, manual=False):
            self.asked.append(manual)
    plain = keys_help.ShortcutsDialog()
    assert not hasattr(plain, "chk_updates")
    shown = " ".join(label.text() for label in plain.findChildren(QLabel))
    for title, rows in keys_help.SHORTCUT_SECTIONS:
        assert title in shown
        for keys, what in rows:
            assert keys_help.platform_keys(keys) in shown and what in shown
    dialog = keys_help.ShortcutsDialog(updates=Updates())
    assert dialog.chk_updates.isChecked()                     # on unless switched off
    dialog.chk_updates.setChecked(False)
    assert update_ui.checks_at_start() is False and store.value(update_ui.CHECK_KEY, True, type=bool) is False
    dialog.chk_updates.setChecked(True)
    assert update_ui.checks_at_start() is True
    dialog.btn_check.click()
    assert Updates.asked == [True]


def test_keys_are_written_for_the_platform(monkeypatch):
    monkeypatch.setattr(keys_help.sys, "platform", "win32")
    windows = keys_help.platform_keys("⌘E")
    monkeypatch.setattr(keys_help.sys, "platform", "darwin")
    assert keys_help.platform_keys("⌘E") == "⌘E" and windows != "⌘E" and "Ctrl" in windows


# ----------------------------------------------------------------------------- Zoom 100 %
def test_zoom_shows_the_picture_at_its_size_from_the_middle(app):
    parent = QWidget()
    picture = np.zeros((1600, 2400, 3), np.uint8)
    dialog = ZoomDialog(picture, "Harbour_0001.nef", parent)
    assert dialog.windowTitle() == "Zoom 100% — Harbour_0001.nef"
    assert dialog.scroll.widget().pixmap().width() == 2400
    # every pixel can be reached: the label is as large as the picture, whatever the screen
    assert (dialog.scroll.widget().width(), dialog.scroll.widget().height()) == (2400, 1600)
    assert dialog.width() <= 1000 and dialog.height() <= 720
    dialog.show()
    app.processEvents()
    for bar in (dialog.scroll.horizontalScrollBar(), dialog.scroll.verticalScrollBar()):
        assert bar.maximum() > 0 and bar.value() == bar.maximum() // 2
    dialog.close()
