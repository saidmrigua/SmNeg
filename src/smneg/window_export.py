# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The main window's exports: the contact sheet, one frame, the batch."""
from __future__ import annotations

import json
import numpy as np
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QProgressDialog

from . import contact_sheet
from .contact_sheet_dialog import ContactSheetDialog
from .export import create_export_folder, ExportDialog, format_duration, save_image, TIFF_METADATA_AVAILABLE
from .window_common import fp_safe_name


class ExportPart:
    """The main window's exports: the contact sheet, one frame, the batch."""

    def export_contact_sheet(self):
        """The frames as small pictures on a page (several for a long roll), graded as they are now."""
        if not self.items:
            QMessageBox.warning(self, "Contact sheet", "No frames for a contact sheet.")
            return
        info = self.session_info if isinstance(self.session_info, dict) else {}
        folder = self.session_folder
        title = str(info.get("shoot_title") or (folder.name if folder is not None else "")).strip()
        subtitle = "  ·  ".join(str(info.get(key)).strip() for key in ("film", "location", "photographer")
                                if str(info.get(key) or "").strip())
        passed = sum(1 for item in self.items if item.is_passed)
        options = ContactSheetDialog(self, len(self.items), passed, title, subtitle)
        if not options.exec():
            return
        chosen = [(number, item) for number, item in enumerate(self.items, start=1)
                  if options.include_passed.isChecked() or not item.is_passed]
        if not chosen:
            QMessageBox.warning(self, "Contact sheet", "Every frame is passed: nothing to show.")
            return
        suffix = options.file_format.currentData()
        start = Path(folder) if folder is not None else Path.home()
        name = fp_safe_name(title or "Contact sheet") + " contact sheet" + suffix
        target, _ = QFileDialog.getSaveFileName(self, "Contact sheet", str(start / name), f"*{suffix}")
        if not target:
            return
        target = Path(target).with_suffix(suffix)
        progress = QProgressDialog("Drawing the frames…", "Cancel", 0, len(chosen), self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        pictures, labels = [], []
        for done, (number, item) in enumerate(chosen):
            progress.setValue(done)
            QApplication.processEvents()
            if progress.wasCanceled():
                return
            picture = self.render_frame(item, item.base_positive)
            if picture is None:
                continue
            pictures.append(np.clip(picture, 0, 255).astype(np.uint8))
            labels.append(options.label_for(number, Path(item.path).stem))
        progress.close()
        try:
            pages = contact_sheet.compose(
                pictures, labels if options.labels.currentText() != "None" else None,
                page=contact_sheet.PAGES[options.page.currentText()], columns=options.columns.value(),
                title=options.title.text().strip(), subtitle=options.subtitle.text().strip(),
                theme=options.theme.currentText())
            from .export import SRGB_ICC
            written = contact_sheet.save(pages, target, icc=SRGB_ICC)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Contact sheet", f"The contact sheet was not saved: {error}")
            return
        self.statusBar().showMessage(
            f"Contact sheet: {len(pictures)} frames on {len(pages)} page{'s' if len(pages) != 1 else ''} · "
            + ", ".join(str(path) for path in written), 15000)

    def export_frame(self):
        """The export, with the selected frame alone ticked (the others stay one click away in the dialog)."""
        self.export_batch(only_current=True)

    def export_batch(self, _clicked=False, *, only_current=False):
        if not any(not item.is_passed for item in self.items):
            QMessageBox.warning(self, "Nothing to export", "No frames to export.")
            return
        current = self.items[self.current_idx] if 0 <= self.current_idx < len(self.items) else None
        if only_current and (current is None or current.is_passed):
            QMessageBox.warning(self, "Nothing to export", "This frame is passed: it is left out of the export. "
                                "Turn Pass off (P) to export it.")
            return

        options = ExportDialog(self.items, self, self.session_info, None if current is None else current.index)
        if only_current:
            options.select_current()
        if not options.exec():
            return
        self.session_info = options.info()
        self.persist_project()

        selected = options.selected_indices()
        valid = [item for item in self.items if item.index in selected and not item.is_passed]
        metadata = options.metadata()
        file_format = options.file_format.currentData()
        extension = "tif" if file_format == "tiff" else "jpg"
        try:
            names = options.output_names(valid, extension)
        except ValueError as error:
            QMessageBox.warning(self, "Export failed", str(error))
            return
        try:
            dest = create_export_folder(Path(options.destination.text().strip()).expanduser(), metadata)
        except OSError as error:
            QMessageBox.warning(self, "Export failed", str(error))
            return

        dlg = QProgressDialog("Exporting at full resolution...", "Cancel", 0, len(valid), self)
        dlg.setWindowTitle("Export")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)

        exported = []
        failed = []
        export_settings = {
            "format": "TIFF 16-bit" if file_format == "tiff" else "JPEG 8-bit",
            "jpeg_quality": options.quality.value() if file_format == "jpeg" else None,
            "max_edge": options.max_edge.value(),
            "color_space": options.color_space.currentText(),
        }
        space = export_settings["color_space"]
        sequence_start, _digits = options.sequence_parameters()
        started = time.monotonic()
        embed = options.embed.isChecked()
        quality = options.quality.value()

        def fetch(item):
            return self.load_scan(item.path, full_resolution=True)

        def write(path, rendered, embedded):
            return save_image(path, rendered, embedded, quality=quality,
                              max_edge=export_settings["max_edge"], file_format=file_format, space=space)

        def collect(job):
            future, filename, photo = job
            try:
                width, height = future.result()
            except (OSError, ValueError) as error:
                failed.append(f"{filename} — {error}")
            else:
                exported.append({**photo, "width": width, "height": height})

        # pipeline: load the next frame ‖ render the current one ‖ write the previous one (identical output, faster)
        loader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="smneg-export-load")
        writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="smneg-export-save")
        next_load = loader.submit(fetch, valid[0]) if valid else None
        previous_job = None
        try:
            for i, item in enumerate(valid):
                remaining = ""
                if i:
                    remaining = f"\nTime remaining: ~{format_duration((time.monotonic() - started) / i * (len(valid) - i))}"
                dlg.setLabelText(f"Frame {i + 1} / {len(valid)} — {names[i]}{remaining}")
                dlg.setValue(i)
                if dlg.wasCanceled():
                    break

                base_full = next_load.result()
                next_load = loader.submit(fetch, valid[i + 1]) if i + 1 < len(valid) else None
                if base_full is None:
                    # never write a preview-resolution image in place of the full-resolution one
                    failed.append(f"{names[i]} — {Path(item.path).name} could not be decoded at full "
                                  f"resolution ({self.load_error(item.path)}); not exported")
                    continue

                rendered = self.render_frame(item, base_full, output_16bit=file_format == "tiff", space=space)
                base_full = None
                source = Path(item.path)
                sequence = sequence_start + i
                filename = names[i]
                try:
                    source_modified_at = datetime.fromtimestamp(source.stat().st_mtime).astimezone().isoformat(timespec="seconds")
                except OSError:
                    source_modified_at = None
                photo = {
                    "file": filename,
                    "sequence": sequence,
                    "source": source.name,
                    "processed_date": item.processed_date,
                    "source_modified_at": source_modified_at,
                    "resolution": "full",
                }
                embedded = {**asdict(metadata), **export_settings, **photo} if embed else None
                if previous_job is not None:
                    collect(previous_job)
                previous_job = (writer.submit(write, dest / filename, rendered, embedded), filename, photo)
                rendered = None
            if previous_job is not None:
                collect(previous_job)
        finally:
            loader.shutdown(wait=False, cancel_futures=True)
            writer.shutdown(wait=True)
            renderer = getattr(self, "gpu", None)
            if renderer is not None:
                renderer.release_large()      # the last full-resolution frame leaves the GPU

        cancelled = dlg.wasCanceled()
        dlg.close()
        if options.sidecar.isChecked():
            try:
                (dest / "metadata.json").write_text(
                    json.dumps({**asdict(metadata), **export_settings, "photos": exported}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError as error:
                failed.append(f"metadata.json — {error}")

        summary = f"{len(exported)} scans exported as {export_settings['format']}.\n{dest}"
        if cancelled:
            summary += "\nExport interrupted."
        if file_format == "tiff" and options.embed.isChecked() and not TIFF_METADATA_AVAILABLE:
            summary += "\nMetadata not embedded in the TIFF: install the module with  pip install tifffile"
        summary += f"\nDuration: {format_duration(time.monotonic() - started)}"
        if failed:
            summary += "\nNot exported:\n" + "\n".join(failed)
        box = QMessageBox(self)
        box.setWindowTitle("Export finished")
        box.setIcon(QMessageBox.Icon.Warning if failed else QMessageBox.Icon.Information)
        box.setText(summary)
        finder = box.addButton("Show in Finder" if sys.platform == "darwin" else "Show in folder", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.setDefaultButton(finder)
        box.exec()
        if box.clickedButton() is finder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest)))
