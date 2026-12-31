# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""How frames come into the main window: from the Camera window, Capture and a hot folder."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from .capture import ACCESSIBILITY_REQUIRED, ACCESSIBILITY_SETTINGS, CAPTURE_SCRIPT, NX_TETHER_PATH, SHOOT_SHORTCUT
from .flat_field import RAW_EXTENSIONS
from .hot_folder import HotFolder
from .models import FrameItem
from .tether import pick_raw
from .window_common import SUPPORTED_EXTS


class ImportPart:
    """How frames come into the main window: from the Camera window, Capture and a hot folder."""

    def on_tether_captured(self, files):
        """Shots downloaded by the Camera window: import them now (the Hot Folder would wait for two polls).

        A 45 MP RAW takes over a second to decode: that happens on the restore workers, so the window and the
        Camera window's live view keep running; ``finish_tether_imports`` adds each frame when it is ready."""
        keep = pick_raw([Path(f) for f in files], RAW_EXTENSIONS)
        for skipped in set(map(Path, files)) - set(keep):
            self.failed_imports.add(skipped.resolve())      # the JPEG of a RAW+JPEG pair: not a frame
        existing = self.known_files()
        added = []
        for path in keep:
            path = path.resolve()
            if path in existing or (self.flat_path and path == self.flat_path):
                continue
            self.submit_tether_import(path)
            added.append(path.name)
        if added:
            self.statusBar().showMessage(f"Importing {', '.join(added)}…")
            self.tether_import_timer.start()

    def known_files(self) -> set:
        """The files that are in the project already or on their way in: its frames and the shots
        still being imported."""
        frames = {Path(item.path).resolve() for item in self.items}
        return frames | self.tether_pending()

    def tether_pending(self) -> set:
        return {path for path, _decoded_for, _folder, _future in self.tether_imports}

    def submit_tether_import(self, path, front=False):
        entry = (path, (self.engine, self.flat_tag()), self.session_folder,
                 self.restore_worker.submit(self.load_preview, str(path)))
        if front:
            self.tether_imports.appendleft(entry)
        else:
            self.tether_imports.append(entry)

    def finish_tether_imports(self):
        """Add the shots whose decoding finished, in the order they were taken."""
        imported = None
        if self.flat_job is not None:       # the flat field is changing: these shots are read through the new one
            return
        while self.tether_imports and self.tether_imports[0][3].done():
            path, decoded_for, folder, future = self.tether_imports.popleft()
            if folder != self.session_folder:
                continue                    # another project was opened meanwhile: the shot stays in its folder
            if decoded_for != (self.engine, self.flat_tag()):
                self.submit_tether_import(path, front=True)     # engine or flat field changed meanwhile: again
                break
            try:
                base, stats = future.result()
            except Exception:               # a file the decoder cannot read: same as a failed import
                base, stats = None, None
            if base is None:
                self.failed_imports.add(path)
                self.statusBar().showMessage(f"Import failed: {path.name} — {self.load_error(str(path))}", 15000)
                continue
            if any(Path(item.path).resolve() == path for item in self.items):
                continue
            self.items.append(FrameItem(index=len(self.items), path=str(path), base_positive=base, stats=stats,
                                        roll=self.current_roll))
            shown = self.items[-1]
            self.auto_rotate_new(shown)
            self.auto_crop_new(shown)
            if self.camera_window is not None and self.engine == "scientific":
                self.camera_window.match_live_view(base)       # the Positive live view learns from each shot
            imported = path
            if self.session_folder is not None:
                self.record_camera_reference(path)
        if not self.tether_imports:
            self.tether_import_timer.stop()
        if imported is None:
            return
        self.current_idx = self.items.index(shown)
        self.current_page = self.current_idx // self.PAGE_SIZE
        self.lbl_count.setText(f"{len(self.items)} Frames")
        self.refresh_current_view()
        self.statusBar().showMessage(f"Shot and imported: {imported.name}", 5000)
        self.session_timer.start()

    def capture_image(self):
        if self.camera_window is not None and self.camera_window.connected:
            self.camera_window.shoot()     # the camera is under SMneg's control: shoot directly
            return
        if sys.platform != "darwin":
            QMessageBox.warning(self, "Capture", "The NX Tether command is only available on macOS.")
            return
        if self.hot_folder is None:
            QMessageBox.warning(self, "Capture", "Enable the Hot Folder and select the NX Tether destination.")
            return
        if self.capture_process.state() != QProcess.ProcessState.NotRunning:
            return
        self.btn_capture.setEnabled(False)
        self.statusBar().showMessage("Triggering Nikon NX Tether…")
        self.opening_tether = True
        self.capture_process.start("/usr/bin/open", ["-a", NX_TETHER_PATH])

    def capture_finished(self, exit_code, exit_status):
        if self.opening_tether:
            self.opening_tether = False
            if exit_code == 0 and exit_status == QProcess.ExitStatus.NormalExit:
                self.capture_process.start("/usr/bin/osascript", ["-l", "JavaScript", "-e", CAPTURE_SCRIPT])
                return
        self.btn_capture.setEnabled(True)
        if exit_code == 0 and exit_status == QProcess.ExitStatus.NormalExit:
            self.statusBar().showMessage(
                f"Command sent. Waiting for an image in {self.hot_folder.directory}."
                if self.hot_folder else "Command sent. Hot Folder stopped.",
                12000,
            )
        else:
            details = bytes(self.capture_process.readAllStandardError()).decode(errors="replace").strip()
            if ACCESSIBILITY_REQUIRED in details or "(1002)" in details:
                self.show_capture_permissions()
                return
            QMessageBox.warning(
                self, "Capture NX Tether",
                f"Check NX Tether, the Shoot shortcut {SHOOT_SHORTCUT} and the macOS permissions.\n{details}",
            )

    def show_capture_permissions(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Capture permission")
        dialog.setText("macOS requires Accessibility access to send ⌘K to NX Tether.")
        dialog.setInformativeText(
            "If the system prompt does not appear, open the settings below. "
            "Allow the application named by macOS, then click CAPTURE again."
        )
        settings = dialog.addButton("Open Accessibility settings", QMessageBox.ButtonRole.ActionRole)
        dialog.addButton(QMessageBox.StandardButton.Close)
        dialog.exec()
        if dialog.clickedButton() == settings:
            QDesktopServices.openUrl(QUrl(ACCESSIBILITY_SETTINGS))

    def capture_process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.opening_tether = False
            self.btn_capture.setEnabled(True)
            QMessageBox.warning(self, "Capture", self.capture_process.errorString())

    def stop_hot_folder(self):
        self.hot_timer.stop()
        self.hot_folder = None
        self.btn_hot_folder.setText("Hot Folder")
        self.btn_hot_folder.setToolTip("")
        self.stop_hot_action.setEnabled(False)
        self.lbl_feed.setText("Semi Mode")

    def watch_session_folder(self):
        if self.session_folder is not None:
            self.start_hot_folder(self.session_folder)

    def choose_hot_folder(self):
        settings = self.app_settings()
        previous = settings.value("hot_folder", "", type=str)
        folder = QFileDialog.getExistingDirectory(self, "Watched folder (Nikon)", previous)
        if folder:
            settings.setValue("hot_folder", folder)
            self.start_hot_folder(Path(folder))

    def start_hot_folder(self, folder):
        folder = folder.resolve()
        self.hot_folder = HotFolder(folder, SUPPORTED_EXTS)
        self.failed_imports = set()
        self.btn_hot_folder.setText("Hot Folder · On")
        self.btn_hot_folder.setToolTip(str(folder))
        self.stop_hot_action.setEnabled(True)
        self.lbl_feed.setText("Hot Folder")
        if not self.restoring_frames:
            self.statusBar().showMessage(f"Watching folder: {folder}")
        self.import_hot_folder()
        self.hot_timer.start()

    def import_hot_folder(self):
        if self.restoring_frames or self.hot_folder is None or QApplication.activeModalWidget() is not None:
            return
        try:
            ready = self.hot_folder.ready_files()
        except OSError:
            self.btn_hot_folder.setToolTip(f"Folder unavailable: {self.hot_folder.directory}")
            return

        self.btn_hot_folder.setToolTip(str(self.hot_folder.directory))
        existing = self.known_files()
        for path in ready:
            if path in existing or path in self.failed_imports:
                continue
            if not self.import_frame(str(path)):
                if not (self.flat_path and path == self.flat_path):
                    self.failed_imports.add(path)
                    self.statusBar().showMessage(f"Import failed: {path.name} — {self.load_error(str(path))}", 15000)
                continue
            self.current_idx = len(self.items) - 1
            self.current_page = self.current_idx // self.PAGE_SIZE
            self.lbl_count.setText(f"{len(self.items)} Frames")
            self.refresh_current_view()
            self.statusBar().showMessage(f"Imported: {path.name}", 5000)
            if self.session_folder is not None:
                self.record_camera_reference(path)
            break
