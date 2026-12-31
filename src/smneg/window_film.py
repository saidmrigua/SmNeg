# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The main window's film: the film profile, the film base reference, and the rolls of a project."""
from __future__ import annotations

import cv2
import numpy as np
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from . import film_profile as fp, scientific as sc
from .engine import decoded_rect
from .flat_field import FLAT_FIELD_VERSION, RAW_EXTENSIONS
from .window_common import _DEFAULT, fp_safe_name, SUPPORTED_EXTS


class FilmPart:
    """The main window's film: the film profile, the film base reference, and the rolls of a project."""

    @staticmethod
    def film_profile_dir() -> Path:
        return Path.home() / "Documents" / "SmNeg" / "film_profiles"

    def calibrate_film_from_chart(self, item, points):
        raw = item.base_positive                               # linear scan (the profile acts at render only)
        if item.base_pick is not None:
            base, origin = np.asarray(item.base_pick, float), "picked"
        else:
            base, origin = sc.estimate_base(raw)
        quad = fp._order_quad(points)
        sides = np.linalg.norm(quad - np.roll(quad, -1, axis=0), axis=1)
        radius = max(2.0, 0.22 * float(np.min(sides)) / (fp.ROWS - 1))
        _, patches, chart = fp.best_layout(raw, points, base, radius)      # which chart, and which way round
        if np.any(patches.max(1) >= sc.SATURATED):
            QMessageBox.warning(self, "Film calibration", "Some patches are clipped in the scan. Scan with less "
                                                           "exposure (or flat field) and retry.")
            return
        film = self.session_info.get("film", "") if isinstance(self.session_info, dict) else ""
        default = f"{film or 'Film'} {datetime.now():%Y-%m-%d}"
        profile = fp.fit_film_profile(patches, base, name=default, chart=chart)
        if not fp.read_well(profile):          # not a chart SMneg knows, or not its corner patches
            why = (f"This chart was not read: after the calibration its colours are still "
                   f"{profile.delta_e_after:.1f} away from the chart's own on average (a chart that is read gives "
                   "less than 5).\n\n"
                   "The four clicks go on the centres of the corner patches (dark skin, bluish green, white, black) "
                   "of a ColorChecker Classic 24 or a Spyder Checkr 24, with the whole chart in the picture, evenly "
                   "lit and not clipped.")
            if not fp.is_usable(profile):      # the fit did not even end on values a profile can hold
                QMessageBox.warning(self, "Film calibration", why + "\n\nNo film profile was made.")
                keep = False
            else:
                keep = QMessageBox.question(
                    self, "Film calibration",
                    why + "\n\nA profile made from a chart that was not read takes the colour out of every picture "
                          "of the roll. Keep it anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
            if not keep:
                self.statusBar().showMessage("No film profile made: the chart was not read.", 8000)
                return
        note = "" if origin in ("rebate", "picked") else (
            "\n\nNote: no rebate was found on this frame; the film base was estimated. Pick it with B "
            "for a more precise calibration.")
        text = (f"Chart read: {chart.name}\n"
                f"Chart colour error (CIEDE2000, mean of 24 patches):\n"
                f"   without crosstalk correction: {profile.delta_e_before:.2f}\n"
                f"   with the calibrated profile:  {profile.delta_e_after:.2f}\n"
                f"Grey patches chroma: {profile.grey_chroma_after:.2f}\n"
                f"Film contrast (gamma): {profile.gamma:.3f}{note}\n\nName of the film profile:")
        name, ok = QInputDialog.getText(self, "Film calibration", text, text=default)
        if not ok or not name.strip():
            return
        profile.name = name.strip()
        profile.source = Path(item.path).name
        path = self.film_profile_dir() / (fp_safe_name(profile.name) + ".json")
        try:
            profile.save(path)
        except OSError as error:
            QMessageBox.warning(self, "Film calibration", f"Unable to save the profile: {error}")
            return
        self.set_film_profile(str(path), chart_known=True)

    MIN_BALANCE_FRAMES = 6

    def save_roll_balance(self):
        """Keep the dye balance measured on this roll, to reuse it on short rolls or single frames of the
        same film scanned on the same set-up (a balance estimated on one frame alone is much less reliable)."""
        if self.engine != "scientific":
            QMessageBox.information(self, "Film profile", "The roll balance belongs to the Scientific engine.")
            return
        number = self.active_roll()
        stats = [s for s in (self.stats_for(item) for item in self.items if item.roll == number)
                 if s is not None and not s.mono]
        if len(stats) < self.MIN_BALANCE_FRAMES:
            QMessageBox.information(
                self, "Film profile", f"A reliable balance needs at least {self.MIN_BALANCE_FRAMES} colour frames "
                                      f"with varied subjects (this roll has {len(stats)}).")
            return
        slopes = sc.roll_model(stats, None, self.roll_base(number)).slopes   # the roll's own, without a profile
        film = self.session_info.get("film", "") if isinstance(self.session_info, dict) else ""
        default = f"{film or 'Film'} balance {datetime.now():%Y-%m-%d}"
        name, ok = QInputDialog.getText(
            self, "Film profile", f"Dye balance of this roll ({len(stats)} frames): R {slopes[0]:.3f}  G 1.000  "
                                  f"B {slopes[2]:.3f}\nName (film + light source):", text=default)
        if not ok or not name.strip():
            return
        profile = fp.FilmProfile(name=name.strip(), matrix=np.eye(3).tolist(),
                                 slopes=[round(float(v), 6) for v in slopes], gamma=sc.FILM_GAMMA,
                                 chart=f"roll balance ({len(stats)} frames)",
                                 source=Path(self.items[0].path).parent.name)
        path = self.film_profile_dir() / (fp_safe_name(profile.name) + ".json")
        try:
            profile.save(path)
        except OSError as error:
            QMessageBox.warning(self, "Film profile", f"Unable to save the profile: {error}")
            return
        self.statusBar().showMessage(f"Roll balance saved: {path}  (FILM → Load film profile… to use it on another roll)", 10000)

    def choose_film_profile(self):
        start = str(self.film_profile_dir()) if self.film_profile_dir().is_dir() else ""
        filename, _ = QFileDialog.getOpenFileName(self, "Film profile", start, "SMneg film profile (*.json)")
        if filename:
            self.set_film_profile(filename)

    def set_film_profile(self, path, quiet=False, chart_known=False) -> bool:
        """Load (empty path: remove) the film profile. It acts at render time: nothing is re-read.
        ``chart_known``: just made here, and how its chart was read has been said already."""
        profile = None
        if path:
            try:
                profile = fp.load_film_profile(path)
            except (OSError, ValueError) as error:
                message = f"Film profile not loaded ({Path(path).name}): {error}"
                self.statusBar().showMessage(message, 15000) if quiet else QMessageBox.warning(self, "Film profile", message)
                path, profile = "", None
        if profile is not None and not quiet:
            if not chart_known and fp.chart_not_read(profile) and QMessageBox.question(
                    self, "Film profile",
                    f"The chart behind \"{profile.name}\" was not read: after the calibration its colours were still "
                    f"{profile.delta_e_after:.1f} away from the chart's own on average (a chart that is read gives "
                    "less than 5).\n\nA profile made from a chart that was not read takes the colour out of every "
                    "picture of the roll.\n\nUse it anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return False
        self.film_profile, self.film_profile_path = profile, str(path or "")
        self._roll_cache = None
        self._log_cache.clear()
        self.zoom_cache = None
        self.btn_film.setText(profile.name if profile else "Auto")
        tip = self.FILM_TIP
        if profile:                              # its whole name first: a long one is cut on the button
            detail = (f"{profile.chart}: ΔE00 {profile.delta_e_before} → {profile.delta_e_after}"
                      if profile.delta_e_after is not None else profile.chart)
            tip = f"{profile.name}\n{path}\n{detail} · gamma {profile.gamma}"
        self.btn_film.setToolTip(tip)
        if not quiet:
            self.persist_project()
            if self.items:
                self.refresh_current_view()
            if profile and self.engine != "scientific":
                self.statusBar().showMessage("The film profile is used by the Scientific engine.", 6000)
        return True

    # ==========================================================================
    # FILM BASE REFERENCE (scans of clear film, e.g. the roll's leader)
    # ==========================================================================
    def choose_base_reference(self):
        filenames, _ = QFileDialog.getOpenFileNames(
            self, "Scans of clear film (1 to 3, same camera exposure as the roll)", str(self.flat_path.parent)
            if self.flat_path else "", "Scans (" + " ".join(f"*{ext}" for ext in SUPPORTED_EXTS) + ")")
        if filenames:
            self.set_base_reference(filenames[:3])

    # ---- rolls: several rolls of film in one project, each with its own film base
    def active_roll(self) -> int:
        """The roll the main window acts on: the selected frame's (the one being shot when there is no frame)."""
        item = self.current_item()
        return item.roll if item is not None else self.current_roll

    def roll_numbers(self) -> list:
        return sorted({item.roll for item in self.items} | set(self.roll_bases) | {self.current_roll})

    def roll_base(self, roll):
        entry = self.roll_bases.get(roll)
        return None if entry is None else entry["base"]

    # the selected roll's film base, as the single reference of a project used to be read
    @property
    def base_reference(self):
        return self.roll_base(self.active_roll())

    @property
    def base_reference_files(self):
        return list((self.roll_bases.get(self.active_roll()) or {}).get("files", []))

    @property
    def base_reference_rect(self):
        return (self.roll_bases.get(self.active_roll()) or {}).get("rect")

    @property
    def base_reference_flat(self):
        return (self.roll_bases.get(self.active_roll()) or {}).get("flat", "")

    def start_roll(self) -> int:
        """A new roll for the frames that come next. An empty roll without a film base is reused."""
        used = any(item.roll == self.current_roll for item in self.items) or self.current_roll in self.roll_bases
        if used:
            self.current_roll = max(self.roll_numbers()) + 1
        return self.current_roll

    def renumber_rolls(self):
        """Rolls are numbered 0, 1, 2 … in the order their first frame appears; rolls without frames follow."""
        order = []
        for roll in [item.roll for item in self.items] + sorted(self.roll_bases) + [self.current_roll]:
            if roll not in order:
                order.append(roll)
        mapping = {old: new for new, old in enumerate(order)}
        for item in self.items:
            item.roll = mapping[item.roll]
        self.roll_bases = {mapping[roll]: entry for roll, entry in self.roll_bases.items()}
        self.current_roll = mapping[self.current_roll]
        self._roll_cache = None
        self._log_cache.clear()

    def split_roll_here(self):
        """The selected frame and those after it in its roll become a new roll (its own base and balance)."""
        item = self.current_item()
        if item is None:
            return
        index = next(i for i, other in enumerate(self.items) if other is item)
        if index == 0 or self.items[index - 1].roll != item.roll:
            self.statusBar().showMessage(f"Frame #{index + 1:02d} already starts roll {item.roll + 1}.", 6000)
            return
        old, new = item.roll, max(self.roll_numbers()) + 1
        last = old == self.current_roll
        for other in self.items[index:]:
            if other.roll != old:
                break
            other.roll = new
        if last:                                  # shooting goes on in the roll that now ends the project
            self.current_roll = new
        self.renumber_rolls()
        self.persist_project()
        self.refresh_current_view()
        self.statusBar().showMessage(
            f"Roll {item.roll + 1} starts at frame #{index + 1:02d}: it has its own film base and colour balance "
            "(pick its base with B on a frame, or in the Camera window).", 10000)

    def join_roll_with_previous(self):
        """The selected frame's roll becomes part of the roll before it."""
        item = self.current_item()
        if item is None:
            return
        first = next(i for i, other in enumerate(self.items) if other.roll == item.roll)
        if first == 0:
            self.statusBar().showMessage("This is the first roll of the project.", 6000)
            return
        old, previous = item.roll, self.items[first - 1].roll
        for other in self.items:
            if other.roll == old:
                other.roll = previous
        entry = self.roll_bases.pop(old, None)
        if entry is not None and previous not in self.roll_bases:
            self.roll_bases[previous] = entry
        if self.current_roll == old:
            self.current_roll = previous
        self.renumber_rolls()
        self.persist_project()
        self.refresh_current_view()
        self.statusBar().showMessage(f"Joined with roll {item.roll + 1}.", 6000)

    def set_base_reference(self, paths, base=None, quiet=False, rect=None, roll=None, live=None) -> bool:
        """Measure the film base on scans of clear film and use it for a whole roll (None: remove).
        ``roll`` is the roll it belongs to (None: the selected frame's). ``base`` restores a saved measurement
        without re-reading the files; ``rect`` is where on the scan it was picked (Camera window), else the
        centre of the scans is measured; ``live`` is the same base on the live view (Positive preview)."""
        roll = self.active_roll() if roll is None else roll
        if paths is None:
            self.roll_bases.pop(roll, None)
        else:
            if base is None:
                scans = []
                for path in paths:
                    values = self.load_scan(path) if self.engine == "scientific" else sc.load_linear(
                        path, False, self.gain_for(path))
                    if values is None:
                        QMessageBox.warning(self, "Film base", f"Unable to read {Path(path).name}: {self.load_error(path)}")
                        return False
                    scans.append(values)
                try:
                    base, spread, orange = sc.measure_film_base(scans)
                except ValueError as error:
                    QMessageBox.warning(self, "Film base", str(error))
                    return False
                problems = []
                if spread > sc.CLEAR_FILM_SPREAD:
                    problems.append("the scans are not uniform (picture or holder inside?)")
                if orange > sc.ORANGE_MASK:
                    problems.append("there is no orange mask (bare light, or B&W film?)")
                if problems and not quiet and QMessageBox.question(
                        self, "Film base", "Check the scans: " + "; ".join(problems) + ".\nUse them anyway?") \
                        != QMessageBox.StandardButton.Yes:
                    return False
            self.roll_bases[roll] = {
                "base": np.asarray(base, np.float32), "files": [str(p) for p in paths],
                "rect": [float(v) for v in rect] if rect is not None else None, "flat": self.flat_tag(),
                "live": [float(v) for v in live] if live is not None else None,
            }
        self._roll_cache = None
        self._log_cache.clear()
        self.zoom_cache = None
        if not quiet:
            self.persist_project()
            if self.items:
                self.refresh_current_view()
            entry = self.roll_bases.get(roll)
            which = f" of roll {roll + 1}" if len(self.roll_numbers()) > 1 else ""
            self.statusBar().showMessage(
                f"Film base reference{which}: " + (", ".join(Path(p).name for p in entry["files"])
                                                   if entry is not None else "removed (automatic)"), 8000)
        return True

    def measure_film_base_spot(self, path, rect, flat_field=_DEFAULT):
        """The film base in a region (x0, y0, x1, y1) of the camera's frame on a scan of the roll's clear film
        (the Camera window's Pick film base), read like the roll's frames (same decode and flat field). Safe on
        worker threads. Returns (base, share, orange) as scientific.measure_base_region; ValueError when it
        cannot."""
        gain = self.gain_for(path, flat_field)
        values = self.load_scan(path, flat_field=gain) if self.engine == "scientific" else sc.load_linear(
            path, False, gain)
        if values is None:
            raise ValueError(f"Unable to read {Path(path).name}: {self.load_error(path)}")
        return sc.measure_base_region(values, decoded_rect(path, rect))

    def use_camera_film_base(self, path, base, rect=None, live=None, new_roll=False):
        """The Camera window measured the film base on the clear film: it becomes the reference of the roll
        being shot, or of a new roll that starts with the next shots (``new_roll``)."""
        if new_roll:
            self.start_roll()
        if self.set_base_reference([path], base=base, rect=rect, roll=self.current_roll, live=live) \
                and self.engine != "scientific":
            self.statusBar().showMessage(f"Film base reference set from {Path(path).name}: the Scientific engine "
                                         "uses it (ENGINE menu); the Classic engine measures each frame.", 12000)

    def render_live(self, values, frozen=False):
        """A live-view frame, given as the linear values its RAW would hold, drawn as the editor draws the frames
        of the roll being shot: its film base and colour, the film profile, Auto print, and the tone profile,
        contrast and saturation of the roll's last frame. None with the Classic engine (the Camera window then
        uses its own quick inversion)."""
        if self.engine != "scientific":
            return None
        state = self._live_look
        state["count"] += 1
        if state["params"] is None or state["roll"] != self.current_roll or (not frozen and state["count"] % 6 == 0):
            small = cv2.resize(values, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            shot = [item for item in self.items if item.roll == self.current_roll]
            roll = self.roll(self.current_roll) if shot else None
            picked = self.roll_base(self.current_roll)
            # the film in the holder is the roll's: its base, not one guessed from a small live frame
            known = roll.base if roll is not None else picked
            if known is not None:
                h, w = small.shape[:2]
                centre = small[h // 5:h - h // 5, w // 5:w - w // 5]
                if float((centre > np.asarray(known, np.float32) * 1.25).any(axis=-1).mean()) > 0.05:
                    known = roll = picked = None      # clearer than the roll's film: another film, or no film
            stats = sc.frame_stats(small, base=known)
            roll = roll or sc.roll_model([stats], self.film_profile, picked)
            if roll is None:
                return None
            params = sc.frame_params(stats, roll, self.film_profile, auto_print=True,
                                     meter=sc.METER_STRENGTHS[self.meter])
            old = state["params"]
            if old is not None and state["roll"] == self.current_roll and old.mono == params.mono:
                # exposure and print ends move in steps of a third, so the picture does not pump
                params.anchor = old.anchor + 0.35 * (params.anchor - old.anchor)
                if old.bounds is not None and params.bounds is not None:
                    params.bounds = old.bounds + 0.35 * (params.bounds - old.bounds)
            state.update(params=params, roll=self.current_roll)
        last = next((item for item in reversed(self.items) if item.roll == self.current_roll), None)
        options = dict(camera_matrix=self._camera_matrix, denoise=False,
                       profile=last.tone_profile if last else "Natural",
                       contrast=last.contrast if last else 1.0, saturation=last.saturation if last else 1.0)
        picture = None
        renderer = self.gpu_renderer()
        if renderer is not None:
            picture = renderer.render(values, state["params"], **options)
        if picture is None:
            picture = sc.render(values, state["params"], **options)
        return picture

    def camera_roll_info(self) -> dict:
        """What the Camera window shows and asks about the roll being shot."""
        entry = self.roll_bases.get(self.current_roll) or {}
        return {"roll": self.current_roll, "rolls": len(self.roll_numbers()),
                "frames": sum(1 for item in self.items if item.roll == self.current_roll),
                "files": list(entry.get("files", [])), "live": entry.get("live")}

    def use_camera_flat_field(self, path) -> bool:
        """The Camera window shot the light without film: it becomes the project's flat field."""
        self.set_flat_field(Path(path))
        return self.flat_job is not None          # under way: finish_flat_job tells the Camera window

    @staticmethod
    def _base_data(entry):
        data = {"files": entry["files"], "base": [float(v) for v in entry["base"]], "flat": entry.get("flat", "")}
        if entry.get("rect") is not None:
            data["rect"] = entry["rect"]
        if entry.get("live") is not None:
            data["live"] = entry["live"]
        return data

    def base_reference_data(self):
        """The selected roll's film base, as a project with one roll saves it (and older versions read it)."""
        entry = self.roll_bases.get(self.active_roll())
        return None if entry is None else self._base_data(entry)

    def rolls_data(self):
        """Every roll's film base, and the roll being shot, for the project file."""
        return {"current": self.current_roll,
                "bases": {str(roll): self._base_data(entry) for roll, entry in sorted(self.roll_bases.items())}}

    def restore_rolls(self, data):
        """The rolls of a saved project (a project saved before rolls existed has one roll, 0)."""
        self.roll_bases, self.current_roll = {}, 0
        rolls = data.get("film_rolls")
        saved = {}
        if isinstance(rolls, dict):
            saved = {int(key): value for key, value in (rolls.get("bases") or {}).items()}
            self.current_roll = int(rolls.get("current", 0))
        elif data.get("film_base_reference"):
            saved = {0: data["film_base_reference"]}
        for roll, entry in saved.items():
            rect = entry.get("rect")
            live = entry.get("live")
            self.roll_bases[roll] = {
                "base": np.asarray(entry["base"], np.float32), "files": [str(p) for p in entry.get("files", [])],
                "rect": rect if isinstance(rect, list) and len(rect) == 4 else None,
                "flat": entry.get("flat") or "",            # projects before: no flat field recorded
                "live": live if isinstance(live, list) and len(live) == 3 else None,
            }
        self._roll_cache = None
        self._log_cache.clear()
        self.zoom_cache = None

    def gain_for(self, path, flat_field=_DEFAULT):
        """The flat field ``path`` is read through, or None: it evens out RAWs, not a TIFF or a JPEG.

        ``flat_field``: another gain map than the project's (the one a flat field change is bringing in)."""
        if Path(path).suffix.lower() not in RAW_EXTENSIONS:
            return None
        return self.flat_gain if flat_field is _DEFAULT else flat_field

    def flat_tag(self) -> str:
        """Which flat field the scans are read through (its file and the gain's version), "" for none."""
        return f"{self.flat_path}|v{FLAT_FIELD_VERSION}" if self.flat_path and self.flat_gain is not None else ""

    def remeasure_base_reference(self, roll=None) -> bool:
        """Measure the rolls' film bases again through the flat field now in use (they were set through
        another): on the same scans, at the same place. ``roll``: only that roll. False when nothing could be
        measured again (scans gone: the old values stay)."""
        done = False
        for number in ([roll] if roll is not None else sorted(self.roll_bases)):
            entry = self.roll_bases.get(number)
            if entry is None:
                continue
            base = self.measure_roll_base(entry, self.flat_gain)
            if base is None:                 # scans gone, or no clear film found on them: the old values stay
                continue
            done = self.set_base_reference(entry["files"], base=base, quiet=True, rect=entry["rect"], roll=number,
                                           live=entry.get("live")) or done
        return done

    def reconcile_base_reference(self):
        """After a project's flat field is restored: a film base measured through another flat field (or an
        older version of it) is measured again, so the orange mask and the frames agree."""
        stale = [roll for roll, entry in self.roll_bases.items() if (entry.get("flat") or "") != self.flat_tag()]
        if [roll for roll in stale if self.remeasure_base_reference(roll)]:
            self.statusBar().showMessage("Film base reference measured again through the current flat field", 8000)

    def remeasure_base_picks(self, items=None):
        """Frames whose film base was picked by hand: measure it again where it was picked (after the flat field
        changed, the scan's values there changed with it)."""
        if self.engine != "scientific":
            return
        for item in items if items is not None else self.items:
            if item.base_pick is None or not item.base_pick_at or item.base_positive is None:
                continue
            h, w = item.base_positive.shape[:2]
            x0, y0, x1, y1 = item.base_pick_at
            region = (slice(int(y0 * h), max(int(y1 * h), int(y0 * h) + 1)),
                      slice(int(x0 * w), max(int(x1 * w), int(x0 * w) + 1)))
            values = item.base_positive[region].reshape(-1, 3)
            values = values[values.max(-1) < sc.SATURATED]
            if len(values):
                item.base_pick = [float(v) for v in np.median(values, axis=0)]

    def clear_base_pick(self):
        item = self.current_item()
        if item is None or item.base_pick is None:
            return
        self.begin_edit()
        item.base_pick = None
        item.base_pick_at = None
        self.refresh_current_view()
        self.statusBar().showMessage("Film base: automatic detection", 4000)
