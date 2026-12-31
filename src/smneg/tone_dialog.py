# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The Tone dialog: shadows and highlights sliders, a curve drawn with the mouse, the colour of each tone range
and skin protection (tone_curve.py)."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from . import tone_curve
from .export import DIALOG_STYLE

GRAB_PX = 12                  # how near a point a click must be to take it


class CurveEditor(QWidget):
    """A tone curve on a square: input left to right (shadows to highlights), output bottom to top.

    Click to add a point and drag it; drag an existing point; right-click (or double-click) a point to remove
    it. The first and last points can be moved too (a black or a white point)."""

    changed = Signal()

    def __init__(self, points=None, parent=None):
        super().__init__(parent)
        self.setFixedSize(300, 300)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.points = [list(p) for p in tone_curve.clean_points(points)]
        self.drag = None

    # ------------------------------------------------------------------ values
    def value(self):
        """The points for the frame: None when the curve is the straight line."""
        points = tone_curve.clean_points(self.points)
        return None if points == tone_curve.IDENTITY else [list(p) for p in points]

    def set_points(self, points):
        self.points = [list(p) for p in tone_curve.clean_points(points)]
        self.update()

    # ------------------------------------------------------------------ geometry
    def plot(self) -> QRectF:
        return QRectF(12, 12, self.width() - 24, self.height() - 24)

    def to_screen(self, x, y) -> QPointF:
        area = self.plot()
        return QPointF(area.left() + x * area.width(), area.bottom() - y * area.height())

    def to_value(self, pos):
        area = self.plot()
        x = (pos.x() - area.left()) / area.width()
        y = (area.bottom() - pos.y()) / area.height()
        return min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)

    def point_at(self, pos):
        for index, (x, y) in enumerate(self.points):
            if (self.to_screen(x, y) - pos).manhattanLength() <= GRAB_PX:
                return index
        return None

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, event):
        pos = event.position()
        index = self.point_at(pos)
        if event.button() == Qt.MouseButton.RightButton:
            self.remove(index)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if index is None and len(self.points) < tone_curve.MAX_POINTS:
            x, y = self.to_value(pos)
            self.points.append([x, y])
            self.points.sort()
            index = self.points.index([x, y])
            self.changed.emit()
        self.drag = index
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.remove(self.point_at(event.position()))

    def remove(self, index):
        if index is not None and len(self.points) > 2:
            del self.points[index]
            self.drag = None
            self.update()
            self.changed.emit()

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        x, y = self.to_value(event.position())
        low = self.points[self.drag - 1][0] + 0.01 if self.drag > 0 else 0.0
        high = self.points[self.drag + 1][0] - 0.01 if self.drag < len(self.points) - 1 else 1.0
        self.points[self.drag] = [min(max(x, low), max(low, high)), y]
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, event):
        self.drag = None

    # ------------------------------------------------------------------ drawing
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.plot()
        painter.fillRect(self.rect(), QColor("#141618"))
        painter.setPen(QPen(QColor("#2E3236"), 1))
        for step in range(5):
            x = area.left() + area.width() * step / 4
            y = area.top() + area.height() * step / 4
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        painter.setPen(QPen(QColor("#454B51"), 1, Qt.PenStyle.DashLine))
        painter.drawLine(self.to_screen(0, 0), self.to_screen(1, 1))
        xs = np.linspace(0, 1, 200)
        ys = tone_curve.spline(self.points, xs)
        path = QPainterPath(self.to_screen(xs[0], ys[0]))
        for x, y in zip(xs[1:], ys[1:]):
            path.lineTo(self.to_screen(x, y))
        painter.setPen(QPen(QColor("#00E5FF"), 2))
        painter.drawPath(path)
        for index, (x, y) in enumerate(self.points):
            painter.setBrush(QColor("#00E5FF") if index == self.drag else QColor("#1A1C1E"))
            painter.drawEllipse(self.to_screen(x, y), 5, 5)
        painter.end()


LIGHTS = (("C", "#36C5D8", "Cyan: + takes red out of this range"), ("M", "#D9509F", "Magenta: + takes green out"),
          ("Y", "#E6C23A", "Yellow: + takes blue out"))


