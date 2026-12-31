# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Pictures taken on the camera itself: Watch, and the ones nothing was waiting for."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QProcess, QTimer
from PySide6.QtWidgets import QMessageBox

from .flat_field import RAW_EXTENSIONS
from .hot_folder import HotFolder
from .tether import friendly_error, is_claim_error, place_incoming, TetherError, WATCH_STAGING

LEFT_BEHIND_S = 5.0                  # a RAW that has sat this long in an incoming folder: nothing is bringing it in
LEFT_ALONE_KEPT = 200                # pictures left behind the user chose to leave there: not asked about again


class IncomingPart:
    """Pictures taken on the camera itself: Watch, and the ones nothing was waiting for."""

    # ------------------------------------------------------------------ watch (camera shutter / cable release)
    def toggle_watch(self, on: bool):
        if on:
            self.watch_retried = False
            self.start_watch()
        else:
            self.stop_watch()

    def start_watch(self):
        folder = self.destination()
        if not self.connected or folder is None or self.watch_process is not None:
            if self.watch_process is None:
                self.chk_watch.setChecked(False)
            return
        if self.busy:                      # a live-view frame or a setting is on its way: start right after
            QTimer.singleShot(150, self.start_watch)
            return
        if self.events:
            staging = Path(folder) / WATCH_STAGING
            self.watch_staging = staging
            self.run(lambda: self.camera.watch(True, staging), self._helper_watch_started, "Starting Watch…")
            return
        self.chk_live.setChecked(False)
        self.watch_staging = Path(folder) / WATCH_STAGING
        try:
            self.watch_staging.mkdir(exist_ok=True)
            command = self.camera.watch_command(self.watch_staging)
        except (OSError, TetherError) as error:
            self.chk_watch.setChecked(False)
            self.lbl_status.problem(f"Watch not started: {error}")
            return
        self.watch_inbox = HotFolder(self.watch_staging, tuple(RAW_EXTENSIONS) + (".jpg", ".jpeg", ".tif", ".tiff",
                                                                                ".heif", ".hif"))
        process = QProcess(self)
        process.setProgram(command[0])
        process.setArguments(command[1:])
        process.finished.connect(self.watch_finished)
        self.watch_process = process
        process.start()
        self.watch_timer.start()
        self.lbl_status.setText("Watching: take pictures with the camera's shutter or your cable release.")
        self.update_state()

    def _helper_watch_started(self, _result, error):
        if error:
            self.chk_watch.blockSignals(True)
            self.chk_watch.setChecked(False)
            self.chk_watch.blockSignals(False)
            self.lbl_status.problem(f"Watch not started: {error}")
            return
        self.lbl_status.setText("Watching: take pictures with the camera's shutter or your cable release.")

    def place_watched_file(self, staged):
        """A picture the helper says has arrived (one of SHOOT's, or taken on the camera): give it the project's
        next name (RAW only)."""
        staged = Path(staged)
        raw = staged.suffix.lower() in RAW_EXTENSIONS
        folder = self.destination()
        if folder is None:
            if raw:
                self.lbl_status.problem(f"{staged.name} came from the camera with no project open: it waits in "
                                        f"{staged.parent}.")
            return
        if not staged.exists():
            if not raw or str(staged) in self.swept:
                return                              # a JPEG nobody keeps, or the sweep was quicker than the event
            # the camera library saved it where its last shot went, not where the helper thought
            elsewhere = [place / staged.name for place in self.incoming_folders(folder)
                         if (place / staged.name).is_file()]
            if not elsewhere:
                self.lbl_status.problem(f"The camera says it sent {staged.name}, but the file is not on the "
                                        "computer. It may still be on the card.")
                return
            staged = elsewhere[0]
        prefix = self.file_prefix()
        try:
            target = place_incoming(staged, Path(folder), prefix, RAW_EXTENSIONS)
        except OSError as error:
            self.lbl_status.problem(f"Could not move {staged.name}: {error}")
            return
        if target is not None:
            took = ""
            if self.pending_shots:                       # one of SHOOT's own: how long from the press
                took = f" · {time.monotonic() - self.pending_shots.popleft():.1f} s"
            self.lbl_status.setText(self.pending_text(f"Received {target.name}{took}."))
            self.captured.emit([target])
            self.update_next_name()

    # ------------------------------------------------------------------ pictures nothing was waiting for
    @staticmethod
    def incoming_folders(folder) -> list:
        """Where a picture from the camera can be waiting: the project's incoming folder, and those of the film
        base, exposure and flat-field shots (Nikon's SDK saves a picture taken on the camera where the last
        shot it was asked for went)."""
        folder = Path(folder)
        return [folder / WATCH_STAGING, *sorted((folder / ".smneg").glob(f"*/{WATCH_STAGING}"))]

    def waiting_pictures(self, folder) -> list:
        """RAW files that have sat in an incoming folder for a while, oldest first, each with the time it was
        written: nothing is about to bring them in."""
        now = time.time()
        found = []
        for place in self.incoming_folders(folder):
            try:
                entries = list(place.iterdir())
            except OSError:
                continue
            for path in entries:
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if (path.suffix.lower() in RAW_EXTENSIONS and path.is_file() and stat.st_size
                        and now - stat.st_mtime >= LEFT_BEHIND_S):
                    found.append((stat.st_mtime, path.name, path))
        return [(path, taken) for taken, _name, path in sorted(found)]

    def _left_alone(self) -> list:
        try:
            saved = json.loads(self.settings.value("tether/left_behind", "[]", type=str) or "[]")
        except ValueError:
            saved = []
        return saved if isinstance(saved, list) else []

    def sweep_incoming(self):
        """Pictures the camera sent that nothing brought into the project: taken with the camera's own shutter
        while Watch was off, or arrived after their shot had been given up. They come in as frames instead of
        staying in a hidden folder; the ones from before this connection are asked about first."""
        folder = self.destination()
        if folder is None or not self.connected or not self.events or self.busy:
            return                                   # busy: a shot may be waiting for its own file there
        waiting = self.waiting_pictures(folder)
        if not waiting:
            return
        fresh = [path for path, taken in waiting if taken >= self.connected_at]
        if fresh:
            self.bring_in(fresh, " (taken on the camera, or arrived late)")
        if self.asking_leftovers:
            return
        declined = set(self._left_alone())
        older = [(path, taken) for path, taken in waiting
                 if taken < self.connected_at and f"{path}|{int(taken)}" not in declined]
        if older:
            self.ask_leftovers(older)

    def bring_in(self, staged_files, note="") -> list:
        """Move waiting pictures into the project under its next names, and say so."""
        folder = self.destination()
        if folder is None:
            return []
        prefix = self.file_prefix()
        placed = []
        for staged in staged_files:
            try:
                target = place_incoming(Path(staged), Path(folder), prefix, RAW_EXTENSIONS)
            except OSError as error:
                self.lbl_status.problem(f"Could not move {Path(staged).name}: {error}")
                continue
            if target is not None:
                placed.append(target)
                self.swept.append(str(staged))
                if self.pending_shots:               # most likely the picture one of SHOOT's presses waits for
                    self.pending_shots.popleft()
        if placed:
            self.lbl_status.setText(self.pending_text(f"Received {', '.join(p.name for p in placed)}{note}."))
            self.captured.emit(placed)
            self.update_next_name()
        return placed

    def ask_leftovers(self, older):
        """Pictures left behind before this connection (an earlier day, perhaps): the user decides."""
        count = len(older)
        lines = [f"{path.name}   {time.strftime('%d %b %H:%M', time.localtime(taken))}" for path, taken in older[:8]]
        if count > 8:
            lines.append(f"… and {count - 8} more")
        self.asking_leftovers = True
        try:
            answer = QMessageBox.question(
                self, "Pictures left behind",
                f"{count} picture{'s' if count != 1 else ''} from the camera "
                f"{'were' if count != 1 else 'was'} never brought into this project:\n\n" + "\n".join(lines)
                + "\n\nThe camera took them while SMneg was not waiting for a picture (its own shutter button "
                  "with Watch off, or a shot SMneg had given up).\n\nBring them in now, as the next frames?")
        finally:
            self.asking_leftovers = False
        if answer == QMessageBox.StandardButton.Yes:
            self.bring_in([path for path, _taken in older], " (left behind earlier)")
            return
        kept = self._left_alone() + [f"{path}|{int(taken)}" for path, taken in older]
        self.settings.setValue("tether/left_behind", json.dumps(kept[-LEFT_ALONE_KEPT:]))
        self.lbl_status.setText(f"{count} picture{'s' if count != 1 else ''} left in {older[0][0].parent}.")

    def helper_event(self, name, data):
        if name == "settings_changed":       # the camera changed something (mode, AF/MF, a value): read again
            if self.connected:
                self.settings_timer.start()
            return
        if name == "watch_stopped":
            self.chk_watch.blockSignals(True)
            self.chk_watch.setChecked(False)
            self.chk_watch.blockSignals(False)
            self.lbl_status.problem(f"Watch stopped: {data.get('message', '')}")
            self.update_state()
        elif name == "download_failed":
            self.lbl_status.problem(f"Could not download {data.get('name', 'a picture')}: {data.get('message', '')}")

    def stop_watch(self):
        if self.events:
            if self.connected and self.camera.port:
                self.run(lambda: self.camera.watch(False), lambda _r, _e: None, "Watch stopped.")
            return
        process, self.watch_process = self.watch_process, None
        self.watch_timer.stop()
        if process is not None:
            process.finished.disconnect(self.watch_finished)
            process.terminate()
            if not process.waitForFinished(3000):
                process.kill()
                process.waitForFinished(2000)
            self.collect_watched(final=True)
            self.lbl_status.setText("Watch stopped.")
        self.update_state()

    def watch_finished(self, _code, _status):
        """gphoto2 ended by itself: the camera went away, or something else holds it."""
        process, self.watch_process = self.watch_process, None
        self.watch_timer.stop()
        self.collect_watched(final=True)
        text = ""
        if process is not None:
            text = bytes(process.readAllStandardError()).decode(errors="replace") + \
                bytes(process.readAllStandardOutput()).decode(errors="replace")
        if not self.watch_retried and is_claim_error(text) and self.camera.release_mac_camera_service():
            self.watch_retried = True
            self.start_watch()
            return
        self.chk_watch.blockSignals(True)
        self.chk_watch.setChecked(False)
        self.chk_watch.blockSignals(False)
        self.lbl_status.setText(f"Watch stopped: {friendly_error(text)}" if text.strip() else "Watch stopped.")
        self.update_state()

    def collect_watched(self, final=False):
        """Move every shot that finished downloading into the project, with the project's next name."""
        folder = self.destination()
        if self.watch_inbox is None or folder is None:
            return
        try:
            ready = self.watch_inbox.ready_files()
            if final:                       # the process has ended: whatever is there is complete
                ready = sorted({*ready, *[p for p in self.watch_staging.iterdir() if p.is_file()]},
                               key=lambda p: (p.stat().st_mtime_ns, p.name))
        except OSError:
            return
        prefix = self.file_prefix()
        placed = []
        for staged in ready:
            try:
                target = place_incoming(staged, Path(folder), prefix, RAW_EXTENSIONS)
            except OSError as error:
                self.lbl_status.problem(f"Could not move {staged.name}: {error}")
                continue
            if target is not None:
                placed.append(target)
        if placed:
            self.lbl_status.setText("Received " + ", ".join(p.name for p in placed))
            self.captured.emit(placed)
