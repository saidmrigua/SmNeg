# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Projects and camera in the real window, with private settings and synthetic 16-bit scans."""
import os
import sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from smneg import camera_live_view, projects, session, window, window_flat_field


@pytest.fixture
def gui(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    from smneg import tether_panel
    from smneg.tether import GPhoto
    for module in (window, session, projects, tether_panel):
        monkeypatch.setattr(module, "app_settings", lambda: store)
    # never the real Nikon helper or camera from this machine
    monkeypatch.setattr(tether_panel, "available_drivers", lambda: ["gphoto2"])
    monkeypatch.setattr(tether_panel, "make_camera", lambda driver: GPhoto())
    monkeypatch.setattr(window.SMnegWindow, "restore_startup", lambda self: None)
    widget = window.SMnegWindow()
    widget.show()
    app.processEvents()
    yield widget
    widget.session_timer.stop()
    widget.hot_timer.stop()
    widget.stop_hot_folder()
    widget.close()
    app.processEvents()


def wait_restored(widget):
    app = QApplication.instance()
    for _ in range(400):
        app.processEvents()
        if not widget.restoring_frames:
            return
        import time
        time.sleep(0.01)


def wait_imports(widget):
    """Shots from the Camera window are decoded in the background: wait until they are frames."""
    app = QApplication.instance()
    import time
    for _ in range(800):
        app.processEvents()
        if not widget.tether_imports:
            return
        time.sleep(0.01)


def negative_tiff(path, seed=0):
    import cv2
    rng = np.random.default_rng(seed)
    pixels = (rng.random((60, 90, 3)) * 30000 + 8000).astype(np.uint16)
    pixels[:6] = [52000, 30000, 18000]          # an orange rebate
    cv2.imwrite(str(path), pixels)
    return path


def test_activating_a_project_adds_it_to_the_library_with_a_cover(gui, tmp_path):
    folder = tmp_path / "2026-11-17_Session-001"
    folder.mkdir()
    shot = negative_tiff(folder / "Roll_0001.tif")
    session.write_project(folder, [], 0, 0, {}, info={"shoot_title": "Rabat roll", "film": "Gold 200"})
    gui.activate_project(folder, session.read_project(folder))
    wait_restored(gui)
    gui.on_tether_captured([shot])
    wait_imports(gui)
    assert [s.title for s in projects.library()] == ["Rabat roll"]
    assert gui.persist_project()
    assert projects.cover_path(folder).is_file()
    assert projects.library()[0].frames == 1


def test_tether_shot_imports_the_raw_of_a_pair_and_skips_its_jpeg(gui, tmp_path, monkeypatch):
    folder = tmp_path / "project"
    folder.mkdir()
    gui.session_folder = folder
    raw = folder / "Roll_0001.nef"
    jpeg = negative_tiff(folder / "Roll_0001.jpg")
    raw.write_bytes(b"raw")
    imported = []
    monkeypatch.setattr(gui, "load_preview", lambda path: imported.append(path) or (np.zeros((4, 6, 3), np.float32), None))
    monkeypatch.setattr(gui, "record_camera_reference", lambda path: None)
    monkeypatch.setattr(gui, "refresh_current_view", lambda: None)
    gui.on_tether_captured([raw, jpeg])
    assert gui.tether_pending() == {raw.resolve()}       # decoding in the background
    gui.on_tether_captured([raw])                        # the same shot again (Watch and SHOOT): not twice
    wait_imports(gui)
    assert imported == [str(raw.resolve())]
    assert [item.path for item in gui.items] == [str(raw.resolve())]
    assert jpeg.resolve() in gui.failed_imports          # the Hot Folder will not import the JPEG either


def test_tether_import_keeps_the_window_responsive(gui, tmp_path, monkeypatch):
    """A slow decode (a 45 MP RAW takes over a second) must not block the event loop."""
    import threading
    import time
    folder = tmp_path / "project"
    folder.mkdir()
    gui.session_folder = folder
    raw = folder / "Roll_0001.nef"
    raw.write_bytes(b"raw")
    release = threading.Event()

    def slow(path):
        release.wait(5)
        return np.zeros((4, 6, 3), np.float32), None
    monkeypatch.setattr(gui, "load_preview", slow)
    monkeypatch.setattr(gui, "record_camera_reference", lambda path: None)
    monkeypatch.setattr(gui, "refresh_current_view", lambda: None)
    started = time.time()
    gui.on_tether_captured([raw])
    assert time.time() - started < 0.5 and not gui.items
    release.set()
    wait_imports(gui)
    assert len(gui.items) == 1


def test_capture_button_shoots_through_the_camera_window_when_connected(gui):
    gui.open_camera()
    shots = []
    gui.camera_window.connected = True
    gui.camera_window.shoot = lambda: shots.append(1)
    gui.capture_image()
    assert shots == [1]
    gui.camera_window.connected = False
    gui.camera_window.close()


def test_camera_window_needs_a_project(gui, tmp_path):
    gui.session_folder = None
    gui.open_camera()
    cw = gui.camera_window
    cw.connected = True
    cw.update_state()
    assert not cw.btn_shoot.isEnabled()
    gui.session_folder = tmp_path
    cw.update_state()
    assert cw.btn_shoot.isEnabled()
    cw.connected = False
    cw.close()


FAKE_GPHOTO2 = '''#!{python}
"""A camera for the tests: --capture-tethered writes two RAW+JPEG shots, as if fired by a cable release."""
import sys, time
args = sys.argv[1:]
if "--capture-tethered" in args:
    pattern = args[args.index("--filename") + 1]
    for n in range(2):
        for ext in ("nef", "jpg"):
            name = pattern.replace("%f", "DSC_0001").replace("%n", str(n)).replace("%C", ext)
            with open(name, "wb") as f:
                f.write(b"shot")
        time.sleep(0.3)
    time.sleep(30)          # keeps waiting for the next shutter release until SMneg stops it
'''


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in gphoto2 is a script, which Windows does not start")
def test_command_line_watch_brings_cable_release_shots_into_the_project(gui, tmp_path, monkeypatch):
    import sys
    import time
    from smneg import tether_panel
    fake = tmp_path / "gphoto2"
    fake.write_text(FAKE_GPHOTO2.format(python=sys.executable))
    fake.chmod(0o755)
    project = tmp_path / "project"
    project.mkdir()
    gui.session_folder = project
    monkeypatch.setattr(tether_panel, "WATCH_POLL_MS", 100)
    from smneg.tether import GPhoto
    monkeypatch.setattr(tether_panel, "make_camera", lambda driver: GPhoto())   # the command-line fallback
    received = []
    monkeypatch.setattr(gui, "on_tether_captured", lambda files: received.extend(files))
    gui.open_camera()
    cw = gui.camera_window
    cw.captured.disconnect()
    cw.captured.connect(gui.on_tether_captured)
    cw.camera.program, cw.camera.port = str(fake), "usb:1"
    cw.connected = True
    cw.prefix.setText("Roll")
    cw.update_state()
    cw.chk_watch.setChecked(True)
    assert cw.watch_process is not None and not cw.btn_shoot.isEnabled()
    app = QApplication.instance()
    deadline = time.time() + 10
    while len(received) < 2 and time.time() < deadline:
        app.processEvents()
        time.sleep(0.05)
    cw.chk_watch.setChecked(False)
    assert [p.name for p in received] == ["Roll_0001.nef", "Roll_0002.nef"]
    assert sorted(p.name for p in project.iterdir() if p.is_file()) == ["Roll_0001.nef", "Roll_0002.nef"]
    assert list((project / ".smneg-incoming").iterdir()) == []      # JPEGs dropped, nothing left behind
    assert cw.watch_process is None and cw.btn_shoot.isEnabled()
    cw.connected = False
    cw.close()


def test_helper_watch_brings_cable_release_shots_and_keeps_live_view(gui, tmp_path, monkeypatch):
    import sys
    import time
    from pathlib import Path
    from smneg import tether_panel
    from smneg.camera_client import HelperCamera
    fake = Path(__file__).with_name("fake_camera_helper.py")
    monkeypatch.setattr(tether_panel, "make_camera", lambda driver: HelperCamera(command=[sys.executable, str(fake)]))
    project = tmp_path / "project"
    project.mkdir()
    gui.session_folder = project
    received = []
    monkeypatch.setattr(gui, "on_tether_captured", lambda files: received.extend(files))
    gui.open_camera()
    cw = gui.camera_window
    cw.captured.disconnect()
    cw.captured.connect(gui.on_tether_captured)
    cw.prefix.setText("Roll")
    app = QApplication.instance()

    def wait(condition, seconds=8):
        deadline = time.time() + seconds
        while not condition() and time.time() < deadline:
            app.processEvents()
            time.sleep(0.02)

    cw.toggle_connection()
    wait(lambda: cw.connected and not cw.busy)
    assert cw.connected and cw.lbl_camera.text() == "Nikon Z8"
    cw.chk_watch.setChecked(True)
    wait(lambda: len(received) >= 2)
    assert [p.name for p in received] == ["Roll_0001.nef", "Roll_0002.nef"]
    assert cw.btn_shoot.isEnabled() and cw.chk_live.isEnabled()    # the helper keeps everything available
    cw.shoot()
    wait(lambda: len(received) >= 3)
    assert received[-1].name == "Roll_0003.nef"
    cw.chk_watch.setChecked(False)
    wait(lambda: not cw.busy)
    cw.shutdown()
    cw.close()


def test_camera_window_offers_to_open_a_project(gui, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(gui, "open_projects", lambda: opened.append(1))
    gui.session_folder = None
    gui.open_camera()
    cw = gui.camera_window
    cw.open_project = gui.open_projects
    cw.update_state()
    assert cw.lbl_destination.text() == "No project open"
    assert cw.btn_open_project.text() == "Open project…"
    cw.btn_open_project.click()
    assert opened == [1]
    gui.session_folder = tmp_path / "2026-11-17_Session-001"
    gui.session_folder.mkdir()          # a real folder: closing the window saves the project into it
    cw.update_state()
    assert cw.lbl_destination.text() == "2026-11-17_Session-001"
    assert cw.lbl_destination.toolTip() == str(gui.session_folder)
    assert cw.btn_open_project.text() == "Change…"
    cw.close()


def test_live_view_frames_do_not_touch_the_buttons(gui, tmp_path, monkeypatch):
    """Live view used to mark the window busy for every frame, which made the buttons blink."""
    import time
    gui.session_folder = tmp_path
    gui.open_camera()
    cw = gui.camera_window
    frame = tmp_path / "frame.jpg"
    import cv2
    import numpy as np
    cv2.imwrite(str(frame), np.full((60, 90, 3), 120, np.uint8))
    cw.camera.preview = lambda target: frame
    cw.connected = True
    cw.update_state()
    states = []
    original = cw.update_state

    def spy():
        states.append(cw.btn_shoot.isEnabled())
        original()
    monkeypatch.setattr(cw, "update_state", spy)
    cw.chk_peaking.setChecked(True)
    cw.chk_live.setChecked(True)
    app = QApplication.instance()
    deadline = time.time() + 2
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    cw.chk_live.setChecked(False)
    assert states == []                       # no button refresh from live frames at all
    assert cw.btn_shoot.isEnabled()
    cw.connected = False
    cw.close()


def _live_window(gui, tmp_path):
    import cv2
    import numpy as np
    gui.session_folder = tmp_path
    gui.open_camera()
    cw = gui.camera_window
    frame = tmp_path / "frame.jpg"
    img = np.zeros((100, 200, 3), np.uint8)
    img[:, 100:] = 255                       # left half black, right half white
    cv2.imwrite(str(frame), img)
    cw.camera.preview = lambda target: frame
    cw.connected = True
    cw.chk_live.setChecked(True)
    return cw, frame


def test_double_click_zooms_digitally_when_the_camera_cannot(gui, tmp_path):
    cw, frame = _live_window(gui, tmp_path)
    cw.zoom_level.setCurrentText("×4")
    cw.toggle_zoom(0.9, 0.5)                 # on the white half
    assert cw.zoomed and cw.digital_zoom == (0.9, 0.5, 4.0)
    image = cw.live_pixmap(frame).toImage()
    assert image.pixelColor(10, 50).red() > 200 and image.pixelColor(190, 50).red() > 200   # all white now
    cw.toggle_zoom(0.5, 0.5)
    assert not cw.zoomed and cw.digital_zoom is None
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_positive_shows_the_live_view_inverted(gui, tmp_path):
    cw, frame = _live_window(gui, tmp_path)
    image = cw.live_pixmap(frame).toImage()
    assert image.pixelColor(10, 50).red() < 50 and image.pixelColor(190, 50).red() > 200    # as shot
    cw.chk_positive.setChecked(True)
    image = cw.live_pixmap(frame).toImage()
    assert image.pixelColor(10, 50).red() > 200 and image.pixelColor(190, 50).red() < 50    # inverted
    assert cw.positive.stats is not None
    cw.chk_positive.setChecked(False)
    assert cw.positive.stats is None                         # switched off: measured afresh next time
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_double_click_asks_the_camera_to_zoom_when_it_can(gui, tmp_path):
    import time
    cw, _ = _live_window(gui, tmp_path)
    calls = []
    cw.camera.camera_zoom = True
    cw.camera.zoom = lambda x, y, level: calls.append((round(x, 2), round(y, 2), level))
    app = QApplication.instance()
    cw.toggle_zoom(0.25, 0.75)
    for _ in range(100):
        app.processEvents()
        if cw.zoomed:
            break
        time.sleep(0.01)
    cw.toggle_zoom(0.5, 0.5)
    for _ in range(100):
        app.processEvents()
        if not cw.zoomed:
            break
        time.sleep(0.01)
    assert calls == [(0.25, 0.75, "4"), (0.5, 0.5, "fit")]
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_settings_are_read_again_when_the_camera_changes_them(gui, tmp_path):
    import time
    from smneg.tether import ConfigValue
    gui.session_folder = tmp_path
    gui.open_camera()
    cw = gui.camera_window
    cw.connected = True
    readonly = {"value": True}
    cw.camera.find_setting = lambda names: ConfigValue(names[0], "x", "RADIO", "1/60", ["1/60", "1/125"],
                                                        readonly["value"])
    cw.settings_timer.setInterval(10)
    cw.helper_event("settings_changed", {})          # e.g. the mode switched to M
    app = QApplication.instance()
    readonly["value"] = False
    deadline = time.time() + 3
    box, name = cw.setting_boxes["Shutter"]
    while time.time() < deadline and not name:
        app.processEvents()
        time.sleep(0.01)
        box, name = cw.setting_boxes["Shutter"]
    assert name == "shutterspeed" and box.count() == 2      # settable now
    cw.connected = False
    cw.close()


def test_info_strip_text():
    from smneg.tether_panel import format_info
    text = format_info({"battery": "15", "shots_left": "1105", "lens": "VR 105/F2.8", "exposure_mode": "Manual",
                        "exposure_status": "-1.00", "level": "0.17", "exposure_comp": "0"},
                       {"Shutter": "1/3", "Aperture": "5.6", "ISO": "160", "Quality": "RAW", "White balance": "—"})
    assert "#FF5252'>Battery 15%" in text                    # low battery in red
    assert "1105 shots left" in text and "VR 105/F2.8" in text
    assert "<b>Manual  1/3  f/5.6  ISO 160</b>" in text        # no "+0 EV" when compensation is zero
    assert "meter -1.0 EV" in text and "level +0.2°" in text
    assert format_info({}, {}) == ""
    # gPhoto2 gives a Nikon's aperture as "f/8", the Nikon SDK driver as "8": written once either way
    for aperture in ("8", "f/8"):
        assert format_info({}, {"Aperture": aperture}) == "<b>f/8</b>"


def test_guides_draw_on_a_copy():
    from PySide6.QtGui import QColor, QPixmap
    from smneg.tether_panel import draw_guides
    QApplication.instance() or QApplication([])
    pix = QPixmap(300, 200)
    pix.fill(QColor(0, 0, 0))
    assert draw_guides(pix, "Off", False) is pix
    out = draw_guides(pix, "Thirds", True)
    image = out.toImage()
    assert image.pixelColor(100, 150).red() > 0            # a third line
    assert image.pixelColor(150, 3).red() > 0              # a ruler tick on the top edge (yellow)
    assert pix.toImage().pixelColor(100, 150).red() == 0   # the original is untouched


def test_info_reads_do_not_make_the_window_busy(gui, tmp_path):
    import time
    gui.session_folder = tmp_path
    gui.open_camera()
    cw = gui.camera_window
    asked = []
    cw.camera.info = lambda keys=None: asked.append(keys) or {"battery": "80", "shots_left": "9"}
    cw.connected = True
    cw.chk_info.setChecked(True)
    states = []
    cw.poll_info(full=True)
    states.append(cw.busy)
    app = QApplication.instance()
    deadline = time.time() + 2
    while time.time() < deadline and "Battery 80%" not in cw.info_bar.text():
        app.processEvents()
        time.sleep(0.01)
    assert states == [False] and "Battery 80%" in cw.info_bar.text()
    cw.poll_info(full=False)
    deadline = time.time() + 2
    while time.time() < deadline and len(asked) < 2:
        app.processEvents()
        time.sleep(0.01)
    assert asked[0] is None and set(asked[1]) >= {"battery", "exposure_status", "level"}   # full, then quick
    cw.connected = False
    cw.update_state()
    assert cw.info_bar.text() == "" and not cw.info_timer.isActive()
    cw.close()


def test_shots_are_named_after_the_project_and_each_project_keeps_its_name(gui, tmp_path):
    first = tmp_path / "2026-11-17_Session-001"
    second = tmp_path / "2026-11-18_Session-002"
    for folder in (first, second):
        folder.mkdir()
    (first / "2026-11-17_Session-001_0001.nef").write_bytes(b"x")
    gui.session_folder = first
    gui.open_camera()
    cw = gui.camera_window
    assert cw.prefix.text() == "" and cw.prefix.placeholderText() == "2026-11-17_Session-001"
    assert cw.file_prefix() == "2026-11-17_Session-001"
    assert "2026-11-17_Session-001_0002" in cw.lbl_next.text()
    cw.prefix.setText("Rabat")
    cw.prefix.editingFinished.emit()
    assert "Rabat_0001" in cw.lbl_next.text()
    gui.session_folder = second                 # another project: its own name
    cw.update_state()
    assert cw.prefix.text() == "" and cw.file_prefix() == "2026-11-18_Session-002"
    gui.session_folder = first                  # back: the name typed for it
    cw.update_state()
    assert cw.prefix.text() == "Rabat"
    gui.session_folder = second                 # (closing saves the project into a real folder)
    cw.update_state()
    cw.close()


def test_shot_timing_says_when_usb_is_the_slow_part(tmp_path):
    from smneg.tether_panel import shot_timing_text
    raw = tmp_path / "a.nef"
    raw.write_bytes(b"x" * 60_000_000)
    slow = shot_timing_text({"shutter": 0.4, "transfer": 1.95}, [raw])
    assert "2.4 s" in slow and "31 MB/s" in slow and "USB 3" in slow
    fast = shot_timing_text({"shutter": 0.4, "transfer": 0.3}, [raw])
    assert "200 MB/s" in fast and "USB" not in fast
    assert shot_timing_text(None, [raw]) == ""


def test_live_view_tools_wrap_on_a_narrow_window(gui):
    from smneg.tether_panel import FlowLayout
    gui.open_camera()
    cw = gui.camera_window
    flow = next(w.layout() for w in cw.findChildren(QWidget) if isinstance(w.layout(), FlowLayout))
    assert flow.heightForWidth(400) > flow.heightForWidth(1400)        # more lines when narrow
    cw.close()


def test_af_frame_maps_into_the_picture_shown():
    from smneg.tether_panel import af_rect
    whole = {"total": [8000, 6000], "display": [4000, 3000, 8000, 6000], "af": [2000, 4500, 400, 300]}
    assert af_rect(whole) == pytest.approx((0.225, 0.725, 0.05, 0.05))
    # magnified: the picture shown is a 2000 x 1500 window centred on (2000, 4500); the frame is in its middle
    zoomed = {"total": [8000, 6000], "display": [2000, 4500, 2000, 1500], "af": [2000, 4500, 400, 300]}
    assert af_rect(zoomed) == pytest.approx((0.4, 0.4, 0.2, 0.2))
    no_display = {"total": [8000, 6000], "display": [0, 0, 0, 0], "af": [4000, 3000, 0, 0]}
    x, y, w, h = af_rect(no_display)
    assert w > 0 and h > 0 and x + w / 2 == pytest.approx(0.5)
    assert af_rect({}) is None and af_rect(None) is None


def test_a_click_is_a_click_and_a_double_click_is_not(gui):
    import time
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from smneg.tether_panel import LiveView
    view = LiveView()
    view.resize(200, 100)
    pix = QPixmap(200, 100)
    view.setPixmap(pix)
    view.show()
    events = []
    view.pressed.connect(lambda x, y: events.append(("pressed", round(x, 2), round(y, 2))))
    view.clicked.connect(lambda x, y: events.append(("clicked", round(x, 2), round(y, 2))))
    view.double_clicked.connect(lambda x, y: events.append(("double", round(x, 2), round(y, 2))))
    app = QApplication.instance()

    def settle():
        deadline = time.time() + 1.5
        while time.time() < deadline:
            app.processEvents()
            time.sleep(0.01)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(50, 75))
    settle()
    assert events == [("pressed", 0.25, 0.75), ("clicked", 0.25, 0.75)]
    events.clear()
    QTest.mouseDClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(150, 25))
    settle()
    assert ("double", 0.75, 0.25) in events and not any(e[0] == "clicked" for e in events)
    view.close()


