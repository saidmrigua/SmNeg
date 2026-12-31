# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""What the user sees of an update: the notice when SMneg opens, the download, the restart."""
from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from . import __version__, updater
from .settings import app_settings

CHECK_KEY = "updates/check"          # look for a new version when SMneg opens (on unless switched off)
SKIP_KEY = "updates/skipped"         # a version the user does not want to hear about again
NOTES_SHOWN = 600                    # characters of the release notes shown in the notice


def checks_at_start() -> bool:
    return app_settings().value(CHECK_KEY, True, type=bool)


def set_checks_at_start(on: bool) -> None:
    app_settings().setValue(CHECK_KEY, bool(on))


class UpdateFlow(QObject):
    """Looks for a new version without holding the window up, and walks the user through installing it."""

    found = Signal(object, object, bool)         # Update or None, error text or None, asked by hand
    progressed = Signal(int, int)
    fetched = Signal(object, object)             # staged app (Path) or None, error text or None

    def __init__(self, window, current: str = __version__):
        super().__init__(window)
        self.window = window
        self.current = current
        self.busy = False
        self.cancel = threading.Event()
        self.dialog = None
        self.found.connect(self._found)
        self.progressed.connect(self._progress)
        self.fetched.connect(self._fetched)

    # ------------------------------------------------------------------ looking
    def check(self, manual: bool = False) -> None:
        """Ask which release is the latest, on a thread of its own. ``manual``: the user asked (answer either
        way, and whatever was skipped before); otherwise only a new version is spoken of."""
        if self.busy or (not manual and not checks_at_start()):
            return
        self.busy = True

        def work():
            try:
                self.found.emit(updater.find_update(self.current), None, manual)
            except updater.UpdateError as error:
                self.found.emit(None, str(error), manual)
        threading.Thread(target=work, name="smneg-update-check", daemon=True).start()

    def _found(self, update, error, manual):
        self.busy = False
        if error:
            if manual:
                QMessageBox.warning(self.window, "Updates", error)
            return                                   # at start: no network is not worth a dialog
        if update is None:
            if manual:
                QMessageBox.information(self.window, "Updates", f"SMneg {self.current} is the latest version.")
            return
        if not manual and app_settings().value(SKIP_KEY, "", type=str) == update.version:
            return
        self.announce(update)

    def announce(self, update) -> None:
        installable = bool(update.url) and updater.can_install()
        box = QMessageBox(self.window)
        box.setWindowTitle("Updates")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"SMneg {update.version} is available (you have {self.current}).")
        notes = update.notes[:NOTES_SHOWN] + ("…" if len(update.notes) > NOTES_SHOWN else "")
        how = (f"Download and install: about {update.size / 1e6:.0f} MB; SMneg is replaced and starts again, your "
               "projects and settings stay." if installable else
               "This copy of SMneg cannot replace itself: the download page opens instead.")
        box.setInformativeText((notes + "\n\n" if notes else "") + how)
        go = box.addButton("Download and install" if installable else "Open the download page",
                           QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        skip = box.addButton("Skip this version", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is skip:
            app_settings().setValue(SKIP_KEY, update.version)
        elif box.clickedButton() is go:
            if installable:
                self.install(update)
            else:
                QDesktopServices.openUrl(QUrl(update.page))

    # ------------------------------------------------------------------ installing
    def install(self, update) -> None:
        bundle = updater.app_bundle()
        self.cancel.clear()
        self.dialog = QProgressDialog(f"Downloading SMneg {update.version}…", "Cancel", 0, 100, self.window)
        self.dialog.setWindowTitle("Updates")
        self.dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.dialog.setMinimumDuration(0)
        self.dialog.setAutoClose(False)
        self.dialog.setAutoReset(False)
        self.dialog.canceled.connect(self.cancel.set)
        self.dialog.setValue(0)

        def work():
            try:
                with tempfile.TemporaryDirectory(prefix="smneg-download-") as folder:
                    image = updater.download(update, Path(folder), self.progressed.emit, self.cancel.is_set)
                    self.progressed.emit(-1, 0)                      # the download is whole: unpacking
                    self.fetched.emit(updater.stage(image, bundle), None)
            except updater.UpdateError as error:
                self.fetched.emit(None, str(error))
            except Exception as error:                               # never let an update take SMneg down
                self.fetched.emit(None, f"{type(error).__name__}: {error}")
        threading.Thread(target=work, name="smneg-update-download", daemon=True).start()

    def _progress(self, done, total):
        if self.dialog is None:
            return
        if done < 0:
            self.dialog.setLabelText("Checking and unpacking…")
            self.dialog.setRange(0, 0)
        elif total:
            self.dialog.setValue(min(99, int(done * 100 / total)))

    def _fetched(self, staged, error):
        if self.dialog is not None:
            self.dialog.canceled.disconnect(self.cancel.set)
            self.dialog.close()
            self.dialog = None
        if error:
            if error != "Cancelled.":
                QMessageBox.warning(self.window, "Updates", f"SMneg was not updated. {error}")
            return
        answer = QMessageBox.question(
            self.window, "Updates",
            "The new version is ready. It takes the place of this one when SMneg closes, and SMneg opens again."
            "\n\nClose SMneg now? Your project is saved first.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
        updater.swap_when_closed(staged, updater.app_bundle())
        if answer == QMessageBox.StandardButton.Yes:
            self.window.close()
        else:
            self.window.statusBar().showMessage("The new version is installed when you quit SMneg.", 15000)