class ToneDialog(QDialog):
    """Shadows, highlights, the curve, the colour of each tone range and skin protection of one frame.
    ``changed`` fires on every move, for the live preview."""

    changed = Signal()

    def __init__(self, parent, shadows=0, highlights=0, curve=None, balance=None, skin=0):
        super().__init__(parent)
        self.setWindowTitle("Tone and colour by range")
        self.setStyleSheet(DIALOG_STYLE)
        root = QVBoxLayout(self)
        columns = QHBoxLayout()
        root.addLayout(columns)

        # ---- left: shadows, highlights and the curve
        left = QVBoxLayout()
        columns.addLayout(left)
        grid = QGridLayout()
        self.sliders, self.labels = {}, {}
        for row, (key, text, value) in enumerate((("shadows", "Shadows", shadows), ("highlights", "Highlights", highlights))):
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(-tone_curve.LIMIT, tone_curve.LIMIT)
            slider.setValue(int(value))
            label = QLabel(f"{int(value):+d}")
            label.setMinimumWidth(36)
            slider.valueChanged.connect(lambda v, k=key: (self.labels[k].setText(f"{v:+d}"), self.changed.emit()))
            grid.addWidget(QLabel(text), row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(label, row, 2)
            self.sliders[key], self.labels[key] = slider, label
        left.addLayout(grid)
        self.editor = CurveEditor(curve)
        self.editor.changed.connect(self.changed.emit)
        left.addWidget(self.editor, 0, Qt.AlignmentFlag.AlignHCenter)
        hint = QLabel("Click to add a point and drag it. Right-click a point to remove it.")
        hint.setStyleSheet("color: #8A9399;")
        left.addWidget(hint)

        # ---- right: the colour of each tone range, and skin
        right = QVBoxLayout()
        columns.addSpacing(18)
        columns.addLayout(right)
        title = QLabel("Colour by tone range")
        title.setStyleSheet("font-weight: bold; color: #FFFFFF;")
        right.addWidget(title)
        about = QLabel("Printer lights for the shadows, the midtones and the\nhighlights alone. Black and white stay where they are.")
        about.setStyleSheet("color: #8A9399;")
        right.addWidget(about)
        values = tone_curve.clean_balance(balance)
        lights = QGridLayout()
        lights.setHorizontalSpacing(8)
        self.balance_sliders, self.balance_labels = [], []
        for tone, name in enumerate(tone_curve.RANGES):
            head = QLabel(name)
            head.setStyleSheet("color: #C9D1D6; padding-top: 6px;")
            lights.addWidget(head, tone * 4, 0, 1, 3)
            for light, (letter, colour, tip) in enumerate(LIGHTS):
                index = tone * 3 + light
                tag = QLabel(letter)
                tag.setStyleSheet(f"color: {colour}; font-weight: bold;")
                slider = QSlider(Qt.Orientation.Horizontal)
                slider.setRange(-tone_curve.LIMIT, tone_curve.LIMIT)
                slider.setValue(values[index])
                slider.setMinimumWidth(170)
                slider.setToolTip(f"{name}: {tip}.")
                label = QLabel(f"{values[index]:+d}")
                label.setMinimumWidth(36)
                slider.valueChanged.connect(lambda v, i=index: (self.balance_labels[i].setText(f"{v:+d}"), self.changed.emit()))
                row = tone * 4 + 1 + light
                lights.addWidget(tag, row, 0)
                lights.addWidget(slider, row, 1)
                lights.addWidget(label, row, 2)
                self.balance_sliders.append(slider)
                self.balance_labels.append(label)
        right.addLayout(lights)
        skin_row = QGridLayout()
        skin_title = QLabel("Protect skin")
        skin_title.setStyleSheet("color: #C9D1D6; padding-top: 10px;")
        skin_row.addWidget(skin_title, 0, 0, 1, 2)
        self.skin = QSlider(Qt.Orientation.Horizontal)
        self.skin.setRange(0, tone_curve.LIMIT)
        self.skin.setValue(int(skin))
        self.skin.setToolTip("How much skin keeps the colour it had before the colour by tone range: at 100 a face\n"
                             "is not touched by it. It acts on that balance only, not on the printer lights.")
        self.skin_label = QLabel(str(int(skin)))
        self.skin_label.setMinimumWidth(36)
        self.skin.valueChanged.connect(lambda v: (self.skin_label.setText(str(v)), self.changed.emit()))
        skin_row.addWidget(self.skin, 1, 0)
        skin_row.addWidget(self.skin_label, 1, 1)
        right.addLayout(skin_row)
        right.addStretch()

        reset = QPushButton("Reset")
        reset.clicked.connect(self.reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(reset, QDialogButtonBox.ButtonRole.ResetRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def reset(self):
        for slider in list(self.sliders.values()) + self.balance_sliders + [self.skin]:
            slider.blockSignals(True)
            slider.setValue(0)
            slider.blockSignals(False)
        for label in list(self.labels.values()) + self.balance_labels:
            label.setText("+0")
        self.skin_label.setText("0")
        self.editor.set_points(None)
        self.changed.emit()

    def values(self):
        """(shadows, highlights, curve points or None, colour by tone range or None, skin protection)."""
        balance = [slider.value() for slider in self.balance_sliders]
        return (self.sliders["shadows"].value(), self.sliders["highlights"].value(), self.editor.value(),
                balance if any(balance) else None, self.skin.value())
