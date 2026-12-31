# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The main window's flat field: the reference, and the job that applies it to a roll."""
from __future__ import annotations

import cv2
import numpy as np
from collections import deque
from pathlib import Path
from rawpy import LibRawError

from PySide6.QtWidgets import QFileDialog, QMessageBox

from . import preview_cache, scientific as sc
from .engine import load_flat_field
from .flat_field import flat_field_report, FLAT_FIELD_VERSION, RAW_EXTENSIONS


class FlatFieldPart:
    """The main window's flat field: the reference, and the job that applies it to a roll."""

    def update_flat_button(self):
        self.btn_flat.setText("Flat Field · On" if self.flat_gain is not None else "Flat Field")
        self.btn_flat.setToolTip(str(self.flat_path) if self.flat_path else "RAW reference of the diffuser without film; the empty holder may stay in place")

    def restore_flat_field(self, saved):
        self.flat_path = Path(saved).resolve() if saved else None
        self.flat_gain = None
        if self.flat_path:
            try:
                # the gain map is kept with the project's previews: the flat RAW is decoded once
                kept = preview_cache.gain_file(self.session_folder, self.flat_path, FLAT_FIELD_VERSION) \
                    if self.session_folder is not None else None
                self.flat_gain = preview_cache.read_gain(kept) if kept is not None else None
                if self.flat_gain is None:
                    self.flat_gain = load_flat_field(str(self.flat_path))
                    if kept is not None:
                        preview_cache.write_gain(kept, self.flat_gain)
            except (ValueError, OSError, RuntimeError, LibRawError, cv2.error) as error:
                self.statusBar().showMessage(f"Flat field unavailable: {error}", 15000)
        self.update_flat_button()

    def choose_flat_field(self):
        item = self.current_item()
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Flat Field")
        if self.flat_path:
            dialog.setText(f"Active reference: {self.flat_path.name}")
        else:
            dialog.setText("Choose the RAW scan of the light source without film.")
        use_selected = dialog.addButton("Use the selected frame", QMessageBox.ButtonRole.AcceptRole)
        use_selected.setEnabled(item is not None and Path(item.path).suffix.lower() in RAW_EXTENSIONS)
        browse = dialog.addButton("Choose a file…", QMessageBox.ButtonRole.ActionRole)
        disable = None
        if self.flat_path:
            disable = dialog.addButton("Disable", QMessageBox.ButtonRole.ActionRole)
        dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()
        clicked = dialog.clickedButton()
        if clicked == use_selected and item is not None:
            self.set_flat_field(Path(item.path))
            return
        if disable is not None and clicked == disable:
            self.set_flat_field(None)
            return
        if clicked != browse:
            return

        filename, _ = QFileDialog.getOpenFileName(
            self, "Flat-field reference (diffuser without film)",
            str(self.flat_path.parent) if self.flat_path else "",
            "RAW (" + " ".join(f"*{ext} *{ext.upper()}" for ext in sorted(RAW_EXTENSIONS)) + ")",
        )
        if filename:
            self.set_flat_field(Path(filename).resolve())

    def set_flat_field(self, reference):
        """Change the project's flat field (None: none). Every RAW frame, and every film base, is read again
        through it. That is a second or more per frame, so it runs on the worker threads: the window waits
        (disabled, progress in the status bar) but SMneg does not freeze, and the Camera window stays live.
        ``finish_flat_job`` applies the result; an error leaves everything as it was."""
        if self.flat_job is not None or self.restoring_frames:
            return
        if reference is not None:
            reference = reference.resolve()
            if reference.suffix.lower() not in RAW_EXTENSIONS:
                QMessageBox.warning(self, "Flat Field", "Select a RAW reference.")
                return
        frames = [item for item in self.items if reference is None or Path(item.path).resolve() != reference]
        raws = deque(item for item in frames if Path(item.path).suffix.lower() in RAW_EXTENSIONS)
        self.flat_job = {
            "reference": reference, "frames": frames, "total": len(raws), "pending": raws, "running": deque(),
            "updated": [], "gain": None, "bases": None,
            "gain_future": self.restore_worker.submit(load_flat_field, str(reference)) if reference else None,
        }
        self.centralWidget().setEnabled(False)
        self.statusBar().showMessage("Flat field · reading the reference…" if reference else "Flat field · off…")
        self.flat_timer.start()

    def advance_flat_job(self):
        """One step of the flat field change (a timer tick): start what can start, collect what is done."""
        job = self.flat_job
        if job is None:
            self.flat_timer.stop()
            return
        try:
            if job["gain_future"] is not None:
                if not job["gain_future"].done():
                    return
                job["gain"], job["gain_future"] = job["gain_future"].result(), None
            while job["pending"] and len(job["running"]) < self.RESTORE_WORKERS:
                item = job["pending"].popleft()
                job["running"].append((item, self.restore_worker.submit(self.load_preview, item.path, job["gain"])))
            while job["running"] and job["running"][0][1].done():
                item, future = job["running"].popleft()
                base, stats = future.result()
                if base is None:
                    raise ValueError(f"Unable to recompute {Path(item.path).name}.")
                job["updated"].append((item, base, stats))
                self.statusBar().showMessage(f"Flat field · {len(job['updated'])}/{job['total']}")
            if job["pending"] or job["running"]:
                return
            if job["bases"] is None:          # the rolls' film bases, through the new flat field
                job["bases"] = [(roll, entry, self.restore_worker.submit(self.measure_roll_base, entry, job["gain"]))
                                for roll, entry in sorted(self.roll_bases.items())]
                self.statusBar().showMessage("Flat field · film base…")
            if any(not future.done() for _roll, _entry, future in job["bases"]):
                return
        except (ValueError, OSError, RuntimeError, LibRawError, cv2.error) as error:
            self.end_flat_job()
            QMessageBox.warning(self, "Flat Field", str(error))
            return
        self.finish_flat_job(job)

    def end_flat_job(self):
        job, self.flat_job = self.flat_job, None
        self.flat_timer.stop()
        if job is not None:
            for _item, future in job["running"]:
                future.cancel()
        self.centralWidget().setEnabled(True)
        self.statusBar().clearMessage()

    def measure_roll_base(self, entry, gain):
        """A roll's film base through the flat field ``gain``, on the scans and at the place it was measured.
        Safe on worker threads. None when it cannot be measured again (scans gone or unreadable)."""
        files = entry["files"]
        if not files or not all(Path(f).is_file() for f in files):
            return None
        try:
            if entry["rect"] is not None:
                return self.measure_film_base_spot(files[0], entry["rect"], flat_field=gain)[0]
            scans = []
            for path in files:
                values = self.load_scan(path, flat_field=gain) if self.engine == "scientific" else sc.load_linear(
                    path, False, self.gain_for(path, gain))
                if values is None:
                    return None
                scans.append(values)
            # no place was kept: the centre of the scans, when that is the clear film measured before (their
            # rebate otherwise), and nothing at all when it is a picture: a picture's centre taken for the film
            # base colours the roll
            return sc.clear_film_base(scans, like=entry["base"])
        except ValueError:
            return None

    def finish_flat_job(self, job):
        reference, gain, frames = job["reference"], job["gain"], job["frames"]
        for item, base, stats in job["updated"]:
            if item.base_pick is not None and not item.base_pick_at and self.engine == "scientific":
                # picked before SMneg kept where: find the place on the old scan (the film of that base), read
                # it on the new one
                old = np.log10(np.clip(item.base_positive.reshape(-1, 3), 1e-5, None))
                near = np.all(np.abs(old - np.log10(np.asarray(item.base_pick))) < 0.02, axis=-1)
                if near.sum() >= 10:
                    item.base_pick = [float(v) for v in np.median(base.reshape(-1, 3)[near], axis=0)]
            item.base_positive, item.stats = base, stats
        self._log_cache.clear()
        selected = self.current_item()
        if selected is not None:
            self.current_idx = next(
                (index for index, item in enumerate(frames) if item is selected),
                min(self.current_idx, max(0, len(frames) - 1)),
            )
        self.clear_history()
        self.items = frames
        for index, item in enumerate(self.items):
            item.index = index
        self.current_page = self.current_idx // self.PAGE_SIZE
        self.lbl_count.setText(f"{len(self.items)} Frames")
        if not self.items:
            self.switch_to_grid_view()
        self.flat_path, self.flat_gain = reference, gain
        self.app_settings().setValue("flat_field_reference", str(reference) if reference else "")
        # the film base of each frame and of each roll are read through the new flat field too
        self.remeasure_base_picks()
        rebased, kept = False, []
        for roll, measured, future in job["bases"]:
            base, entry = future.result(), self.roll_bases.get(roll)
            if entry is not None and entry is not measured:
                # The roll's film base was picked again while the frames were being read (the Camera window
                # stays live): what was measured here is the base it replaced. Putting that value on the new
                # pick gave a roll the base of another exposure. The new pick was read through the old flat
                # field: it is measured again, on its own scans, through the new one.
                rebased = self.remeasure_base_reference(roll) or rebased
                continue
            if base is not None and entry is not None:
                rebased = self.set_base_reference(entry["files"], base=base, quiet=True, rect=entry["rect"], roll=roll,
                                                  live=entry.get("live")) or rebased
            elif entry is not None:
                kept.append(roll + 1)             # not measured again: the base stays as it was read before
        self._roll_cache = None
        self.end_flat_job()
        self.update_flat_button()
        self.persist_project()
        self.refresh_current_view()
        if gain is not None:
            lift, colour = flat_field_report(gain)
            self.statusBar().showMessage(
                f"Flat field {reference.name}: corners brightened up to {lift:+.0%}, colour evened by up to "
                f"{colour:.0%}" + (" · film base measured again through it" if rebased else "")
                + (f" · film base of roll {', '.join(map(str, kept))} not measured again (no clear film found on "
                   "its scan): pick it again" if kept else ""), 15000)
        else:
            self.statusBar().showMessage("Flat field off.", 6000)
        if self.camera_window is not None:
            self.camera_window.update_state()
            if gain is not None:
                self.camera_window.lbl_status.setText(f"Flat field {reference.name} is in use.")
