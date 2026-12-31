# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The options of a contact sheet: page, columns, labels, which frames."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QSpinBox, QVBoxLayout,
)

from . import contact_sheet
from .export import DIALOG_STYLE
from .settings import app_settings

LABELS = ("Number and file name", "Number", "File name", "None")
FORMATS = (("PDF", ".pdf"), ("JPEG", ".jpg"), ("PNG", ".png"))


class ContactSheetDialog(QDialog):
    def __init__(self, parent, frames: int, passed: int, title: str = "", subtitle: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Contact sheet")
        self.setStyleSheet(DIALOG_STYLE)
        self.frames, self.passed = frames, passed
        settings = app_settings()
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.title = QLineEdit(title)
        self.subtitle = QLineEdit(subtitle)
        form.addRow("Title", self.title)
        form.addRow("Second line", self.subtitle)
        self.page = QComboBox()
        self.page.addItems(list(contact_sheet.PAGES))
        self.page.setCurrentText(settings.value("contact_sheet/page", "A4 landscape", type=str))
        form.addRow("Page", self.page)
        self.columns = QSpinBox()
        self.columns.setRange(2, 12)
        self.columns.setValue(settings.value("contact_sheet/columns", 6, type=int))
        form.addRow("Frames in a row", self.columns)
        self.labels = QComboBox()
        self.labels.addItems(LABELS)
        self.labels.setCurrentText(settings.value("contact_sheet/labels", LABELS[0], type=str))
        form.addRow("Under each frame", self.labels)
        self.theme = QComboBox()
        self.theme.addItems(list(contact_sheet.THEMES))
        self.theme.setCurrentText(settings.value("contact_sheet/theme", "Dark", type=str))
        form.addRow("Background", self.theme)
        self.file_format = QComboBox()
        for name, suffix in FORMATS:
            self.file_format.addItem(name, suffix)
        self.file_format.setCurrentIndex(max(0, self.file_format.findData(
            settings.value("contact_sheet/format", ".pdf", type=str))))
        form.addRow("File", self.file_format)
        layout.addLayout(form)
        self.include_passed = QCheckBox(f"Include the {passed} passed frame{'s' if passed != 1 else ''}")
        self.include_passed.setVisible(passed > 0)
        layout.addWidget(self.include_passed)
        self.summary = QLabel("")
        self.summary.setStyleSheet("color: #8A9399;")
        layout.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for signal in (self.page.currentTextChanged, self.columns.valueChanged, self.labels.currentTextChanged,
                       self.include_passed.toggled, self.title.textChanged, self.subtitle.textChanged):
            signal.connect(self.refresh)
        self.refresh()

    def count(self) -> int:
        return self.frames if self.include_passed.isChecked() else self.frames - self.passed

    def refresh(self, *_):
        place = contact_sheet.layout(contact_sheet.PAGES[self.page.currentText()], self.columns.value(),
                                     self.labels.currentText() != "None",
                                     bool(self.title.text().strip() or self.subtitle.text().strip()))
        pages = -(-max(self.count(), 1) // place["per_page"])
        self.summary.setText(f"{self.count()} frames, {place['per_page']} a page: {pages} page{'s' if pages != 1 else ''}")

    def accept(self):
        settings = app_settings()
        settings.setValue("contact_sheet/page", self.page.currentText())
        settings.setValue("contact_sheet/columns", self.columns.value())
        settings.setValue("contact_sheet/labels", self.labels.currentText())
        settings.setValue("contact_sheet/theme", self.theme.currentText())
        settings.setValue("contact_sheet/format", self.file_format.currentData())
        super().accept()

    def label_for(self, number: int, name: str):
        kind = self.labels.currentText()
        return {"Number and file name": f"{number:02d}  {name}", "Number": f"{number:02d}", "File name": name}.get(kind)
