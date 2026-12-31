# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""What the Camera window draws over the live view, and the live view itself."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel

from . import frame_finder
from .engine import flip_point

DEFAULT_AF_SIZE = 0.06               # AF frame width (share of the picture) when the camera does not say
ZOOMED_AF_SIZE = 0.12                # the focus point's mark while the camera magnifies (no AF frame then)
DRAG_MIN_PX = 6                      # a press that moves this far on live view is a drag (a box), not a click
FRAME_LEVEL, FRAME_OFF = QColor(90, 220, 120), QColor(255, 200, 60)


def draw_guides(pix: QPixmap, grid: str, rulers: bool) -> QPixmap:
    """A copy of ``pix`` with the grid and / or rulers drawn on it."""
    if grid == "Off" and not rulers:
        return pix
    out = QPixmap(pix)
    w, h = out.width() / out.devicePixelRatio(), out.height() / out.devicePixelRatio()
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    line = QPen(QColor(255, 255, 255, 120))
    line.setWidthF(1.0)
    painter.setPen(line)
    divisions = {"Thirds": 3, "Quarters": 4, "Fine": 10}.get(grid)
    if divisions:
        for i in range(1, divisions):
            painter.drawLine(int(w * i / divisions), 0, int(w * i / divisions), int(h))
            painter.drawLine(0, int(h * i / divisions), int(w), int(h * i / divisions))
    elif grid == "Crosshair":
        painter.drawLine(int(w / 2), 0, int(w / 2), int(h))
        painter.drawLine(0, int(h / 2), int(w), int(h / 2))
    if rulers:
        tick = QPen(QColor(255, 210, 0, 200))
        tick.setWidthF(1.0)
        painter.setPen(tick)
        font = QFont()
        font.setPixelSize(9)
        painter.setFont(font)
        for i in range(0, 101, 5):
            length = 12 if i % 10 == 0 else 6
            x, y = w * i / 100, h * i / 100
            painter.drawLine(int(x), 0, int(x), length)
            painter.drawLine(int(x), int(h), int(x), int(h - length))
            painter.drawLine(0, int(y), length, int(y))
            painter.drawLine(int(w), int(y), int(w - length), int(y))
            if i % 20 == 0 and 0 < i < 100:
                painter.drawText(int(x) + 2, 22, str(i))
                painter.drawText(14, int(y) + 4, str(i))
        cx, cy = w / 2, h / 2
        painter.drawLine(int(cx - 10), int(cy), int(cx + 10), int(cy))
        painter.drawLine(int(cx), int(cy - 10), int(cx), int(cy + 10))
    painter.end()
    return out

def af_rect(live) -> tuple | None:
    """The camera's AF frame as (x, y, w, h) in 0..1 of the picture shown, from the live-view geometry the
    helper reports (whole-image coordinates; the picture shown is the magnified window while magnifying)."""
    try:
        total_w, total_h = live["total"]
        cx, cy, dw, dh = live["display"]
        ax, ay, aw, ah = live["af"]
    except (KeyError, TypeError, ValueError):
        return None
    if not (total_w and total_h):
        return None
    if not (dw and dh and cx and cy):
        cx, cy, dw, dh = total_w / 2, total_h / 2, total_w, total_h
    if not (ax and ay):
        if dw >= total_w:
            return None
        # magnified: the camera reports no AF frame, and its window is centred on the focus point
        ax, ay, aw, ah = cx, cy, dw * ZOOMED_AF_SIZE, dw * ZOOMED_AF_SIZE
    aw = aw or dw * DEFAULT_AF_SIZE
    ah = ah or aw
    left, top = cx - dw / 2, cy - dh / 2
    return ((ax - aw / 2 - left) / dw, (ay - ah / 2 - top) / dh, aw / dw, ah / dh)

def draw_focus(pix: QPixmap, rect, colour: QColor) -> QPixmap:
    """A copy of ``pix`` with the focus frame ``rect`` (0..1 of the picture) drawn as corner brackets."""
    out = QPixmap(pix)
    w, h = out.width() / out.devicePixelRatio(), out.height() / out.devicePixelRatio()
    x, y, rw, rh = rect[0] * w, rect[1] * h, max(rect[2] * w, 14), max(rect[3] * h, 14)
    painter = QPainter(out)
    pen = QPen(colour)
    pen.setWidthF(2.0)
    painter.setPen(pen)
    arm = min(rw, rh) * 0.3
    for cx, cy, dx, dy in ((x, y, 1, 1), (x + rw, y, -1, 1), (x, y + rh, 1, -1), (x + rw, y + rh, -1, -1)):
        painter.drawLine(int(cx), int(cy), int(cx + dx * arm), int(cy))
        painter.drawLine(int(cx), int(cy), int(cx), int(cy + dy * arm))
    painter.end()
    return out