class FocusCamera:
    """A camera that can focus at a point (like the Nikon SDK driver), for the window tests."""
    available = True
    supports_events = False
    focus_point = True
    camera_zoom = True
    port = "nikon:1"

    def __init__(self, frame):
        self.frame = frame
        self.calls = []
        self.fail = False
        self.live_info = {"total": [8000, 6000], "display": [4000, 3000, 8000, 6000], "af": [4000, 3000, 400, 300]}

    def preview(self, target):
        return self.frame

    def focus_at(self, x, y, af=True):
        self.calls.append((round(x, 2), round(y, 2), af))
        if self.fail:
            from smneg.tether import TetherError
            raise TetherError("The camera could not find focus")
        self.live_info = dict(self.live_info, af=[x * 8000, y * 6000, 400, 300])

    def disconnect(self):
        pass


def test_click_to_focus_moves_the_focus_point_and_shows_the_result(gui, tmp_path):
    import time
    cw, frame = _live_window(gui, tmp_path)
    cw.camera = FocusCamera(frame)
    cw.chk_click_focus.setChecked(True)
    cw.update_state()
    assert cw.chk_click_focus.isEnabled()
    app = QApplication.instance()

    def wait(condition, seconds=5):
        deadline = time.time() + seconds
        while not condition() and time.time() < deadline:
            app.processEvents()
            time.sleep(0.01)
    wait(lambda: cw.last_frame is not None)
    cw.focus_pressed(0.25, 0.75)
    assert cw.focus_mark["state"] == "pending"                  # the frame is drawn at once
    cw.focus_clicked(0.25, 0.75)
    wait(lambda: cw.focus_mark["state"] in ("ok", "failed") and not cw.busy)
    assert cw.camera.calls == [(0.25, 0.75, True)]
    assert cw.focus_mark["state"] == "ok" and cw.lbl_status.text() == "In focus."
    rect, colour = cw.focus_frame()
    assert rect == pytest.approx((0.225, 0.725, 0.05, 0.05)) and colour.green() > 200 and colour.red() < 100
    image = cw.decorate(cw.last_frame).toImage()
    w, h = image.width() / cw.last_frame.devicePixelRatio(), image.height() / cw.last_frame.devicePixelRatio()
    corner = image.pixelColor(int(0.225 * w) + 3, int(0.725 * h))
    assert corner.green() > 200 and corner.red() < 100            # green corner bracket where the camera focused
    cw.camera.fail = True
    cw.focus_pressed(0.6, 0.4)
    cw.focus_clicked(0.6, 0.4)
    wait(lambda: cw.focus_mark["state"] in ("ok", "failed") and not cw.busy)
    assert cw.focus_mark["state"] == "failed" and "could not find focus" in cw.lbl_status.text()
    assert cw.focus_frame()[1].red() > 200
    cw.focus_pressed(0.5, 0.5)                                    # first half of a double-click …
    cw.zoom_level.setCurrentText("×4")
    cw.camera.zoom = lambda x, y, level: None
    cw.toggle_zoom(0.5, 0.5)                                      # … magnifies, and does not focus
    assert cw.focus_mark is None
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_click_to_focus_needs_a_driver_that_can(gui, tmp_path):
    cw, frame = _live_window(gui, tmp_path)                      # the gPhoto2 command line: no focus point
    cw.update_state()
    assert not cw.chk_click_focus.isEnabled()
    cw.focus_pressed(0.5, 0.5)
    assert cw.focus_mark is None
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_magnified_view_marks_the_focus_point_at_its_centre():
    from smneg.tether_panel import af_rect
    # the Z 8 at x16: a 512-pixel window, no AF frame reported; the window is centred on the focus point
    zoomed = {"total": [8256, 5504], "display": [5682, 3334, 512, 342], "af": [0, 0, 0, 0]}
    x, y, w, h = af_rect(zoomed)
    assert x + w / 2 == pytest.approx(0.5) and y + h / 2 == pytest.approx(0.5)
    assert af_rect({"total": [8256, 5504], "display": [4128, 2752, 8256, 5504], "af": [0, 0, 0, 0]}) is None


