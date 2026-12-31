# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
from __future__ import annotations

import copy
import dataclasses
from collections import OrderedDict
import os
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional

import cv2
import numpy as np
from rawpy import LibRawError
from PySide6.QtCore import QPointF, QProcess, QThread, QTimer, Qt, QSize
from PySide6.QtGui import QCursor, QFont, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
    QLabel,
    QMainWindow, QMenu,
    QMessageBox, QProgressDialog, QPushButton, QSizePolicy, QSlider, QStackedWidget, QVBoxLayout, QWidget
)

from .settings import app_settings
from .camera_reference import camera_differences, read_camera_reference
from .capture import SHOOT_SHORTCUT
from .crop import ManualCropDialog, apply_crop, straighten_image
from . import film_profile as fp
from . import cineon, colour, paper, preview_cache
from . import tone_curve as tone_adjust      # (engine.tone_curve is the Classic engine's profile curve)
from . import scientific as sc
from .gpu import GpuRenderer
from .tone_dialog import ToneDialog
from .engine import OfficialFilmEngine, decode_negative, source_max_edge, tone_curve
from .toolbar import (ACCENTS, CONTROL_HEIGHT, ICON, MODE_TEXT, PRIMARIES, SPACE_M, SPACE_S, SPACE_XS, TEXT,
                      TEXT_QUIET, TRAILING, Choice, FittedButton, FittedLabel, FlowLayout, MenuButton, action_font,
                      bar_icon, bar_style, button_style, field, field_style, label_width, plain, separator,
                      setting_font, switch_icon, together)
from .toolbar import group as bar_group
from .flat_field import RAW_EXTENSIONS
from .export import SessionInfoDialog
from .help import ShortcutsDialog
from .update_ui import UpdateFlow
from .models import FrameItem
from .session import (
    EDIT_FIELDS, ENGINES, FRAME_FIELDS, METERS, create_session_folder, list_backups, load_session, project_path,
    read_project, restore_backup, save_session, write_project,
)
from .zoom import ZoomDialog
from . import projects
from .project_library import ProjectsDialog
from .tether_panel import CameraWindow
from .views import EnlargedView, FrameCard, mark_passed
from .window_pickers import PickersPart
from .window_film import FilmPart
from .window_lut import LutPart
from .window_flat_field import FlatFieldPart
from .window_import import ImportPart
from .window_export import ExportPart
from .window_frame_edit import FrameEditPart
from .window_common import _DEFAULT, SUPPORTED_EXTS

ENGINE_LABELS = {"scientific": "Scientific", "classic": "Classic"}


