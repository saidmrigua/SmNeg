# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The Camera window's side dialog: every setting of the camera."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .export import DIALOG_STYLE

if TYPE_CHECKING:
    from .tether_panel import CameraWindow


def pretty_label(text: str) -> str:
    """Nikon's descriptions are sometimes the raw constant name (kNkMAIDCapability_AFModeAtLiveView)."""
    import re
    text = re.sub(r"^kNkMAIDCapability_", "", text.strip())
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    return text.replace("_", " ").strip() or text

class AllSettingsDialog(QDialog):
    """Every choice-type setting of the connected camera, with a search box. Each change is sent at once and the
    value the camera confirms is shown (it may clamp or refuse)."""

    def __init__(self, panel: "CameraWindow", values):
        super().__init__(panel)
        self.panel = panel
        self.setWindowTitle("All camera settings")
        self.setStyleSheet(DIALOG_STYLE)
        self.resize(560, 720)
        root = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search: exposure, focus, metering, picture control …")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        root.addWidget(self.search)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self.form = QFormLayout(body)
        self.rows = []
        for value in sorted(values, key=lambda v: (v.label or v.name).lower()):
            box = QComboBox()
            box.addItems(value.choices)
            if value.current in value.choices:
                box.setCurrentIndex(value.choices.index(value.current))
            box.setEnabled(not value.readonly)
            box.setToolTip(value.name)
            box.activated.connect(lambda _i, v=value, b=box: self.change(v, b))
            label = QLabel(pretty_label(value.label or value.name))
            label.setWordWrap(True)
            self.form.addRow(label, box)
            self.rows.append((value, label, box))
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        self.status = QLabel("")
        self.status.setStyleSheet("color: #8A9399;")
        root.addWidget(self.status)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        root.addWidget(close)

    def filter(self, text):
        words = text.lower().split()
        for value, label, box in self.rows:
            haystack = f"{pretty_label(value.label)} {value.name} {box.currentText()}".lower()
            show = all(w in haystack for w in words)
            label.setVisible(show)
            box.setVisible(show)

    def change(self, value, box):
        wanted = box.currentText()
        box.setEnabled(False)

        def done(confirmed, error):
            box.setEnabled(not value.readonly)
            if error or confirmed is None:
                self.status.setText(f"{value.label}: not changed ({error})")
                current = value.current
            else:
                current = confirmed.current
                value.current = current
                self.status.setText(f"{value.label}: {current}")
            box.blockSignals(True)
            if current in value.choices:
                box.setCurrentIndex(value.choices.index(current))
            box.blockSignals(False)
        self.panel.write_setting(value.name, wanted, done)