def test_magnify_menu_offers_the_cameras_own_steps(gui, tmp_path):
    from smneg.camera_client import NikonCamera
    gui.open_camera()
    cw = gui.camera_window
    assert [cw.zoom_level.itemData(i) for i in range(cw.zoom_level.count())] == ["2", "4", "8"]   # digital crop
    gphoto = cw.camera
    cw.camera = type("Nikon", (), {"zoom_levels": NikonCamera.zoom_levels})()   # the SDK driver's steps
    cw.fill_zoom_levels()
    assert [cw.zoom_level.itemText(i) for i in range(cw.zoom_level.count())] == ["×4", "×8", "×16", "×32"]
    assert cw.zoom_level.currentText() in ("×4", "×8")
    cw.camera = gphoto
    cw.close()


class BaseCamera(FocusCamera):
    """Takes a picture into the folder it is given, like the helper (no real RAW: the measurement is faked)."""
    def __init__(self, frame):
        super().__init__(frame)
        self.shots = []

    def capture(self, folder, stem):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{stem}.nef"
        path.write_bytes(b"raw")
        self.shots.append(path)
        return [path]


def _wait(condition, seconds=5):
    import time
    deadline = time.time() + seconds
    while not condition() and time.time() < deadline:
        QApplication.instance().processEvents()
        time.sleep(0.01)
    return condition()