def draw_film_frame(pix: QPixmap, frame, flip: int = 0) -> QPixmap:
    """A copy of ``pix`` with the film frame found in the camera's picture drawn on it as it is shown (``flip``:
    the live view's turn), and what to correct written inside its top edge."""
    out = QPixmap(pix)
    w, h = out.width() / out.devicePixelRatio(), out.height() / out.devicePixelRatio()
    shown = [flip_point(x, y, flip) for x, y in frame.corners]
    offset = (sum(p[0] for p in shown) / 4 - 0.5, sum(p[1] for p in shown) / 4 - 0.5)
    level = abs(frame.tilt) < frame_finder.LEVEL_TILT and max(abs(v) for v in offset) < frame_finder.LEVEL_OFFSET
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(FRAME_LEVEL if level else FRAME_OFF)
    pen.setWidthF(1.5)
    painter.setPen(pen)
    points = [QPoint(int(round(x * w)), int(round(y * h))) for x, y in shown]
    for a, b in zip(points, points[1:] + points[:1]):
        painter.drawLine(a, b)
    cx, cy = (0.5 + offset[0]) * w, (0.5 + offset[1]) * h
    painter.drawLine(int(cx - 6), int(cy), int(cx + 6), int(cy))          # the frame's centre
    painter.drawLine(int(cx), int(cy - 6), int(cx), int(cy + 6))
    text = frame_finder.describe(frame, offset=offset) + ("   (cut by the edge)" if frame.cut() else "")
    left, top = min(p.x() for p in points), min(p.y() for p in points)
    painter.drawText(int(max(left, 0) + 8), int(max(top, 0) + 16), text)
    painter.end()
    return out

LEVEL_FULL = 0.5                     # degrees at the rim of the level's circle

LEVEL_RADIUS = 46                    # the circle's size on live view, in pixels

def draw_level(pix: QPixmap, level, flip: int = 0) -> QPixmap:
    """A copy of ``pix`` with the precision level drawn on it: the opening's measured edges and a bubble that
    sits in the middle of its circle when the camera is square to the film. Like a spirit level, the bubble goes
    to the side that is nearer the camera (the high side when the camera looks down)."""
    out = QPixmap(pix)
    w, h = out.width() / out.devicePixelRatio(), out.height() / out.devicePixelRatio()
    shown = level.shown(flip, flip_point)
    colour = FRAME_LEVEL if shown.level else FRAME_OFF
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(colour)
    pen.setWidthF(1.2)
    painter.setPen(pen)
    points = [QPoint(int(round(x * w)), int(round(y * h))) for x, y in shown.corners]
    for a, b in zip(points, points[1:] + points[:1]):
        painter.drawLine(a, b)
    # the circle in the middle of the picture, where the eye is while the stand is adjusted
    cx, cy, radius = w / 2, h / 2, LEVEL_RADIUS
    painter.setBrush(QColor(0, 0, 0, 120))
    painter.drawEllipse(QRectF(cx - radius, cy - radius, 2 * radius, 2 * radius))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    inner = radius * frame_finder.LEVEL_EDGE / LEVEL_FULL
    painter.drawEllipse(QRectF(cx - inner, cy - inner, 2 * inner, 2 * inner))    # inside this: level
    painter.drawLine(int(cx - radius), int(cy), int(cx + radius), int(cy))
    painter.drawLine(int(cx), int(cy - radius), int(cx), int(cy + radius))
    bx, by = -shown.across / LEVEL_FULL, -shown.along / LEVEL_FULL
    reach = max(1.0, (bx * bx + by * by) ** 0.5)                                 # held at the rim when further
    bubble = 7.0
    painter.setBrush(colour)
    painter.drawEllipse(QRectF(cx + bx / reach * radius - bubble, cy + by / reach * radius - bubble,
                               2 * bubble, 2 * bubble))
    font = QFont(painter.font())
    font.setBold(True)
    painter.setFont(font)
    text = (f"Level   ↔ {shown.across:+.2f}°   ↕ {shown.along:+.2f}°   turn {shown.turn:+.2f}°   "
            + frame_finder.describe_level(shown))
    box = painter.fontMetrics().boundingRect(text)
    painter.fillRect(QRectF(cx - box.width() / 2 - 8, cy + radius + 8, box.width() + 16, box.height() + 8),
                     QColor(0, 0, 0, 150))
    painter.drawText(int(cx - box.width() / 2), int(cy + radius + 8 + box.height()), text)
    painter.end()
    return out

