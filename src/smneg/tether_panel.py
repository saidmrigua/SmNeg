# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The Camera window: connect, camera settings, live view and SHOOT straight into the project."""
from __future__ import annotations

import json
import tempfile
import time
from collections import deque

import numpy as np
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QKeyEvent, QPixmap, QTransform
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QInputDialog, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .camera_client import DRIVERS, available_drivers, make_camera
from .camera_log import camera_log, log_path
from .export import DIALOG_STYLE
from . import auto_exposure, frame_finder, peaking
from .live_positive import LivePositive
from .scientific import BASE_SPOT_RADIUS, ORANGE_MASK
from .engine import flip_point
from .flat_field import RAW_EXTENSIONS
from .toolbar import FlowLayout
from .settings import app_settings
from .tether import SETTINGS, ConfigValue, GPhoto, TetherError, next_frame_name
from .camera_live_view import (
    DEFAULT_AF_SIZE, LiveView, af_rect, draw_film_frame, draw_focus, draw_guides, draw_level, draw_spot,
)
from .camera_dialogs import AllSettingsDialog
from .camera_incoming import IncomingPart

LIVE_INTERVAL_MS = 150        # pause between two live-view frames (each frame itself takes a few hundred ms)
WATCH_POLL_MS = 500           # how often the command-line Watch looks for shots that finished downloading
INFO_INTERVAL_MS = 3000       # the info strip's quick read
QUICK_INFO = ("exposure_status", "level", "battery", "shots_left", "buffer")
GRIDS = ("Off", "Thirds", "Quarters", "Fine", "Crosshair")
SIDEBAR_WIDTH = 330
NEGATIVES, FLAT = "Negatives", "Flat field"   # the two camera setups SMneg uses by name
PRESET_ORDER = ("Quality", "White balance", "ISO", "Aperture", "Shutter")   # shutter last (always settable in M)
ROTATIONS = (0, 90, 180, 270)        # live view turned clockwise, for a strip or a camera that is not square
ROTATION_FLIP = {0: 0, 90: 6, 180: 3, 270: 5}   # the same turns as LibRaw's flip codes (engine.flip_point)
BASE_RESULT_S = 2.0                  # how long the film base box stays on live view once the base is measured
BASE_SHARE_MIN = 0.25                # below this share of clear film in the measured box: ask
BASE_COLOURS = {"pending": QColor(0, 229, 255), "measuring": QColor(0, 229, 255),
                "ok": QColor(0, 229, 255), "failed": QColor(255, 82, 82)}
FOCUS_RESULT_S = 3.0                 # how long the AF frame stays green / red after click to focus
FOCUS_COLOURS = {"pending": QColor(255, 210, 0), "focusing": QColor(255, 210, 0),
                 "ok": QColor(80, 230, 120), "failed": QColor(255, 82, 82), "idle": QColor(255, 255, 255, 170)}
ARRIVAL_TIMEOUT_S = 30               # a picture whose shutter fired should be on the computer by then
SLOW_LINK_MB_S = 60                  # below this, a shot's transfer is USB 2 speed: say so
SWEEP_MS = 2000                      # how often the incoming folders are looked at for such pictures


def _group(*widgets) -> QWidget:
    """Controls that belong together (they wrap as one)."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    for widget in widgets:
        row.addWidget(widget)
    return box


def _small(text) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet("color: #8A9399; font-size: 11px;")
    return label


def _number(text):
    try:
        return float(str(text).replace(",", "."))
    except (TypeError, ValueError):
        return None


def format_info(info: dict, settings: dict) -> str:
    """The info strip's text (rich text): power and card, lens, exposure, meter and level."""
    parts = []
    battery = _number(info.get("battery"))
    if battery is not None:
        colour = "#FF5252" if battery < 20 else "#FFB300" if battery < 40 else "#80DFAB"
        parts.append(f"<span style='color:{colour}'>Battery {battery:.0f}%</span>")
    if info.get("shots_left"):
        parts.append(f"{info['shots_left']} shots left")
    if info.get("buffer"):
        parts.append(f"buffer {info['buffer']}")
    lens = info.get("lens")
    focal = _number(info.get("focal_length"))
    if lens or focal:
        parts.append(" ".join(x for x in (lens, f"{focal:g} mm" if focal else "") if x))
    exposure = [info.get("exposure_mode", ""), settings.get("Shutter", ""),
                f"f/{settings['Aperture'].removeprefix('f/')}" if settings.get("Aperture") and settings["Aperture"] != "—" else "",
                f"ISO {settings['ISO']}" if settings.get("ISO") and settings["ISO"] != "—" else ""]
    ec = _number(info.get("exposure_comp"))
    if ec:
        exposure.append(f"{ec:+g} EV")
    exposure = [x for x in exposure if x and x != "—"]
    if exposure:
        parts.append("<b>" + "  ".join(exposure) + "</b>")
    extra = [x for x in (info.get("metering"), info.get("picture_control"),
                         settings.get("Quality") if settings.get("Quality") != "—" else "",
                         settings.get("White balance") if settings.get("White balance") != "—" else "") if x]
    if extra:
        parts.append(" · ".join(extra))
    meter = _number(info.get("exposure_status"))
    if meter is not None:
        colour = "#80DFAB" if abs(meter) < 0.7 else "#FFB300"
        parts.append(f"<span style='color:{colour}'>meter {meter:+.1f} EV</span>")
    level = _number(info.get("level"))
    if level is not None and level >= 0:           # below 0: the camera cannot tell (it points up or down)
        level = level - 360 if level > 180 else level       # the camera counts 0 to 360
        colour = "#80DFAB" if abs(level) < 0.5 else "#FFB300"
        parts.append(f"<span style='color:{colour}'>level {level:+.1f}°</span>")
    return "  ·  ".join(parts)


def shot_timing_text(timing, files) -> str:
    """' · 2.3 s (shutter 0.4 s, transfer 1.9 s, 31 MB/s)', and a hint when USB is the slow part."""
    if not timing:
        return ""
    shutter, transfer = timing.get("shutter"), timing.get("transfer")
    if shutter is None or transfer is None:
        return ""
    text = f" · {shutter + transfer:.1f} s (shutter {shutter:.1f} s, transfer {transfer:.1f} s"
    try:
        size = sum(Path(f).stat().st_size for f in files) / 1e6
    except OSError:
        size = 0
    if size > 1 and transfer > 0.05:
        rate = size / transfer
        text += f", {rate:.0f} MB/s)"
        if rate < SLOW_LINK_MB_S:
            text += ". USB 2 speed: a USB 3 cable is several times faster."
    else:
        text += ")"
    return text




def open_camera_log() -> bool:
    """Show the camera log (on macOS it opens in Console). False when there is none yet."""
    path = log_path()
    if path is None or not path.is_file():
        return False
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))


class StatusLine(QLabel):
    """The Camera window's status line. Each line is gone with the next one, so every text it shows also goes
    to the camera log, where a refused shot can still be read afterwards. A click opens that log."""

    def __init__(self):
        super().__init__("")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click for the camera log: every command sent to the camera with its answer,\n"
                        "and every line shown here.")

    NORMAL, PROBLEM = "color: #8A9399;", "color: #FFB300;"

    def setText(self, text, problem=False):
        if text and text != self.text():
            camera_log(f"shown: {text}")
        style = self.PROBLEM if problem else self.NORMAL
        if style != self.styleSheet():
            self.setStyleSheet(style)
        super().setText(text)

    def problem(self, text):
        """A line that says something went wrong (no picture, no camera): in the warning colour, so it is seen."""
        self.setText(text, problem=True)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            open_camera_log()
        super().mouseReleaseEvent(event)


class _Bridge(QObject):
    """Carries results from the camera thread back to the UI thread (queued signal)."""
    done = Signal(object, object, object)       # callback, result, error
    live = Signal(object, object, object)       # a live-view frame: delivered without touching the buttons
    quiet = Signal(object, object, object)      # background reads (the info strip): same, no busy state
    file = Signal(object)                       # a picture taken on the camera while watching (helper)
    event = Signal(str, object)                 # other helper events