class SMnegWindow(FrameEditPart, ExportPart, ImportPart, FlatFieldPart, LutPart, FilmPart, PickersPart, QMainWindow):
    PAGE_SIZE = 6
    RESTORE_WORKERS = max(2, min(4, (os.cpu_count() or 2) // 2))     # RAW previews decoded at the same time

    def __init__(self):
        super().__init__()
        self.setWindowTitle("SMneg | Film Negative Inversion")
        self.resize(1380, 890)
        self.setStyleSheet("background-color: #1A1C1E; color: #FFFFFF;")

        self.items: List[FrameItem] = []
        self.current_idx = 0
        self.current_page = 0
        self.copied_settings: Optional[dict] = None
        self.held_settings: Optional[dict] = None
        self.undo_stack: list = []
        self.redo_stack: list = []
        self.last_edit = None

        self.session_folder = None
        self.camera_reference = {}
        self.session_info = {}
        self.session_timer = QTimer(self)
        self.session_timer.setSingleShot(True)
        self.session_timer.setInterval(700)
        self.session_timer.timeout.connect(self.persist_project)
        self.hot_folder = None
        self.failed_imports = set()
        self.hot_timer = QTimer(self)
        self.hot_timer.setInterval(2000)
        self.hot_timer.timeout.connect(self.import_hot_folder)
        self.flat_path = None
        self.flat_gain = None
        self.opening_tether = False
        self.capture_process = QProcess(self)
        self.capture_process.finished.connect(self.capture_finished)
        self.capture_process.errorOccurred.connect(self.capture_process_error)
        self.zoom_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="smneg-zoom")
        self.zoom_item = None
        self.zoom_base = None
        self.zoom_cache = None
        self.zoom_future = None
        self.zoom_version = 0
        self.zoom_timer = QTimer(self)
        self.zoom_timer.setInterval(60)
        self.zoom_timer.timeout.connect(self.poll_zoom_job)
        self.zoom_refresh_timer = QTimer(self)
        self.zoom_refresh_timer.setSingleShot(True)
        self.zoom_refresh_timer.setInterval(250)
        self.zoom_refresh_timer.timeout.connect(self.start_zoom_job)
        self.restoring_frames = False
        self.unread_frames = []              # (place, frame) in the session but not readable here: saved as they were
        self.camera_window = None
        self.flat_job = None                 # a flat field change in progress (set_flat_field)
        self.flat_timer = QTimer(self)
        self.flat_timer.setInterval(30)
        self.flat_timer.timeout.connect(self.advance_flat_job)
        # shots from the Camera window, decoding in the background: (path, engine, project folder, future)
        self.tether_imports = deque()
        self.tether_import_timer = QTimer(self)
        self.tether_import_timer.setInterval(30)
        self.tether_import_timer.timeout.connect(self.finish_tether_imports)
        self._cover_key = None
        engine = app_settings().value("engine", "scientific", type=str)
        self.engine = engine if engine in ENGINES else "scientific"
        self._roll_cache = None
        self._log_cache = OrderedDict()
        self.gpu = GpuRenderer()             # the Scientific engine on the graphics processor (window's thread)
        self.zoom_gpu = None                 # the same for the zoom worker's thread (its own OpenGL context)
        self._card_signatures = {}           # grid slot -> what its card shows (refresh_grid redraws on change)
        self._thumb_cache = {}               # id(item) -> (preview, size, reduced preview) for the grid
        self.camera_profile = None          # scientific.CameraProfile (camera + light, from an IT8 target)
        self.film_profile = None            # film_profile.FilmProfile (film + rig, from a chart shot on the film)
        self.updates = UpdateFlow(self)     # new versions: looked for when SMneg opens (app.main), never in tests
        self.film_profile_path = ""
        self.chart_points = []
        meter = app_settings().value("meter", "frame", type=str)
        self.meter = meter if meter in METERS else "frame"     # how much Auto print follows each frame
        # A project can hold several rolls of film, scanned one after the other. Each frame knows its roll
        # (FrameItem.roll), and each roll has its own film base reference and colour model:
        #   roll_bases[n] = {"base": linear RGB of the clear film, "files": the scans it was measured on,
        #                    "rect": where on them (picked in the Camera window; None = their centre),
        #                    "flat": the flat field it was measured through (flat_tag),
        #                    "live": the same film base on the live view (for the Positive preview), or None}
        self.roll_bases = {}
        self.current_roll = 0                # the roll the next frames join
        self.camera_profile_path = ""
        self._camera_matrix = None
        self._live_look = {"params": None, "roll": None, "count": 0}      # the Positive live view (render_live)
        self.restore_worker = ThreadPoolExecutor(max_workers=self.RESTORE_WORKERS, thread_name_prefix="smneg-restore")
        self.init_ui()
        QTimer.singleShot(50, self.restore_startup)

    def init_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        def tip(button, text):
            button.setToolTip(text)
            return button

        # Top Bar
        top_bar = QFrame()
        top_bar.setObjectName("bar")
        top_bar.setStyleSheet(bar_style())
        header = QHBoxLayout(top_bar)
        header.setContentsMargins(SPACE_M, SPACE_S, SPACE_S, SPACE_S)
        header.setSpacing(SPACE_S)
        tbl = header

        brand = QLabel("SMneg")
        brand.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        brand.setStyleSheet("color: #00E5FF;")
        tbl.addWidget(brand)

        self.lbl_batch_indicator = QLabel("Batch 1 (Frames 1-6)")
        self.lbl_batch_indicator.setFont(setting_font())
        self.lbl_batch_indicator.setStyleSheet("color: #FFB300; margin-left: 8px;")
        tbl.addWidget(self.lbl_batch_indicator)

        # the header's buttons wrap onto another line, to the right, when the window is narrow
        tools = plain()
        tbl = FlowLayout(tools, spacing=SPACE_S, line_spacing=SPACE_S, align=Qt.AlignmentFlag.AlignRight)
        header.addWidget(tools, 1)

        self.lbl_count = QLabel("0 Frames")
        self.lbl_count.setFont(setting_font())
        self.lbl_count.setStyleSheet("background: #12332C; color: #7FD9B0; padding: 4px 8px; border-radius: 4px;")
        tbl.addWidget(self.lbl_count)

        self.lbl_feed = QLabel("Semi Mode")
        self.lbl_feed.setFont(setting_font())
        self.lbl_feed.setStyleSheet("background: #23272C; color: #AEB7BE; padding: 4px 8px; border-radius: 4px;")
        tbl.addWidget(self.lbl_feed)

        tip(self.make_btn(tbl, "Select Roll Folder", self.select_roll_folder, "#37474F"),
            "Open a folder of scans as a roll")
        self.btn_projects = self.make_btn(tbl, "Projects [⇧⌘O]", self.open_projects, "#00838F")
        self.btn_session = self.make_btn(tbl, "New Project", self.new_session, "#37474F")
        self.btn_session_info = self.make_btn(tbl, "Project Info", self.edit_session_info, "#37474F")
        self.btn_backups = tip(self.make_btn(tbl, "Backups", self.restore_project_backup, "#37474F", icon="open"),
                               "Go back to an earlier state of this project: every frame's crop, colour and tone,\n"
                               "the rolls and their film bases, as they were saved. SMneg keeps a copy every few\n"
                               "minutes of work and before a save that drops many frames. The scans themselves are\n"
                               "never touched.")
        self.btn_hot_folder = MenuButton("Hot Folder")
        self.btn_hot_folder.setFont(action_font())
        self.btn_hot_folder.setStyleSheet(button_style("menu"))
        self.btn_hot_folder.setFixedHeight(CONTROL_HEIGHT)
        self.btn_hot_folder.setToolTip("Bring in the scans as they arrive in a folder")
        hot_menu = QMenu(self.btn_hot_folder)
        hot_menu.addAction("Choose Nikon folder…", self.choose_hot_folder)
        self.watch_session_action = hot_menu.addAction("Watch the session folder", self.watch_session_folder)
        self.watch_session_action.setEnabled(False)
        self.stop_hot_action = hot_menu.addAction("Stop watching", self.stop_hot_folder)
        self.stop_hot_action.setEnabled(False)
        self.btn_hot_folder.setMenu(hot_menu)
        tbl.addWidget(self.btn_hot_folder)
        self.btn_capture = self.make_btn(tbl, "Capture [⌘↩]", self.capture_image, "#37474F")
        if sys.platform == "darwin":
            self.btn_capture.setToolTip(f"NX Tether · Shoot shortcut {SHOOT_SHORTCUT}")
        else:
            self.btn_capture.setEnabled(False)
            self.btn_capture.setToolTip("Nikon NX Tether capture is only available on macOS.")

        self.btn_camera = self.make_btn(tbl, "Camera [⇧⌘K]", self.open_camera, "#C62828")
        self.btn_camera.setToolTip("Direct camera control (gPhoto2): settings, live view, shoot into the project.")
        self.make_btn(tbl, "Zoom [Z]", self.open_zoom, "#37474F").setToolTip("The frame at 100 % (Z)")
        self.btn_flat = self.make_btn(tbl, "Flat Field", self.choose_flat_field, "#37474F")
        tip(self.make_btn(tbl, "Original [O]", self.open_original, "#37474F"),
            "The scan as it is, before the inversion (O)")
        self.make_btn(tbl, "Keys [F1]", self.show_shortcuts, "#37474F").setToolTip("Every keyboard shortcut (F1)")

        layout.addWidget(top_bar)
        QShortcut(QKeySequence("Ctrl+Shift+O"), self, activated=self.open_projects)
        QShortcut(QKeySequence("Ctrl+Shift+K"), self, activated=self.open_camera)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):     # ⌘↩ shoots from anywhere in SMneg
            QShortcut(QKeySequence(keys), self, activated=self.capture_image)

        # QStackedWidget
        self.stack = QStackedWidget()

        # Grid view (6 frames)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(8)
        self.cards: List[FrameCard] = []
        for i in range(self.PAGE_SIZE):
            card = FrameCard(i)
            card.clicked.connect(self.on_frame_click)
            card.doubleClicked.connect(self.switch_to_large_view)
            self.cards.append(card)
            self.grid.addWidget(card, i // 3, i % 3)
        self.stack.addWidget(self.grid_host)

        # Enlarged View
        self.large_preview = EnlargedView()
        self.large_preview.doubleClicked.connect(self.switch_to_grid_view)
        self.large_preview.canvas.zoomStarted.connect(self.begin_zoom)
        self.large_preview.canvas.zoomEnded.connect(self.end_zoom)
        self.large_preview.canvas.pointPicked.connect(self.on_point_picked)
        self.pick_kind = None
        self.stack.addWidget(self.large_preview)

        layout.addWidget(self.stack, stretch=1)

        self.lbl_info = FittedLabel("")          # one line that grows with every setting: it never widens the window
        self.lbl_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.lbl_info.setFont(QFont("Menlo", 9))
        self.lbl_info.setStyleSheet("color: #9AA5AB; background: #121415; padding: 4px 10px; border-radius: 3px;")
        layout.addWidget(self.lbl_info)

        # ------------------------------------------------------------------ the bar of controls (toolbar.py)
        # Three groups (printer lights, density and tone, frame) that stay together in the middle of a wide
        # window and go onto more lines, whole, when the window is narrow: no button is ever squeezed.
        def row(*widgets):
            line = QHBoxLayout()
            line.setSpacing(SPACE_S)
            for widget in widgets:
                line.addWidget(widget)
            return line

        self.keypad = QFrame()
        self.keypad.setObjectName("bar")
        self.keypad.setStyleSheet(bar_style())
        groups = FlowLayout(self.keypad, spacing=SPACE_M, line_spacing=SPACE_M, align=Qt.AlignmentFlag.AlignHCenter)
        groups.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S + SPACE_XS)

        # the six lights as on the keyboard: Q W E add cyan, magenta, yellow; A S D, under them, take them off
        lights = (("+C [Q]", "C", 1, "#006064", "More cyan in the print (less red)"),
                  ("+M [W]", "M", 1, "#880E4F", "More magenta in the print (less green)"),
                  ("+Y [E]", "Y", 1, "#F57F17", "More yellow in the print (less blue)"),
                  ("-C (+R) [A]", "C", -1, "#BF360C", "Less cyan in the print (more red)"),
                  ("-M (+G) [S]", "M", -1, "#1B5E20", "Less magenta in the print (more green)"),
                  ("-Y (+B) [D]", "Y", -1, "#0D47A1", "Less yellow in the print (more blue)"))
        cmy_grid = QGridLayout()
        cmy_grid.setHorizontalSpacing(SPACE_S)
        cmy_grid.setVerticalSpacing(SPACE_S)
        for place, (text, channel, step, tint, what) in enumerate(lights):
            button = self.make_btn(None, text, lambda _=False, c=channel, d=step: self.adjust_color(c, d), tint)
            cmy_grid.addWidget(tip(button, what + ": one printer point"), place // 3, place % 3)
        cmy_grid.addWidget(tip(self.make_btn(None, "Reset Color", self.clear_color, "#424242"),
                               "Cyan, magenta and yellow of this frame back to 0"), 0, 3)
        groups.addWidget(bar_group("PRINTER LIGHTS", cmy_grid))
        groups.addWidget(separator())

        self.btn_auto_print = self.make_btn(None, "Auto Print [L]", self.toggle_auto_print, "#00695C", switch=True)
        self.btn_auto_print.setToolTip(
            "Scientific engine: automatic print exposure and contrast for each frame, the same for the three\n"
            "channels (greys stay grey). Off: the flat master (scene contrast 1:1).")
        density_row = row(
            tip(self.make_btn(None, "-3D", lambda: self.adjust_density(-3), "#546E7A"), "Darker by 3 density points"),
            tip(self.make_btn(None, "-1D [↓]", lambda: self.adjust_density(-1), "#455A64"), "Darker by 1 density point"),
            tip(self.make_btn(None, "0", self.clear_density, "#424242"), "Density of this frame back to 0"),
            tip(self.make_btn(None, "+1D [↑]", lambda: self.adjust_density(1), "#37474F"), "Lighter by 1 density point"),
            tip(self.make_btn(None, "+3D", lambda: self.adjust_density(3), "#263238"), "Lighter by 3 density points"),
            self.btn_auto_print)
        density_row.addStretch()

        self.tone_profile = Choice()
        self.tone_profile.setFont(setting_font())
        self.tone_profile.addItems(list(sc.PROFILES))        # Natural, Flat, S Curve, Print, Cineon
        self.tone_profile.setStyleSheet(field_style())
        self.tone_profile.fit(96)                            # as wide as its longest profile's name
        self.tone_profile.setToolTip("Tone profile of this frame (T)")
        self.tone_profile.activated.connect(self.change_tone_profile)
        self.btn_curve = self.make_btn(None, "Curve [U]", self.open_tone_dialog, "#37474F", icon="open")
        self.btn_curve.setToolTip("Opens the tone editor: shadows, highlights, a free curve, colour by tone range (U).")
        # the LUT's name shows whole when the row has room for it (the row grows with it, up to a limit); only a
        # longer name is cut, and the tooltip then has all of it
        self.btn_lut = FittedButton("LUT: None")
        self.btn_lut.setFont(setting_font())
        self.btn_lut.setStyleSheet(button_style("field"))
        self.btn_lut.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_lut.clicked.connect(self.open_lut_menu)
        self.cineon_cube = None             # the 3D LUT of the Cineon tone profile (cineon.Cube), or None
        self.cineon_path = ""
        self.cineon_strength = 100          # how much of the LUT is in the picture, in percent
        self.restore_lut()
        tone_field = field("TONE", self.tone_profile)
        groups.addWidget(bar_group("DENSITY  ·  TONE", density_row, row(tone_field, self.btn_curve, self.btn_lut)))
        groups.addWidget(separator())

        self.btn_hold = self.make_btn(None, "Hold [H]", self.toggle_hold, "#E65100", switch=("#F58A2A", "#14100A"))
        self.btn_hold.setToolTip("On: this frame's settings are given to every frame after it, and to new ones (H).")
        self.btn_pass = self.make_btn(None, "Pass [P]", self.toggle_pass, "#B71C1C", switch=("#E5484D", "#FFFFFF"))
        self.btn_pass.setToolTip("On: this frame is passed over, it is left out of the export (P).")
        self.btn_undo = self.make_btn(None, "Undo [⌘Z]", self.undo, "#455A64", quiet=True, icon="undo")
        self.btn_redo = self.make_btn(None, "Redo [⇧⌘Z]", self.redo, "#455A64", quiet=True, icon="redo")
        groups.addWidget(bar_group(
            "FRAME",
            row(tip(self.make_btn(None, "Rotate [←/→]", self.rotate_cw, "#37474F", icon="rotate"),
                    "Turn this frame a quarter turn (→ clockwise, ← the other way)"),
                tip(self.make_btn(None, "Auto Rotate [J]", self.auto_rotate_frames, "#37474F"),
                    "Turn every frame of the project upright, where SMneg is sure of the sky (J)"),
                tip(self.make_btn(None, "Auto Crop [⇧C]", self.auto_crop_frames, "#37474F"),
                    "Crop every frame of the project that has no crop yet to its picture, where SMneg finds\n"
                    "it for sure inside the clear film around it (⇧C or ⇧K). Scientific engine; one undo step.\n"
                    "C crops this frame alone; C again shows the whole scan."),
                tip(self.make_btn(None, "Mirror [M]", self.toggle_mirror, "#37474F", icon="mirror"),
                    "Flip this frame left to right (M)"),
                self.btn_hold, self.btn_pass,
                tip(self.make_btn(None, "Prev 6", self.prev_batch_six, "#37474F", quiet=True, icon="prev"),
                    "The six frames before (⇧⌘←)"),
                tip(self.make_btn(None, "Next 6", self.next_batch_six, "#37474F", quiet=True, icon="next"),
                    "The next six frames (⇧⌘→)")),
            row(self.btn_undo, self.btn_redo,
                tip(self.make_btn(None, "Manual Crop [K]", self.open_manual_crop, "#37474F", icon="open"),
                    "Opens the crop editor for this frame (K)"),
                tip(self.make_btn(None, "Sharpness", self.open_sharpness, "#37474F", icon="open"),
                    "Opens the sharpness setting of this frame"),
                tip(self.make_btn(None, "Reset Frame [R]", self.reset_frame, "#424242"),
                    "Every setting of this frame back to its default: colour, density, tone, crop (R)"),
                tip(self.make_btn(None, "Export Image [⌘E]", self.export_batch, "#00C853", icon="open"),
                    "Opens the export of the frames that are not passed (⌘E)"),
                tip(self.make_btn(None, "Export This Frame", self.export_frame, "#37474F", icon="open"),
                    "Opens the export with this frame alone ticked"),
                tip(self.make_btn(None, "Contact Sheet [⇧⌘E]", self.export_contact_sheet, "#37474F", icon="open"),
                    "The roll's frames as small pictures on one page, as they are graded now: PDF, JPEG\n"
                    "or PNG (⇧⌘E)"))))
        layout.addWidget(self.keypad)

        # ------------------------------------------------------------------ the set-up bar: label and field
        self.engine_box = Choice()
        self.engine_box.setFont(setting_font())
        self.engine_box.setStyleSheet(field_style())
        for key in ENGINES:
            self.engine_box.addItem(ENGINE_LABELS[key], key)
        self.engine_box.setToolTip(
            "Scientific: measured film base, density, roll-level neutral balance, sRGB output.\n"
            "Classic: the original SMneg inversion (per-frame auto levels).")
        self.engine_box.setFixedWidth(self.engine_box.fit(140))
        self.engine_box.activated.connect(self.change_engine)
        self.sync_engine_box()
        # two switches of the same family as HOLD and AUTO PRINT (they were check boxes in the system's red)
        self.chk_gpu = self.make_btn(None, "GPU", None, "#37474F", switch="option")
        self.chk_gpu.setChecked(app_settings().value("render/gpu", True, type=bool))
        self.chk_gpu.setToolTip("Draw the previews of the Scientific engine on the graphics processor: the same\n"
                                "picture as the CPU's, in a few milliseconds. SMneg checks that both agree before\n"
                                "using it and goes back to the CPU by itself if they do not.")
        self.chk_gpu.toggled.connect(self.toggle_gpu)
        self.chk_auto_rotate = self.make_btn(None, "Rotate on import", None, "#37474F", switch="option")
        self.chk_auto_rotate.setChecked(app_settings().value("auto_rotate", True, type=bool))
        self.chk_auto_rotate.setToolTip("Turn new frames upright as they come in (a folder, the hot folder, the camera):\n"
                                        "SMneg looks for clear sky and puts it at the top. Frames without that cue\n"
                                        "(interiors, grey skies) are left as they are. Auto Rotate (J) does the same\n"
                                        "for the frames already in the project.")
        self.chk_auto_rotate.toggled.connect(lambda on: app_settings().setValue("auto_rotate", on))
        self.chk_auto_crop = self.make_btn(None, "Crop on import", None, "#37474F", switch="option")
        self.chk_auto_crop.setChecked(app_settings().value("auto_crop_import", False, type=bool))
        self.chk_auto_crop.setToolTip("Crop new frames to the picture as they come in (a folder, the hot folder, the camera):\n"
                                      "SMneg finds the picture inside the clear film around it (the rebate, the\n"
                                      "perforations, the holder) and crops to it. A frame where the picture cannot be\n"
                                      "told for sure is left whole. Scientific engine; Manual Crop (K) changes or\n"
                                      "removes the crop of a frame.")
        self.chk_auto_crop.toggled.connect(lambda on: app_settings().setValue("auto_crop_import", on))
        self.btn_profile = FittedButton("None")
        self.btn_profile.setFont(setting_font())
        self.btn_profile.setStyleSheet(button_style("field"))
        self.btn_profile.setFixedWidth(170)
        self.btn_profile.setToolTip("Camera profile (IT8): the scanning camera's colour, measured")
        profile_menu = QMenu(self.btn_profile)
        profile_menu.addAction("Load camera profile (IT8 .json)…", self.choose_camera_profile)
        profile_menu.addAction("No camera profile", lambda: self.set_camera_profile(""))
        self.btn_profile.setMenu(profile_menu)
        self.btn_film = FittedButton("Auto")
        self.btn_film.setFont(setting_font())
        self.btn_film.setStyleSheet(button_style("field"))
        film_menu = QMenu(self.btn_film)
        film_menu.addAction("Calibrate from a colour chart on this frame…", lambda: self.start_pick("chart"))
        film_menu.addAction("Save this roll's colour balance as a film profile…", self.save_roll_balance)
        film_menu.addAction("Load film profile…", self.choose_film_profile)
        film_menu.addAction("Automatic (no film profile)", lambda: self.set_film_profile(""))
        film_menu.addSeparator()
        film_menu.addAction("Film base reference from scans of clear film (leader)…", self.choose_base_reference)
        film_menu.addAction("Remove film base reference", lambda: self.set_base_reference(None))
        film_menu.addSeparator()
        film_menu.addAction("New roll starts at this frame", self.split_roll_here)
        film_menu.addAction("Join this roll with the previous one", self.join_roll_with_previous)
        self.btn_film.setMenu(film_menu)
        self.btn_film.setToolTip(self.FILM_TIP)
        self.btn_film.setFixedWidth(170)
        self.meter_box = Choice()
        self.meter_box.setFont(setting_font())
        self.meter_box.setStyleSheet(field_style())
        for key, text in (("frame", "Frame"), ("balanced", "Balanced"), ("roll", "Roll lock")):
            self.meter_box.addItem(text, key)
        self.meter_box.setToolTip(
            "Auto print exposure and contrast (the colour always comes from the roll):\n"
            "Frame: each frame fills black to white on its own (default).\n"
            "Balanced: half frame, half roll.\n"
            "Roll lock: one setting for the whole roll; the same tone prints the same in every frame.")
        self.meter_box.setFixedWidth(self.meter_box.fit(130))
        self.meter_box.setCurrentIndex(max(0, self.meter_box.findData(self.meter)))
        self.meter_box.activated.connect(self.change_meter)
        self.btn_grey_pick = self.make_btn(None, "Grey Pick [N]", lambda: self.start_pick("grey"), "#37474F")
        self.btn_grey_pick.setToolTip("Click something that should be neutral grey: sets C and Y (Scientific engine)")
        self.btn_black_pick = self.make_btn(None, "Black Pick [G]", lambda: self.start_pick("black"), "#37474F")
        self.btn_black_pick.setToolTip("Click the darkest thing in the picture: it becomes a neutral black, each colour\n"
                                       "on its own, as the black eyedropper of a curves tool does (Scientific engine).\n"
                                       "⌘G gives this frame's black to every frame of its roll; ⇧G removes it.")
        self.btn_area_pick = self.make_btn(None, "Area Pick [I]", lambda: self.start_pick("area"), "#37474F")
        self.btn_area_pick.setToolTip("The analysis area: click two opposite corners around the part of the picture\n"
                                      "that matters. The frame's exposure and contrast are then read from it alone\n"
                                      "(not from a bright sky or a lamp beside it); the picture is not cropped.\n"
                                      "Works with Auto print and the Frame or Balanced meter. ⇧I removes it.")
        self.btn_base_pick = self.make_btn(None, "Base Pick [B]", lambda: self.start_pick("base"), "#37474F")
        self.btn_base_pick.setToolTip("Click the clear film between frames (rebate): sets the film base for the roll.\n"
                                      "⇧B returns to automatic detection.")
        self.setup_bar = QFrame()
        self.setup_bar.setObjectName("bar")
        self.setup_bar.setStyleSheet(bar_style())
        setup = FlowLayout(self.setup_bar, spacing=SPACE_M, line_spacing=SPACE_S, align=Qt.AlignmentFlag.AlignHCenter)
        setup.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
        for piece in (field("ENGINE", self.engine_box), together(self.chk_gpu, self.chk_auto_rotate, self.chk_auto_crop),
                      field("CAMERA", self.btn_profile), field("FILM", self.btn_film), field("METER", self.meter_box),
                      together(self.btn_grey_pick, self.btn_black_pick, self.btn_area_pick, self.btn_base_pick)):
            setup.addWidget(piece)
        layout.addWidget(self.setup_bar)

        # Pictures' buttons never take focus, so Space and the arrow keys always reach the keyboard handler. The
        # bars' controls take it from the Tab key only (never from a click): the bars can be walked with the
        # keyboard, a bright outline shows where you are, and Escape gives the keys back to the pictures.
        for kind in (QPushButton, QComboBox):
            for widget in self.findChildren(kind):
                widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for bar in (top_bar, self.keypad, self.setup_bar):
            for kind in (QPushButton, QComboBox):
                for widget in bar.findChildren(kind):
                    widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)
                    widget.setFixedHeight(CONTROL_HEIGHT)
                    if kind is QPushButton and not widget.accessibleName():
                        widget.setAccessibleName(widget.text())
        for widget in self.findChildren(QPushButton):
            key = widget.property("key")
            if key and f"({key})" not in widget.toolTip() and f"[{key}]" not in widget.toolTip():
                widget.setToolTip((widget.toolTip() + "\n" if widget.toolTip() else "") + f"Key: {key}")
        for bar in (top_bar, self.keypad, self.setup_bar):       # what a control does, for a screen reader too
            for widget in bar.findChildren(QPushButton):
                widget.setAccessibleDescription(widget.toolTip())
        # texts that change while you work keep the room of their longest form: nothing moves when they do
        for widget, longest in ((self.btn_flat, "Flat Field · On"), (self.btn_hot_folder, "Hot Folder · On"),
                                (self.lbl_count, "888 Frames"), (self.lbl_feed, "Hot Folder"),
                                (self.lbl_batch_indicator, "Batch 88 (Frames 888-888)")):
            shown = widget.text()
            widget.setText(longest)
            width = label_width(widget) if isinstance(widget, QPushButton) else widget.sizeHint().width()
            widget.setFixedWidth(width)
            widget.setText(shown)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()

    def app_settings(self):
        """The settings, asked for through this module: the parts of the window in their own modules use this."""
        return app_settings()

    def make_btn(self, layout, text: str, cb, color: str, quiet: bool = False, icon: str = "",
                 switch=False) -> QPushButton:
        """A bar's button. "Hold [H]": the button says Hold and its key shows when the pointer rests on it.
        ``quiet``: history and navigation. ``icon``: a drawn sign (toolbar.bar_icon); "open" marks a button that
        opens an editor or a dialog. ``switch``: it stays on or off (True, (fill, text) for its own colour when
        on, or "option" for a preference) and carries a ring / tick; its state always follows the application
        (``sync_switches``), never the click alone."""
        text, _, key = text.partition(" [")
        btn = QPushButton(text)
        if key:
            btn.setProperty("key", key.rstrip("]"))
        primary = color in PRIMARIES
        role = "option" if switch == "option" else "quiet" if quiet else "primary" if primary else "secondary"
        btn.setFont(setting_font() if role == "option" else action_font())
        btn.setStyleSheet(button_style(role, ACCENTS.get(color), switch if isinstance(switch, tuple) else None))
        btn.setFixedHeight(CONTROL_HEIGHT)
        btn.setIconSize(QSize(ICON, ICON))
        if switch:
            btn.setCheckable(True)
            btn.setIcon(switch_icon(switch[1] if isinstance(switch, tuple) else
                                    "#8FCFC5" if switch == "option" else MODE_TEXT))
        elif icon:
            btn.setIcon(bar_icon(icon, "#FFFFFF" if primary else TEXT_QUIET if quiet or icon == "open" else TEXT))
            if icon in TRAILING:                    # its sign after the words
                btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        btn.setMinimumWidth(label_width(btn))        # its whole label, always: a button is never cut
        if cb is not None:
            btn.clicked.connect(cb)
            if switch:
                btn.clicked.connect(self.sync_switches)
        if layout is not None:
            layout.addWidget(btn)
        return btn

    def sync_switches(self, *_):
        """HOLD, PASS and AUTO PRINT show what the application holds, whatever was clicked (a click on PASS
        with no frame open changes nothing, and the button says so)."""
        item = self.current_item()
        self.btn_auto_print.setChecked(item is None or item.auto_print)
        self.btn_pass.setChecked(item is not None and item.is_passed)
        self.btn_hold.setChecked(self.held_settings is not None)

    def v_sep(self) -> QFrame:
        sep = QFrame()
        sep.setFixedWidth(1)
        sep.setStyleSheet("background: #3A4047; border: none;")
        return sep

    def render_item(self, item: FrameItem) -> np.ndarray:
        return self.render_frame(item, item.base_positive, show_clipping=item.show_clipping)

    def render_frame(self, item, base_positive, *, show_clipping=False, edit_crop=False, output_16bit=False,
                     params=None, space="sRGB"):
        """The frame as a positive, encoded in ``space`` (sRGB on screen; exports may ask Display P3 or Rec. 2020)."""
        if self.engine == "scientific":
            params = params or self.frame_params(item)
            options = dict(
                camera_matrix=self._camera_matrix,
                cyan=item.cyan, magenta=item.magenta, yellow=item.yellow, density=item.density,
                contrast=item.contrast, saturation=item.saturation, profile=item.tone_profile,
                rotation=item.rotation, mirror=item.mirror,
                auto_crop=item.auto_crop and item.manual_crop is None and not edit_crop,
                show_clipping=show_clipping and not output_16bit,
                curve=tone_adjust.light_lut(item.shadows, item.highlights, item.curve, item.balance, item.skin,
                                            item.black),
            )
            if item.tone_profile == cineon.NAME:      # film-scanner log values, shown through the chosen 3D LUT
                options["cube"] = self.cineon_cube
                options["cube_strength"] = self.cineon_strength / 100.0
            rendered = None
            renderer = self.gpu_renderer()
            if renderer is not None:            # the same picture, drawn by the graphics processor
                rendered = renderer.render(base_positive, params, space=space, output_float=output_16bit, **options)
                if rendered is None and renderer.failed and renderer is self.gpu:
                    self.gpu_off(renderer.failed)
            if rendered is None:
                rendered = sc.render(None, params, log_e=self.log_exposure(item, base_positive, params),
                                     output_float=output_16bit, space=space, **options)
            if not edit_crop:
                rendered = straighten_image(rendered, item.straighten)
            rendered = self.sharpen(rendered, item.sharpness)
            if edit_crop:
                return rendered
            rendered = apply_crop(rendered, item.manual_crop)
            if output_16bit:  # in place: the float array is ours, and a 45 MP copy costs 550 MB
                np.clip(rendered, 0.0, 1.0, out=rendered)
                rendered *= 65535.0
                np.rint(rendered, out=rendered)
                return rendered.astype(np.uint16)
            return rendered
        printed = item.tone_profile == paper.NAME        # Print: the channels are the RA-4 paper's light
        if output_16bit:
            toned = tone_adjust.through_display(self.render_frame_16bit(item, base_positive), item.shadows,
                                               item.highlights, item.curve, item.balance, item.skin)
            return colour.convert_encoded(toned, space, printed)
        rendered = OfficialFilmEngine.apply_pipeline(
            base_positive=base_positive,
            cyan_points=item.cyan,
            magenta_points=item.magenta,
            yellow_points=item.yellow,
            density_step=item.density,
            contrast=item.contrast,
            saturation=item.saturation,
            rotation=item.rotation,
            mirror=item.mirror,
            auto_crop=item.auto_crop and item.manual_crop is None and not edit_crop,
            show_clipping=show_clipping and item.tone_profile in ("Natural", cineon.NAME),
        )
        if item.tone_profile not in ("Natural", cineon.NAME):      # Cineon belongs to the Scientific engine
            curve = tone_curve(np.linspace(0, 1, 256), item.tone_profile)
            rendered = cv2.LUT(rendered, np.rint(curve * 255).astype(np.uint8))
            rendered = tone_adjust.through_display(rendered, item.shadows, item.highlights, item.curve, item.balance, item.skin)
            rendered = colour.convert_encoded(rendered, space, printed)
            if show_clipping:
                rendered[np.all(rendered >= 250, axis=-1)] = [255, 0, 0]
                rendered[np.all(rendered <= 5, axis=-1)] = [0, 0, 255]
        else:
            rendered = tone_adjust.through_display(rendered, item.shadows, item.highlights, item.curve, item.balance, item.skin)
            rendered = colour.convert_encoded(rendered, space)
        if not edit_crop:
            rendered = straighten_image(rendered, item.straighten)
        rendered = self.sharpen(rendered, item.sharpness)
        return rendered if edit_crop else apply_crop(rendered, item.manual_crop)

    @staticmethod
    def sharpen(image, sharpness):
        """Unsharp mask whose radius follows the image size, so preview and export look the same
        (the radius is 1 px on a 1600 px preview and scales up at full resolution)."""
        if not sharpness:
            return image
        sigma = max(1.0, max(image.shape[:2]) / 1600)
        blurred = cv2.GaussianBlur(image, (0, 0), sigmaX=sigma)
        amount = sharpness / 100
        return cv2.addWeighted(image, 1 + amount, blurred, -amount, 0)

    # ==========================================================================
    # SCIENTIFIC ENGINE: per-frame statistics, roll model, cached inversion
    # ==========================================================================
    def ensure_stats(self, item):
        if item.stats is None and item.base_positive is not None:
            item.stats = sc.frame_stats(item.base_positive)
        return item.stats

    def stats_for(self, item):
        """Frame statistics, with the film base the user picked (if any) instead of the detected one."""
        stats = self.area_stats(item)
        if stats is None or item.base_pick is None:
            return stats
        return dataclasses.replace(stats, base=np.asarray(item.base_pick, np.float32), source="picked")

    def area_stats(self, item):
        """A frame's statistics read from its analysis area, when it has one: the tones are those of that part
        of the picture, the film base stays the scan's. Kept until the area or the scan changes."""
        stats = self.ensure_stats(item)
        if stats is None or not item.analysis or item.base_positive is None:
            return stats
        kept = self.__dict__.setdefault("_area_stats", {})
        key = (id(stats), tuple(item.analysis))
        hit = kept.get(id(item))
        if hit is None or hit[0] != key:
            read = sc.frame_stats(item.base_positive, base=stats.base, area=item.analysis)
            hit = (key, dataclasses.replace(read, source=stats.source))
            kept[id(item)] = hit
        return hit[1]

    def roll(self, number=None):
        """Film base, dye balance and exposure reference shared by every frame of a roll (``number``; None: the
        roll of the selected frame). Each roll of the project has its own, from its own frames and film base."""
        number = self.active_roll() if number is None else number
        items = [item for item in self.items if item.roll == number]
        base = self.roll_base(number)
        key = (tuple((id(self.ensure_stats(item)), tuple(item.base_pick) if item.base_pick else None,
                      tuple(item.analysis) if item.analysis else None)
                     for item in items), None if base is None else base.tobytes())
        cache = self._roll_cache if isinstance(self._roll_cache, dict) else {}
        hit = cache.get(number)
        if hit is None or hit[0] != key:
            stats = [self.stats_for(item) for item in items]
            hit = (key, sc.roll_model([s for s in stats if s is not None], self.film_profile, base))
            cache[number] = hit
            self.check_roll(number, hit[1], base, [s for s in stats if s is not None])
        self._roll_cache = cache
        return hit[1]

    def check_roll(self, number, model, base, stats):
        """Said once, when a roll is first worked out: its film base reference was overruled by the frames, or its
        film profile was made from a chart that was not read. Both colour every frame of the roll without a sign."""
        told = self.__dict__.setdefault("_roll_notices", set())
        notices = []
        if model is not None and model.reference_off and base is not None:
            mark = ("base", number, base.tobytes())
            if mark not in told:
                told.add(mark)
                notices.append(f"Roll {number + 1}: its film base reference is not the film at the frames' edges "
                               "(measured on a picture?), so the frames' own base is used. Pick the film base "
                               "again, or remove the reference (FILM menu).")
        colour = [s for s in stats if not s.mono]
        if colour and self.film_profile is not None and fp.chart_not_read(self.film_profile):
            mark = ("chart", number, self.film_profile_path)
            if mark not in told:
                told.add(mark)
                notices.append(f"The chart behind film profile \"{self.film_profile.name}\" was not read (error "
                               f"{self.film_profile.delta_e_after:.1f}, a chart that is read gives less than 5): it "
                               "takes the colour out of the pictures (FILM menu: Automatic, or another profile).")
        if notices:                              # this may run on a worker thread: say it from the window's own
            QTimer.singleShot(0, self, lambda: self.statusBar().showMessage("  ·  ".join(notices), 30000))

    def frame_params(self, item):
        stats = self.stats_for(item)
        roll = self.roll(item.roll) if any(other is item for other in self.items) else None
        params = sc.frame_params(stats, roll or sc.roll_model([stats], self.film_profile), self.film_profile,
                                 auto_print=bool(getattr(item, "auto_print", True)),
                                 meter=sc.METER_STRENGTHS[self.meter], grey_picks=item.grey_picks)
        lock = getattr(item, "print_lock", None)
        if lock:      # pasted from another frame: its exposure, contrast and balance instead of this frame's own
            params.anchor = float(lock["anchor"])
            if lock.get("bounds") is not None and params.bounds is not None:
                params.bounds = np.asarray(lock["bounds"], np.float64)
            if lock.get("balance") is not None and params.balance is None and not params.mono:
                params.balance = tuple(float(v) for v in lock["balance"])
        return params

    def print_settings(self, item):
        """The print settings a frame is rendered with, to paste on another frame (None in the Classic engine)."""
        if self.engine != "scientific" or self.stats_for(item) is None:
            return None
        params = self.frame_params(item)
        return {"anchor": float(params.anchor),
                "bounds": None if params.bounds is None else np.asarray(params.bounds, float).tolist(),
                "balance": None if params.balance is None else [float(v) for v in params.balance]}

    # ---- graphics processor
    def gpu_renderer(self):
        """The GPU renderer when it may be used: switched on, on the window's own thread (an OpenGL context
        belongs to one thread: zoom and export render on theirs, with the CPU), and proven equal to the CPU."""
        if QThread.currentThread() is not self.thread():
            # the zoom worker: its own renderer, made for it once the window's has proved itself
            usable = self.zoom_gpu is not None and not self.zoom_gpu.failed and self.chk_gpu.isChecked()
            return self.zoom_gpu if usable else None
        if not self.chk_gpu.isChecked():
            return None
        if self.gpu.failed:
            self.gpu_off(self.gpu.failed)
            return None
        if not self.gpu.checked:
            if self.gpu.self_check():
                self.statusBar().showMessage(f"Previews are drawn on the GPU ({self.gpu.name}).", 8000)
            else:
                self.gpu_off(self.gpu.failed)
                return None
        return self.gpu

    def gpu_off(self, reason):
        """The GPU cannot be used (no OpenGL, a mismatch with the CPU, a driver error): the CPU from now on."""
        self.chk_gpu.blockSignals(True)
        self.chk_gpu.setChecked(False)
        self.chk_gpu.blockSignals(False)
        self.chk_gpu.setEnabled(False)
        self.chk_gpu.setToolTip(f"The GPU is not used: {reason}.\nPreviews are drawn on the CPU.")
        self.statusBar().showMessage(f"GPU not used ({reason}): previews are drawn on the CPU.", 12000)

    def toggle_gpu(self, on):
        app_settings().setValue("render/gpu", bool(on))
        self._card_signatures.clear()
        self.refresh_current_view()
        if not on:
            self.statusBar().showMessage("Previews are drawn on the CPU.", 5000)

    def log_exposure(self, item, values, params):
        """Inversion of the preview, cached for the frames on screen (keys only change the look-up)."""
        if values is not item.base_positive:
            return sc.scene_log_exposure(values, params)
        key = (id(values), params.base.tobytes(), params.slopes.tobytes(), params.anchor, params.mono, params.gamma,
               None if params.crosstalk is None else params.crosstalk.tobytes(),
               params.balance, None if params.bounds is None else params.bounds.tobytes())
        hit = self._log_cache.get(id(item))
        if hit is not None and hit[0] == key:
            self._log_cache.move_to_end(id(item))
            return hit[1]
        log_e = sc.scene_log_exposure(values, params)
        self._log_cache[id(item)] = (key, log_e)
        self._log_cache.move_to_end(id(item))
        while len(self._log_cache) > self.PAGE_SIZE + 2:
            self._log_cache.popitem(last=False)
        return log_e

    def change_meter(self, index):
        self.set_meter(self.meter_box.itemData(index))

    def set_meter(self, meter, quiet=False):
        self.meter = meter if meter in METERS else "frame"
        self.meter_box.setCurrentIndex(max(0, self.meter_box.findData(self.meter)))
        self._log_cache.clear()
        self.zoom_cache = None
        if not quiet:
            app_settings().setValue("meter", self.meter)
            self.persist_project()
            if self.items:
                self.refresh_current_view()

    def sync_engine_box(self):
        self.engine_box.setCurrentIndex(max(0, self.engine_box.findData(self.engine)))

    def change_engine(self, index):
        engine = self.engine_box.itemData(index)
        if engine == self.engine:
            return
        if self.items:
            answer = QMessageBox.question(
                self, "Engine",
                f"Switch to the {ENGINE_LABELS[engine]} engine? All {len(self.items)} frames are re-read "
                "(your color, density and crop settings are kept, but the same keys give a different result).",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.sync_engine_box()
                return
        previous = self.engine
        self.engine = engine
        if not self.reload_previews():      # nothing was replaced: the previous previews are still there
            self.engine = previous
            self._log_cache.clear()
            self._roll_cache = None
            self.sync_engine_box()
            return
        app_settings().setValue("engine", engine)
        self.persist_project()
        self.refresh_current_view()

    # ==========================================================================
    # PICKERS: neutral grey (sets C/Y) and film base (rebate), Scientific engine
    # ==========================================================================
    PICK_RADIUS = 0.004          # half-size of the sampled square, fraction of the long side

    # ==========================================================================
    # FILM PROFILE (a colour chart photographed on the film: crosstalk, dye balance, contrast)
    # ==========================================================================
    FILM_TIP = ("Film profile: crosstalk, dye balance and contrast measured on a colour chart (ColorChecker\n"
                "Classic 24 or Spyder Checkr 24) photographed on the film and scanned on this set-up\n"
                "(Scientific engine).")

    def reload_previews(self) -> bool:
        """Re-read every frame for the current engine (preview size). False if cancelled or failed."""
        self.zoom_cache = None
        self.zoom_base = None
        self._log_cache.clear()
        self._roll_cache = None
        if not self.items:
            return True
        dialog = QProgressDialog("Re-reading negatives…", "Cancel", 0, len(self.items), self)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        # several frames at a time, on the threads that open a project (one after the other, a roll of 55 took
        # over a minute); a preview kept for this engine is read back instead
        futures = [(item, self.restore_worker.submit(self.load_preview, item.path)) for item in self.items]
        loaded = []
        for i, (item, future) in enumerate(futures):
            dialog.setValue(i)
            while not future.done():
                QApplication.processEvents()
                if dialog.wasCanceled():
                    break
                time.sleep(0.01)
            if dialog.wasCanceled():
                for _item, other in futures:
                    other.cancel()
                dialog.close()
                return False
            base, stats = future.result()
            if base is None:
                for _item, other in futures:
                    other.cancel()
                dialog.close()
                QMessageBox.warning(self, "Engine", f"Unable to read {Path(item.path).name}: {self.load_error(item.path)}")
                return False
            loaded.append((item, base, stats))
        dialog.close()
        for item, base, stats in loaded:
            item.base_positive, item.stats = base, stats
        return True

    # ==========================================================================
    # UNDO / REDO  (a snapshot of the frame is taken before each edit)
    # ==========================================================================
    HISTORY_LIMIT = 200

    @staticmethod
    def snapshot(item):
        return {key: getattr(item, key) for key in EDIT_FIELDS}

    def clear_history(self):
        # called from set_flat_field and on session change: the zoom cache is cleared as well
        self.zoom_cache = None
        self.zoom_base = None
        self._log_cache.clear()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.last_edit = None

    def push_undo(self, item, snapshot):
        self.push_undo_group([(item, snapshot)])

    def push_undo_group(self, entries):
        """One undo step that restores several frames at once (e.g. HOLD applied to the following frames)."""
        if not entries:
            return
        self.undo_stack.append(list(entries))
        del self.undo_stack[:-self.HISTORY_LIMIT]
        self.redo_stack.clear()

    def begin_edit(self, kind=None):
        """Records the state before an edit. Consecutive edits of the same kind (within one second) become a single step."""
        item = self.current_item()
        if item is None:
            return
        now = time.monotonic()
        last = self.last_edit
        self.last_edit = (kind, item, now)
        if kind and last and last[0] == kind and last[1] is item and now - last[2] < 1.0:
            return
        self.push_undo(item, self.snapshot(item))

    def step_history(self, source, target, label):
        self.last_edit = None
        while source:
            entries = []
            for item, saved in source.pop():
                index = next((i for i, other in enumerate(self.items) if other is item), None)
                if index is not None:
                    entries.append((index, item, saved))
            if not entries:
                continue
            target.append([(item, self.snapshot(item)) for _, item, _ in entries])
            for _, item, saved in entries:
                for key, value in saved.items():
                    setattr(item, key, value)
            index = entries[0][0]
            self.current_idx = index
            self.current_page = index // self.PAGE_SIZE
            self.refresh_current_view()
            self.statusBar().showMessage(f"{label} · frame #{index + 1:02d}", 3000)
            return True
        self.statusBar().showMessage(f"Nothing to {label.lower()}", 2000)
        return False

    def undo(self):
        self.step_history(self.undo_stack, self.redo_stack, "Undo")

    def redo(self):
        self.step_history(self.redo_stack, self.undo_stack, "Redo")

    def update_info_bar(self):
        item = self.current_item()
        self.btn_undo.setEnabled(bool(self.undo_stack))        # nothing to undo or redo: the button says so
        self.btn_redo.setEnabled(bool(self.redo_stack))
        self.sync_switches()                                   # HOLD, PASS, AUTO PRINT: also when a key set them
        if item is None:
            self.lbl_info.setText("")
            return
        crop = "Cropped" if item.manual_crop else ("Auto-crop" if item.auto_crop else "No crop")

        def changed(on):                    # what was moved from its default stands out
            return "set" if on else "plain"

        # related values together: the frame; its colour; its tone; how it is printed; its shape; its marks
        lights = item.cyan or item.magenta or item.yellow or item.density
        frame = [(f"#{item.index + 1:02d} {Path(item.path).name}", "name")]
        printer = [(f"C{item.cyan:+d} M{item.magenta:+d} Y{item.yellow:+d} D{item.density:+d}",
                    "colour" if lights else "plain")]
        tone = [(f"Contrast {item.contrast:.2f}", changed(abs(item.contrast - 1.0) > 1e-6)),
                (f"Sat {item.saturation:.2f}", changed(abs(item.saturation - 1.0) > 1e-6)),
                (f"Sharp {item.sharpness}", changed(item.sharpness)),
                (item.tone_profile, "mode" if item.tone_profile != "Natural" else "plain")]
        if item.shadows or item.highlights or item.curve or item.balance or item.black or item.analysis:
            tone.append((" ".join(text for text in (f"Sh {item.shadows:+d}" if item.shadows else "",
                                                    f"Hi {item.highlights:+d}" if item.highlights else "",
                                                    "Curve" if item.curve else "",
                                                    "Black" if item.black else "",
                                                    "Area" if item.analysis else "",
                                                    "Balance" if item.balance else "",
                                                    f"Skin {item.skin}" if item.balance and item.skin else "") if text),
                         "set"))
        printing = []
        if self.engine == "scientific" and item.stats is not None:
            stats = self.stats_for(item)
            if stats.source in ("rebate", "picked") or stats.mono:
                origin = stats.source
            elif self.roll_base(item.roll) is not None:
                origin = "reference"
            else:
                roll = self.roll(item.roll)
                origin = f"{stats.source} → roll" if roll is None or not np.allclose(roll.base, stats.base) else stats.source
            if len(self.roll_numbers()) > 1:
                frame.append((f"Roll {item.roll + 1}", "plain"))
            printing.append(("Auto print: On", "plain") if item.auto_print else ("Auto print: Off (Flat master)", "set"))
            printing.append((f"Base: {origin}" + (" · B&W" if stats.mono else ""),
                             changed(origin in ("picked", "reference"))))
            if item.grey_picks:
                printing.append((f"Grey picks: {len(item.grey_picks)}", "set"))
            if item.print_lock:
                printing.append(("Matched (pasted)", "set"))
            if self.camera_profile is not None:
                printing.append((f"Profile: {self.camera_profile.name}", "set"))
            if self.film_profile is not None:
                printing.append((f"Film: {self.film_profile.name}", "set"))
        else:
            printing.append((ENGINE_LABELS[self.engine], "plain"))
        shape = [(crop, changed(crop != "No crop"))]
        if item.straighten:
            shape.append((f"Straightened {item.straighten:+.1f}°", "set"))
        marks = [(text, "tag") for text, on in (("PASSED", item.is_passed), ("CLIPPING", item.show_clipping),
                                                ("HOLD ON", bool(self.held_settings))) if on]
        history = [(f"Undo {len(self.undo_stack)}", "plain" if self.undo_stack else "off")]
        self.lbl_info.setGroups((frame, printer, tone, printing, shape, marks, history))

    def toggle_view(self):
        if self.stack.currentIndex() == 0:
            if self.items:
                self.switch_to_large_view()
        else:
            self.switch_to_grid_view()

    def cycle_tone_profile(self):
        if self.current_item() is None:
            return
        index = (self.tone_profile.currentIndex() + 1) % self.tone_profile.count()
        self.tone_profile.setCurrentIndex(index)
        self.change_tone_profile(index)

    def render_frame_16bit(self, item, base_positive):  # Classic engine
        # same pipeline but fully in float, outputs uint16 (for TIFF export)
        rendered = OfficialFilmEngine.apply_pipeline(
            base_positive=base_positive,
            cyan_points=item.cyan,
            magenta_points=item.magenta,
            yellow_points=item.yellow,
            density_step=item.density,
            contrast=item.contrast,
            saturation=item.saturation,
            rotation=item.rotation,
            mirror=item.mirror,
            auto_crop=item.auto_crop and item.manual_crop is None,
            show_clipping=False,
            output_float=True,
        )
        if item.tone_profile != "Natural":
            rendered = tone_curve(rendered, item.tone_profile).astype(np.float32)
        rendered = straighten_image(rendered, item.straighten)
        rendered = self.sharpen(rendered, item.sharpness)
        rendered = apply_crop(rendered, item.manual_crop)
        return np.rint(np.clip(rendered, 0.0, 1.0) * 65535.0).astype(np.uint16)

    def load_error(self, path):
        return OfficialFilmEngine.errors.get(path, "unreadable file")

    # ------------------------------------------------------------------ Cineon: the 3D LUT
    LUT_STRENGTHS = (100, 75, 50, 25)
    RECENT_LUTS = 6

    def change_tone_profile(self, index):
        item = self.current_item()
        if item is not None:
            self.begin_edit()
            item.tone_profile = self.tone_profile.itemText(index)
            self.refresh_current_view()

    def sync_tone_profile(self):
        item = self.current_item()
        self.tone_profile.setEnabled(item is not None)
        self.tone_profile.setCurrentText(item.tone_profile if item else "Natural")
        self.sync_switches()
        # a tone profile other than Natural shows on its menu, like a field that holds a value
        self.tone_profile.setStyleSheet(field_style(item is not None and item.tone_profile != "Natural"))
        self.update_lut_button()

    def toggle_auto_print(self):
        item = self.current_item()
        if item is None:
            return
        self.begin_edit()
        item.auto_print = not item.auto_print
        self.refresh_current_view()
        if self.engine != "scientific":
            self.statusBar().showMessage("Auto print is part of the Scientific engine.", 4000)

    def reset_frame(self):
        item = self.current_item()
        if item is None:
            return
        self.begin_edit()
        fresh = FrameItem(
            index=item.index, path=item.path, base_positive=item.base_positive,
            processed_date=item.processed_date,
        )
        for key in EDIT_FIELDS:
            setattr(item, key, getattr(fresh, key))
        self.refresh_current_view()

    def open_sharpness(self):
        item = self.current_item()
        if item is None:
            return

        original = item.sharpness
        snapshot = self.snapshot(item)
        dialog = QDialog(self)
        dialog.setWindowTitle("Sharpness")
        layout = QVBoxLayout(dialog)
        label = QLabel(f"Sharpness · {original}")
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 100)
        slider.setValue(original)

        def update_sharpness(value):
            item.sharpness = value
            label.setText(f"Sharpness · {value}")
            self.refresh_current_view()

        slider.valueChanged.connect(update_sharpness)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(label)
        layout.addWidget(slider)
        layout.addWidget(buttons)
        if not dialog.exec():
            update_sharpness(original)
        elif item.sharpness != original:
            self.push_undo(item, snapshot)

    def open_tone_dialog(self):
        """Shadows, highlights, the free curve, the colour of each tone range and skin protection of the selected
        frame, with the picture following every move."""
        item = self.current_item()
        if item is None:
            return
        snapshot = self.snapshot(item)
        before = (item.shadows, item.highlights, item.curve, item.balance, item.skin)
        dialog = ToneDialog(self, *before)

        def follow():
            item.shadows, item.highlights, item.curve, item.balance, item.skin = dialog.values()
            self.refresh_current_view()
        dialog.changed.connect(follow)
        if not dialog.exec():
            item.shadows, item.highlights, item.curve, item.balance, item.skin = before
            self.refresh_current_view()
        elif (item.shadows, item.highlights, item.curve, item.balance, item.skin) != before:
            self.push_undo(item, snapshot)

    def open_manual_crop(self):
        item = self.current_item()
        if item is None:
            return
        preview = self.render_frame(item, item.base_positive, edit_crop=True)
        bounds = item.manual_crop
        if bounds is None and item.auto_crop:
            height, width = preview.shape[:2]
            bounds = (
                int(width * 0.05) / width,
                int(height * 0.05) / height,
                int(width * 0.95) / width,
                int(height * 0.95) / height,
            )
        dialog = ManualCropDialog(preview, bounds, self, angle=item.straighten)
        if dialog.exec():
            self.push_undo(item, self.snapshot(item))
            item.manual_crop = dialog.crop
            item.straighten = dialog.angle.value()
            item.auto_crop = False
            self.refresh_current_view()

    def load_scan(self, path, full_resolution=False, flat_field=_DEFAULT):
        """Classic: normalized inverted base. Scientific: linear scan values (inversion happens at render)."""
        gain = self.gain_for(path, flat_field)
        if self.engine == "scientific":
            return sc.load_linear(path, full_resolution, gain)
        return OfficialFilmEngine.load_negative_base(path, full_resolution, gain)

    def load_preview(self, path, flat_field=_DEFAULT):
        """Preview data and (scientific engine) its film statistics. Safe to call from worker threads.

        In a project the preview is kept on disk (preview_cache): decoded once, read back in milliseconds when
        the project is opened again. A fresh preview goes through the cache's 16-bit rounding before it is used,
        so a frame is the same when it was just scanned and after the project is reopened."""
        gain = self.gain_for(path, flat_field)
        folder, engine = self.session_folder, self.engine
        file = preview_cache.cache_file(folder, path, engine, preview_cache.gain_id(gain)) if folder is not None else None
        if file is not None:
            kept = preview_cache.read(file)
            if kept is not None:
                return kept
        base = self.load_scan(path, False, gain)
        if base is None:
            return None, None
        quantised = None
        if file is not None:
            quantised = preview_cache.quantise(base)
            base = preview_cache.restore(quantised)
        stats = sc.frame_stats(base) if engine == "scientific" else None
        if quantised is not None:
            preview_cache.write(file, quantised, stats)
        return base, stats

    def open_original(self):
        item = self.current_item()
        if item is None:
            return
        try:
            values = decode_negative(item.path, full_resolution=False)
        except (OSError, ValueError, RuntimeError, LibRawError, cv2.error) as error:
            QMessageBox.warning(self, "Original", f"Unable to open the source file: {error}")
            return
        if Path(item.path).suffix.lower() in RAW_EXTENSIONS:
            values = np.power(np.clip(values, 0, 1), 1 / 2.2)
        image = (np.clip(values, 0, 1) * 255).astype(np.uint8)
        dialog = ZoomDialog(image, Path(item.path).name, self)
        dialog.setWindowTitle(f"Original before inversion — {Path(item.path).name}")
        dialog.exec()

    # ==========================================================================
    # In-place ZOOM (wheel / drag / Z). The full-size image loads in a background thread
    # ==========================================================================
    def open_zoom(self):
        """Z: toggle between fit and 100% in the same enlarged view."""
        if self.current_item() is None:
            return
        if self.stack.currentIndex() == 0:
            self.switch_to_large_view(self.current_idx)
        canvas = self.large_preview.canvas
        if canvas.is_zoomed():
            canvas.reset_fit()
            return
        self.begin_zoom()
        local = canvas.mapFromGlobal(QCursor.pos())
        canvas.zoom_to_100(QPointF(local) if canvas.rect().contains(local) else None)

    def begin_zoom(self):
        item = self.current_item()
        if item is None or self.zoom_item is item:
            return
        self.zoom_item = item
        cache, self.zoom_cache = self.zoom_cache, None
        reusable = cache is not None and cache[0] is item and cache[1] is self.flat_gain
        self.zoom_base = cache[2] if reusable else None
        edge = source_max_edge(item.path)
        preview_edge = max(item.base_positive.shape[:2])
        self.large_preview.canvas.set_full_ratio(edge / preview_edge if edge else 3.0)
        self.zoom_version += 1
        self.start_zoom_job()

    def end_zoom(self):
        if self.zoom_item is not None:
            if self.zoom_future is not None:
                self.statusBar().clearMessage()
            if self.zoom_base is not None:   # kept so the next zoom on the same frame is instant
                self.zoom_cache = (self.zoom_item, self.flat_gain, self.zoom_base)
        self.zoom_item = None
        self.zoom_base = None
        self.zoom_version += 1
        self.zoom_refresh_timer.stop()
        if self.zoom_gpu is not None:           # the full-resolution frame leaves the GPU with the zoom
            try:
                self.zoom_worker.submit(self.zoom_gpu.release_large)
            except RuntimeError:
                pass

    def schedule_zoom_refresh(self):
        self.zoom_version += 1
        self.zoom_refresh_timer.start()

    def start_zoom_job(self):
        item = self.zoom_item
        if item is None or self.zoom_future is not None:
            return
        version = self.zoom_version
        if self.zoom_gpu is None and self.gpu_renderer() is not None:
            # the zoom renders on its worker thread: a second renderer there, on a surface made here
            from PySide6.QtGui import QOffscreenSurface, QSurfaceFormat
            wanted = QSurfaceFormat()
            wanted.setVersion(4, 1)
            wanted.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
            surface = QOffscreenSurface()
            surface.setFormat(wanted)
            surface.create()
            self.zoom_gpu = GpuRenderer(surface)
            self.zoom_gpu.checked = True          # same shaders, same graphics processor
        snapshot = copy.copy(item)
        base = self.zoom_base
        params = self.frame_params(item) if self.engine == "scientific" else None

        def job():
            full = base if base is not None else self.load_scan(snapshot.path, full_resolution=True)
            if full is None:
                return item, version, None, None, self.load_error(snapshot.path)
            rendered = np.ascontiguousarray(
                self.render_frame(snapshot, full, show_clipping=snapshot.show_clipping, params=params))
            if snapshot.is_passed:
                mark_passed(rendered)
            return item, version, full, cv2.cvtColor(rendered, cv2.COLOR_RGB2BGRA), None

        self.zoom_future = self.zoom_worker.submit(job)
        self.statusBar().showMessage("Loading full resolution…")
        self.zoom_timer.start()

    def poll_zoom_job(self):
        future = self.zoom_future
        if future is None:
            self.zoom_timer.stop()
            return
        if not future.done():
            return
        self.zoom_timer.stop()
        self.zoom_future = None
        try:
            item, version, full, image, reason = future.result()
        except Exception as exc:
            self.statusBar().showMessage(f"Zoom unavailable: {exc}", 10000)
            return
        if item is not self.zoom_item:
            return
        if full is None:
            self.statusBar().showMessage(f"Full resolution unavailable: {reason}", 10000)
            return
        self.zoom_base = full
        if version != self.zoom_version:
            self.start_zoom_job()
            return
        self.large_preview.canvas.set_full_bgra(image)
        self.statusBar().clearMessage()

    def persist_project(self):
        if self.session_folder is None:
            return save_session(self.items, self.current_idx, self.stack.currentIndex(),
                                str(self.flat_path or ""), self.session_info, self.engine,
                                self.camera_profile_path, self.film_profile_path, self.base_reference_data(), self.meter,
                                rolls=self.rolls_data(), unread=self.unread_frames)
        try:
            write_project(self.session_folder, self.items, self.current_idx,
                          self.stack.currentIndex(), self.camera_reference, str(self.flat_path or ""),
                          self.session_info, self.engine, self.camera_profile_path, self.film_profile_path,
                          self.base_reference_data(), self.meter, rolls=self.rolls_data(), unread=self.unread_frames)
        except OSError as error:
            self.statusBar().showMessage(f"Session not saved: {error}", 15000)
            return False
        self.update_cover()
        return True

    def update_cover(self, force=False):
        """The project's cover in the Projects window: the first frame that is not passed, as it is graded."""
        if self.session_folder is None or not self.items or self.restoring_frames:
            return
        item = next((i for i in self.items if not i.is_passed), self.items[0])
        key = (str(self.session_folder), item.path, item.cyan, item.magenta, item.yellow, item.density,
               item.contrast, item.saturation, item.rotation, item.mirror, item.manual_crop, self.engine)
        if not force and key == self._cover_key and projects.cover_path(self.session_folder).is_file():
            return
        try:
            rendered = self.render_frame(item, item.base_positive)
        except Exception:      # a cover is a convenience: never block saving
            return
        if rendered is not None and rendered.dtype != np.uint8:
            rendered = np.clip(rendered, 0, 255).astype(np.uint8)
        if projects.write_cover(self.session_folder, rendered) is not None:
            self._cover_key = key

    def edit_session_info(self):
        dialog = SessionInfoDialog(self, self.session_info)
        if dialog.exec():
            self.session_info = dialog.info()
            self.persist_project()

    def restore_project_backup(self):
        """BACKUPS: choose an earlier copy of the project file and open the project as it was then."""
        if self.restoring_frames:
            return
        if self.session_folder is None:
            QMessageBox.information(self, "Backups", "Backups are kept in a project: open or make one first.")
            return
        self.persist_project()                      # what is on screen now is saved (and backed up) first
        backups = list_backups(self.session_folder)
        if not backups:
            QMessageBox.information(self, "Backups", "This project has no backup yet. SMneg keeps one every few "
                                                     "minutes of work, and before a save that drops many frames.")
            return
        from datetime import datetime
        names = [f"{datetime.fromtimestamp(when):%d %b %Y  %H:%M:%S}  ·  {frames} frame{'s' if frames != 1 else ''}"
                 + ("  ·  before frames were removed" if drop else "") for _path, when, frames, drop in backups]
        name, chosen = QInputDialog.getItem(
            self, "Backups", f"This project has {len(self.items)} frames now.\nGo back to the project as it was on:",
            names, 0, False)
        if not chosen:
            return
        backup = backups[names.index(name)][0]
        try:
            restore_backup(self.session_folder, backup)
            data = read_project(Path(self.session_folder))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Backups", f"This backup cannot be restored:\n{error}")
            return
        self.stop_hot_folder()
        self.activate_project(Path(self.session_folder), data)
        self.statusBar().showMessage(f"Project restored to {name.split('  ·  ')[0]}. The state before is kept as a "
                                     "backup too.", 12000)

    def new_session(self):
        settings = app_settings()
        dialog = SessionInfoDialog(self, {}, "New project · information")
        if not dialog.exec():
            return
        info = projects.project_info_with_created(dialog.info())
        parent = QFileDialog.getExistingDirectory(
            self, "Parent folder for projects", settings.value("session_parent", "", type=str),
        )
        if not parent:
            return
        if not self.persist_project():
            return
        try:
            folder = create_session_folder(Path(parent).resolve())
            # a new roll: no base reference yet, and no film profile (it belongs to one film under one light;
            # carried into the next project, it coloured another film's roll without a word)
            write_project(folder, [], 0, 0, {}, str(self.flat_path or ""), info, self.engine,
                          self.camera_profile_path, "")
        except OSError as error:
            QMessageBox.warning(self, "Session", str(error))
            return
        settings.setValue("session_parent", parent)
        self.activate_project(folder, {"flat_field_reference": str(self.flat_path or ""), "session_info": info,
                                       "engine": self.engine, "camera_profile": self.camera_profile_path,
                                       "film_profile": ""})

    def apply_session_engine(self, data):
        """Sessions saved before the scientific engine existed keep the Classic look."""
        engine = data.get("engine") or ("classic" if data.get("frames") else self.engine)
        self.engine = engine if engine in ENGINES else "classic"
        self._roll_cache = None
        self._log_cache.clear()
        self.sync_engine_box()
        saved = data.get("camera_profile")
        if saved is None:   # sessions without the field: keep the profile last used in the app
            saved = app_settings().value("camera_profile", "", type=str)
        self.set_camera_profile(saved, quiet=True)
        self.set_film_profile(data.get("film_profile", ""), quiet=True)
        self.set_meter(data.get("meter") or self.meter, quiet=True)
        self.restore_rolls(data)

    # ==========================================================================
    # CAMERA PROFILE (IT8 transparency target: camera + light source colours)
    # ==========================================================================
    def choose_camera_profile(self):
        start = str(Path(self.camera_profile_path).parent) if self.camera_profile_path else ""
        filename, _ = QFileDialog.getOpenFileName(
            self, "Camera profile (IT8 report from it8_profiler)", start, "IT8 profile (*.json)")
        if filename:
            self.set_camera_profile(filename)

    def set_camera_profile(self, path, quiet=False) -> bool:
        """Load (or, with an empty path, remove) the camera profile. Applies to the Scientific engine."""
        profile = None
        if path:
            try:
                profile = sc.load_camera_profile(path)
            except (OSError, ValueError) as error:
                message = f"Camera profile not loaded ({Path(path).name}): {error}"
                if quiet:
                    self.statusBar().showMessage(message, 15000)
                else:
                    QMessageBox.warning(self, "Camera profile", message)
                path, profile = "", None
        self.camera_profile, self.camera_profile_path = profile, str(path or "")
        self._camera_matrix = profile.working_matrix() if profile else None
        self.btn_profile.setText(profile.name if profile else "None")
        tip = "Colour profile of the camera + light source, measured on an IT8 transparency target."
        if profile:                              # its whole name first: a long one is cut on the button
            tip = f"{profile.name}\n{tip}\n{path}" + (f"\nAccuracy on the target: mean ΔE00 {profile.mean_de00:.2f}"
                                                       if profile.mean_de00 else "")
        self.btn_profile.setToolTip(tip)
        if not quiet:
            app_settings().setValue("camera_profile", self.camera_profile_path)
            self.zoom_cache = None
            self.persist_project()
            if self.items:
                self.refresh_current_view()
            if profile and self.engine != "scientific":
                self.statusBar().showMessage("The camera profile is used by the Scientific engine.", 6000)
        return profile is not None or not path

    def activate_project(self, folder, data):
        self.session_timer.stop()
        self.apply_session_engine(data)
        self.session_folder = folder
        self.camera_reference = data.get("camera_reference", {})
        self.session_info = data.get("session_info", {})
        settings = app_settings()
        reference = data.get("flat_field_reference")
        if reference is None:
            legacy = settings.value("flat_field_reference", "", type=str)
            if legacy and Path(legacy).resolve().parent == folder.resolve():
                reference = legacy
        self.restore_flat_field(reference)
        self.reconcile_base_reference()
        self.clear_history()
        self.items = []
        self.current_idx = self.current_page = 0
        self.stack.setCurrentIndex(0)
        self.setWindowTitle(f"SMneg | {folder.name}")
        self.btn_session.setToolTip(str(folder))
        settings.setValue("active_project", str(folder))
        settings.sync()
        projects.remember(folder)
        self._cover_key = None
        self.restore_frames(data)
        if self.camera_window is not None:
            self.camera_window.update_state()
        self.watch_session_action.setEnabled(True)
        self.start_hot_folder(folder)

    def record_camera_reference(self, path):
        current = read_camera_reference(path)
        if self.camera_reference:
            differences = camera_differences(self.camera_reference, current)
        else:
            settings = app_settings()
            previous = settings.value("camera_reference", {})
            differences = camera_differences(previous or {}, current)
            self.camera_reference = current
            if len(current) > 1:
                settings.setValue("camera_reference", current)
        if differences:
            self.statusBar().showMessage(
                f"Settings differ from the reference ({Path(path).name}): {', '.join(differences)}", 15000,
            )
        elif len(current) == 1:
            self.statusBar().showMessage(f"Camera settings unavailable: {Path(path).name}", 10000)

    def show_shortcuts(self):
        ShortcutsDialog(self, updates=self.updates).exec()

    def shutdown_workers(self):
        if self.camera_window is not None:
            self.camera_window.shutdown()
        self.zoom_timer.stop()
        self.zoom_refresh_timer.stop()
        self.tether_import_timer.stop()
        self.flat_timer.stop()
        self.gpu.close()
        if self.zoom_gpu is not None:
            try:
                self.zoom_worker.submit(self.zoom_gpu.close)
            except RuntimeError:
                pass
        self.restore_worker.shutdown(wait=False, cancel_futures=True)
        self.zoom_worker.shutdown(wait=self.zoom_gpu is not None, cancel_futures=False)

    def closeEvent(self, event):
        if self.flat_job is not None:        # a flat field change under way: dropped, the project is as before
            self.end_flat_job()
        if self.restoring_frames:
            self.restoring_frames = False
            self.shutdown_workers()
            super().closeEvent(event)
            return
        saved = self.persist_project()
        if not saved:
            choice = QMessageBox.warning(
                self, "Session not saved", "Close without saving the session?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if choice != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.shutdown_workers()
        super().closeEvent(event)

    def restore_startup(self):
        self.restore_session()

    def restore_session(self):
        if self.items:
            return
        settings = app_settings()
        folder = settings.value("active_project", "", type=str)
        if folder:
            try:
                project = read_project(Path(folder))
            except (OSError, ValueError) as error:
                self.statusBar().showMessage(f"Session unavailable: {error}", 15000)
            else:
                self.activate_project(Path(folder), project)
                return
        data = load_session()
        self.apply_session_engine(data)
        self.session_info = data.get("session_info", {})
        self.restore_flat_field(data.get("flat_field_reference"))
        self.reconcile_base_reference()
        self.restore_frames(data)
        if not data.get("frames") and any(p.exists for p in projects.library()):
            QTimer.singleShot(0, self, self.open_projects)      # nothing open: show the projects to pick from

    def restore_frames(self, session):
        self.unread_frames = []
        frames = session.get("frames", [])
        if not frames:
            self.lbl_count.setText("0 Frames")
            self.refresh_current_view()
            return

        selected = min(max(session.get("current_idx", 0), 0), len(frames) - 1)
        selected_path = frames[selected]["path"]
        shown = [time.monotonic()]              # when the grid was last drawn during this restore
        pending = iter(enumerate(frames, start=1))
        decoding = deque()
        missing = lost = 0                      # lost: the frames before this one that leave the session
        missing_names = []
        restored_selection = 0
        self.restoring_frames = True
        self.centralWidget().setEnabled(False)
        self.statusBar().showMessage(f"Restoring session · 0/{len(frames)}")

        def restore_next():
            if not self.restoring_frames:
                return
            while len(decoding) < self.RESTORE_WORKERS:
                entry = next(pending, None)
                if entry is None:
                    break
                index, frame = entry
                path = frame["path"]
                is_reference = self.flat_path and Path(path).resolve() == self.flat_path
                future = None if is_reference else self.restore_worker.submit(self.load_preview, path)
                decoding.append((index, frame, future))

            if not decoding:
                self.restoring_frames = False
                self.centralWidget().setEnabled(True)
                if self.session_folder is not None:
                    preview_cache.prune(self.session_folder, [frame["path"] for frame in frames])
                self.current_idx = restored_selection
                self.current_page = self.current_idx // self.PAGE_SIZE
                self.lbl_count.setText(f"{len(self.items)} Frames")
                if self.items and session.get("view") == 1:
                    self.stack.setCurrentIndex(1)
                self.refresh_current_view()
                if missing:
                    names = ", ".join(missing_names[:3]) + (" …" if len(missing_names) > 3 else "")
                    self.statusBar().showMessage(f"{missing} session file(s) unavailable: {names}", 20000)
                else:
                    self.statusBar().clearMessage()
                return

            index, frame, future = decoding[0]
            if future is not None and not future.done():
                QTimer.singleShot(5, self, restore_next)
                return
            decoding.popleft()
            finish_frame(index, frame, future.result() if future is not None else None)

        def finish_frame(index, frame, loaded):
            nonlocal missing, lost, restored_selection
            base, stats = loaded if loaded is not None else (None, None)
            if base is not None:
                item = FrameItem(index=len(self.items), path=frame["path"], base_positive=base, stats=stats)
                for key in FRAME_FIELDS:
                    if key in frame:
                        setattr(item, key, frame[key])
                self.remeasure_base_picks([item])
                self.items.append(item)
                self.lbl_count.setText(f"{len(self.items)} Frames")
                # the first page fills in as it loads, but not on every frame: each one changes the roll's
                # balance and so every card (a project read from its kept previews is drawn once, at the end)
                if item.index < self.PAGE_SIZE and time.monotonic() - shown[0] > 0.5:
                    self.refresh_current_view()
                    shown[0] = time.monotonic()
                if item.path == selected_path:
                    restored_selection = item.index
            else:
                missing += 1
                missing_names.append(Path(frame["path"]).name)
                if loaded is not None and Path(frame["path"]).is_file():      # there, but not for this version: kept
                    self.unread_frames.append((index - 1 - lost, frame))
                else:
                    lost += 1
            self.statusBar().showMessage(f"Restoring session · {index}/{len(frames)}")
            QTimer.singleShot(0, self, restore_next)

        QTimer.singleShot(0, self, restore_next)

    # ==========================================================================
    # PROJECTS
    # ==========================================================================
    def open_projects(self):
        if self.restoring_frames:
            return
        dialog = ProjectsDialog(self, self.session_folder)
        if not dialog.exec() or dialog.choice is None:
            return
        action, folder = dialog.choice
        if action == "new":
            self.new_session()
            return
        if self.session_folder is not None and Path(folder).resolve() == Path(self.session_folder).resolve():
            return
        try:
            data = read_project(Path(folder))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Projects", f"This project cannot be opened:\n{error}")
            return
        if not self.persist_project():
            return
        self.stop_hot_folder()
        self.activate_project(Path(folder), data)

    # ==========================================================================
    # CAMERA (direct control through gPhoto2)
    # ==========================================================================
    def project_prefix(self) -> str:
        title = str(self.session_info.get("shoot_title", "") if isinstance(self.session_info, dict) else "").strip()
        if title:
            return title
        return self.session_folder.name if self.session_folder is not None else "Frame"

    def open_camera(self):
        if self.camera_window is None:
            self.camera_window = CameraWindow(self, destination=lambda: self.session_folder,
                                              default_prefix=self.project_prefix,
                                              open_project=self.open_projects,
                                              measure_base=self.measure_film_base_spot,
                                              use_base=self.use_camera_film_base,
                                              roll_info=self.camera_roll_info,
                                              flat_gain=lambda: self.flat_gain,
                                              use_flat=self.use_camera_flat_field,
                                              flat_file=lambda: self.flat_path, look=self.render_live)
            self.camera_window.captured.connect(self.on_tether_captured)
        self.camera_window.update_state()
        self.camera_window.show()
        self.camera_window.raise_()
        self.camera_window.activateWindow()

    def import_frame(self, path: str) -> bool:
        if self.flat_path and Path(path).resolve() == self.flat_path:
            return False
        base, stats = self.load_preview(path)
        if base is None:
            return False
        self.items.append(FrameItem(index=len(self.items), path=path, base_positive=base, stats=stats,
                                    roll=self.current_roll))
        self.auto_rotate_new(self.items[-1])
        self.auto_crop_new(self.items[-1])
        return True

    def select_roll_folder(self):
        settings = app_settings()
        last_folder = settings.value("last_roll_folder", "", type=str)
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select the negatives folder",
            last_folder if os.path.isdir(last_folder) else "",
        )
        if not folder:
            return

        settings.setValue("last_roll_folder", folder)
        project_folder = Path(folder).resolve()
        if project_path(project_folder).is_file():
            if not self.persist_project():
                return
            try:
                project = read_project(project_folder)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "Session", str(error))
                return
            self.activate_project(project_folder, project)
            return
        if not self.persist_project():
            return
        self.session_timer.stop()

        files = sorted([
            os.path.join(folder, f) for f in os.listdir(folder)
            if f.lower().endswith(SUPPORTED_EXTS)
        ])

        if not files:
            QMessageBox.warning(self, "No files", "No compatible negatives found.")
            return

        dlg = QProgressDialog("Quick inversion of negatives...", "Cancel", 0, len(files), self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)

        previous_rolls = (self.roll_bases, self.current_roll)
        self.roll_bases, self.current_roll = {}, 0         # a new roll: the previous rolls' bases do not apply
        self._roll_cache = None
        self._log_cache.clear()
        previous_items, self.items = self.items, []
        failed = []
        # previews decode in parallel (LibRaw and NumPy release the GIL); frames are added in file order
        with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1), thread_name_prefix="smneg-import") as pool:
            jobs = [(path, None if self.flat_path and Path(path).resolve() == self.flat_path
                     else pool.submit(self.load_preview, path)) for path in files]
            for i, (path, job) in enumerate(jobs):
                dlg.setValue(i)
                while job is not None and not job.done() and not dlg.wasCanceled():
                    QApplication.processEvents()
                    time.sleep(0.01)
                if dlg.wasCanceled():
                    for _, pending in jobs:
                        if pending is not None:
                            pending.cancel()
                    break
                if job is None:
                    continue
                base, stats = job.result()
                if base is None:
                    failed.append(f"{Path(path).name}: {self.load_error(path)}")
                    continue
                self.items.append(FrameItem(index=len(self.items), path=path, base_positive=base, stats=stats))

        for item in self.items:              # judged once the roll is whole: its colour is the roll's
            self.auto_rotate_new(item)
            self.auto_crop_new(item)
        cancelled = dlg.wasCanceled()
        dlg.close()
        if cancelled or not self.items:
            self.items = previous_items
            self.roll_bases, self.current_roll = previous_rolls
            self._roll_cache = None
            if failed and not cancelled:
                QMessageBox.warning(self, "Import", "No frame could be read:\n" + "\n".join(failed[:10]))
            return
        if failed:
            QMessageBox.warning(self, "Import", f"{len(failed)} file(s) could not be read:\n"
                                + "\n".join(failed[:10]) + ("\n…" if len(failed) > 10 else ""))
        self.session_timer.stop()
        self.session_folder = None
        self.unread_frames = []
        self.camera_reference = {}
        self.current_page = self.current_idx = 0
        self.stack.setCurrentIndex(0)
        self.persist_project()
        settings.remove("active_project")
        settings.sync()
        self.watch_session_action.setEnabled(False)
        self.stop_hot_folder()
        self.setWindowTitle("SMneg | Film Negative Inversion")
        self.btn_session.setToolTip("")
        self.lbl_count.setText(f"{len(self.items)} Frames")
        self.current_page = 0
        self.current_idx = 0
        self.switch_to_grid_view()
        self.refresh_current_view()

    def refresh_current_view(self):
        if self.items and not self.restoring_frames:
            self.session_timer.start()
        total = len(self.items)
        if total > 0:
            start_num = self.current_page * self.PAGE_SIZE + 1
            end_num = min((self.current_page + 1) * self.PAGE_SIZE, total)
            self.lbl_batch_indicator.setText(f"Batch {self.current_page + 1} (Frames {start_num}-{end_num})")
        else:
            self.lbl_batch_indicator.setText("Batch 0 (0-0)")

        if self.stack.currentIndex() == 0:
            self.refresh_grid()
        else:
            self.update_large_view()
        self.update_info_bar()

    def refresh_grid(self):
        if self.zoom_cache is not None and self.zoom_cache[0] is not self.current_item():
            self.zoom_cache = None
        self.sync_tone_profile()
        start = self.current_page * self.PAGE_SIZE
        for s in range(self.PAGE_SIZE):
            idx = start + s
            card = self.cards[s]
            if idx < len(self.items):
                item = self.items[idx]
                card.setVisible(True)
                # A card is drawn again only when its picture changed (one edit used to redraw all six), and at
                # the card's size, not the 1600 px preview: a shot or a key press no longer stalls the window
                # and the Camera window's live view.
                params = self.frame_params(item) if self.engine == "scientific" and self.stats_for(item) is not None \
                    else None
                size = self.card_render_size(card)
                signature = self.card_signature(item, params, size)
                if self._card_signatures.get(s) != signature:
                    rendered = self.render_frame(item, self.thumb_base(item, size), show_clipping=item.show_clipping,
                                                 params=params)
                    card.update_card(item, rendered)
                    self._card_signatures[s] = signature
                card.set_active(idx == self.current_idx)
            else:
                card.setVisible(True)
                if self._card_signatures.pop(s, None) is not None or card.frame_idx != -1:
                    card.update_card(None, None)
                card.set_active(False)

    CARD_FIELDS = ("cyan", "magenta", "yellow", "density", "contrast", "saturation", "tone_profile", "rotation",
                   "mirror", "auto_crop", "manual_crop", "straighten", "sharpness", "show_clipping", "is_passed",
                   "shadows", "highlights", "curve", "balance", "skin", "black", "analysis")

    def card_signature(self, item, params, size):
        """Everything a grid card's picture and labels depend on: equal signatures, same card."""
        print_key = None if params is None else (
            params.base.tobytes(), params.slopes.tobytes(), params.anchor, params.mono, params.gamma,
            None if params.crosstalk is None else params.crosstalk.tobytes(), params.balance,
            None if params.bounds is None else params.bounds.tobytes())
        return (item.path, item.index, id(item.base_positive), size, self.engine, id(self._camera_matrix),
                tuple(getattr(item, field) for field in self.CARD_FIELDS), print_key,
                (id(self.cineon_cube), self.cineon_strength) if item.tone_profile == cineon.NAME else None)

    @staticmethod
    def card_render_size(card) -> int:
        """Long side to render a card at: its size on screen with some margin, in steps (a small resize of the
        window does not redraw everything)."""
        shown = max(card.image_label.width(), card.image_label.height())
        return int(min(1600, max(480, -(-shown * 1.5 // 160) * 160)))

    def thumb_base(self, item, size):
        """The frame's preview reduced to ``size`` (long side) for a grid card; the preview itself when it is
        hardly larger."""
        base = item.base_positive
        h, w = base.shape[:2]
        if max(h, w) <= size * 1.2:
            return base
        hit = self._thumb_cache.get(id(item))
        if hit is not None and hit[0] is base and hit[1] == size:
            return hit[2]
        scale = size / max(h, w)
        small = cv2.resize(base, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
        self._thumb_cache[id(item)] = (base, size, small)
        while len(self._thumb_cache) > 4 * self.PAGE_SIZE:
            self._thumb_cache.pop(next(iter(self._thumb_cache)))
        return small

    def update_large_view(self):
        self.sync_tone_profile()
        item = self.current_item()
        if not item:
            return
        if self.zoom_item is not None and self.zoom_item is not item:
            self.large_preview.canvas.reset_fit()
            self.end_zoom()
        if self.zoom_cache is not None and self.zoom_cache[0] is not item:
            self.zoom_cache = None
        rendered = self.render_item(item)
        self.large_preview.update_view(item, rendered)
        if self.zoom_item is item:
            self.schedule_zoom_refresh()

    def switch_to_large_view(self, frame_index: Optional[int] = None):
        if frame_index is not None and 0 <= frame_index < len(self.items):
            self.current_idx = frame_index
            self.current_page = self.current_idx // self.PAGE_SIZE
        self.stack.setCurrentIndex(1)
        self.update_large_view()

    def switch_to_grid_view(self):
        self.large_preview.canvas.reset_fit()
        self.end_zoom()
        self.stack.setCurrentIndex(0)
        self.refresh_grid()

    def on_frame_click(self, frame_index: int):
        self.current_idx = frame_index
        self.refresh_grid()

    def current_item(self) -> Optional[FrameItem]:
        if 0 <= self.current_idx < len(self.items):
            return self.items[self.current_idx]
        return None

    # ==========================================================================
    # FRAME AND BATCH NAVIGATION (6 FRAMES)
    # ==========================================================================
    def next_image(self):
        """Go forward one frame."""
        if self.current_idx < len(self.items) - 1:
            self.current_idx += 1
            self.current_page = self.current_idx // self.PAGE_SIZE
            self.refresh_current_view()

    def prev_image(self):
        """Go back one frame."""
        if self.current_idx > 0:
            self.current_idx -= 1
            self.current_page = self.current_idx // self.PAGE_SIZE
            self.refresh_current_view()

    def next_batch_six(self):
        """Jump forward 6 frames (Next 6 Frames)."""
        max_page = (len(self.items) - 1) // self.PAGE_SIZE
        if self.current_page < max_page:
            self.current_page += 1
            self.current_idx = self.current_page * self.PAGE_SIZE
            self.refresh_current_view()
        else:
            QMessageBox.information(self, "End of roll", "You are already on the last batch of 6 frames.")

    def prev_batch_six(self):
        """Jump back 6 frames (Previous 6 Frames)."""
        if self.current_page > 0:
            self.current_page -= 1
            self.current_idx = self.current_page * self.PAGE_SIZE
            self.refresh_current_view()
        else:
            QMessageBox.information(self, "Start of roll", "You are already on the first batch of 6 frames.")

    # ==========================================================================
    # KEYBOARD CONTROLLER
    # ==========================================================================
    def keyPressEvent(self, event: QKeyEvent):
        k = event.key()
        mod = event.modifiers()
        is_cmd = bool(mod & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))
        is_alt = bool(mod & Qt.KeyboardModifier.AltModifier)
        is_shift = bool(mod & Qt.KeyboardModifier.ShiftModifier)

        if k in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not is_cmd:      # walk the bars' controls
            self.focusNextPrevChild(k == Qt.Key.Key_Tab)
            return
        # Escape from a bar's control reached with Tab: the keys go back to the pictures
        if k == Qt.Key.Key_Escape and QApplication.focusWidget() not in (None, self):
            self.setFocus()
            return

        # leave the Enlarged view and go back to the Grid
        if k == Qt.Key.Key_Escape and self.large_preview.canvas.is_picking():
            self.cancel_pick()
            return
        if k == Qt.Key.Key_Escape:
            if self.large_preview.canvas.is_zoomed():
                self.large_preview.canvas.reset_fit()
            elif self.stack.currentIndex() == 1:
                self.switch_to_grid_view()
            return

        if k in (Qt.Key.Key_F1, Qt.Key.Key_Question):
            self.show_shortcuts()
            return

        # Undo / Redo / Export
        if is_cmd and k == Qt.Key.Key_Z:
            self.redo() if is_shift else self.undo()
            return
        if is_cmd and k == Qt.Key.Key_G:
            self.black_to_roll()
            return
        if is_cmd and k == Qt.Key.Key_E:
            self.export_contact_sheet() if is_shift else self.export_batch()
            return

        # -------------------------------------------------------------
        # 6-frame navigation (CMD + Shift + ← / → / Backspace)
        # -------------------------------------------------------------
        if is_cmd and is_shift:
            if k in (Qt.Key.Key_Left, Qt.Key.Key_Backspace):
                self.prev_batch_six()
                return
            elif k == Qt.Key.Key_Right:
                self.next_batch_six()
                return

        # Copy / Paste Settings
        if is_cmd and k == Qt.Key.Key_C:
            self.copy_settings()
            return
        elif is_cmd and is_shift and k == Qt.Key.Key_V:
            self.release_print_lock()
            return
        elif is_cmd and k == Qt.Key.Key_V:
            self.paste_settings()
            return

        # CMY / RGB (Q, W, E / A, S, D)
        if k == Qt.Key.Key_Q and not is_cmd:
            self.adjust_color("C", 1)
        elif k == Qt.Key.Key_A and not is_cmd:
            self.adjust_color("C", -1)
        elif k == Qt.Key.Key_W and not is_cmd:
            self.adjust_color("M", 1)
        elif k == Qt.Key.Key_S and not is_cmd:
            self.adjust_color("M", -1)
        elif k == Qt.Key.Key_E and not is_cmd:
            self.adjust_color("Y", 1)
        elif k == Qt.Key.Key_D and not is_cmd:
            self.adjust_color("Y", -1)

        # Up / Down arrows
        elif k == Qt.Key.Key_Up:
            if is_cmd:
                self.adjust_saturation(0.1)
            elif is_alt:
                self.adjust_contrast(0.05)
            else:
                self.adjust_density(1)
        elif k == Qt.Key.Key_Down:
            if is_cmd:
                self.adjust_saturation(-0.1)
            elif is_alt:
                self.adjust_contrast(-0.05)
            else:
                self.adjust_density(-1)

        # Left / Right arrows
        elif k == Qt.Key.Key_Left:
            if is_cmd:
                self.prev_image()          # one frame back
            else:
                self.rotate_ccw()          # rotate
        elif k == Qt.Key.Key_Right:
            if is_cmd:
                self.next_image()          # one frame forward
            else:
                self.rotate_cw()           # rotate

        # Tools
        elif k == Qt.Key.Key_M and not is_cmd:
            self.toggle_mirror()
        elif k in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Meta, Qt.Key.Key_Alt):
            return  # a lone modifier key press does nothing
        elif k == Qt.Key.Key_X and not is_cmd:
            self.toggle_clipping()
        elif k == Qt.Key.Key_C and not is_cmd:
            self.auto_crop_frames() if is_shift else self.toggle_auto_crop()
        elif k == Qt.Key.Key_P and not is_cmd:
            self.toggle_pass()
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.next_image()
        elif k == Qt.Key.Key_Space:
            self.toggle_view()
        elif k == Qt.Key.Key_Z and not is_cmd:
            self.open_zoom()
        elif k == Qt.Key.Key_O and not is_cmd:
            self.open_original()
        elif k == Qt.Key.Key_K and not is_cmd:
            self.auto_crop_frames() if is_shift else self.open_manual_crop()
        elif k == Qt.Key.Key_H and not is_cmd:
            self.toggle_hold()
        elif k == Qt.Key.Key_R and not is_cmd:
            self.reset_frame()
        elif k == Qt.Key.Key_J and not is_cmd:
            self.auto_rotate_frames()
        elif k == Qt.Key.Key_N and not is_cmd:
            self.clear_grey_picks() if is_shift else self.start_pick("grey")
        elif k == Qt.Key.Key_B and not is_cmd:
            self.clear_base_pick() if is_shift else self.start_pick("base")
        elif k == Qt.Key.Key_G and not is_cmd:
            self.clear_black_pick() if is_shift else self.start_pick("black")
        elif k == Qt.Key.Key_I and not is_cmd:
            self.clear_area_pick() if is_shift else self.start_pick("area")
        elif k == Qt.Key.Key_L and not is_cmd:
            self.toggle_auto_print()
        elif k == Qt.Key.Key_T and not is_cmd:
            self.cycle_tone_profile()
        elif k == Qt.Key.Key_U and not is_cmd:
            self.open_tone_dialog()

        else:
            super().keyPressEvent(event)