def draw_spot(pix: QPixmap, rect, colour: QColor) -> QPixmap:
    """A copy of ``pix`` with the film base region (x, y, w, h in 0..1) drawn as a box labelled "base"."""
    out = QPixmap(pix)
    w, h = out.width() / out.devicePixelRatio(), out.height() / out.devicePixelRatio()
    painter = QPainter(out)
    pen = QPen(colour)
    pen.setWidthF(2.0)
    painter.setPen(pen)
    side_w, side_h = max(rect[2] * w, 8), max(rect[3] * h, 8)
    cx, cy = (rect[0] + rect[2] / 2) * w, (rect[1] + rect[3] / 2) * h
    left, top = cx - side_w / 2, cy - side_h / 2
    painter.drawRect(int(left), int(top), int(side_w), int(side_h))
    label_y = top - 4 if top > 14 else top + side_h + 13        # above the box, or below it at the top edge
    painter.drawText(int(left), int(label_y), "base")
    painter.end()
    return out

class LiveView(QLabel):
    """The live-view picture. Positions are (x, y) in 0..1 of the picture shown.

    ``pressed`` comes at once, ``clicked`` once it is clear the click is not the first half of a double-click,
    ``double_clicked`` on a double-click (which cancels ``clicked``). With ``drag_enabled``, a press and drag
    draws a box and ``area_selected`` gives it as (x0, y0, x1, y1) on release (instead of ``clicked``)."""
    pressed = Signal(float, float)
    clicked = Signal(float, float)
    double_clicked = Signal(float, float)
    area_selected = Signal(float, float, float, float)

    def __init__(self, text=""):
        super().__init__(text)
        self._pending = None
        self._click = QTimer(self)
        self._click.setSingleShot(True)
        self._click.timeout.connect(self._single_click)
        self.drag_enabled = False
        self._origin = None               # where a press began (widget pixels), while the button is down
        self._drag_to = None              # the other corner, once the mouse moved far enough to be a drag

    def mouseMoveEvent(self, event):
        if self.drag_enabled and self._origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._drag_to is not None or (pos - self._origin).manhattanLength() >= DRAG_MIN_PX:
                self._click.stop()            # a drag, not a click
                self._pending = None
                self._drag_to = pos
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        origin, corner = self._origin, self._drag_to
        self._origin = self._drag_to = None
        if origin is not None and corner is not None:
            self.update()
            a, b = self.position(origin, clamp=True), self.position(event.position(), clamp=True)
            if a is not None and b is not None:
                self.area_selected.emit(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._origin is not None and self._drag_to is not None:
            painter = QPainter(self)
            pen = QPen(QColor(0, 229, 255))
            pen.setWidthF(1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QColor(0, 229, 255, 40))
            painter.drawRect(QRectF(self._origin, self._drag_to).normalized())
            painter.end()

    def _single_click(self):
        if self._pending is not None:
            point, self._pending = self._pending, None
            self.clicked.emit(*point)

    def position(self, pos, clamp=False):
        """(x, y) in 0..1 of the picture, or None outside it (``clamp``: the nearest point of the picture)."""
        pix = self.pixmap()
        if pix is None or pix.isNull():
            return None
        w, h = pix.width() / pix.devicePixelRatio(), pix.height() / pix.devicePixelRatio()
        left, top = (self.width() - w) / 2, (self.height() - h) / 2
        x, y = (pos.x() - left) / max(w, 1), (pos.y() - top) / max(h, 1)
        if clamp:
            return min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
        return (x, y) if 0 <= x <= 1 and 0 <= y <= 1 else None

    def mousePressEvent(self, event):
        point = self.position(event.position()) if event.button() == Qt.MouseButton.LeftButton else None
        if point is not None:
            self._pending = point
            self._origin = event.position() if self.drag_enabled else None
            self._drag_to = None
            self.pressed.emit(*point)
            self._click.start(QGuiApplication.styleHints().mouseDoubleClickInterval())
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self._click.stop()
        self._pending = None
        point = self.position(event.position())
        if point is not None:
            self.double_clicked.emit(*point)