class CameraWindow(IncomingPart, QDialog):
    """Non-modal: stays open next to the main window while scanning a roll.

    ``captured`` is emitted with the list of downloaded files after every shot. ``destination`` is a callable
    returning the folder to shoot into (the project folder), or None when no project is open."""

    captured = Signal(list)

    def __init__(self, parent=None, destination=None, default_prefix=None, camera: GPhoto | None = None,
                 open_project=None, measure_base=None, use_base=None, roll_info=None, flat_gain=None,
                 use_flat=None, flat_file=None, look=None):
        super().__init__(parent)
        self.setWindowTitle("Camera")
        self.setStyleSheet(DIALOG_STYLE)
        self.setModal(False)
        self.setMinimumSize(900, 560)
        self.destination = destination or (lambda: None)
        self.default_prefix = default_prefix or (lambda: "Frame")
        self.open_project = open_project
        # The film base of the roll being shot, kept by the main window (a project can hold several rolls, each
        # with its own): measure_base(path, rect) -> (base, share, orange) on its worker-safe loader;
        # use_base(path, base, rect, live, new_roll) sets it for the roll being shot or starts a new roll with it;
        # roll_info() -> {"roll": number, "rolls": how many, "frames": in this roll, "files": the scans its base
        # came from, "live": that base on the live view, for the Positive preview}
        self.measure_base = measure_base
        self.use_base = use_base
        self.roll_info = roll_info or (lambda: {"roll": 0, "rolls": 1, "frames": 0, "files": [], "live": None})
        self._live_base_key = None        # the (project, roll, base) the Positive preview is set to
        # the project's flat field: flat_gain() the gain map (sensor orientation) or None, use_flat(path) makes a
        # RAW of the light without film the flat field, flat_file() the RAW in use
        self.flat_gain = flat_gain or (lambda: None)
        self.use_flat = use_flat
        self.flat_file = flat_file or (lambda: None)
        self.picking_base = False
        self.base_mark = None             # the spot picked as film base: {"x", "y", "state"}
        self.drivers = available_drivers()
        saved = app_settings().value("tether/driver", "", type=str)
        self.driver = saved if saved in self.drivers else self.drivers[0]
        self.camera = camera or make_camera(self.driver)
        self.events = getattr(self.camera, "supports_events", False)
        self.settings = app_settings()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="smneg-camera")
        self.closed = False                 # after shutdown(): no more camera work
        self.bridge = _Bridge()
        self.bridge.done.connect(self._deliver)
        self.bridge.live.connect(self._deliver_live)
        self.bridge.quiet.connect(self._deliver_quiet)
        self.live_pending = False
        self.bridge.file.connect(self.place_watched_file)
        self.bridge.event.connect(self.helper_event)
        self._wire_camera()
        self.busy = False
        self.connected = False
        self.shooting = False
        self.setting_boxes: dict[str, tuple[QComboBox, str]] = {}
        self.preview_dir = Path(tempfile.mkdtemp(prefix="smneg-live-"))
        self.live_timer = QTimer(self)
        self.live_timer.setSingleShot(True)
        self.live_timer.timeout.connect(self.request_live_frame)
        self.watch_process = None
        self.watch_staging = None
        self.watch_inbox = None
        self.watch_retried = False
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(WATCH_POLL_MS)
        self.watch_timer.timeout.connect(self.collect_watched)
        self.pending_shots = deque()         # when each press fired whose picture has not arrived yet
        self.arrival_timer = QTimer(self)
        self.arrival_timer.setInterval(1000)
        self.arrival_timer.timeout.connect(self.check_arrivals)
        self.sweep_timer = QTimer(self)      # pictures the camera sent that nothing brought into the project
        self.sweep_timer.setInterval(SWEEP_MS)
        self.sweep_timer.timeout.connect(self.sweep_incoming)
        self.connected_at = 0.0              # when this connection began (time.time())
        self.asking_leftovers = False
        self.swept = deque(maxlen=50)        # the staged files the sweep brought in, so their late event is no error

        # Two columns: the live view and what acts on it on the left, the camera, its exposure and the project on
        # a sidebar on the right (scrolls on a small screen; SHOOT stays at its foot). Fits a laptop screen.
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # ============================================================== left: live view
        left = QVBoxLayout()
        left.setSpacing(6)
        root.addLayout(left, 1)

        self.live = LiveView("Live view is off")
        self.live.setToolTip("Click: focus there (Click to focus). Double-click: magnify there, to check sharpness;\n"
                             "double-click again for the whole frame.")
        # the picture may be turned (Rotate): clicks arrive in the picture shown, the camera works in its own frame
        self.rotation = self.settings.value("tether/rotation", 0, type=int)
        self.rotation = self.rotation if self.rotation in ROTATIONS else 0
        self.live.double_clicked.connect(lambda x, y: self.toggle_zoom(*self.to_camera(x, y)))
        self.live.pressed.connect(lambda x, y: self.live_pressed(*self.to_camera(x, y)))
        self.live.clicked.connect(lambda x, y: self.live_clicked(*self.to_camera(x, y)))
        self.live.area_selected.connect(lambda x0, y0, x1, y1: self.live_area(*self.rect_to_camera((x0, y0, x1, y1))))
        self.focus_mark = None            # the point clicked: {"x", "y", "state", "time"} (click to focus)
        self.live_geometry = None         # the camera's report on the last frame (shown area, AF frame)
        self.zoomed = False
        self.digital_zoom = None          # (x, y, factor) when the camera cannot magnify by itself
        self.live.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.live.setMinimumSize(360, 240)
        # Ignored: the frame is scaled to the label, so the label must never take its size from the frame
        self.live.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.live.setStyleSheet("background: #0E0F10; color: #5A6268; border: 1px solid #2E3236; border-radius: 4px;")
        left.addWidget(self.live, 1)

        # what is drawn on the live view, and focus: groups that wrap onto a second line on a narrow window
        self.chk_live = QCheckBox("Live view")
        self.chk_live.setToolTip("The camera's viewfinder image, to frame and focus the negative.")
        self.chk_live.toggled.connect(self.toggle_live)
        self.chk_positive = QCheckBox("Positive")
        self.chk_positive.setToolTip("Show the live view inverted, as a positive, to judge framing and focus on the\n"
                                     "picture itself. After the first shot of a camera it is drawn as the editor\n"
                                     "draws the roll's frames (Scientific engine): same film base, colour, Auto\n"
                                     "print and tone profile. SMneg compares the live view with each RAW that\n"
                                     "comes in to keep the two alike. Before that, a quick inversion is shown.")
        self.chk_positive.setChecked(self.settings.value("tether/positive", False, type=bool))
        self.positive = LivePositive()
        self.positive.look = look
        self.shot_live = deque(maxlen=4)    # (time, live frame) of the shots under way: compared with their RAW
        self._relation_key = None
        self.chk_positive.toggled.connect(lambda on: (self.settings.setValue("tether/positive", on),
                                                      self.positive.reset()))
        self.chk_peaking = QCheckBox("Peaking")
        self.chk_peaking.setToolTip("Focus peaking: paint the sharpest edges in colour, to focus on the film grain or\n"
                                    "the frame edge.")
        self.chk_peaking.setChecked(self.settings.value("tether/peaking", False, type=bool))
        self.chk_peaking.toggled.connect(lambda on: self.settings.setValue("tether/peaking", on))
        self.peaking_colour = QComboBox()
        self.peaking_colour.addItems(list(peaking.COLOURS))
        self.peaking_colour.setCurrentText(self.settings.value("tether/peaking_colour", "Red", type=str))
        self.peaking_colour.setToolTip("Colour of focus peaking.")
        self.peaking_colour.currentTextChanged.connect(lambda t: self.settings.setValue("tether/peaking_colour", t))
        self.peaking_level = QComboBox()
        self.peaking_level.addItems(list(peaking.LEVELS))
        self.peaking_level.setCurrentText(self.settings.value("tether/peaking_level", "Medium", type=str))
        self.peaking_level.setToolTip("Sensitivity of focus peaking: High also marks softer edges.")
        self.peaking_level.currentTextChanged.connect(lambda t: self.settings.setValue("tether/peaking_level", t))
        self.grid = QComboBox()
        self.grid.addItems(list(GRIDS))
        self.grid.setCurrentText(self.settings.value("tether/grid", "Off", type=str))
        self.grid.setToolTip("Guides on the live view: to square the film holder and centre the frame.")
        self.grid.currentTextChanged.connect(lambda t: (self.settings.setValue("tether/grid", t), self.redraw_live()))
        self.chk_rulers = QCheckBox("Rulers")
        self.chk_rulers.setToolTip("Scales along the edges (percent of the frame) and a centre mark.")
        self.chk_rulers.setChecked(self.settings.value("tether/rulers", False, type=bool))
        self.chk_rulers.toggled.connect(lambda on: (self.settings.setValue("tether/rulers", on), self.redraw_live()))
        self.chk_frame = QCheckBox("Frame")
        self.chk_frame.setToolTip("Find the film frame in the live view (the lit rectangle inside the dark holder) and\n"
                                  "draw it with its tilt, how far it is from the centre and how much of the picture it\n"
                                  "fills: green when it is square and centred. Paused while the view is magnified.")
        self.chk_frame.setChecked(self.settings.value("tether/frame", False, type=bool))
        self.chk_frame.toggled.connect(self.toggle_frame)
        self.steady_frame = frame_finder.Steady()
        self.chk_level = QCheckBox("Level")
        self.chk_level.setToolTip(
            "Precision level: is the camera square to the film? The camera's own level cannot say on a copy\n"
            "stand, so SMneg reads it off the picture: the holder's opening is a rectangle, and a camera that is\n"
            "not parallel to it sees its sides unequal. The bubble goes to the side that is nearer the camera;\n"
            "adjust the stand until it sits in the small circle (↔ and ↕ at 0.00°, to a few hundredths).\n"
            "Light on, the opening whole in the picture with the dark holder around it, no magnification.")
        self.chk_level.setChecked(self.settings.value("tether/level", False, type=bool))
        self.chk_level.toggled.connect(self.toggle_level)
        self.steady_level = frame_finder.SteadyLevel()
        self.film_level = None              # frame_finder.Level of the opening in the camera's picture
        self.film_frame = None              # the film frame found in the camera's picture (frame_finder.Frame)
        self.btn_rotate = QPushButton("")
        self.btn_rotate.setToolTip("Turn the live view a quarter turn clockwise (a strip lying the other way, or the\n"
                                   "camera turned on the stand). Focus, magnify and the film base still go to the\n"
                                   "right place of the camera's frame; the shots are not changed.")
        self.btn_rotate.clicked.connect(self.rotate_live)
        self.chk_info = QCheckBox("Info")
        self.chk_info.setToolTip("Battery, shots left, lens, exposure and the camera's meter and level, under the\n"
                                 "live view.")
        self.chk_info.setChecked(self.settings.value("tether/info", True, type=bool))
        self.btn_af = QPushButton("AF")
        self.btn_af.setToolTip("Focus once with the camera's autofocus (lens and camera on AF). On a magnified view\n"
                               "it focuses on what is magnified.")
        self.btn_af.clicked.connect(self.autofocus)
        self.btn_near = QPushButton("◀ Near")
        self.btn_near.setToolTip("Move the focus closer (works with the lens on MF).")
        self.btn_near.clicked.connect(lambda: self.focus_drive("near"))
        self.btn_far = QPushButton("Far ▶")
        self.btn_far.setToolTip("Move the focus farther.")
        self.btn_far.clicked.connect(lambda: self.focus_drive("far"))
        self.focus_step = QComboBox()
        for text, steps in (("Fine", 20), ("Medium", 100), ("Coarse", 500)):
            self.focus_step.addItem(text, steps)
        self.focus_step.setCurrentText(self.settings.value("tether/focus_step", "Fine", type=str))
        self.focus_step.currentTextChanged.connect(lambda t: self.settings.setValue("tether/focus_step", t))
        self.focus_step.setToolTip("How far one Near / Far press moves the focus.")
        self.chk_click_focus = QCheckBox("Click to focus")
        self.chk_click_focus.setToolTip("Click the live view: the camera moves its focus point there and focuses\n"
                                        "(Nikon SDK driver; lens on AF, AF-area mode Single-point, Pinpoint or\n"
                                        "Wide-area). The frame turns green when in focus, red when not.")
        self.chk_click_focus.setChecked(self.settings.value("tether/click_focus", True, type=bool))
        self.chk_click_focus.toggled.connect(lambda on: (self.settings.setValue("tether/click_focus", on),
                                                         self.redraw_live()))
        self.zoom_level = QComboBox()
        self.fill_zoom_levels()
        self.zoom_level.currentTextChanged.connect(lambda t: t and self.settings.setValue("tether/zoom_level", t))
        self.zoom_level.setToolTip("Magnification of a double-click on the live view (double-click again for the\n"
                                   "whole frame).")
        tools = QWidget()
        flow = FlowLayout(tools)
        for widget in (_group(self.chk_live, self.chk_positive, self.btn_rotate),
                       _group(self.chk_peaking, self.peaking_colour, self.peaking_level),
                       _group(QLabel("Grid"), self.grid, self.chk_rulers, self.chk_frame, self.chk_level,
                              self.chk_info),
                       _group(QLabel("Focus"), self.btn_af, self.btn_near, self.btn_far, self.focus_step),
                       _group(self.chk_click_focus),
                       _group(QLabel("Magnify"), self.zoom_level)):
            flow.addWidget(widget)
        left.addWidget(tools)

        # what the camera reports
        self.info_bar = QLabel("")
        self.info_bar.setWordWrap(True)
        self.info_bar.setTextFormat(Qt.TextFormat.RichText)
        self.info_bar.setStyleSheet("background: #141618; color: #C9D1D6; border: 1px solid #2E3236; "
                                    "border-radius: 4px; padding: 4px 8px;")
        left.addWidget(self.info_bar)
        self.info = {}
        self.info_pending = False
        self.last_frame = None              # the last live-view pixmap before guides, to redraw them at once
        self.info_timer = QTimer(self)
        self.info_timer.setInterval(INFO_INTERVAL_MS)
        self.info_timer.timeout.connect(lambda: self.poll_info(full=False))
        self.chk_info.toggled.connect(self.toggle_info)
        self.toggle_info(self.chk_info.isChecked())
        self.settings_timer = QTimer(self)
        self.settings_timer.setSingleShot(True)
        self.settings_timer.setInterval(700)
        self.settings_timer.timeout.connect(self.refresh_main_settings)

        # ============================================================== right: sidebar
        side = QWidget()
        side.setFixedWidth(SIDEBAR_WIDTH)
        side_column = QVBoxLayout(side)
        side_column.setContentsMargins(0, 0, 0, 0)
        side_column.setSpacing(8)
        root.addWidget(side)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; } "
                             "QScrollArea > QWidget > QWidget { background: transparent; } "
                             "QScrollBar:vertical { background: transparent; width: 8px; margin: 0; } "
                             "QScrollBar::handle:vertical { background: #3A4045; border-radius: 4px; min-height: 30px; } "
                             "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; } "
                             "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }")
        panel = QWidget()
        sidebar = QVBoxLayout(panel)
        sidebar.setContentsMargins(0, 0, 4, 0)
        sidebar.setSpacing(6)
        scroll.setWidget(panel)
        side_column.addWidget(scroll, 1)

        # --- camera
        camera_group = QGroupBox("Camera")
        camera_box = QVBoxLayout(camera_group)
        camera_box.setSpacing(6)
        self.lbl_camera = QLabel("No camera connected")
        self.lbl_camera.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 15px;")
        camera_box.addWidget(self.lbl_camera)
        row = QHBoxLayout()
        self.driver_box = QComboBox()
        for key in self.drivers:
            self.driver_box.addItem(DRIVERS[key], key)
        self.driver_box.setCurrentIndex(self.drivers.index(self.driver))
        self.driver_box.setToolTip("How SMneg talks to the camera. Nikon SDK: Nikon's own library (Z series),\n"
                                   "built with native/nikon-helper/build.sh. gPhoto2: most other cameras.")
        self.driver_box.currentIndexChanged.connect(self.change_driver)
        row.addWidget(self.driver_box, 1)
        self.btn_connect = QPushButton("Connect")
        self.btn_connect.setObjectName("primary")
        self.btn_connect.clicked.connect(self.toggle_connection)
        row.addWidget(self.btn_connect)
        camera_box.addLayout(row)
        sidebar.addWidget(camera_group)

        # --- exposure
        group = QGroupBox("Exposure")
        exposure_grid = QGridLayout(group)
        exposure_grid.setHorizontalSpacing(6)
        exposure_grid.setVerticalSpacing(2)
        # ISO, shutter and aperture side by side, like the camera's own display; quality and white balance below
        places = {"ISO": (0, 0, 2), "Shutter": (0, 2, 2), "Aperture": (0, 4, 2), "Quality": (2, 0, 3),
                  "White balance": (2, 3, 3)}
        for label, names in SETTINGS:
            box = QComboBox()
            box.setEnabled(False)
            box.setMinimumWidth(60)
            box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            box.activated.connect(lambda _index, l=label: self.change_setting(l))
            row, column, span = places.get(label, (4 + len(self.setting_boxes), 0, 6))
            exposure_grid.addWidget(_small(label), row, column, 1, span)
            exposure_grid.addWidget(box, row + 1, column, 1, span)
            self.setting_boxes[label] = (box, "")
        self.btn_all_settings = QPushButton("All settings…")
        self.btn_all_settings.setToolTip("Every setting the camera offers: exposure mode, compensation, metering,\n"
                                         "focus, Picture Control, image size …")
        self.btn_all_settings.clicked.connect(self.open_all_settings)
        exposure_grid.setRowMinimumHeight(4, 6)
        exposure_grid.addWidget(self.btn_all_settings, 5 + len(SETTINGS), 0, 1, 6)
        # saved setups: the negatives and the flat field are shot with different exposures
        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        self.preset_box = QComboBox()
        self.preset_box.setToolTip("Saved camera setups (ISO, shutter, aperture, quality, white balance) for this\n"
                                   "camera model: \"Negatives\" for the roll, \"Flat field\" for the light without\n"
                                   "film (Shoot flat field switches to it for its shot, then back).")
        self.preset_box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        preset_row.addWidget(self.preset_box, 1)
        self.btn_apply_preset = QPushButton("Apply")
        self.btn_apply_preset.setToolTip("Set the camera to the chosen setup.")
        self.btn_apply_preset.clicked.connect(lambda: self.apply_preset(self.preset_box.currentText()))
        preset_row.addWidget(self.btn_apply_preset)
        self.btn_save_preset = QPushButton("Save…")
        self.btn_save_preset.setToolTip("Save the camera's settings shown above as a setup (Negatives, Flat field, or\n"
                                        "a name of your own).")
        self.btn_save_preset.clicked.connect(lambda: self.save_preset())
        preset_row.addWidget(self.btn_save_preset)
        self.btn_delete_preset = QPushButton("✕")
        self.btn_delete_preset.setToolTip("Forget the chosen setup.")
        self.btn_delete_preset.setFixedWidth(30)
        self.btn_delete_preset.setStyleSheet("QPushButton { padding: 6px 0px; }")
        self.btn_delete_preset.clicked.connect(self.delete_preset)
        preset_row.addWidget(self.btn_delete_preset)
        exposure_grid.addWidget(_small("Saved setups"), 6 + len(SETTINGS), 0, 1, 6)
        exposure_grid.addLayout(preset_row, 7 + len(SETTINGS), 0, 1, 6)
        self.camera_model = ""
        sidebar.addWidget(group)

        # --- project and file names
        shoot_group = QGroupBox("Project")
        shoot_box = QVBoxLayout(shoot_group)
        shoot_box.setSpacing(6)
        folder_row = QHBoxLayout()
        self.lbl_destination = QLabel("")
        self.lbl_destination.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        folder_row.addWidget(self.lbl_destination, 1)
        self.btn_open_project = QPushButton("Open project…")
        self.btn_open_project.setObjectName("primary")
        self.btn_open_project.clicked.connect(lambda: self.open_project and self.open_project())
        folder_row.addWidget(self.btn_open_project)
        shoot_box.addLayout(folder_row)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("File name"))
        self.prefix = QLineEdit("")
        self.prefix.setToolTip("Shots are named after the project, numbered in order. Type another name for this\n"
                               "project's shots; empty = the project's name.")
        self.prefix.setClearButtonEnabled(True)
        self.prefix.textChanged.connect(self.update_next_name)
        self.prefix.editingFinished.connect(self.save_prefix)
        self._prefix_folder = None          # the project whose file name the field shows
        name_row.addWidget(self.prefix, 1)
        shoot_box.addLayout(name_row)
        self.lbl_next = QLabel("")
        self.lbl_next.setStyleSheet("color: #8A9399;")
        self.lbl_next.setWordWrap(True)
        shoot_box.addWidget(self.lbl_next)
        self.chk_watch = QCheckBox("Watch camera shutter / cable release")
        self.update_watch_hint()
        self.chk_watch.toggled.connect(self.toggle_watch)
        shoot_box.addWidget(self.chk_watch)
        self.btn_auto_exposure = QPushButton("Auto exposure")
        self.btn_auto_exposure.setToolTip(
            "Find the shutter speed for this film: SMneg takes a test RAW, reads how high the clearest film sits in\n"
            "the sensor's range and sets the shutter speed that puts it at 70 % (exposed to the right, not\n"
            "clipped). Only the shutter speed changes: ISO and aperture stay as you set them. Camera on M,\n"
            "quality RAW. Do it with the film in place, before Pick film base; the test shots are not kept.")
        self.btn_auto_exposure.clicked.connect(self.auto_expose)
        shoot_box.addWidget(self.btn_auto_exposure)
        flat_row = QHBoxLayout()
        self.btn_flat = QPushButton("Shoot flat field")
        self.btn_flat.setToolTip("Take the light without film (lens, aperture, focus and stand as for the roll; bright\n"
                                 "but not clipped): it becomes the project's flat field, which evens out vignetting\n"
                                 "and uneven light in every frame and in the Positive live view. Shoot it before\n"
                                 "picking the film base (a base picked before is measured again through it).")
        self.btn_flat.clicked.connect(self.shoot_flat)
        flat_row.addWidget(self.btn_flat)
        self.lbl_flat = QLabel("")
        self.lbl_flat.setStyleSheet("color: #8A9399;")
        self.lbl_flat.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        flat_row.addWidget(self.lbl_flat, 1)
        shoot_box.addLayout(flat_row)
        base_row = QHBoxLayout()
        self.btn_film_base = QPushButton("Pick film base")
        self.btn_film_base.setCheckable(True)
        self.btn_film_base.setToolTip("Then click the clear film in live view: the leader, or the rebate between two\n"
                                      "frames. SMneg takes one RAW at the camera's exposure, measures the film base\n"
                                      "there and uses it for the whole roll's inversion (Scientific engine); the\n"
                                      "Positive live view uses it too. Shoot the roll at the same exposure.")
        self.btn_film_base.toggled.connect(self.toggle_base_pick)
        base_row.addWidget(self.btn_film_base)
        self.lbl_film_base = QLabel("")
        self.lbl_film_base.setStyleSheet("color: #8A9399;")
        self.lbl_film_base.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        base_row.addWidget(self.lbl_film_base, 1)
        shoot_box.addLayout(base_row)
        sidebar.addWidget(shoot_group)
        sidebar.addStretch()

        # --- SHOOT, always visible at the foot of the sidebar
        self.btn_shoot = QPushButton("SHOOT  [Space]")
        self.btn_shoot.setMinimumHeight(48)
        self.btn_shoot.setStyleSheet("QPushButton { background: #C62828; font-size: 17px; padding: 12px; }"
                                     "QPushButton:hover { background: #E53935; }"
                                     "QPushButton:disabled { background: #3A2A2A; color: #7A6A6A; }")
        self.btn_shoot.clicked.connect(self.shoot)
        side_column.addWidget(self.btn_shoot)

        self.lbl_status = StatusLine()
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setMinimumHeight(34)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.lbl_status.setStyleSheet(StatusLine.NORMAL)
        # a styled check box asks for less room than its box and text take (the style's own box is wider than the
        # system's): each one is given its real width, or its label is cut and runs into the next control
        for box in self.findChildren(QCheckBox):
            box.setMinimumWidth(box.fontMetrics().horizontalAdvance(box.text()) + 18 + 8 + 8)
        side_column.addWidget(self.lbl_status)

        self.update_rotate_button()
        geometry = self.settings.value("tether/geometry")
        if geometry is None or not self.restoreGeometry(geometry):
            self.resize(1240, 780)

        if not self.camera.available:
            self.lbl_status.setText("gPhoto2 is not installed, so SMneg cannot control the camera directly.\n"
                                    "macOS: install Homebrew, then run: brew install gphoto2")
            self.btn_connect.setEnabled(False)
        self.update_state()

    # ------------------------------------------------------------------ driver
    def update_watch_hint(self):
        """What Watch does depends on the driver: Nikon's SDK hands over every RAW whether Watch is on or not."""
        if self.driver == "nikon":
            self.chk_watch.setToolTip(
                "With the Nikon SDK driver a RAW taken on the camera itself (its shutter button or a cable\n"
                "release) comes into the project whether Watch is on or off.\n"
                "Watch on tells the camera to save into this project from the first picture, before any\n"
                "SHOOT. RAW only; the card keeps its copy.")
        else:
            self.chk_watch.setToolTip(
                "SMneg waits for pictures taken on the camera itself (its shutter button or a\n"
                "cable release) and brings each one into the project as it is taken (RAW only;\n"
                "the card keeps its copy).")

    def _wire_camera(self):
        self.events = getattr(self.camera, "supports_events", False)
        if self.events:
            self.camera.on_file = self.bridge.file.emit       # emitted on the helper's reader thread: queued
            self.camera.on_event = self.bridge.event.emit

    def change_driver(self, index):
        key = self.driver_box.itemData(index)
        if key == self.driver or self.connected or self.busy:
            self.driver_box.blockSignals(True)
            self.driver_box.setCurrentIndex(self.drivers.index(self.driver))
            self.driver_box.blockSignals(False)
            return
        old = self.camera
        self.driver = key
        self.camera = make_camera(key)
        self._wire_camera()
        self.update_watch_hint()
        self.fill_zoom_levels()
        self.settings.setValue("tether/driver", key)
        if hasattr(old, "close"):
            self.submit(old.close)
        self.lbl_status.setText(f"Driver: {DRIVERS[key]}")
        self.update_state()

    def fill_zoom_levels(self):
        """Magnify menu: the camera's own steps (Nikon SDK: x4 … x32 of the whole frame) or digital crops."""
        levels = getattr(self.camera, "zoom_levels", ("2", "4", "8"))
        saved = self.settings.value("tether/zoom_level", "", type=str)
        self.zoom_level.blockSignals(True)
        self.zoom_level.clear()
        for level in levels:
            self.zoom_level.addItem(f"×{level}", level)
        texts = [f"×{level}" for level in levels]
        self.zoom_level.setCurrentText(saved if saved in texts else texts[min(1, len(texts) - 1)])
        self.zoom_level.blockSignals(False)

    # ------------------------------------------------------------------ plumbing
    def run(self, work, callback, label=None):
        """Run ``work()`` on the camera thread; ``callback(result, error)`` on the UI thread."""
        if label:
            self.lbl_status.setText(label)
        self.busy = True
        self.update_state()

        def job():
            try:
                self.bridge.done.emit(callback, work(), None)
            except TetherError as error:
                self.bridge.done.emit(callback, None, error)
            except Exception as error:      # never let a camera problem take the app down
                self.bridge.done.emit(callback, None, TetherError(f"{type(error).__name__}: {error}"))
        self.submit(job)

    def run_live(self, work, callback):
        """Like ``run`` for live-view frames: many a second, so they never mark the window busy or refresh the
        buttons (that made them blink). Frames still go through the same camera thread, in order."""
        self.live_pending = True

        def job():
            try:
                self.bridge.live.emit(callback, work(), None)
            except TetherError as error:
                self.bridge.live.emit(callback, None, error)
            except Exception as error:
                self.bridge.live.emit(callback, None, TetherError(f"{type(error).__name__}: {error}"))
        self.submit(job)

    def submit(self, job):
        if self.closed:
            return
        try:
            self.worker.submit(job)
        except RuntimeError:              # the camera thread was shut down meanwhile
            self.closed = True

    def run_quiet(self, work, callback):
        """Background reads (the info strip): never mark the window busy, never refresh the buttons."""
        def job():
            try:
                self.bridge.quiet.emit(callback, work(), None)
            except TetherError as error:
                self.bridge.quiet.emit(callback, None, error)
            except Exception as error:
                self.bridge.quiet.emit(callback, None, TetherError(f"{type(error).__name__}: {error}"))
        self.submit(job)

    def _deliver_quiet(self, callback, result, error):
        if error is not None and getattr(self.camera, "lost", None) and self.connected:
            self.camera_lost(str(error))
            self.update_state()
        callback(result, error)

    def _deliver_live(self, callback, result, error):
        self.live_pending = False
        if error is not None and getattr(self.camera, "lost", None) and self.connected:
            self.camera_lost(str(error))
            self.update_state()
        callback(result, error)

    def _deliver(self, callback, result, error):
        self.busy = False
        if error is not None and getattr(self.camera, "lost", None) and self.connected:
            self.camera_lost(str(error))
        callback(result, error)
        self.update_state()

    def camera_lost(self, message):
        self.info_timer.stop()
        self.sweep_timer.stop()
        self.info = {}
        self.info_bar.setText("")
        """The camera library stopped (helper crash) or the camera stopped answering: back to disconnected."""
        self.connected = False
        self.chk_live.setChecked(False)
        self.chk_watch.blockSignals(True)
        self.chk_watch.setChecked(False)
        self.chk_watch.blockSignals(False)
        self.lbl_camera.setText("No camera connected")
        self.lbl_status.problem(message)

    def update_state(self):
        if not self.connected and (self.info or self.info_timer.isActive()):
            self.info_timer.stop()
            self.info = {}
            self.info_bar.setText("")
        folder = self.destination()
        self.load_prefix(folder)
        self.update_next_name()
        if folder:
            self.lbl_destination.setText(Path(folder).name)
            self.lbl_destination.setToolTip(str(folder))
            self.lbl_destination.setStyleSheet("color: #E0E6EA;")
        else:
            self.lbl_destination.setText("No project open")
            self.lbl_destination.setToolTip("Shots go into a project: open one, or start a new one.")
            self.lbl_destination.setStyleSheet("color: #FFB300;")
        self.btn_open_project.setVisible(self.open_project is not None)
        self.btn_open_project.setText("Change…" if folder else "Open project…")
        self.btn_open_project.setObjectName("" if folder else "primary")
        self.btn_open_project.style().unpolish(self.btn_open_project)
        self.btn_open_project.style().polish(self.btn_open_project)
        self.btn_connect.setText("Disconnect" if self.connected else "Connect")
        self.btn_connect.setEnabled(self.camera.available and not self.busy)
        self.driver_box.setEnabled(not self.connected and not self.busy and len(self.drivers) > 1)
        watching = self.watch_process is not None      # the command-line Watch blocks every other camera call
        can_shoot = self.connected and not self.busy and folder is not None and not watching
        self.btn_shoot.setEnabled(can_shoot)
        self.chk_live.setEnabled(self.connected and not watching)
        self.btn_af.setEnabled(self.connected and not self.busy and not watching)
        can_pick = (self.connected and folder is not None and not watching and self.use_base is not None
                    and (self.picking_base or not self.busy))
        self.btn_film_base.setEnabled(can_pick)
        if not can_pick and self.picking_base:
            self.btn_film_base.setChecked(False)
        self.btn_flat.setEnabled(self.connected and folder is not None and not watching and not self.busy
                                 and self.use_flat is not None)
        shutter_box, shutter_name = self.setting_boxes.get("Shutter", (None, ""))
        self.btn_auto_exposure.setEnabled(self.connected and folder is not None and not watching and not self.busy
                                          and bool(shutter_name) and shutter_box.count() > 1)
        flat = self.flat_file() if folder is not None else None
        self.lbl_flat.setText(f"Flat: {Path(flat).stem}" if flat else "Flat: none")
        self.lbl_flat.setToolTip(str(flat) if flat else "No flat field: vignetting and uneven light stay in the frames")
        info = self.roll_info() if folder is not None else {"roll": 0, "rolls": 1, "frames": 0, "files": [], "live": None}
        files = info["files"]
        roll = f"Roll {info['roll'] + 1} · " if info["rolls"] > 1 else ""
        self.lbl_film_base.setText(roll + (f"Base: {Path(files[0]).stem}" if files else "Base: automatic"))
        self.lbl_film_base.setToolTip(
            f"Roll {info['roll'] + 1} ({info['frames']} frames). Film base: "
            + (", ".join(map(str, files)) if files else "measured on each frame (automatic)")
            + ".\nEach roll of the project keeps its own film base: pick it again when you start another roll.")
        # the Positive preview prints the roll's film base black: the one picked for this roll, also after SMneg
        # was closed and opened again
        live = info.get("live")
        key = (str(folder), info["roll"], tuple(live) if live else None)
        if key != self._live_base_key:
            self._live_base_key = key
            self.positive.set_base(live)
        self.load_live_relation()
        self.chk_click_focus.setEnabled(bool(getattr(self.camera, "focus_point", False)))
        for widget in (self.btn_near, self.btn_far):
            widget.setEnabled(self.connected and not self.busy and not watching and hasattr(self.camera, "focus_drive"))
        can_set = self.connected and not self.busy and not watching
        self.preset_box.setEnabled(self.connected)
        self.btn_save_preset.setEnabled(can_set)
        self.btn_apply_preset.setEnabled(can_set and self.preset_box.count() > 0)
        self.btn_delete_preset.setEnabled(self.connected and self.preset_box.count() > 0)
        self.btn_all_settings.setEnabled(self.connected and not self.busy and not watching
                                         and hasattr(self.camera, "list_settings"))
        self.chk_watch.setEnabled(self.connected and (folder is not None or watching) and not self.busy)
        for box, _name in self.setting_boxes.values():
            box.setEnabled(self.connected and not self.busy and box.count() > 1 and not watching)

    # ------------------------------------------------------------------ file names
    def file_prefix(self) -> str:
        """Shots are named ``PREFIX_0001``: the name typed for this project, or the project's own name."""
        return self.prefix.text().strip() or self.default_prefix()

    def _prefixes(self) -> dict:
        try:
            saved = json.loads(self.settings.value("tether/prefixes", "{}", type=str) or "{}")
        except ValueError:
            saved = {}
        return saved if isinstance(saved, dict) else {}

    def load_prefix(self, folder):
        """The project changed: show the file name chosen for it (empty = the project's name)."""
        key = str(folder) if folder else ""
        if key == self._prefix_folder:
            return
        self._prefix_folder = key
        self.base_mark = None                      # the picked spot belonged to the other project
        self.prefix.blockSignals(True)
        self.prefix.setText(str(self._prefixes().get(key, "")) if key else "")
        self.prefix.blockSignals(False)
        self.prefix.setPlaceholderText(self.default_prefix() if key else "Open a project first")
        self.prefix.setEnabled(bool(key))

    def save_prefix(self):
        if not self._prefix_folder:
            return
        saved = self._prefixes()
        text = self.prefix.text().strip()
        if text:
            saved[self._prefix_folder] = text
        else:
            saved.pop(self._prefix_folder, None)
        self.settings.setValue("tether/prefixes", json.dumps(saved))

    def update_next_name(self, *_):
        folder = self.destination()
        if folder is None:
            self.lbl_next.setText("")
            return
        self.lbl_next.setText(f"Next shot: <b style='color:#E0E6EA'>{next_frame_name(Path(folder), self.file_prefix())}</b>")

    # ------------------------------------------------------------------ connection
    def toggle_connection(self):
        if self.connected:
            self.chk_live.setChecked(False)
            self.chk_watch.setChecked(False)
            self.connected = False
            self.sweep_timer.stop()
            self.lbl_camera.setText("No camera connected")
            for label in list(self.setting_boxes):
                box, _ = self.setting_boxes[label]
                box.clear()
                self.setting_boxes[label] = (box, "")
            # on the camera thread, after what is still running there: the window does not wait for the camera
            self.run(self.camera.disconnect, lambda _result, _error: self.lbl_status.setText("Disconnected."),
                     "Disconnecting…")
            return

        def work():
            camera = self.camera.connect()
            values = {label: self.camera.find_setting(names) for label, names in SETTINGS}
            return camera, values
        self.run(work, self._connected, "Looking for the camera…")

    def _connected(self, result, error):
        if error:
            self.lbl_status.problem(f"Camera not connected: {error}")
            return
        camera, values = result
        self.connected = True
        self.connected_at = time.time()
        if self.events:
            self.sweep_timer.start()
        self.lbl_camera.setText(camera.model)
        self.camera_model = camera.model
        self.lbl_status.setText(f"Connected on {camera.port}. Shots go straight into the project.")
        for label, value in values.items():
            self._fill_setting(label, value)
        self.fill_presets()
        self.info = {}
        self.poll_info(full=True)

    def _fill_setting(self, label: str, value: ConfigValue | None):
        box, _ = self.setting_boxes[label]
        box.blockSignals(True)
        box.clear()
        if value is None:
            box.addItem("—")
            self.setting_boxes[label] = (box, "")
        else:
            choices = value.choices or [value.current]
            box.addItems(choices)
            if value.current in choices:
                box.setCurrentIndex(choices.index(value.current))
            box.setToolTip(value.label or value.name)
            if value.readonly:
                box.setEnabled(False)
            self.setting_boxes[label] = (box, "" if value.readonly else value.name)
        box.blockSignals(False)

    # ------------------------------------------------------------------ autofocus / all settings
        self.update_info_bar()

    def autofocus(self):
        if self.connected:
            self.run(self.camera.autofocus,
                     lambda _r, error: self.lbl_status.setText(f"No focus: {error}" if error else "Focused."),
                     "Focusing…")

    def focus_drive(self, direction):
        if self.connected:
            steps = self.focus_step.currentData()
            self.run(lambda: self.camera.focus_drive(direction, steps),
                     lambda _r, error: self.lbl_status.setText(f"Focus not moved: {error}" if error
                                                               else f"Focus {direction} ({self.focus_step.currentText()})"))

    def toggle_zoom(self, x, y):
        """Double-click on live view: magnify there, or back to the whole frame."""
        if self.focus_mark is not None and self.focus_mark["state"] == "pending":
            self.focus_mark = None                 # the first click of the double-click: no focusing
            self.redraw_live()
        if not (self.connected and self.chk_live.isChecked()):
            return
        level = self.zoom_level.currentData()
        if not getattr(self.camera, "camera_zoom", False):         # a digital crop of the frame instead
            if self.digital_zoom:
                self.digital_zoom = None
            else:
                self.digital_zoom = (x, y, float(level))
            self.zoomed = self.digital_zoom is not None
            return
        target = "fit" if self.zoomed else level

        def done(_result, error):
            if error:
                self.lbl_status.setText(f"Not magnified: {error}")
                return
            self.zoomed = target != "fit"
            self.lbl_status.setText("Magnified: double-click again for the whole frame" if self.zoomed else "Whole frame")
        self.run(lambda: self.camera.zoom(x, y, target), done)

    # ------------------------------------------------------------------ clicks on live view
    def live_pressed(self, x, y):
        if self.picking_base:
            self.base_mark = {"rect": self.spot_rect(x, y), "state": "pending"}
            self.redraw_live()
        else:
            self.focus_pressed(x, y)

    def live_clicked(self, x, y):
        if self.picking_base:
            self.pick_base(self.spot_rect(x, y))
        else:
            self.focus_clicked(x, y)

    def live_area(self, x0, y0, x1, y1):
        """A box dragged on live view: in Pick film base, the region to measure the base on."""
        if self.picking_base:
            self.pick_base((x0, y0, x1, y1))

    def spot_rect(self, x, y):
        """The small square measured around a click (BASE_SPOT_RADIUS of the width each side)."""
        last = self.last_frame
        aspect = (last.width() / max(last.height(), 1)) if last is not None and not last.isNull() else 1.5
        if self.rotation in (90, 270):
            aspect = 1 / aspect                 # the camera's frame is the picture shown, turned back
        return (x - BASE_SPOT_RADIUS, y - BASE_SPOT_RADIUS * aspect, x + BASE_SPOT_RADIUS, y + BASE_SPOT_RADIUS * aspect)

    # ------------------------------------------------------------------ film base
    def toggle_base_pick(self, on):
        self.picking_base = on
        self.live.drag_enabled = on
        self.live.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)
        if on:
            if not self.chk_live.isChecked():
                self.chk_live.setChecked(True)
            self.lbl_status.setText("Click the clear film in live view, or drag a box over it (small or large): "
                                    "the leader, or the rebate between two frames.")
        elif self.base_mark is not None and self.base_mark["state"] == "pending":
            self.base_mark = None
            self.redraw_live()

    def pick_base(self, rect):
        """Shoot one RAW and measure the film base in ``rect`` (x0, y0, x1, y1 of the live view): it becomes the
        roll's base."""
        folder = self.destination()
        if folder is None or not self.connected or self.measure_base is None:
            return
        if self.zoomed:
            self.base_mark = None
            self.lbl_status.setText("Back to the whole frame first (double-click), then pick the clear film.")
            self.redraw_live()
            return
        self.btn_film_base.setChecked(False)
        info = self.roll_info()
        new_roll = False
        if info["frames"]:                        # the roll being shot already has frames: theirs, or a new roll's?
            answer = self.ask_which_roll(info)
            if answer is None:
                self.base_mark = None
                self.redraw_live()
                return
            new_roll = answer == "new"
        negatives = self.presets().get(NEGATIVES)
        switch = None
        if negatives and self.differs(negatives):
            answer = QMessageBox.question(
                self, "Film base", f"The camera is not on your \"{NEGATIVES}\" settings ({self.describe(negatives)}).\n"
                "The film base must be measured at the roll's exposure. Switch to them first?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Cancel:
                self.base_mark = None
                self.redraw_live()
                return
            switch = negatives if answer == QMessageBox.StandardButton.Yes else None
        self.base_mark = {"rect": rect, "state": "measuring"}
        self.redraw_live()
        try:                                   # the same spot on the live view, for the Positive preview
            import cv2
            frame = cv2.imread(str(self.preview_dir / "live.jpg"), cv2.IMREAD_COLOR)
            from .live_positive import live_base
            self.sync_live_flat()
            preview_base = (live_base(self.positive.flatten(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)), rect)
                            if frame is not None else None)
        except (ValueError, cv2.error):
            preview_base = None
        base_dir = Path(folder) / ".smneg" / "film-base"
        stem = next_frame_name(base_dir, "film_base") if base_dir.is_dir() else "film_base_0001"

        def work():
            base_dir.mkdir(parents=True, exist_ok=True)
            if switch:
                refused = self.set_values(switch)
                if refused:
                    raise TetherError("the camera refused " + "; ".join(refused))
            files = self.camera.capture(base_dir, stem)
            raws = [f for f in files if Path(f).suffix.lower() in RAW_EXTENSIONS] or list(files)
            for other in files:
                if other not in raws:
                    Path(other).unlink(missing_ok=True)
            try:
                base, share, orange = self.measure_base(str(raws[0]), rect)
            except ValueError as error:
                raise TetherError(str(error))
            return raws[0], base, share, orange

        def done(result, error):
            if error:
                self.base_mark = {"rect": rect, "state": "failed", "time": time.monotonic()}
                QTimer.singleShot(int(BASE_RESULT_S * 1000) + 100, self.redraw_live)
                self.lbl_status.problem(f"Film base not measured: {error}")
                self.redraw_live()
                return
            path, base, share, orange = result
            problems = []
            if share < BASE_SHARE_MIN:
                problems.append("only part of this place is clear film (pick inside the rebate or the leader)")
            if orange > ORANGE_MASK:
                problems.append("it has no orange mask (bare light, or B&W film?)")
            if problems and QMessageBox.question(
                    self, "Film base", "Check the film base: " + "; ".join(problems) + ".\nUse it anyway?") \
                    != QMessageBox.StandardButton.Yes:
                self.base_mark = None
                self.lbl_status.setText("Film base not changed.")
                self.redraw_live()
                return
            self.use_base(str(path), base, rect, None if preview_base is None else [float(v) for v in preview_base],
                          new_roll)
            self.base_mark = {"rect": rect, "state": "ok", "time": time.monotonic()}
            QTimer.singleShot(int(BASE_RESULT_S * 1000) + 100, self.redraw_live)     # also with live view paused
            now = self.roll_info()
            self.lbl_status.setText(f"Film base set from {Path(path).name}: used for "
                                    + (f"roll {now['roll'] + 1}" if now["rolls"] > 1 else "the whole roll")
                                    + (", which starts with the next shot." if new_roll else "."))
            if switch:
                self.refresh_main_settings()
            self.update_state()
            self.redraw_live()
        self.run(work, done, "Measuring the film base…")

    def sync_live_flat(self):
        """The Positive live view goes through the project's flat field, like the RAW frames."""
        gain = self.flat_gain()
        if gain is not self.positive.gain:
            self.positive.set_gain(gain)

    def shoot_flat(self):
        """Shoot the light without film into the project and make it the flat field."""
        folder = self.destination()
        if folder is None or not self.connected or self.use_flat is None:
            return
        flat = self.presets().get(FLAT)
        before = self.current_settings()
        text = ("Shoot the flat field now?\n\nTake the film out of the holder: the light only, with the lens, "
                "aperture, focus and stand as for the roll. Bright, but not clipped.\n\n")
        if flat:
            text += f"SMneg switches to your \"{FLAT}\" settings ({self.describe(flat)}) for this shot, then back."
            roll = self.presets().get(NEGATIVES) or before
            if "Aperture" in flat and "Aperture" in roll and flat["Aperture"][1] != roll["Aperture"][1]:
                text += (f"\n\nCareful: its aperture (f/{flat['Aperture'][1]}) is not the roll's (f/{roll['Aperture'][1]}). "
                         "Vignetting changes with the aperture, so the flat would not match the frames: change the "
                         "shutter speed or ISO instead.")
        else:
            text += (f"No \"{FLAT}\" settings saved: the shot uses the camera's settings as they are. To switch "
                     f"automatically, set the flat field's exposure once and Save… it as \"{FLAT}\".")
        if QMessageBox.question(self, "Flat field", text) != QMessageBox.StandardButton.Yes:
            return
        flat_dir = Path(folder) / ".smneg" / "flat-field"
        stem = next_frame_name(flat_dir, "flat_field") if flat_dir.is_dir() else "flat_field_0001"
        refused = []

        def work():
            flat_dir.mkdir(parents=True, exist_ok=True)
            if flat:
                refused.extend(self.set_values(flat))
            try:
                files = self.camera.capture(flat_dir, stem)
            finally:
                if flat:                          # back to the roll's settings, whatever happened
                    refused.extend(self.set_values({k: v for k, v in before.items() if k in flat}))
            raws = [f for f in files if Path(f).suffix.lower() in RAW_EXTENSIONS]
            for other in files:
                if other not in raws:
                    Path(other).unlink(missing_ok=True)
            if not raws:
                raise TetherError("The camera sent no RAW file: set its image quality to RAW.")
            return raws[0]

        def done(path, error):
            if flat:
                self.refresh_main_settings()
            if error:
                self.lbl_status.problem(f"No flat field: {error}" + (" · refused: " + "; ".join(refused) if refused else ""))
                return
            if refused:
                QMessageBox.warning(self, "Flat field", "The camera refused some settings: " + "; ".join(refused)
                                    + ".\nCheck the exposure before shooting the roll.")
            if self.use_flat(path):
                self.lbl_status.setText(f"Flat field {Path(path).name}: reading the project's frames through it…")
                self.positive.set_gain(None)            # taken again from the project at the next frame
            else:
                self.lbl_status.setText(f"{Path(path).name} was not used as flat field (see the main window).")
            self.update_state()
        self.run(work, done, "Shooting the flat field…")

    def ask_which_roll(self, info):
        """A film base picked when the roll being shot already has frames: "new" (a new roll starts with the
        next shot, the frames already shot keep their own base), "this" (the base of those frames), or None."""
        number = info["roll"] + 1
        box = QMessageBox(self)
        box.setWindowTitle("Film base")
        box.setText(f"Roll {number} already has {info['frames']} frame{'s' if info['frames'] != 1 else ''}"
                    + (" and a film base" if info["files"] else "") + ".")
        box.setInformativeText(f"Is this the film base of a new roll (roll {info['rolls'] + 1}, from the next shot on), "
                               f"or of roll {number}?\n\nA new roll leaves the frames already shot as they are.")
        new = box.addButton("New roll", QMessageBox.ButtonRole.AcceptRole)
        this = box.addButton(f"Roll {number}", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(new if info["files"] else this)
        box.exec()
        return "new" if box.clickedButton() is new else "this" if box.clickedButton() is this else None

    def base_frame(self):
        """(rect, colour) of the picked film base spot, or (None, None)."""
        mark = self.base_mark
        if mark is None or self.zoomed:
            return None, None
        if mark["state"] in ("ok", "failed") and time.monotonic() - mark.get("time", 0.0) > BASE_RESULT_S:
            # measured: the box has said so and leaves the picture. The roll keeps its base (shown beside
            # "Pick film base") until another one is picked.
            self.base_mark = None
            return None, None
        x0, y0, x1, y1 = mark["rect"]
        return (x0, y0, x1 - x0, y1 - y0), BASE_COLOURS[mark["state"]]

    # ------------------------------------------------------------------ click to focus
    def click_focus_ready(self) -> bool:
        return (self.connected and self.chk_live.isChecked() and self.chk_click_focus.isChecked()
                and bool(getattr(self.camera, "focus_point", False)) and not self.shooting)

    def focus_pressed(self, x, y):
        """Show the frame where the click is, at once (the camera is asked once it is not a double-click)."""
        if not self.click_focus_ready():
            return
        self.focus_mark = {"x": x, "y": y, "state": "pending", "time": time.monotonic()}
        self.redraw_live()

    def focus_clicked(self, x, y):
        if not self.click_focus_ready() or self.focus_mark is None:
            return
        self.focus_mark["state"] = "focusing"
        self.redraw_live()

        def done(_result, error):
            self.focus_mark = {"x": x, "y": y, "state": "failed" if error else "ok", "time": time.monotonic()}
            self.live_geometry = getattr(self.camera, "live_info", None) or self.live_geometry
            self.lbl_status.setText(f"No focus: {error}" if error else "In focus.")
            self.redraw_live()
        self.run(lambda: self.camera.focus_at(x, y, True), done, "Focusing there…")

    def focus_frame(self):
        """(rect, colour) of the frame to draw on live view, or (None, None)."""
        if not (self.chk_click_focus.isChecked() and getattr(self.camera, "focus_point", False)):
            return None, None
        mark = self.focus_mark
        camera_rect = af_rect(self.live_geometry) if self.live_geometry else None
        if mark is not None and mark["state"] in ("pending", "focusing"):
            # where the click is, the size of the camera's frame: the camera has not moved its frame yet
            w, h = (camera_rect[2], camera_rect[3]) if camera_rect else (DEFAULT_AF_SIZE, DEFAULT_AF_SIZE * 1.5)
            return (mark["x"] - w / 2, mark["y"] - h / 2, w, h), FOCUS_COLOURS[mark["state"]]
        if camera_rect is None:
            return None, None
        if mark is not None and time.monotonic() - mark["time"] < FOCUS_RESULT_S:
            return camera_rect, FOCUS_COLOURS[mark["state"]]
        return camera_rect, FOCUS_COLOURS["idle"]

    def decorate(self, pix: QPixmap) -> QPixmap:
        """The live-view frame with what is drawn on it: grid, rulers, the film base spot and the focus frame."""
        out = draw_guides(pix, self.grid.currentText(), self.chk_rulers.isChecked())
        if self.film_frame is not None and self.chk_frame.isChecked():
            out = draw_film_frame(out, self.film_frame, ROTATION_FLIP[self.rotation])
        if self.film_level is not None and self.chk_level.isChecked():
            out = draw_level(out, self.film_level, ROTATION_FLIP[self.rotation])
        rect, colour = self.base_frame()
        if rect is not None:
            out = draw_spot(out, self.rect_to_display(rect), colour)
        rect, colour = self.focus_frame()
        return draw_focus(out, self.rect_to_display(rect), colour) if rect is not None else out

    # ------------------------------------------------------------------ auto exposure
    def auto_expose(self):
        """Test shots until the clearest film sits at auto_exposure.TARGET of the sensor's range; only the
        shutter speed is changed."""
        folder = self.destination()
        _box, name = self.setting_boxes.get("Shutter", (None, ""))
        if folder is None or not self.connected or not name:
            return
        test_dir = Path(folder) / ".smneg" / "exposure"

        def work():
            test_dir.mkdir(parents=True, exist_ok=True)
            first = last = None
            for shot in range(auto_exposure.MAX_SHOTS):
                setting = self.camera.get_config(name)
                if setting.readonly or auto_exposure.parse_shutter(setting.current) is None:
                    raise TetherError(f"the shutter speed ({setting.current or 'none'}) cannot be set: "
                                      "put the camera on M")
                first = first or setting.current
                files = self.camera.capture(test_dir, f"exposure_test_{shot + 1}")
                raws = [f for f in files if Path(f).suffix.lower() in RAW_EXTENSIONS]
                try:
                    if not raws:
                        raise TetherError("the test shot is not a RAW: set the camera's quality to RAW")
                    try:
                        level, clipped = auto_exposure.measure_raw(str(raws[0]))
                    except ValueError as error:
                        raise TetherError(str(error))
                finally:
                    for file in files:
                        Path(file).unlink(missing_ok=True)
                chosen, check = auto_exposure.next_shutter(setting.current, setting.choices, level, clipped)
                last = (setting.current, level, clipped)
                if chosen == setting.current:
                    return first, chosen, last, shot + 1
                self.camera.set_config(name, chosen)
                if not check:
                    return first, chosen, last, shot + 1
            return first, self.camera.get_config(name).current, last, auto_exposure.MAX_SHOTS

        def done(result, error):
            if error:
                self.lbl_status.problem(f"Auto exposure: {error}")
                self.refresh_main_settings()
                return
            first, chosen, (measured_at, level, clipped), shots = result
            over = clipped > auto_exposure.CLIPPED_SHARE or level >= auto_exposure.CLIPPED
            if over:
                text = (f"Auto exposure: still clipped at {measured_at}, the shortest time tried. "
                        "Close the aperture, lower the ISO or dim the light.")
            else:
                # what the chosen speed gives: the sensor is linear, so the level follows the time
                reached = level * 2 ** auto_exposure.stops(measured_at, chosen)
                change = auto_exposure.stops(first, chosen)
                text = (f"Auto exposure: shutter {first} → {chosen} ({change:+.1f} stops)" if chosen != first
                        else f"Auto exposure: {chosen} is already right")
                text += f", clearest film at {reached * 100:.0f} % of the sensor's range"
                if reached < auto_exposure.TARGET * 0.8:
                    text += " (the longest time the camera offers: open the aperture or raise the light for more)"
                text += f". {shots} test shot{'s' if shots > 1 else ''}."
            self.lbl_status.setText(text)
            self.refresh_main_settings()
        self.run(work, done, "Auto exposure: test shot…")

    # ------------------------------------------------------------------ Positive as the editor shows it
    def camera_key(self) -> str:
        return self.lbl_camera.text() if self.connected else ""

    def load_live_relation(self):
        """The live view -> RAW relation found for this camera in an earlier session."""
        key = self.camera_key()
        if key == self._relation_key:
            return
        self._relation_key = key
        relation = None
        try:
            relation = json.loads(self.settings.value("tether/live_relations", "{}", type=str)).get(key)
        except (TypeError, ValueError):
            pass
        ok = isinstance(relation, dict) and len(relation.get("matrix", ())) == 3 and len(relation.get("offset", ())) == 3
        self.positive.relation = relation if ok and key else None

    def remember_live_frame(self):
        """SHOOT was pressed: keep the live frame, to compare it with the RAW when it comes in."""
        if not self.chk_live.isChecked() or self.zoomed or self.digital_zoom:
            return
        import cv2
        bgr = cv2.imread(str(self.preview_dir / "live.jpg"), cv2.IMREAD_COLOR)
        if bgr is not None:
            self.shot_live.append((time.monotonic(), cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)))

    def match_live_view(self, raw_values) -> bool:
        """A shot came in (its decoded values): find what takes the live view to the RAW, so the Positive live
        view can be drawn by the editor's engine. True when a relation was found."""
        while self.shot_live and time.monotonic() - self.shot_live[0][0] > 120:
            self.shot_live.popleft()
        if not self.shot_live:
            return False
        from .live_positive import fit_live_to_raw
        _when, frame = self.shot_live.popleft()
        relation = fit_live_to_raw(self.positive.flatten(frame), raw_values)
        if relation is None:
            return False
        first = self.positive.relation is None
        self.positive.relation = relation
        key = self.camera_key()
        if key:
            try:
                stored = json.loads(self.settings.value("tether/live_relations", "{}", type=str))
            except (TypeError, ValueError):
                stored = {}
            stored[key] = relation
            self.settings.setValue("tether/live_relations", json.dumps(stored))
            self._relation_key = key
        if first:
            self.lbl_status.setText("Positive live view now matches the editor.")
        return True

    # ------------------------------------------------------------------ film frame
    def toggle_frame(self, on):
        self.settings.setValue("tether/frame", on)
        self.steady_frame.reset()
        self.film_frame = None
        self.redraw_live()

    def toggle_level(self, on):
        self.settings.setValue("tether/level", on)
        self.steady_level.reset()
        self.film_level = None
        self.redraw_live()

    def find_film_frame(self, path):
        """Look for the film frame in the camera's picture (whole frame only: not while it is magnified), and
        with Level on measure how square the camera is to it."""
        want_frame, want_level = self.chk_frame.isChecked(), self.chk_level.isChecked()
        if not want_frame and not want_level:
            return
        if self.zoomed or self.digital_zoom:
            self.steady_frame.reset()
            self.steady_level.reset()
            self.film_frame = self.film_level = None
            return
        import cv2
        if want_level:
            # the level is read on the whole live-view picture: every pixel of an edge counts
            whole = cv2.imread(str(path), cv2.IMREAD_COLOR)
            found = frame_finder.find(whole) if whole is not None else None
            measured = frame_finder.measure_level(whole, found) if found is not None and not found.cut() else None
            self.film_level = self.steady_level(measured)
        else:
            bgr = cv2.imread(str(path), cv2.IMREAD_REDUCED_COLOR_2)
            found = frame_finder.find(bgr) if bgr is not None else None
        if want_frame:
            self.film_frame = self.steady_frame(found)

    # ------------------------------------------------------------------ rotation
    def rotate_live(self):
        self.rotation = ROTATIONS[(ROTATIONS.index(self.rotation) + 1) % len(ROTATIONS)]
        self.settings.setValue("tether/rotation", self.rotation)
        self.update_rotate_button()
        self.last_frame = None              # the next frame is drawn turned
        if self.chk_live.isChecked() and self.connected:
            self.live_timer.start(0)

    def update_rotate_button(self):
        self.btn_rotate.setText(f"⟳ {self.rotation}°")

    def to_camera(self, x, y):
        """A point of the picture shown (0..1) in the camera's frame."""
        return flip_point(x, y, ROTATION_FLIP[(360 - self.rotation) % 360])

    def rect_to_camera(self, rect):
        (ax, ay), (bx, by) = self.to_camera(rect[0], rect[1]), self.to_camera(rect[2], rect[3])
        return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)

    def rect_to_display(self, rect):
        """A box (x, y, w, h) of the camera's frame, in the picture shown."""
        flip = ROTATION_FLIP[self.rotation]
        (ax, ay), (bx, by) = flip_point(rect[0], rect[1], flip), flip_point(rect[0] + rect[2], rect[1] + rect[3], flip)
        return min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay)

    def refresh_main_settings(self):
        """Read the five main settings again: what is settable changes with the camera's mode (shutter speed
        only in M and S), and the camera itself may have changed a value."""
        if not self.connected:
            return
        if self.busy:
            self.settings_timer.start()
            return

        def work():
            return {label: self.camera.find_setting(names) for label, names in SETTINGS}

        def done(values, error):
            if error or not values:
                return
            for label, value in values.items():
                self._fill_setting(label, value)
            self.poll_info(full=True)
        self.run(work, done)

    # ------------------------------------------------------------------ saved setups
    def _all_presets(self) -> dict:
        try:
            saved = json.loads(self.settings.value("tether/presets", "{}", type=str) or "{}")
        except ValueError:
            saved = {}
        return saved if isinstance(saved, dict) else {}

    def presets(self) -> dict:
        """This camera model's setups: {name: {label: [setting name, value]}}."""
        mine = self._all_presets().get(self.camera_model or "", {})
        return mine if isinstance(mine, dict) else {}

    def _store_presets(self, mine: dict):
        saved = self._all_presets()
        saved[self.camera_model or ""] = mine
        self.settings.setValue("tether/presets", json.dumps(saved))

    def fill_presets(self, select=None):
        names = sorted(self.presets(), key=lambda n: ({NEGATIVES: 0, FLAT: 1}.get(n, 2), n.lower()))
        current = select or self.preset_box.currentText()
        self.preset_box.blockSignals(True)
        self.preset_box.clear()
        self.preset_box.addItems(names)
        if current in names:
            self.preset_box.setCurrentText(current)
        self.preset_box.blockSignals(False)
        self.update_state()

    def current_settings(self) -> dict:
        """The settable main settings as the window shows them: {label: [setting name, value]}."""
        out = {}
        for label, (box, name) in self.setting_boxes.items():
            value = box.currentText()
            if name and value and value != "—":
                out[label] = [name, value]
        return out

    @staticmethod
    def describe(values: dict) -> str:
        parts = [values[label][1] if label != "Aperture" else f"f/{values[label][1]}"
                 for label in ("ISO", "Shutter", "Aperture", "Quality") if label in values]
        if "ISO" in values:
            parts[0] = f"ISO {parts[0]}"
        return " · ".join(parts)

    def save_preset(self, name=None):
        values = self.current_settings()
        if not values:
            self.lbl_status.setText("Nothing to save: connect the camera first.")
            return
        if name is None:
            choices = list(dict.fromkeys([NEGATIVES, FLAT, *self.presets()]))
            current = self.preset_box.currentText() or NEGATIVES
            name, ok = QInputDialog.getItem(self, "Save camera settings",
                                            f"Save {self.describe(values)} as:", choices,
                                            choices.index(current) if current in choices else 0, True)
            if not ok or not name.strip():
                return
        name = name.strip()
        mine = self.presets()
        mine[name] = values
        self._store_presets(mine)
        self.fill_presets(select=name)
        self.lbl_status.setText(f"Saved \"{name}\": {self.describe(values)}")

    def delete_preset(self):
        name = self.preset_box.currentText()
        mine = self.presets()
        if name in mine:
            del mine[name]
            self._store_presets(mine)
            self.fill_presets()
            self.lbl_status.setText(f"Forgot \"{name}\".")

    def set_values(self, values: dict) -> list:
        """On the camera thread: set the saved settings, shutter last. Returns what the camera refused."""
        refused = []
        for label in PRESET_ORDER:
            if label not in values:
                continue
            name, value = values[label]
            try:
                self.camera.set_config(name, value)
            except TetherError as error:
                refused.append(f"{label} {value} ({error})")
        return refused

    def apply_preset(self, name):
        values = self.presets().get(name)
        if not values or not self.connected:
            return

        def done(refused, error):
            if error:
                self.lbl_status.setText(f"\"{name}\" not applied: {error}")
            elif refused:
                self.lbl_status.setText(f"\"{name}\" applied, except: " + "; ".join(refused))
            else:
                self.lbl_status.setText(f"\"{name}\": {self.describe(values)}")
            self.refresh_main_settings()
        self.run(lambda: self.set_values(values), done, f"Setting \"{name}\"…")

    def differs(self, values: dict) -> bool:
        """Is the camera on other settings than ``values`` (labels both have)?"""
        now = self.current_settings()
        return any(label in now and now[label][1] != value for label, (_name, value) in values.items())

    def open_all_settings(self):
        if not self.connected:
            return
        self.run(self.camera.list_settings, self._show_all_settings, "Reading the camera's settings…")

    def _show_all_settings(self, values, error):
        if error:
            self.lbl_status.setText(f"Settings not read: {error}")
            return
        self.lbl_status.setText(f"{len(values)} settings")
        dialog = AllSettingsDialog(self, values)
        dialog.exec()
        self.refresh_main_settings()

    def write_setting(self, name, value, done):
        """Set one setting from the All settings window; ``done(ConfigValue | None, error)``."""
        def work():
            self.camera.set_config(name, value)
            return self.camera.get_config(name)
        self.run(work, done, f"{name}: {value}…")

    def change_setting(self, label: str):
        box, name = self.setting_boxes[label]
        if not name or not self.connected:
            return
        text = box.currentText()

        def work():
            self.camera.set_config(name, text)
            return self.camera.get_config(name)
        self.run(work, lambda value, error: self._setting_changed(label, value, error), f"{label}: {text}…")

    def _setting_changed(self, label, value, error):
        if error:
            self.lbl_status.setText(f"{label} not changed: {error}")
            return
        self._fill_setting(label, value)
        self.lbl_status.setText(f"{label}: {value.current}")
        self.settings_timer.start()        # e.g. exposure mode changes what shutter speed allows

    # ------------------------------------------------------------------ live view
    def toggle_live(self, on: bool):
        self.zoomed = False
        self.digital_zoom = None
        self.positive.reset()
        if on:
            self.request_live_frame()
        else:
            self.live_timer.stop()
            self.focus_mark = None
            self.live_geometry = None
            self.live.setPixmap(QPixmap())
            self.live.setText("Live view is off")

    def live_interval(self) -> int:
        return getattr(self.camera, "live_interval_ms", LIVE_INTERVAL_MS)

    def request_live_frame(self):
        if not (self.chk_live.isChecked() and self.connected) or self.busy or self.shooting or self.live_pending:
            if self.chk_live.isChecked():
                self.live_timer.start(self.live_interval())
            return
        target = self.preview_dir / "live.jpg"
        self.run_live(lambda: self.camera.preview(target), self._live_frame)

    def _live_frame(self, path, error):
        if error:
            self.chk_live.setChecked(False)
            self.lbl_status.problem(f"Live view stopped: {error}")
            return
        pix = self.live_pixmap(path)
        self.find_film_frame(path)
        self.live_geometry = getattr(self.camera, "live_info", None)
        if not pix.isNull():
            self.last_frame = pix.scaled(self.live.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
            self.live.setPixmap(self.decorate(self.last_frame))
        if self.chk_live.isChecked():
            self.live_timer.start(self.live_interval())

    def redraw_live(self):
        """Grid or rulers changed: draw them on the frame now (live view may be paused)."""
        if self.last_frame is not None and self.chk_live.isChecked():
            self.live.setPixmap(self.decorate(self.last_frame))

    # ------------------------------------------------------------------ camera info
    def toggle_info(self, on):
        self.settings.setValue("tether/info", on)
        self.info_bar.setVisible(on)
        if on and self.connected:
            self.poll_info(full=True)

    def poll_info(self, full=False):
        """Read what the camera reports: everything (on connect, after a change) or only what moves by itself
        (meter, level, battery, shots left): a fraction of a second, so live view keeps running."""
        if not (self.connected and self.chk_info.isChecked() and hasattr(self.camera, "info")):
            self.info_timer.stop()
            return
        if not self.info_timer.isActive():
            self.info_timer.start()
        if self.info_pending or self.busy:
            return
        self.info_pending = True
        keys = None if full or not self.info else QUICK_INFO

        def done(values, error):
            self.info_pending = False
            if error or not values:
                return
            self.info.update(values)
            self.update_info_bar()
        self.run_quiet(lambda: self.camera.info(keys), done)

    def update_info_bar(self):
        self.info_bar.setText(format_info(self.info, {label: box.currentText()
                                                      for label, (box, _name) in self.setting_boxes.items()})
                              if self.connected else "")

    def live_pixmap(self, path) -> QPixmap:
        """The frame as it is shown: as a positive, digitally magnified (drivers without camera zoom), with focus
        peaking, and turned (Rotate), in that order (the positive is measured on the whole frame)."""
        if not self.chk_peaking.isChecked() and not self.digital_zoom and not self.chk_positive.isChecked():
            pix = QPixmap(str(path))
            return pix.transformed(QTransform().rotate(self.rotation)) if self.rotation and not pix.isNull() else pix
        import cv2
        bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if bgr is None:
            return QPixmap()
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        if self.chk_positive.isChecked():
            self.sync_live_flat()
            # while the camera magnifies, keep the whole frame's measurement (a small region would re-measure it)
            self.positive.frozen = self.zoomed and getattr(self.camera, "camera_zoom", False)
            rgb = self.positive(rgb)
        if self.digital_zoom:
            x, y, factor = self.digital_zoom
            h, w = rgb.shape[:2]
            cw, ch = max(8, int(w / factor)), max(8, int(h / factor))
            left = min(max(int(x * w - cw / 2), 0), w - cw)
            top = min(max(int(y * h - ch / 2), 0), h - ch)
            rgb = cv2.resize(np.ascontiguousarray(rgb[top:top + ch, left:left + cw]), (w, h),
                             interpolation=cv2.INTER_NEAREST)
        if self.chk_peaking.isChecked():
            rgb = peaking.apply_peaking(rgb, self.peaking_colour.currentText(), self.peaking_level.currentText())
        if self.rotation:
            rgb = np.rot90(rgb, k=-self.rotation // 90)          # clockwise
        rgb = np.ascontiguousarray(rgb)
        h, w = rgb.shape[:2]
        image = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        return QPixmap.fromImage(image)

    # ------------------------------------------------------------------ shoot
    def shoot(self):
        folder = self.destination()
        if not self.connected or folder is None:
            return
        if self.busy:
            # a live-view frame is on its way: shoot right after it
            self.shooting = True
            QTimer.singleShot(100, self.shoot)
            return
        self.shooting = True
        self.remember_live_frame()
        if getattr(self.camera, "fast_shutter", False) and self.events:
            # the press alone: SHOOT is free again as soon as the shutter has fired, the picture comes in behind
            self.run(lambda: self.camera.shoot(Path(folder)), self._pressed, "Shooting…")
            return
        stem = next_frame_name(Path(folder), self.file_prefix())
        self.run(lambda: self.camera.capture(Path(folder), stem), self._shot, f"Shooting {stem}…")

    def _pressed(self, result, error):
        self.shooting = False
        if error:
            self.lbl_status.problem(f"No picture: {error}")
            return
        self.pending_shots.append(time.monotonic())
        self.arrival_timer.start()
        self.lbl_status.setText(self.pending_text("Shot."))
        if self.chk_live.isChecked():
            self.live_timer.start(self.live_interval())

    def pending_text(self, text: str) -> str:
        count = len(self.pending_shots)
        return text + (f" {count} picture{'s' if count != 1 else ''} on the way." if count else "")

    def check_arrivals(self):
        """A picture whose shutter fired has not arrived in time: say so instead of waiting for ever."""
        if self.pending_shots and time.monotonic() - self.pending_shots[0] > ARRIVAL_TIMEOUT_S:
            lost = len(self.pending_shots)
            self.pending_shots.clear()
            self.lbl_status.problem(f"{lost} picture{'s' if lost != 1 else ''} did not arrive from the camera "
                                    "(check the card and the cable). It may still be on the card.")
        if not self.pending_shots:
            self.arrival_timer.stop()

    def _shot(self, files, error):
        self.shooting = False
        if error:
            self.lbl_status.problem(f"No picture: {error}")
            return
        self.lbl_status.setText(f"Saved {', '.join(f.name for f in files)}" + shot_timing_text(
            getattr(self.camera, "last_timing", None), files))
        self.captured.emit(list(files))
        self.update_next_name()
        if self.chk_live.isChecked():
            self.live_timer.start(self.live_interval())

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.btn_shoot.isEnabled():
            self.shoot()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        # Watch keeps running with the window closed: shots taken on the camera keep coming in.
        self.chk_live.setChecked(False)
        self.save_prefix()
        self.settings.setValue("tether/geometry", self.saveGeometry())
        super().closeEvent(event)

    def shutdown(self):
        self.closed = True
        for timer in (self.live_timer, self.info_timer, self.settings_timer, self.watch_timer, self.arrival_timer,
                      self.sweep_timer):
            timer.stop()
        self.live_timer.stop()
        if not self.events:
            self.stop_watch()
        self.worker.shutdown(wait=False, cancel_futures=True)
        if hasattr(self.camera, "close"):
            self.camera.close()          # the helper closes the camera and exits