def test_pick_film_base_on_live_view_sets_the_rolls_base(gui, tmp_path, monkeypatch):
    import cv2
    from pathlib import Path
    from smneg import tether_panel
    cw, frame = _live_window(gui, tmp_path)
    cw.camera = BaseCamera(frame)
    cv2.imwrite(str(cw.preview_dir / "live.jpg"), np.full((60, 90, 3), (70, 120, 200), np.uint8))   # BGR
    measured = []

    def measure(path, rect):
        measured.append((Path(path).name, tuple(round(v, 3) for v in rect)))
        return np.array([0.6, 0.35, 0.18], np.float32), 0.9, -0.52
    cw.measure_base = measure
    cw.update_state()
    assert cw.btn_film_base.isEnabled() and cw.lbl_film_base.text() == "Base: automatic"
    cw.btn_film_base.setChecked(True)
    assert cw.picking_base
    cw.live_pressed(0.3, 0.6)
    assert cw.base_mark["state"] == "pending" and cw.focus_mark is None     # a base pick, not a focus
    cw.live_clicked(0.3, 0.6)
    _wait(lambda: not cw.busy and cw.base_mark["state"] != "measuring")
    shot = tmp_path / ".smneg" / "film-base" / "film_base_0001.nef"
    assert cw.camera.shots == [shot] and [name for name, _rect in measured] == ["film_base_0001.nef"]
    x0, y0, x1, y1 = measured[0][1]                                          # a click: a small box around it
    assert x0 < 0.3 < x1 and y0 < 0.6 < y1 and x1 - x0 < 0.05
    assert (x0 + x1) / 2 == pytest.approx(0.3, abs=0.001) and (y0 + y1) / 2 == pytest.approx(0.6, abs=0.001)
    assert gui.base_reference == pytest.approx([0.6, 0.35, 0.18]) and gui.base_reference_files == [str(shot)]
    assert cw.base_mark["state"] == "ok" and not cw.picking_base
    assert cw.lbl_film_base.text() == "Base: film_base_0001"
    assert cw.positive.base is not None                                      # the Positive preview uses it too
    # a doubtful spot: asked, and refused
    monkeypatch.setattr(tether_panel.QMessageBox, "question",
                        lambda *a, **k: tether_panel.QMessageBox.StandardButton.No)
    cw.measure_base = lambda path, rect: (np.array([0.5, 0.5, 0.5], np.float32), 0.1, 0.0)
    cw.btn_film_base.setChecked(True)
    cw.live_pressed(0.5, 0.5)
    cw.live_clicked(0.5, 0.5)
    _wait(lambda: not cw.busy and cw.lbl_status.text() == "Film base not changed.")
    assert gui.base_reference_files == [str(shot)]                         # the first one stays
    assert (tmp_path / ".smneg" / "film-base" / "film_base_0002.nef").exists()
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_pick_film_base_needs_the_whole_frame(gui, tmp_path):
    cw, frame = _live_window(gui, tmp_path)
    cw.camera = BaseCamera(frame)
    cw.btn_film_base.setChecked(True)
    cw.zoomed = True
    cw.live_pressed(0.5, 0.5)
    cw.live_clicked(0.5, 0.5)
    assert cw.camera.shots == [] and "whole frame" in cw.lbl_status.text()
    cw.zoomed = False
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_film_base_measured_on_a_scan_like_the_frames(gui, tmp_path):
    import cv2
    folder = tmp_path / "roll"
    folder.mkdir()
    gui.session_folder = folder
    scan = np.full((120, 180, 3), 6000, np.uint16)                       # dense film (BGR on disk)
    scan[:, 80:100] = (12000, 23000, 39000)                               # the clear rebate: orange
    path = folder / "film_base_0001.tif"
    cv2.imwrite(str(path), scan)
    loaded = gui.load_scan(str(path))
    h, w = loaded.shape[:2]
    expected = np.median(loaded[h // 2 - 2:h // 2 + 3, int(w * 0.5) - 2:int(w * 0.5) + 3].reshape(-1, 3), axis=0)
    base, share, orange = gui.measure_film_base_spot(str(path), (0.47, 0.45, 0.53, 0.55))     # inside the rebate
    assert base == pytest.approx(expected, rel=0.02) and share > 0.6 and orange < -0.15
    wide, wide_share, _ = gui.measure_film_base_spot(str(path), (0.2, 0.1, 0.8, 0.9))          # rebate and film
    assert wide == pytest.approx(expected, rel=0.02) and wide_share < share
    gui.use_camera_film_base(str(path), base)
    assert gui.base_reference == pytest.approx(base) and gui.base_reference_files == [str(path)]
    assert gui.base_reference_data()["files"] == [str(path)]                # saved with the project


def test_a_box_dragged_on_live_view_is_the_film_base_region(gui, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    cw, frame = _live_window(gui, tmp_path)
    cw.camera = BaseCamera(frame)
    rects = []
    cw.measure_base = lambda path, rect: rects.append(rect) or (np.array([0.6, 0.35, 0.18], np.float32), 0.9, -0.52)
    _wait(lambda: cw.last_frame is not None)
    cw.btn_film_base.setChecked(True)
    assert cw.live.drag_enabled
    pix = cw.live.pixmap()
    w, h = pix.width() / pix.devicePixelRatio(), pix.height() / pix.devicePixelRatio()
    left, top = (cw.live.width() - w) / 2, (cw.live.height() - h) / 2

    def at(x, y):
        return QPoint(int(left + x * w), int(top + y * h))
    QTest.mousePress(cw.live, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(0.6, 0.2))
    QTest.mouseMove(cw.live, at(0.7, 0.4))
    QTest.mouseMove(cw.live, at(0.9, 0.7))
    QTest.mouseRelease(cw.live, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(0.9, 0.7))
    _wait(lambda: not cw.busy and cw.base_mark is not None and cw.base_mark["state"] == "ok", 3)
    assert len(rects) == 1 and len(cw.camera.shots) == 1                  # one shot, no extra click
    assert rects[0] == pytest.approx((0.6, 0.2, 0.9, 0.7), abs=0.01)
    assert cw.base_frame()[0] == pytest.approx((0.6, 0.2, 0.3, 0.5), abs=0.01)
    cw.base_mark["time"] -= 60                                  # a moment later the box has left the picture …
    assert cw.base_frame() == (None, None) and cw.base_mark is None
    assert gui.roll_bases[gui.current_roll]["base"] is not None             # … and the roll keeps its base
    assert not cw.live.drag_enabled                                        # the pick is done
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def _scan_with_rebate(h=60, w=90):
    """A linear scan: dense picture, a clear orange rebate along the left edge (where the light falls off)."""
    scan = np.full((h, w, 3), 0.05, np.float32)
    scan[:, :8] = (0.6, 0.35, 0.18)
    return scan


def test_film_base_follows_the_flat_field(gui, tmp_path, monkeypatch):
    from smneg.models import FrameItem
    folder = tmp_path / "roll"
    folder.mkdir()
    gui.session_folder = folder
    for name in ("a.nef", "b.nef", "flat.nef", "base.nef"):
        (folder / name).write_bytes(b"raw")
    gain = np.ones((60, 90, 3), np.float32)
    gain[:, :20] = (1.30, 1.25, 1.40)                          # the flat brings the left edge up

    def load_preview(path, flat_field=None):
        scan = _scan_with_rebate()
        return (scan * flat_field if flat_field is not None else scan), None
    monkeypatch.setattr(gui, "load_preview", load_preview)
    monkeypatch.setattr(window_flat_field, "load_flat_field", lambda path: gain)
    picked = FrameItem(index=0, path=str(folder / "a.nef"), base_positive=_scan_with_rebate())
    picked.base_pick, picked.base_pick_at = [0.6, 0.35, 0.18], [0.0, 0.3, 0.08, 0.7]     # picked on the rebate
    older = FrameItem(index=1, path=str(folder / "b.nef"), base_positive=_scan_with_rebate())
    older.base_pick = [0.6, 0.35, 0.18]                          # picked before SMneg kept where
    gui.items = [picked, older]
    gui.engine = "scientific"
    gui.set_base_reference([str(folder / "base.nef")], base=[0.6, 0.35, 0.18], quiet=True, rect=[0, 0.3, 0.08, 0.7])
    monkeypatch.setattr(gui, "measure_film_base_spot",
                        lambda path, rect, flat_field=None: (np.array([0.6, 0.35, 0.18]) * (
                            gain[30, 2] if flat_field is not None else 1), 0.9, -0.5))
    monkeypatch.setattr(gui, "refresh_current_view", lambda: None)
    gui.set_flat_field(folder / "flat.nef")
    assert gui.flat_job is not None and not gui.centralWidget().isEnabled()     # under way, not blocking
    _wait(lambda: gui.flat_job is None, 10)
    assert gui.centralWidget().isEnabled()
    expected = pytest.approx([0.6 * 1.30, 0.35 * 1.25, 0.18 * 1.40], rel=0.01)
    assert picked.base_pick == expected and older.base_pick == expected       # read through the new flat
    assert gui.base_reference == expected and gui.base_reference_flat == gui.flat_tag() != ""
    assert gui.base_reference_data()["rect"] == [0, 0.3, 0.08, 0.7]


def test_a_film_base_without_its_place_is_not_read_off_a_picture(gui, tmp_path, monkeypatch):
    """A roll's base kept without where it was picked used to be read again at the centre of its scan, unasked
    and unchecked: on a scan that shows a picture, that put the picture's colour in place of the film's."""
    from smneg import window as window_module
    from smneg.models import FrameItem
    folder = tmp_path / "roll"
    folder.mkdir()
    gui.session_folder = folder
    for name in ("a.nef", "flat.nef", "base.nef"):
        (folder / name).write_bytes(b"raw")
    gain = np.ones((60, 90, 3), np.float32)
    monkeypatch.setattr(gui, "load_preview", lambda path, flat_field=None: (_scan_with_rebate(), None))
    monkeypatch.setattr(gui, "load_scan", lambda path, full_resolution=False, flat_field=None: _scan_with_rebate())
    monkeypatch.setattr(window_flat_field, "load_flat_field", lambda path: gain)
    monkeypatch.setattr(gui, "refresh_current_view", lambda: None)
    gui.items = [FrameItem(index=0, path=str(folder / "a.nef"), base_positive=_scan_with_rebate())]
    gui.engine = "scientific"
    gui.set_base_reference([str(folder / "base.nef")], base=[0.6, 0.35, 0.18], quiet=True)      # no place kept
    asked, answers = [], [None]
    monkeypatch.setattr(window_module.sc, "clear_film_base",
                        lambda scans, like=None: (asked.append(np.asarray(like)), answers[0])[1])
    gui.set_flat_field(folder / "flat.nef")
    _wait(lambda: gui.flat_job is None, 10)
    assert len(asked) == 1 and asked[0] == pytest.approx([0.6, 0.35, 0.18])    # the film measured before is looked for
    assert gui.base_reference == pytest.approx([0.6, 0.35, 0.18])              # not found: the base stays as it was
    assert "film base of roll 1 not measured again" in gui.statusBar().currentMessage()
    answers[0] = np.array([0.63, 0.36, 0.19], np.float32)                      # found (the scan's rebate)
    gui.set_flat_field(None)
    _wait(lambda: gui.flat_job is None, 10)
    assert gui.base_reference == pytest.approx([0.63, 0.36, 0.19]) and len(asked) == 2


def test_a_project_reopened_with_another_flat_measures_its_base_again(gui, monkeypatch):
    calls = []
    monkeypatch.setattr(gui, "remeasure_base_reference", lambda roll=None: calls.append(roll) or True)
    base = np.array([0.6, 0.35, 0.18], np.float32)
    gui.roll_bases = {0: {"base": base, "files": ["/x/a.nef"], "rect": None, "flat": gui.flat_tag(), "live": None}}
    gui.reconcile_base_reference()
    assert calls == []                                          # same flat: kept
    gui.roll_bases[1] = {"base": base, "files": ["/x/b.nef"], "rect": None, "flat": "/old/flat.nef|v1", "live": None}
    gui.reconcile_base_reference()
    assert calls == [1]                                         # only the roll measured through another flat


def test_base_pick_place_is_saved_with_the_project(tmp_path):
    from smneg import session
    frames = {"frames": [{"path": "a.nef", "base_pick": [0.6, 0.35, 0.18], "base_pick_at": [0, 0.3, 0.08, 0.7]}]}
    assert session.validate_session(frames)["frames"][0]["base_pick_at"] == [0, 0.3, 0.08, 0.7]
    with pytest.raises(ValueError, match="base_pick_at"):
        session.validate_session({"frames": [{"path": "a.nef", "base_pick_at": [0, 0, 2, 1]}]})


def test_live_view_turns_and_clicks_still_land_on_the_camera_frame(gui, tmp_path):
    cw, frame = _live_window(gui, tmp_path)                    # 200 x 100 frame: black left, white right
    calls = []
    cw.camera.camera_zoom = True
    cw.camera.zoom = lambda x, y, level: calls.append((round(x, 2), round(y, 2)))
    assert cw.btn_rotate.text() == "⟳ 0°"
    cw.btn_rotate.click()
    assert cw.rotation == 90 and cw.btn_rotate.text() == "⟳ 90°"
    assert gui.camera_window.settings.value("tether/rotation", type=int) == 90
    pix = cw.live_pixmap(frame)
    assert (pix.width(), pix.height()) == (100, 200)            # turned a quarter
    image = pix.toImage()
    assert image.pixelColor(50, 10).red() < 50 and image.pixelColor(50, 190).red() > 200   # black on top now
    assert cw.to_camera(1.0, 0.0) == pytest.approx((0.0, 0.0))  # the shown top-right is the camera's top-left
    assert cw.rect_to_display((0.0, 0.0, 0.5, 1.0)) == pytest.approx((0.0, 0.0, 1.0, 0.5))
    cw.live.double_clicked.emit(0.75, 0.25)                     # double-click on the turned picture …
    import time
    deadline = time.time() + 3
    while not calls and time.time() < deadline:
        QApplication.instance().processEvents()
        time.sleep(0.01)
    assert calls == [(0.25, 0.25)]                              # … magnifies there on the camera's frame
    for _ in range(3):
        cw.btn_rotate.click()
    assert cw.rotation == 0
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_frame_switch_finds_the_film_frame_on_live_view(gui, tmp_path):
    import cv2
    cw, _ = _live_window(gui, tmp_path)
    shot = np.full((200, 300, 3), 5, np.uint8)
    shot[30:150, 60:270] = (80, 140, 215)                       # the lit film, right of and above the centre (BGR)
    path = tmp_path / "holder.jpg"
    cv2.imwrite(str(path), shot)
    cw.find_film_frame(path)
    assert cw.film_frame is None                                # the switch is off
    cw.chk_frame.setChecked(True)
    assert gui.camera_window.settings.value("tether/frame", type=bool)
    cw.find_film_frame(path)
    frame = cw.film_frame
    assert frame.offset == pytest.approx((0.05, -0.05), abs=0.01) and abs(frame.tilt) < 0.3 and not frame.level
    pix = cw.live_pixmap(path)
    plain = cw.decorate(pix).toImage()
    box = plain.pixelColor(165, 30)                             # on the frame's top edge
    assert box.red() > 200 and box.green() > 150 and box.blue() < 120       # drawn, amber: not centred
    cw.btn_rotate.click()                                       # turned: the box turns with the picture
    turned = cw.decorate(cw.live_pixmap(path)).toImage()
    edge = turned.pixelColor(170, 165)                          # the frame's top edge is now its right edge
    assert edge.red() > 180 and edge.green() > 120 and edge.blue() < 80
    for _ in range(3):
        cw.btn_rotate.click()
    cw.zoomed = True                                            # magnified: no frame
    cw.find_film_frame(path)
    assert cw.film_frame is None
    cw.zoomed = False
    cw.chk_frame.setChecked(False)
    assert cw.decorate(pix).toImage() == pix.toImage()
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_positive_live_view_is_drawn_like_the_editor_after_a_shot(gui, tmp_path):
    import cv2
    from smneg import scientific as sc
    from test_live_positive import _as_camera_shows, _negative
    cw, _ = _live_window(gui, tmp_path)
    raw = _negative(shape=(240, 360))
    live = _as_camera_shows(raw)
    frame = tmp_path / "negative.jpg"
    cv2.imwrite(str(frame), cv2.cvtColor(live, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 98])
    cv2.imwrite(str(cw.preview_dir / "live.jpg"), cv2.cvtColor(live, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 98])
    cw.lbl_camera.setText("Test camera")
    cw.chk_positive.setChecked(True)
    cw.live_pixmap(frame)
    assert not cw.positive.matched                              # before any shot: the quick inversion
    assert not cw.match_live_view(raw)                          # no shot was taken from this window
    cw.remember_live_frame()                                    # SHOOT …
    assert cw.match_live_view(raw)                              # … and its RAW came in
    assert cw.positive.relation["error"] < 0.03
    assert "Test camera" in gui.camera_window.settings.value("tether/live_relations", type=str)
    shown = cw.live_pixmap(frame).toImage().convertToFormat(QImage.Format.Format_RGB888)
    assert cw.positive.matched
    got = np.frombuffer(shown.constBits(), np.uint8).reshape(shown.height(), shown.bytesPerLine())[:, :360 * 3]
    got = got.reshape(240, 360, 3).astype(float)
    stats = sc.frame_stats(raw)                                 # what the editor shows for this frame
    wanted = sc.render(raw, sc.frame_params(stats, sc.roll_model([stats]), None, auto_print=True)).astype(float)
    assert np.abs(got[50:190, 70:290] - wanted[50:190, 70:290]).mean() < 12
    cw._relation_key = None                                     # the next session: the relation is still known
    cw.positive.relation = None
    cw.load_live_relation()
    assert cw.positive.relation is not None
    gui.engine = "classic"                                      # the Classic engine: the quick inversion
    cw.live_pixmap(frame)
    assert not cw.positive.matched
    gui.engine = "scientific"
    cw.chk_positive.setChecked(False)
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_cineon_profile_and_its_lut_in_the_window(gui, tmp_path, monkeypatch):
    from smneg import cineon, scientific as sc
    from smneg.models import FrameItem
    rng = np.random.default_rng(6)
    base = np.array([0.42, 0.30, 0.14], np.float32)
    values = (base * 10 ** -rng.uniform(0.05, 1.3, (80, 120, 1))).astype(np.float32) * np.ones(3, np.float32)
    item = FrameItem(0, str(tmp_path / "n.tif"), values, stats=sc.frame_stats(values))
    gui.items = [item]
    gui.refresh_current_view()
    assert [gui.tone_profile.itemText(i) for i in range(gui.tone_profile.count())][-1] == "Cineon"
    assert gui.cineon_cube is None and gui.btn_lut.text() == "LUT: None"
    natural = gui.render_item(item)
    item.tone_profile = "Cineon"
    soft = gui.render_item(item)                                # no LUT: the standard conversion
    assert not np.array_equal(soft, natural)
    plain = cineon.identity_cube(9)
    look = cineon.Cube((1 - plain.table).astype(np.float32), plain.low, plain.high, "inverse")
    path = tmp_path / "inverse.cube"
    cineon.write_cube(look, path)
    assert gui.set_lut(str(path)) and gui.btn_lut.text() == "LUT: inverse"
    assert gui.camera_window is None and "1 frame set to Cineon" in gui.statusBar().currentMessage()
    through = gui.render_item(item)
    wanted = sc.render(values, gui.frame_params(item), profile="Cineon", cube=gui.cineon_cube)
    assert np.abs(through.astype(int) - wanted).max() <= 2 and not np.array_equal(through, soft)
    gui.cineon_cube = None                                      # the next start: the choice is still there
    gui.restore_lut()
    assert gui.cineon_cube is not None and gui.cineon_cube.title == "inverse"
    warnings = []
    monkeypatch.setattr(window.QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    bad = tmp_path / "bad.cube"
    bad.write_text("LUT_1D_SIZE 2\n0 0 0\n1 1 1\n")
    assert not gui.set_lut(str(bad)) and "1D LUT" in warnings[0]
    assert gui.cineon_cube.title == "inverse"                   # a file that does not read changes nothing
    # strength, the recent files and Resolve's looks in the menu
    assert gui.set_lut(str(path))
    gui.set_lut_strength(50)
    assert gui.btn_lut.text() == "LUT: inverse 50 %" and gui.cineon_strength == 50
    half = gui.render_item(item)
    assert np.abs(half.astype(int) - through).mean() > 1 and np.abs(half.astype(int) - soft).mean() > 1
    gui.cineon_strength = 100
    gui.restore_lut()
    assert gui.cineon_strength == 50                            # kept for the next start
    looks = tmp_path / "Film Looks"
    looks.mkdir()
    cineon.write_cube(plain, looks / "Rec709 Kodak 2383 D65.cube")
    cineon.write_cube(plain, looks / "DCI-P3 Kodak 2383 D65.cube")
    monkeypatch.setattr(type(gui), "resolve_film_looks", staticmethod(lambda: sorted(looks.glob("*.cube"), reverse=True)))
    menu = gui.lut_menu()
    texts = [action.text() for action in menu.actions()]
    assert texts[0] == "Choose a .cube file…" and "DaVinci Resolve film looks" in texts and "inverse" in texts
    assert "Strength: 50 %" in texts and texts[-1].startswith("No LUT")
    assert "SMneg looks" in texts and texts.index("SMneg looks") < texts.index("DaVinci Resolve film looks")
    assert [action.text() for action in menu.submenus[0].actions()] == ["Warm Print"]     # the looks SMneg comes with
    resolve = menu.submenus[1]
    assert [action.text() for action in resolve.actions()] == ["Rec709 Kodak 2383 D65", "DCI-P3 Kodak 2383 D65"]
    assert resolve.actions()[0].data() == ("file", str(looks / "Rec709 Kodak 2383 D65.cube"))
    gui.set_lut_strength(100)
    assert gui.set_lut(None) and gui.cineon_cube is None and gui.btn_lut.text() == "LUT: None"
    assert np.array_equal(gui.render_item(item), soft)
    gui.engine = "classic"                                      # Cineon belongs to the Scientific engine
    item.base_positive = np.clip(rng.random((80, 120, 3)), 0, 1).astype(np.float32)
    classic = gui.render_item(item)
    item.tone_profile = "Natural"
    assert np.array_equal(gui.render_item(item), classic)
    gui.engine = "scientific"


def test_shoot_flat_field_from_the_camera_window(gui, tmp_path, monkeypatch):
    from smneg import tether_panel
    cw, frame = _live_window(gui, tmp_path)
    cw.camera = BaseCamera(frame)
    used = []
    cw.use_flat = lambda path: used.append(path) or True
    cw.update_state()
    assert cw.btn_flat.isEnabled() and cw.lbl_flat.text() == "Flat: none"
    monkeypatch.setattr(tether_panel.QMessageBox, "question",
                        lambda *a, **k: tether_panel.QMessageBox.StandardButton.Yes)
    cw.shoot_flat()
    _wait(lambda: not cw.busy and used)
    assert used == [tmp_path / ".smneg" / "flat-field" / "flat_field_0001.nef"]
    assert cw.lbl_status.text().startswith("Flat field flat_field_0001.nef")
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


class SetupCamera(BaseCamera):
    """Keeps its five main settings and logs every change and shot, in order."""
    CHOICES = {"iso": ["100", "200", "400"], "shutterspeed": ["1/30", "1/60", "1/250"], "f-number": ["5.6", "8", "11"],
               "imagequality": ["RAW", "JPEG"], "whitebalance": ["Daylight", "Auto"]}

    def __init__(self, frame):
        super().__init__(frame)
        self.log = []
        self.state = {"iso": "100", "shutterspeed": "1/30", "f-number": "8", "imagequality": "RAW",
                      "whitebalance": "Daylight"}

    def set_config(self, name, value):
        self.log.append(("set", name, value))
        self.state[name] = value

    def get_config(self, name):
        from smneg.tether import ConfigValue
        return ConfigValue(name=name, label=name, current=self.state[name], choices=self.CHOICES[name])

    def find_setting(self, names):
        return next((self.get_config(n) for n in names if n in self.state), None)

    def capture(self, folder, stem):
        self.log.append(("capture", stem))
        return super().capture(folder, stem)


def _setup_window(gui, tmp_path, model="Z 8"):
    from smneg.tether import SETTINGS
    cw, frame = _live_window(gui, tmp_path)
    cw.camera = SetupCamera(frame)
    cw.camera_model = model
    for label, names in SETTINGS:
        cw._fill_setting(label, cw.camera.find_setting(names))
    cw.fill_presets()
    return cw


def _show(cw, **values):
    """The camera (and the window) on these settings."""
    names = {"ISO": "iso", "Shutter": "shutterspeed", "Aperture": "f-number"}
    for label, value in values.items():
        cw.camera.state[names[label]] = value
        cw.setting_boxes[label][0].setCurrentText(value)


def test_auto_exposure_changes_only_the_shutter_speed(gui, tmp_path, monkeypatch):
    from smneg import auto_exposure
    cw = _setup_window(gui, tmp_path)
    cw.camera.CHOICES = dict(cw.camera.CHOICES, shutterspeed=["1/250", "1/125", "1/60", "1/30", "1/15", "1/8"])
    cw._fill_setting("Shutter", cw.camera.get_config("shutterspeed"))
    cw.update_state()
    assert cw.btn_auto_exposure.isEnabled()
    light = 0.2 * 30                                            # the film reads 20 % of the range at 1/30

    def measure(path):                                          # a linear sensor: the level follows the time
        level = light * auto_exposure.parse_shutter(cw.camera.state["shutterspeed"])
        return min(level, 1.0), 0.5 if level >= 1 else 0.0
    monkeypatch.setattr(auto_exposure, "measure_raw", measure)
    cw.btn_auto_exposure.click()
    assert _wait(lambda: "Auto exposure:" in cw.lbl_status.text() and not cw.busy)
    assert cw.camera.state["shutterspeed"] == "1/15"            # 40 %: 1/8 would be 75 %, over the target's margin
    assert "1/30 → 1/15 (+1.0 stops)" in cw.lbl_status.text() and "40 %" in cw.lbl_status.text()
    assert [entry for entry in cw.camera.log if entry[0] == "set"] == [("set", "shutterspeed", "1/15")]
    assert cw.camera.state["iso"] == "100" and cw.camera.state["f-number"] == "8"
    assert not list((tmp_path / ".smneg" / "exposure").glob("*"))           # the test shots are not kept
    assert not list(tmp_path.glob("*.nef")) and not list(tmp_path.glob("*.NEF"))

    cw.camera.log.clear()
    light = 5.0 * 30                                            # far too much light: clipped at 1/30
    cw.camera.state["shutterspeed"] = "1/30"
    cw.btn_auto_exposure.click()
    assert _wait(lambda: "Auto exposure:" in cw.lbl_status.text() and not cw.busy and cw.camera.log)
    # 1/30 clipped -> two stops less (1/125), still clipped -> 1/250 (the shortest), measured there: 60 %
    assert cw.camera.state["shutterspeed"] == "1/250" and "60 %" in cw.lbl_status.text()
    assert len([entry for entry in cw.camera.log if entry[0] == "capture"]) == 3

    cw.btn_auto_exposure.click()                                # once more: nothing to change
    assert _wait(lambda: "already right" in cw.lbl_status.text() and not cw.busy)
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_camera_setups_are_saved_and_applied(gui, tmp_path):
    cw = _setup_window(gui, tmp_path)
    assert cw.preset_box.count() == 0 and not cw.btn_apply_preset.isEnabled()
    cw.save_preset("Negatives")
    _show(cw, Shutter="1/250")
    cw.save_preset("Flat field")
    assert [cw.preset_box.itemText(i) for i in range(cw.preset_box.count())] == ["Negatives", "Flat field"]
    assert cw.presets()["Flat field"]["Shutter"] == ["shutterspeed", "1/250"]
    cw.camera.log.clear()
    cw.apply_preset("Negatives")
    _wait(lambda: not cw.busy and cw.camera.log)
    _wait(lambda: not cw.busy)
    sets = [entry for entry in cw.camera.log if entry[0] == "set"]
    assert [name for _, name, _ in sets] == ["imagequality", "whitebalance", "iso", "f-number", "shutterspeed"]
    assert cw.camera.state["shutterspeed"] == "1/30" and cw.setting_boxes["Shutter"][0].currentText() == "1/30"
    cw.camera_model = "Z 6_3"                                  # another camera: its own setups
    cw.fill_presets()
    assert cw.preset_box.count() == 0
    cw.camera_model = "Z 8"
    cw.fill_presets()
    cw.preset_box.setCurrentText("Flat field")
    cw.delete_preset()
    assert list(cw.presets()) == ["Negatives"]
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_flat_field_is_shot_with_its_settings_then_back(gui, tmp_path, monkeypatch):
    from smneg import tether_panel
    cw = _setup_window(gui, tmp_path)
    cw.save_preset("Negatives")
    _show(cw, Shutter="1/250", ISO="200")
    cw.save_preset("Flat field")
    _show(cw, Shutter="1/30", ISO="100")                       # the camera is back on the roll's settings
    asked = []
    monkeypatch.setattr(tether_panel.QMessageBox, "question",
                        lambda parent, title, text, *a: asked.append(text) or tether_panel.QMessageBox.StandardButton.Yes)
    used = []
    cw.use_flat = lambda path: used.append(path) or True
    cw.camera.log.clear()
    cw.shoot_flat()
    _wait(lambda: not cw.busy and used)
    _wait(lambda: not cw.busy)
    log = cw.camera.log
    shot = log.index(("capture", "flat_field_0001"))
    before, after = dict((n, v) for _, n, v in log[:shot]), dict((n, v) for e in log[shot + 1:] if e[0] == "set" for _, n, v in [e])
    assert before["shutterspeed"] == "1/250" and before["iso"] == "200"          # flat settings for the shot
    assert after["shutterspeed"] == "1/30" and after["iso"] == "100"             # then the roll's again
    assert cw.camera.state["shutterspeed"] == "1/30"
    assert '"Flat field" settings (ISO 200 · 1/250 · f/8 · RAW)' in asked[0] and "Careful" not in asked[0]
    # a flat at another aperture: warned (vignetting changes with the aperture)
    _show(cw, Aperture="5.6")
    cw.save_preset("Flat field")
    _show(cw, Aperture="8")
    asked.clear()
    monkeypatch.setattr(tether_panel.QMessageBox, "question",
                        lambda parent, title, text, *a: asked.append(text) or tether_panel.QMessageBox.StandardButton.No)
    cw.shoot_flat()
    assert "Careful" in asked[0] and "f/5.6" in asked[0]
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_film_base_is_measured_at_the_rolls_settings(gui, tmp_path, monkeypatch):
    from smneg import tether_panel
    cw = _setup_window(gui, tmp_path)
    cw.save_preset("Negatives")
    _show(cw, Shutter="1/250")                                 # left on the flat field's exposure
    cw.measure_base = lambda path, rect: (np.array([0.6, 0.35, 0.18], np.float32), 0.9, -0.52)
    monkeypatch.setattr(tether_panel.QMessageBox, "question",
                        lambda *a, **k: tether_panel.QMessageBox.StandardButton.Yes)
    cw.camera.log.clear()
    cw.btn_film_base.setChecked(True)
    cw.live_pressed(0.5, 0.5)
    cw.live_clicked(0.5, 0.5)
    _wait(lambda: not cw.busy and cw.base_mark is not None and cw.base_mark["state"] in ("ok", "failed"))
    log = cw.camera.log
    shot = next(i for i, e in enumerate(log) if e[0] == "capture")
    assert ("set", "shutterspeed", "1/30") in log[:shot]                       # switched before the shot
    assert cw.base_mark["state"] == "ok"
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def _film_frame(path, base, seed, roll=0):
    """A frame of a roll whose clear film is ``base``: a rebate strip along the top, picture below."""
    from smneg import scientific as sc
    from smneg.models import FrameItem
    rng = np.random.default_rng(seed)
    scan = (np.asarray(base, np.float32) * 10 ** -rng.uniform(0.2, 1.4, (60, 90, 1))).astype(np.float32)
    scan[:6] = base
    return FrameItem(index=0, path=str(path), base_positive=scan, stats=sc.frame_stats(scan), roll=roll)


GOLD, PORTRA = (0.60, 0.35, 0.18), (0.50, 0.33, 0.22)          # two films: two orange masks


def test_each_roll_keeps_its_own_film_base(gui, tmp_path):
    gui.engine = "scientific"
    gui.items = [_film_frame(tmp_path / f"a{i}.tif", GOLD, i, roll=0) for i in range(3)] + \
                [_film_frame(tmp_path / f"b{i}.tif", PORTRA, 10 + i, roll=1) for i in range(3)]
    for index, item in enumerate(gui.items):
        item.index = index
    gui.set_base_reference(["/x/gold.nef"], base=GOLD, quiet=True, roll=0)
    gui.set_base_reference(["/x/portra.nef"], base=PORTRA, quiet=True, roll=1)
    assert gui.roll(0).base == pytest.approx(GOLD) and gui.roll(1).base == pytest.approx(PORTRA)
    assert gui.frame_params(gui.items[0]).base == pytest.approx(GOLD)
    assert gui.frame_params(gui.items[4]).base == pytest.approx(PORTRA)       # not mixed with the roll before
    gui.set_base_reference(["/x/portra2.nef"], base=(0.48, 0.30, 0.20), quiet=True, roll=1)
    assert gui.frame_params(gui.items[0]).base == pytest.approx(GOLD)         # roll 1's new base leaves roll 0 alone
    gui.current_idx = 4                                                        # a frame of roll 1 is selected
    assert gui.base_reference == pytest.approx((0.48, 0.30, 0.20)) and gui.base_reference_files == ["/x/portra2.nef"]
    gui.set_base_reference(None, quiet=True)                                   # "Remove": the selected roll's only
    assert gui.roll_base(1) is None and gui.roll_base(0) == pytest.approx(GOLD)


def test_a_new_roll_starts_with_its_film_base_and_the_next_shots(gui, tmp_path, monkeypatch):
    folder = tmp_path / "project"
    folder.mkdir()
    gui.session_folder = folder
    gui.engine = "scientific"
    gui.items = [_film_frame(folder / f"a{i}.tif", GOLD, i) for i in range(2)]
    gui.use_camera_film_base("/x/gold.nef", GOLD, rect=[0, 0, 0.1, 0.1], live=[0.4, 0.2, 0.1])
    assert gui.current_roll == 0 and gui.camera_roll_info()["frames"] == 2
    gui.use_camera_film_base("/x/portra.nef", PORTRA, rect=[0, 0, 0.1, 0.1], live=[0.3, 0.2, 0.15], new_roll=True)
    assert gui.current_roll == 1 and [item.roll for item in gui.items] == [0, 0]     # shot frames stay in roll 0
    assert gui.roll_base(0) == pytest.approx(GOLD) and gui.roll_base(1) == pytest.approx(PORTRA)
    info = gui.camera_roll_info()
    assert info["roll"] == 1 and info["rolls"] == 2 and info["frames"] == 0 and info["live"] == [0.3, 0.2, 0.15]
    shot = folder / "b0.nef"
    shot.write_bytes(b"raw")
    scan = _film_frame(shot, PORTRA, 20).base_positive
    monkeypatch.setattr(gui, "load_preview", lambda path: (scan, None))
    monkeypatch.setattr(gui, "record_camera_reference", lambda path: None)
    monkeypatch.setattr(gui, "refresh_current_view", lambda: None)
    gui.on_tether_captured([shot])
    wait_imports(gui)
    assert gui.items[-1].roll == 1                                                    # the next shot joins it
    # saved with the project, and read back
    assert gui.persist_project()
    data = session.read_project(folder)
    assert data["film_rolls"]["current"] == 1 and set(data["film_rolls"]["bases"]) == {"0", "1"}
    assert [frame["roll"] for frame in data["frames"]] == [0, 0, 1]
    gui.roll_bases, gui.current_roll = {}, 0
    gui.restore_rolls(data)
    assert gui.current_roll == 1 and gui.roll_base(1) == pytest.approx(PORTRA)
    assert gui.roll_bases[1]["live"] == [0.3, 0.2, 0.15] and gui.roll_bases[0]["rect"] == [0, 0, 0.1, 0.1]
    gui.restore_rolls({"film_base_reference": {"files": ["/x/old.nef"], "base": [0.6, 0.35, 0.18]}})
    assert gui.current_roll == 0 and gui.roll_base(0) == pytest.approx(GOLD)         # a project from before rolls


def test_rolls_split_and_join_in_the_main_window(gui, tmp_path, monkeypatch):
    folder = tmp_path / "project"
    folder.mkdir()
    gui.session_folder = folder
    gui.engine = "scientific"
    gui.items = [_film_frame(folder / f"f{i}.tif", GOLD if i < 3 else PORTRA, i) for i in range(6)]
    for index, item in enumerate(gui.items):
        item.index = index
    monkeypatch.setattr(gui, "refresh_current_view", lambda: None)
    gui.set_base_reference(["/x/gold.nef"], base=GOLD, quiet=True, roll=0)
    gui.current_idx = 3
    gui.split_roll_here()
    assert [item.roll for item in gui.items] == [0, 0, 0, 1, 1, 1] and gui.current_roll == 1
    assert gui.roll_base(0) == pytest.approx(GOLD) and gui.roll_base(1) is None       # its own base to pick
    before = gui.snapshot(gui.items[4])
    assert "roll" not in before                                                        # undo never moves a frame
    gui.current_idx = 1
    gui.split_roll_here()                                                              # a split in the middle
    assert [item.roll for item in gui.items] == [0, 1, 1, 2, 2, 2] and gui.current_roll == 2
    gui.current_idx = 2
    gui.join_roll_with_previous()
    assert [item.roll for item in gui.items] == [0, 0, 0, 1, 1, 1] and gui.current_roll == 1
    gui.current_idx = 0
    gui.join_roll_with_previous()                                                      # the first roll: nothing
    assert [item.roll for item in gui.items] == [0, 0, 0, 1, 1, 1]


def test_camera_window_asks_which_roll_and_keeps_the_positive_base(gui, tmp_path, monkeypatch):
    from pathlib import Path
    cw, frame = _live_window(gui, tmp_path)
    cw.camera = BaseCamera(frame)
    rolls = {"roll": 0, "rolls": 1, "frames": 5, "files": ["/x/film_base_0001.nef"], "live": [0.4, 0.2, 0.1]}
    cw.roll_info = lambda: dict(rolls)
    cw.update_state()
    assert cw.positive.base == pytest.approx([0.4, 0.2, 0.1])            # the roll's base, as after a restart
    assert cw.lbl_film_base.text() == "Base: film_base_0001"
    used = []
    cw.use_base = lambda path, base, rect, live, new_roll: used.append((Path(path).name, new_roll))
    cw.measure_base = lambda path, rect: (np.array([0.6, 0.35, 0.18], np.float32), 0.9, -0.52)
    asked = []
    monkeypatch.setattr(cw, "ask_which_roll", lambda info: asked.append(info["frames"]) or "new")
    cw.btn_film_base.setChecked(True)
    cw.live_pressed(0.5, 0.5)
    cw.live_clicked(0.5, 0.5)
    _wait(lambda: not cw.busy and used)
    assert asked == [5] and used == [("film_base_0001.nef", True)]        # 5 frames shot: asked, a new roll
    rolls.update(roll=1, rolls=2, frames=0, files=[], live=None)          # the new roll has no live base yet
    cw.update_state()
    assert cw.positive.base is None and cw.lbl_film_base.text() == "Roll 2 · Base: automatic"
    monkeypatch.setattr(cw, "ask_which_roll", lambda info: None)          # an empty roll: not asked
    used.clear()
    cw.btn_film_base.setChecked(True)
    cw.live_pressed(0.5, 0.5)
    cw.live_clicked(0.5, 0.5)
    _wait(lambda: not cw.busy and used)
    assert used == [("film_base_0002.nef", False)]
    cw.chk_live.setChecked(False)
    cw.connected = False
    cw.close()


def test_grid_redraws_only_the_card_that_changed(gui, tmp_path, monkeypatch):
    gui.engine = "scientific"
    gui.items = [_film_frame(tmp_path / f"f{i}.tif", GOLD, i) for i in range(3)]
    for index, item in enumerate(gui.items):
        item.index = index
    gui.stack.setCurrentIndex(0)
    drawn = []
    original = gui.render_frame
    monkeypatch.setattr(gui, "render_frame", lambda item, base, **kw: drawn.append(item.index) or original(item, base, **kw))
    gui.refresh_current_view()
    assert sorted(drawn) == [0, 1, 2]
    drawn.clear()
    gui.refresh_current_view()
    assert drawn == []                                  # nothing changed: nothing drawn
    gui.items[1].yellow += 3
    gui.refresh_current_view()
    assert drawn == [1]                                 # one frame edited: one card
    gui.items = []


def test_a_flat_field_that_cannot_be_read_changes_nothing(gui, tmp_path, monkeypatch):
    from smneg import window as window_module
    folder = tmp_path / "roll"
    folder.mkdir()
    gui.session_folder = folder
    (folder / "flat.nef").write_bytes(b"raw")
    item = _film_frame(folder / "a.nef", GOLD, 1)
    before = item.base_positive
    gui.items = [item]

    def broken(path):
        raise ValueError("The reference RAW is overexposed in at least one channel.")
    monkeypatch.setattr(window_flat_field, "load_flat_field", broken)
    warned = []
    monkeypatch.setattr(window_module.QMessageBox, "warning", lambda parent, title, text, *a: warned.append(text))
    gui.set_flat_field(folder / "flat.nef")
    _wait(lambda: gui.flat_job is None, 10)
    assert warned and "overexposed" in warned[0]
    assert gui.flat_path is None and gui.flat_gain is None and gui.items[0].base_positive is before
    assert gui.centralWidget().isEnabled()
    gui.items = []


def test_previews_use_the_gpu_and_fall_back_to_the_cpu(gui, tmp_path):
    gui.engine = "scientific"
    item = _film_frame(tmp_path / "a.tif", GOLD, 1)
    gui.items = [item]
    assert "Print" in [gui.tone_profile.itemText(i) for i in range(gui.tone_profile.count())]

    class Fake:
        failed, checked, name = None, True, "Test GPU"
        calls = 0

        def render(self, values, params, output_float=False, **options):
            Fake.calls += 1
            if self.failed or output_float:        # this one leaves 16 bits to the CPU
                return None
            return np.full(values.shape, 7, np.uint8)

        def release_large(self):
            pass

        def self_check(self):
            return True

        def close(self):
            pass
    gui.gpu = Fake()
    gui.chk_gpu.setEnabled(True)
    gui.chk_gpu.setChecked(True)
    assert gui.render_frame(item, item.base_positive).max() == 7           # the GPU's picture
    assert gui.render_frame(item, item.base_positive, output_16bit=True).dtype == np.uint16   # export: the CPU
    gui.chk_gpu.setChecked(False)
    calls = Fake.calls
    cpu = gui.render_frame(item, item.base_positive)
    assert Fake.calls == calls and cpu.max() != 7                          # switched off: not asked
    gui.chk_gpu.setChecked(True)
    gui.gpu.failed = "driver error"                                        # it breaks: the CPU, and the switch goes off
    assert np.array_equal(gui.render_frame(item, item.base_positive), cpu)
    assert not gui.chk_gpu.isChecked() and not gui.chk_gpu.isEnabled()
    gui.items = []


def test_export_offers_a_colour_space_and_the_print_profile_is_the_papers(gui, tmp_path):
    from smneg.export import ExportDialog
    gui.engine = "scientific"
    item = _film_frame(tmp_path / "a.tif", GOLD, 3)
    gui.items = [item]
    gui.chk_gpu.setChecked(False)
    dialog = ExportDialog([item], gui)
    assert [dialog.color_space.itemText(i) for i in range(dialog.color_space.count())] == ["sRGB", "Display P3", "Rec. 2020"]
    assert dialog.color_space.currentText() == "sRGB"
    dialog.close()
    item.tone_profile = "Print"
    srgb = gui.render_frame(item, item.base_positive, output_16bit=True)
    wide = gui.render_frame(item, item.base_positive, output_16bit=True, space="Rec. 2020")
    assert srgb.dtype == wide.dtype == np.uint16 and srgb.shape == wide.shape
    assert not np.array_equal(srgb, wide)                          # the same colours, other numbers
    gui.engine = "classic"                                         # the Classic engine: Print is the paper's too
    grey = np.full((40, 60, 3), 0.5, np.float32)
    item.base_positive = grey
    printed = gui.render_frame(item, grey).astype(int)
    assert np.ptp(printed, axis=-1).max() <= 1                     # a grey stays grey through the paper's primaries
    assert gui.render_frame(item, grey, output_16bit=True, space="Display P3").dtype == np.uint16
    gui.items = []


def test_shoot_does_not_wait_for_the_file(gui, tmp_path, monkeypatch):
    import sys
    import time
    from pathlib import Path
    from smneg import tether_panel
    from smneg.camera_client import HelperCamera

    class FastCamera(HelperCamera):
        fast_shutter = True                      # as the Nikon SDK driver: the press returns when the shutter fired
    fake = Path(__file__).with_name("fake_camera_helper.py")
    monkeypatch.setattr(tether_panel, "make_camera", lambda driver: FastCamera(command=[sys.executable, str(fake)]))
    project = tmp_path / "project"
    project.mkdir()
    gui.session_folder = project
    received = []
    monkeypatch.setattr(gui, "on_tether_captured", lambda files: received.extend(files))
    gui.open_camera()
    cw = gui.camera_window
    cw.captured.disconnect()
    cw.captured.connect(gui.on_tether_captured)
    cw.prefix.setText("Roll")
    cw.toggle_connection()
    _wait(lambda: cw.connected and not cw.busy, 8)
    pressed = []
    original = cw._pressed
    monkeypatch.setattr(cw, "_pressed", lambda result, error: (pressed.append(time.monotonic()), original(result, error)))
    started = time.monotonic()
    for _ in range(3):                           # three presses, each as soon as SHOOT is free again
        _wait(lambda: cw.btn_shoot.isEnabled() and not cw.busy, 5)
        cw.shoot()
        _wait(lambda: not cw.busy, 5)
    assert len(pressed) == 3 and pressed[-1] - started < 2.0     # the presses did not wait for files
    _wait(lambda: len(received) >= 3, 8)
    assert [p.name for p in received] == ["Roll_0001.nef", "Roll_0002.nef", "Roll_0003.nef"]   # in the order shot
    assert not cw.pending_shots and "Received Roll_0003.nef" in cw.lbl_status.text()
    assert list((project / ".smneg-incoming").iterdir()) == []
    # a picture that never arrives is reported, not waited for for ever
    cw.pending_shots.append(time.monotonic() - 100)
    cw.check_arrivals()
    assert not cw.pending_shots and "did not arrive" in cw.lbl_status.text()
    cw.shutdown()
    cw.close()


def _fast_camera_window(gui, tmp_path, monkeypatch):
    """The Camera window on the simulated helper, driven like the Nikon SDK driver, with a project open."""
    import sys
    from pathlib import Path
    from smneg import tether_panel
    from smneg.camera_client import HelperCamera

    class FastCamera(HelperCamera):
        fast_shutter = True
    fake = Path(__file__).with_name("fake_camera_helper.py")
    monkeypatch.setattr(tether_panel, "make_camera", lambda driver: FastCamera(command=[sys.executable, str(fake)]))
    project = tmp_path / "project"
    project.mkdir()
    gui.session_folder = project
    received = []
    monkeypatch.setattr(gui, "on_tether_captured", lambda files: received.extend(files))
    gui.open_camera()
    cw = gui.camera_window
    cw.captured.disconnect()
    cw.captured.connect(gui.on_tether_captured)
    cw.prefix.setText("Roll")
    cw.toggle_connection()
    assert _wait(lambda: cw.connected and not cw.busy, 8)
    assert cw.sweep_timer.isActive()             # while connected, the incoming folders are looked at
    cw.sweep_timer.stop()                        # the tests run the sweep themselves
    return cw, project, received


def _left_in(folder, name, seconds_ago):
    """A RAW the camera library saved into an incoming folder, written ``seconds_ago``."""
    import os
    import time
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"a picture")
    when = time.time() - seconds_ago
    os.utime(path, (when, when))
    return path


def test_a_picture_nothing_waited_for_comes_into_the_project(gui, tmp_path, monkeypatch):
    """The camera's own shutter with Watch off, or a picture that arrives after its shot was given up: the
    camera library saves it, and it used to stay in the hidden incoming folder for good."""
    import time
    cw, project, received = _fast_camera_window(gui, tmp_path, monkeypatch)
    cw.connected_at -= 60                                  # connected a minute ago
    staging = project / ".smneg-incoming"
    shot = _left_in(staging, "SImage.001.nef", 1)
    cw.sweep_incoming()
    assert shot.exists() and not received                  # just written: it may still be arriving
    _left_in(staging, "SImage.001.nef", 6)
    cw.busy = True
    cw.sweep_incoming()
    assert shot.exists() and not received                  # a shot is in flight: it may be that shot's own file
    cw.busy = False
    cw.sweep_incoming()
    assert [p.name for p in received] == ["Roll_0001.nef"] and not shot.exists()
    assert (project / "Roll_0001.nef").read_bytes() == b"a picture"
    assert "Received Roll_0001.nef (taken on the camera, or arrived late)." in cw.lbl_status.text()
    cw.place_watched_file(shot)                            # the helper's late word about it is not an error
    assert "Received Roll_0001.nef" in cw.lbl_status.text() and len(received) == 1
    # a press whose picture came without its event: found, and the press is no longer waited for
    cw.pending_shots.append(time.monotonic() - 7)
    _left_in(staging, "SImage.002.nef", 6)
    cw.sweep_incoming()
    assert [p.name for p in received] == ["Roll_0001.nef", "Roll_0002.nef"] and not cw.pending_shots
    assert list(staging.iterdir()) == []
    cw.toggle_connection()                                 # disconnected: nothing is looked for any more
    assert not cw.sweep_timer.isActive()
    _wait(lambda: not cw.busy, 5)
    cw.shutdown()
    cw.close()


def test_pictures_left_behind_earlier_are_asked_about_once(gui, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from smneg import tether_panel
    cw, project, received = _fast_camera_window(gui, tmp_path, monkeypatch)
    first = _left_in(project / ".smneg-incoming", "SImage.001.nef", 3600)
    second = _left_in(project / ".smneg" / "film-base" / ".smneg-incoming", "SImage.002.nef", 3500)
    asked = []
    answer = [QMessageBox.StandardButton.No]
    monkeypatch.setattr(tether_panel.QMessageBox, "question",
                        lambda parent, title, text, *rest: (asked.append(text), answer[0])[1])
    cw.sweep_incoming()
    assert len(asked) == 1 and "2 pictures from the camera were never brought into this project" in asked[0]
    assert "SImage.001.nef" in asked[0] and "SImage.002.nef" in asked[0]
    assert first.exists() and second.exists() and not received           # No: they stay where they are
    assert "2 pictures left in" in cw.lbl_status.text()
    cw.sweep_incoming()
    assert len(asked) == 1                                               # and are not asked about again
    third = _left_in(project / ".smneg-incoming", "SImage.003.nef", 3000)
    answer[0] = QMessageBox.StandardButton.Yes
    cw.sweep_incoming()
    assert len(asked) == 2 and "1 picture from the camera was never brought" in asked[1]
    assert "SImage.003.nef" in asked[1] and "SImage.001.nef" not in asked[1]
    assert [p.name for p in received] == ["Roll_0001.nef"] and not third.exists() and first.exists()
    assert "Received Roll_0001.nef (left behind earlier)." in cw.lbl_status.text()
    cw.shutdown()
    cw.close()


def test_a_picture_saved_elsewhere_than_the_helper_said_is_still_found(gui, tmp_path, monkeypatch):
    cw, project, received = _fast_camera_window(gui, tmp_path, monkeypatch)
    staging = project / ".smneg-incoming"
    # Nikon's SDK keeps the folder of the last shot it was asked for (here the film base's), whatever was said
    # for Watch
    real = _left_in(project / ".smneg" / "film-base" / ".smneg-incoming", "SImage.004.nef", 0)
    cw.place_watched_file(staging / "SImage.004.nef")
    assert [p.name for p in received] == ["Roll_0001.nef"] and not real.exists()
    cw.place_watched_file(staging / "SImage.005.nef")                    # announced, and nowhere
    assert "The camera says it sent SImage.005.nef, but the file is not on the computer" in cw.lbl_status.text()
    said = cw.lbl_status.text()
    cw.place_watched_file(staging / "SImage.005.jpg")                    # the JPEG of a pair: nothing to say
    assert cw.lbl_status.text() == said and len(received) == 1
    gui.session_folder = None                                            # the project was closed meanwhile
    orphan = _left_in(tmp_path / "elsewhere", "SImage.006.nef", 0)
    cw.place_watched_file(orphan)
    assert "SImage.006.nef came from the camera with no project open" in cw.lbl_status.text() and orphan.exists()
    cw.shutdown()
    cw.close()


def test_the_status_line_goes_to_the_camera_log_and_opens_it(gui, tmp_path, monkeypatch, camera_log_file):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from smneg import tether_panel
    cw, project, received = _fast_camera_window(gui, tmp_path, monkeypatch)
    cw.lbl_status.setText("No picture: The camera is not ready (check focus, card and mode dial)")
    cw.lbl_status.setText("Shooting…")
    cw.lbl_status.setText("Shooting…")                                   # the same line again: once
    log = camera_log_file.read_text(encoding="utf-8")
    assert "shown: No picture: The camera is not ready (check focus, card and mode dial)" in log
    assert log.count("shown: Shooting…") == 1
    assert "connect -> ok in " in log and "shown: Connected on " in log  # the commands and what the user was told
    opened = []
    monkeypatch.setattr(tether_panel.QDesktopServices, "openUrl",
                        lambda url: (opened.append(url.toLocalFile()), True)[1])
    QTest.mouseClick(cw.lbl_status, Qt.MouseButton.LeftButton)
    assert [type(camera_log_file)(path) for path in opened] == [camera_log_file]     # Qt writes / on Windows too
    # a refusal is shown in the warning colour, so it is seen; the next ordinary line is quiet again
    from smneg.tether import TetherError
    cw._pressed(None, TetherError("The camera is not ready (check focus, card and mode dial)"))
    assert cw.lbl_status.text() == "No picture: The camera is not ready (check focus, card and mode dial)"
    assert "#FFB300" in cw.lbl_status.styleSheet() and not cw.pending_shots
    cw.lbl_status.setText("Shooting…")
    assert "#FFB300" not in cw.lbl_status.styleSheet()
    cw.shutdown()
    cw.close()


def test_tone_dialog_changes_the_picture_and_can_be_undone(gui, tmp_path, monkeypatch):
    from PySide6.QtCore import QPointF
    from smneg import window as window_module
    from smneg.tone_dialog import CurveEditor, ToneDialog
    gui.engine = "scientific"
    gui.chk_gpu.setChecked(False)
    item = _film_frame(tmp_path / "a.tif", GOLD, 5)
    gui.items = [item]
    gui.current_idx = 0
    before = gui.render_frame(item, item.base_positive).astype(int)

    def use(dialog):                                    # the user: shadows up, one point on the curve, OK
        dialog.sliders["shadows"].setValue(60)
        dialog.editor.points.insert(1, [0.5, 0.62])
        dialog.editor.changed.emit()
        return True
    monkeypatch.setattr(ToneDialog, "exec", use)
    gui.open_tone_dialog()
    assert item.shadows == 60 and item.highlights == 0 and item.curve == [[0.0, 0.0], [0.5, 0.62], [1.0, 1.0]]
    after = gui.render_frame(item, item.base_positive).astype(int)
    assert after.mean() > before.mean() + 3                                  # lighter shadows and mid-tones
    assert "Sh +60" in gui.info_text(item) if hasattr(gui, "info_text") else True
    gui.undo() if hasattr(gui, "undo") else None
    monkeypatch.setattr(ToneDialog, "exec", lambda dialog: (dialog.sliders["highlights"].setValue(-40), False)[1])
    kept = (item.shadows, item.highlights, item.curve)
    gui.open_tone_dialog()                                                   # Cancel: nothing changes
    assert (item.shadows, item.highlights, item.curve) == kept
    # the curve editor: add, drag, remove
    editor = CurveEditor(None)
    assert editor.value() is None                                            # the straight line: no curve
    editor.points.insert(1, [0.3, 0.5])
    editor.drag = 1
    area = editor.plot()

    class Move:
        def position(self):
            return QPointF(area.left() + 0.4 * area.width(), area.bottom() - 0.7 * area.height())
    editor.mouseMoveEvent(Move())
    assert editor.value()[1] == pytest.approx([0.4, 0.7], abs=0.01)
    editor.remove(1)
    assert editor.value() is None
    dialog = window_module.ToneDialog(gui, 10, -20, [[0, 0], [0.5, 0.6], [1, 1]])
    assert dialog.values() == (10, -20, [[0.0, 0.0], [0.5, 0.6], [1.0, 1.0]], None, 0)
    dialog.balance_sliders[0].setValue(40)                      # shadows, cyan
    dialog.balance_sliders[8].setValue(-25)                     # highlights, yellow
    dialog.skin.setValue(70)
    assert dialog.values()[3:] == ([40, 0, 0, 0, 0, 0, 0, 0, -25], 70)
    again = window_module.ToneDialog(gui, 0, 0, None, [40, 0, 0, 0, 0, 0, 0, 0, -25], 70)
    assert again.values() == (0, 0, None, [40, 0, 0, 0, 0, 0, 0, 0, -25], 70)
    dialog.reset()
    assert dialog.values() == (0, 0, None, None, 0)
    gui.items = []


def test_precision_level_reads_the_opening_in_live_view_and_draws_its_bubble(gui, tmp_path):
    import cv2
    from smneg import tether_panel
    cw, frame = _live_window(gui, tmp_path)
    cw.chk_live.setChecked(False)
    picture = np.full((683, 1024, 3), 12, np.uint8)
    corners = np.array([(212, 139.5), (812, 142.5), (812, 539.5), (212, 542.5)])       # left side nearer
    cv2.fillConvexPoly(picture, (corners * 16).astype(np.int32), (70, 120, 200), lineType=cv2.LINE_AA, shift=4)
    cv2.imwrite(str(frame), picture)
    assert not cw.chk_level.isChecked() and cw.film_level is None
    cw.find_film_frame(frame)
    assert cw.film_level is None                              # off: nothing is measured
    cw.chk_level.setChecked(True)
    assert cw.settings.value("tether/level", False, type=bool)
    cw.find_film_frame(frame)
    level = cw.film_level
    assert level is not None and level.across == pytest.approx(0.57, abs=0.05) and abs(level.along) < 0.05
    assert not level.level and cw.film_frame is None          # Frame is off: only the level is drawn
    plain = cw.live_pixmap(frame)
    drawn = tether_panel.draw_level(plain, level, 0).toImage()
    centre = drawn.width() // 2, drawn.height() // 2
    left = drawn.pixelColor(centre[0] - camera_live_view.LEVEL_RADIUS + 4, centre[1])
    right = drawn.pixelColor(centre[0] + camera_live_view.LEVEL_RADIUS - 8, centre[1] - 12)
    assert left.red() > 200 and left.green() > 150            # the bubble, at the rim on the nearer (left) side
    assert right.red() < 120                                  # nothing there
    assert cw.decorate(plain).toImage() != plain.toImage()
    cw.zoomed = True                                          # magnified: the opening is not whole
    cw.find_film_frame(frame)
    assert cw.film_level is None
    cw.zoomed = False
    cw.chk_level.setChecked(False)
    assert cw.film_level is None
    cw.close()


def test_a_flat_field_evens_out_raws_only(gui, tmp_path):
    gain, other = np.ones((4, 6, 3), np.float32), np.ones((4, 6, 3), np.float32)
    gui.flat_gain, gui.flat_path = gain, tmp_path / "flat_field_0001.nef"
    assert gui.gain_for(tmp_path / "Roll_0001.nef") is gain
    assert gui.gain_for(tmp_path / "scan.tif") is None
    assert gui.gain_for(tmp_path / "Roll_0001.nef", None) is None            # asked for none
    assert gui.gain_for(tmp_path / "Roll_0001.nef", other) is other          # the one a change is bringing in
    assert gui.gain_for(tmp_path / "scan.tif", other) is None
    gui.flat_gain = gui.flat_path = None
    assert gui.gain_for(tmp_path / "Roll_0001.nef") is None


def test_a_film_base_picked_during_a_flat_field_change_keeps_its_own_value(gui, tmp_path, monkeypatch):
    """The Camera window stays live while the frames are read through a new flat field. A base picked then was
    given the value measured on the base it replaced (a roll shot at 1/10 s got the base of a 1/4 s shot)."""
    from concurrent.futures import Future
    old = {"files": ["old_base.nef"], "base": [0.2, 0.2, 0.2], "rect": None, "flat": ""}
    new = {"files": ["new_base.nef"], "base": [0.08, 0.08, 0.08], "rect": None, "flat": ""}
    gui.roll_bases = {0: dict(old), 3: dict(old)}
    measured_old = Future()
    measured_old.set_result(np.array([0.21, 0.21, 0.21], np.float32))        # the old base, through the new flat
    untouched = Future()
    untouched.set_result(np.array([0.21, 0.21, 0.21], np.float32))
    from collections import deque
    job = {"reference": None, "gain": None, "frames": [], "updated": [], "total": 0, "pending": deque(),
           "running": deque(), "gain_future": None,
           "bases": [(0, gui.roll_bases[0], untouched), (3, gui.roll_bases[3], measured_old)]}
    gui.roll_bases[3] = dict(new)                                            # picked again meanwhile
    again = []
    monkeypatch.setattr(gui, "measure_roll_base", lambda entry, gain: again.append(entry["files"]) or
                        np.array([0.085, 0.085, 0.085], np.float32))
    monkeypatch.setattr(gui, "persist_project", lambda: True)
    monkeypatch.setattr(gui, "refresh_current_view", lambda: None)
    gui.flat_job = job
    gui.finish_flat_job(job)
    assert again == [["new_base.nef"]]                                       # measured on its own scans
    assert gui.roll_bases[3]["files"] == ["new_base.nef"]
    assert np.allclose(gui.roll_bases[3]["base"], 0.085)                     # not the old base's 0.21
    assert np.allclose(gui.roll_bases[0]["base"], 0.21)                      # a roll not picked again: as before
    gui.roll_bases = {}


def test_watch_says_what_it_does_with_each_driver(gui, monkeypatch, tmp_path):
    """Nikon's SDK hands over every RAW whether Watch is on or not: its tooltip must not promise otherwise."""
    gui.open_camera()
    cw = gui.camera_window
    cw.driver = "nikon"
    cw.update_watch_hint()
    assert "whether Watch is on or off" in cw.chk_watch.toolTip()
    cw.driver = "gphoto2"
    cw.update_watch_hint()
    assert "whether Watch is on or off" not in cw.chk_watch.toolTip() and "RAW only" in cw.chk_watch.toolTip()
