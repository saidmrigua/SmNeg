# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The main window's 3D LUTs for the Cineon tone profile."""
from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox

from . import cineon
from .toolbar import button_style


class LutPart:
    """The main window's 3D LUTs for the Cineon tone profile."""

    def update_lut_button(self):
        name = Path(self.cineon_path).stem if self.cineon_cube is not None else ""
        part = f" {self.cineon_strength} %" if name and self.cineon_strength != 100 else ""
        self.btn_lut.setText(f"LUT: {name}{part}" if name else "LUT: None")
        # the LUT belongs to the Cineon profile: on a frame with another profile it is shown faint, and says so
        item = self.current_item()
        used = item is not None and item.tone_profile == cineon.NAME
        self.btn_lut.setStyleSheet(button_style("field") + ("" if used else " QPushButton { color: #6B757B; }"))
        self.btn_lut.setToolTip(
            (f"{name}{part}\n\n" if name else "") +             # its whole name first: a long one is cut on the button
            ("" if used else "Not in use on this frame: its tone profile is not Cineon.\n\n") +
            "The 3D LUT (.cube file) of the Cineon tone profile: a print-film emulation or a grading look that takes\n"
            "Cineon log to the picture. Frames set to Cineon are shown through it; without one they get the standard\n"
            "Cineon conversion (a soft picture for grading). One LUT is in use at a time, for every project.\n"
            "DaVinci Resolve's film looks are listed when Resolve is installed. Strength mixes the LUT with the\n"
            "standard conversion.\n"
            + (f"Now: {self.cineon_path}\nMade for: {self.cineon_cube.display}" if name else "Now: none."))

    def restore_lut(self):
        """The LUT and its strength chosen in an earlier session, if the file is still there and still reads."""
        settings = self.app_settings()
        strength = settings.value("cineon_strength", 100, type=int)
        self.cineon_strength = strength if strength in self.LUT_STRENGTHS else 100
        path = settings.value("cineon_lut", "", type=str)
        if path:
            try:
                self.cineon_cube, self.cineon_path = cineon.read_cube(path), path
            except cineon.CubeError:
                self.cineon_cube, self.cineon_path = None, ""
        self.update_lut_button()

    def recent_luts(self) -> list:
        try:
            names = json.loads(self.app_settings().value("cineon_recent", "[]", type=str))
        except ValueError:
            names = []
        return [name for name in names if isinstance(name, str) and Path(name).is_file()][:self.RECENT_LUTS]

    @staticmethod
    def resolve_film_looks() -> list:
        """DaVinci Resolve's film-look LUTs, when Resolve is installed: they take Cineon log, which is what the
        Cineon profile makes. They stay in Resolve's folder; SMneg only reads them."""
        folders = [Path("/Library/Application Support/Blackmagic Design/DaVinci Resolve/LUT/Film Looks"),
                   Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Blackmagic Design/DaVinci Resolve/Support/LUT/Film Looks"]
        for folder in folders:
            if folder.is_dir():
                return sorted(folder.glob("*.cube"), key=lambda p: (not p.name.startswith("Rec709"), p.name))
        return []

    def lut_changed(self, message: str):
        self.update_lut_button()
        self.zoom_cache = None
        self.refresh_current_view()
        used = sum(1 for item in self.items if item.tone_profile == cineon.NAME)
        self.statusBar().showMessage(message + (f", on {used} frame{'s' if used != 1 else ''} set to Cineon." if used
                                               else ". Set a frame's TONE to Cineon (T) to see it."), 9000)

    def set_lut(self, path) -> bool:
        """Use this .cube file for the Cineon profile (None or "": no LUT). False when the file is not usable."""
        cube = None
        if path:
            try:
                cube = cineon.read_cube(path)
            except cineon.CubeError as error:
                QMessageBox.warning(self, "3D LUT", str(error))
                return False
        self.cineon_cube, self.cineon_path = cube, str(path) if cube is not None else ""
        settings = self.app_settings()
        settings.setValue("cineon_lut", self.cineon_path)
        if cube is not None:
            recent = [self.cineon_path] + [name for name in self.recent_luts() if name != self.cineon_path]
            settings.setValue("cineon_recent", json.dumps(recent[:self.RECENT_LUTS]))
        self.lut_changed(f"3D LUT: {Path(self.cineon_path).name} ({cube.size} points a side, made for {cube.display})"
                         if cube is not None else "3D LUT: none")
        return True

    def set_lut_strength(self, percent: int):
        self.cineon_strength = percent if percent in self.LUT_STRENGTHS else 100
        self.app_settings().setValue("cineon_strength", self.cineon_strength)
        self.lut_changed(f"3D LUT strength: {self.cineon_strength} %")

    @staticmethod
    def smneg_looks() -> list:
        """The looks that come with SMneg (assets/looks/*.cube): they take the Cineon profile's values."""
        folder = Path(__file__).with_name("assets") / "looks"
        return sorted(folder.glob("*.cube")) if folder.is_dir() else []

    def lut_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.submenus = []                  # kept with the menu: Python must not let go of them before it
        menu.addAction("Choose a .cube file…").setData(("choose", None))
        own = self.smneg_looks()
        if own:
            mine = QMenu("SMneg looks", menu)
            menu.addMenu(mine)
            menu.submenus.append(mine)
            for look in own:
                action = mine.addAction(look.stem)
                action.setData(("file", str(look)))
                action.setCheckable(True)
                action.setChecked(str(look) == self.cineon_path)
        looks = self.resolve_film_looks()
        if looks:
            resolve = QMenu("DaVinci Resolve film looks", menu)
            menu.addMenu(resolve)
            menu.submenus.append(resolve)
            for look in looks:
                action = resolve.addAction(look.stem)
                action.setData(("file", str(look)))
                action.setCheckable(True)
                action.setChecked(str(look) == self.cineon_path)
        recent = [name for name in self.recent_luts() if Path(name) not in looks and Path(name) not in own]
        if recent:
            menu.addSeparator()
            for name in recent:
                action = menu.addAction(Path(name).stem)
                action.setData(("file", name))
                action.setCheckable(True)
                action.setChecked(name == self.cineon_path)
        menu.addSeparator()
        strength = QMenu(f"Strength: {self.cineon_strength} %", menu)
        menu.addMenu(strength)
        menu.submenus.append(strength)
        strength.setEnabled(self.cineon_cube is not None)
        for percent in self.LUT_STRENGTHS:
            action = strength.addAction(f"{percent} %")
            action.setData(("strength", percent))
            action.setCheckable(True)
            action.setChecked(percent == self.cineon_strength)
        none = menu.addAction("No LUT (standard Cineon conversion)")
        none.setData(("file", None))
        none.setEnabled(self.cineon_cube is not None)
        return menu

    def open_lut_menu(self):
        menu = self.lut_menu()
        picked = menu.exec(self.btn_lut.mapToGlobal(self.btn_lut.rect().bottomLeft()))
        if picked is None or not picked.data():
            return
        kind, value = picked.data()
        if kind == "choose":
            start = str(Path(self.cineon_path).parent) if self.cineon_path else ""
            path, _filter = QFileDialog.getOpenFileName(self, "3D LUT", start, "3D LUT (*.cube)")
            if path:
                self.set_lut(path)
        elif kind == "file":
            self.set_lut(value)
        elif kind == "strength":
            self.set_lut_strength(value)
