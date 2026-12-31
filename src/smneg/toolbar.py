# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""What the main window's bars are made of: one spacing scale, one set of colours, one style for every state of
a control, drawn icons, a layout that wraps, and labels that keep their width.

The look is a darkroom tool's: dark, compact, colour only where it says something (a line under each printer
light in its colour, a filled button for the session's last step). Every control answers the same way:

* at rest, under the pointer, pressed;
* on (a switch that is checked): its own treatment *and* a tick, so the state never rests on colour alone;
* with keyboard focus: a bright outline (controls take focus from Tab only, so this is never shown for a click);
* disabled: dim, and Qt keeps it from being clicked or focused.

No state changes a control's size: borders are always there, a switch always carries its mark's room.

Three kinds of type say what a word is: a heading (upper case, spaced), an action (Title Case, bold: Rotate,
Export Image) and a setting or its value (sentence case, regular: Rotate on import, Roll lock).

A button always shows its whole label. "…" on screen means one thing only: a name was too long for its field
(a LUT, a profile), and the tooltip has all of it. A button that opens an editor says so with a small sign
(``bar_icon("open")``), not with dots, which read as a label that was cut.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLayout, QPushButton, QStyle, QStyleOptionButton,
                               QStylePainter, QVBoxLayout, QWidget)

# ----------------------------------------------------------------------------- scale and colours
SPACE_XS, SPACE_S, SPACE_M, SPACE_L = 4, 8, 16, 24      # icon to text; related controls; groups; sections
CONTROL_HEIGHT = 28
ICON = 14
CHEVRON = (8.0, 4.0)                                    # the mark of a menu: its width and height
CHEVRON_ROOM = SPACE_S + 8 + SPACE_XS                   # what it takes at a control's right edge, with its gaps

FAMILY = "Arial"


def title_font() -> QFont:
    """A heading or a field's label: small, bold, shown in upper case with spaced letters."""
    return QFont(FAMILY, 8, QFont.Weight.Bold)


def action_font() -> QFont:
    """A button that does something: Title Case."""
    return QFont(FAMILY, 10, QFont.Weight.Bold)


def setting_font() -> QFont:
    """A setting, a switch of the set-up or the value a field holds: sentence case."""
    return QFont(FAMILY, 10)


BAR, BAR_EDGE = "#15171A", "#24272B"                    # a bar and its outline
GROUP = "#1A1D21"                                       # a group of controls on a bar
CONTROL, CONTROL_EDGE, CONTROL_HOVER, CONTROL_PRESSED = "#23272C", "#3A4047", "#2D3238", "#1B1E22"
TEXT, TEXT_QUIET, TEXT_TITLE, TEXT_OFF = "#DDE3E8", "#A4AEB5", "#8C969D", "#596168"
FOCUS = "#00E5FF"                                       # the application's own cyan
MODE, MODE_FILL, MODE_TEXT = "#2BB5A0", "#18302D", "#7BE5D4"      # a setting that is on (Auto print, a tone profile)
PRIMARY, PRIMARY_HOVER = "#1E9E57", "#24B366"                     # the session's last step (Export)
SEPARATOR = "#3A4047"

# the colours the window has always named its buttons with -> the line under the button
ACCENTS = {
    "#006064": "#26C6DA", "#BF360C": "#EF5B45", "#880E4F": "#E0559C", "#1B5E20": "#4CAF50",
    "#F57F17": "#F5C02A", "#0D47A1": "#4A8BE8", "#E65100": "#F58A2A", "#B71C1C": "#E5484D",
    "#C62828": "#E5484D", "#00695C": MODE,
}
PRIMARIES = {"#00C853"}

# the settings line: a value at its default is still a value, so it stays readable; only what is empty is dim
INFO_COLOURS = {"name": "#FFFFFF", "plain": "#A9B2B8", "set": "#F1F4F6", "colour": "#F5C02A", "mode": MODE_TEXT,
                "off": "#6F7980"}


# ----------------------------------------------------------------------------- styles
def _states(kind: str) -> str:
    """Focus and disabled: the same for every control."""
    return (f"{kind}:focus {{ border: 1px solid {FOCUS}; }} "
            f"{kind}:disabled {{ background: {BAR}; color: {TEXT_OFF}; border: 1px solid {BAR_EDGE}; }}")


def button_style(role: str = "secondary", accent: str | None = None, on: tuple[str, str] | None = None) -> str:
    """Style sheet of a bar's button.

    ``role``: "secondary" (a command), "quiet" (history and navigation: an outline, dimmer text), "primary"
    (filled), "menu" (a command that opens a menu), "field" (a button that holds a value) or "option" (a
    preference). ``accent``: a line of that colour under the button. ``on``: for a switch, (fill, text) when
    checked; without it a checked button takes the turquoise treatment of a setting that is on."""
    base = f"border-radius: 4px; padding: 0px {SPACE_S}px;"
    if role == "option":           # a preference (GPU, Rotate on import): present, but quieter than the frame's switches
        return (f"QPushButton {{ background: transparent; color: {TEXT_QUIET}; border: 1px solid #2B3036; {base} }} "
                f"QPushButton:hover {{ background: {CONTROL}; color: {TEXT}; }} "
                f"QPushButton:checked {{ background: #162422; color: #A9D9D1; border: 1px solid #23675E; }} "
                f"QPushButton:checked:hover {{ background: #1A2C29; }} " + _states("QPushButton"))
    if role == "field":            # a button that holds a value (Camera, Film): it reads like the menus beside it
        return (f"QPushButton {{ background: {CONTROL}; color: {TEXT}; border: 1px solid {CONTROL_EDGE}; "
                f"border-radius: 4px; padding-left: {SPACE_S + SPACE_XS}px; padding-right: {CHEVRON_ROOM}px; "
                f"text-align: left; }} "
                f"QPushButton:hover {{ background: {CONTROL_HOVER}; }} "
                f"QPushButton:pressed {{ background: {CONTROL_PRESSED}; }} " + _states("QPushButton"))
    if role == "menu":             # an action that opens a menu (Hot Folder): room for the chevron
        base = f"border-radius: 4px; padding-left: {SPACE_S}px; padding-right: {CHEVRON_ROOM}px;"
        role = "secondary"
    if role == "primary":
        rest = (f"QPushButton {{ background: {PRIMARY}; color: white; border: 1px solid {PRIMARY}; {base} }} "
                f"QPushButton:hover {{ background: {PRIMARY_HOVER}; }} QPushButton:pressed {{ background: #17834A; }}")
    elif role == "quiet":
        rest = (f"QPushButton {{ background: transparent; color: {TEXT_QUIET}; border: 1px solid #2B3036; {base} }} "
                f"QPushButton:hover {{ background: {CONTROL}; color: {TEXT}; }} "
                f"QPushButton:pressed {{ background: {CONTROL_PRESSED}; }}")
    else:
        line = f"border-bottom: 2px solid {accent};" if accent else ""
        rest = (f"QPushButton {{ background: {CONTROL}; color: {TEXT}; border: 1px solid {CONTROL_EDGE}; {line} {base} }} "
                f"QPushButton:hover {{ background: {CONTROL_HOVER}; }} "
                f"QPushButton:pressed {{ background: {CONTROL_PRESSED}; }}")
    fill, text = on or (MODE_FILL, MODE_TEXT)
    edge = on[0] if on else MODE
    checked = (f"QPushButton:checked {{ background: {fill}; color: {text}; border: 1px solid {edge}; }} "
               f"QPushButton:checked:hover {{ border: 1px solid {TEXT}; }}")
    return " ".join((rest, checked, _states("QPushButton")))


def field_style(set_: bool = False) -> str:
    """A menu of choices (QComboBox). ``set_``: it holds something other than its default."""
    edge, text = (MODE, MODE_TEXT) if set_ else (CONTROL_EDGE, TEXT)
    return (f"QComboBox {{ background: {CONTROL}; color: {text}; border: 1px solid {edge}; border-radius: 4px; "
            f"padding-left: {SPACE_S}px; padding-right: 0px; }} "
            f"QComboBox:hover {{ background: {CONTROL_HOVER}; }} "
            f"QComboBox::drop-down {{ border: none; width: {CHEVRON_ROOM}px; }} "
            "QComboBox::down-arrow { image: none; width: 0px; height: 0px; } " + _states("QComboBox"))


def bar_style() -> str:
    return (f"#bar {{ background: {BAR}; border: 1px solid {BAR_EDGE}; border-radius: 6px; }} "
            "#group { background: transparent; border: none; } "
            f"#separator {{ background: {SEPARATOR}; border: none; }} "
            "#plain { background: transparent; border: none; } QLabel { background: transparent; }")


def title_style() -> str:
    return f"color: {TEXT_TITLE}; letter-spacing: 1px; border: none; padding: 0px; background: transparent;"


# ----------------------------------------------------------------------------- icons
def _pixmap(draw, colour: str, flip: bool = False) -> QPixmap:
    scale = 3                                       # drawn large, shown at 14 points: sharp on a Retina screen
    pixmap = QPixmap(ICON * scale, ICON * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(scale, scale)
    if flip:
        painter.translate(ICON, 0)
        painter.scale(-1, 1)
    painter.setPen(QPen(QColor(colour), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    draw(painter, QColor(colour))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def _undo(painter, colour):
    path = QPainterPath(QPointF(3.0, 5.0))
    path.lineTo(8.5, 5.0)
    path.cubicTo(12.2, 5.0, 12.2, 11.0, 8.5, 11.0)
    path.lineTo(5.0, 11.0)
    painter.drawPath(path)
    painter.drawPolyline(QPolygonF([QPointF(5.6, 2.2), QPointF(2.8, 5.0), QPointF(5.6, 7.8)]))


def _rotate(painter, colour):
    path = QPainterPath()
    box = QRectF(2.6, 2.8, 8.8, 8.8)
    path.arcMoveTo(box, 35)
    path.arcTo(box, 35, -290)
    painter.drawPath(path)
    painter.setBrush(colour)
    painter.drawPolygon(QPolygonF([QPointF(8.2, 1.0), QPointF(12.4, 2.6), QPointF(9.2, 5.6)]))


def _mirror(painter, colour):
    painter.setPen(QPen(colour, 1.0, Qt.PenStyle.DotLine))
    painter.drawLine(QPointF(7.0, 1.5), QPointF(7.0, 12.5))
    painter.setPen(QPen(colour, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(colour)
    painter.drawPolygon(QPolygonF([QPointF(5.2, 3.6), QPointF(5.2, 10.4), QPointF(1.4, 7.0)]))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolygon(QPolygonF([QPointF(8.8, 3.6), QPointF(8.8, 10.4), QPointF(12.6, 7.0)]))


def _previous(painter, colour):
    painter.setBrush(colour)
    painter.drawPolygon(QPolygonF([QPointF(9.6, 3.0), QPointF(9.6, 11.0), QPointF(4.0, 7.0)]))


def _open(painter, colour):
    """A box with an arrow leaving it: this button opens an editor or a dialog."""
    painter.setPen(QPen(colour, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPolyline(QPolygonF([QPointF(6.4, 3.6), QPointF(3.2, 3.6), QPointF(3.2, 10.8), QPointF(10.4, 10.8),
                                    QPointF(10.4, 7.6)]))
    painter.drawLine(QPointF(6.8, 7.2), QPointF(11.2, 2.8))
    painter.drawPolyline(QPolygonF([QPointF(8.2, 2.8), QPointF(11.2, 2.8), QPointF(11.2, 5.8)]))


def _tick(painter, colour):
    painter.drawPolyline(QPolygonF([QPointF(2.8, 7.4), QPointF(5.8, 10.4), QPointF(11.4, 3.8)]))


def _ring(painter, colour):
    painter.setPen(QPen(colour, 1.3))
    painter.drawEllipse(QRectF(3.6, 3.6, 6.8, 6.8))


_DRAWINGS = {"undo": (_undo, False), "redo": (_undo, True), "rotate": (_rotate, False), "mirror": (_mirror, False),
             "prev": (_previous, False), "next": (_previous, True), "open": (_open, False)}
TRAILING = {"next", "open"}                 # signs that come after the words


def bar_icon(name: str, colour: str = TEXT) -> QIcon:
    """A drawn sign for a bar's button (undo, redo, rotate, mirror, prev, next, open): one size, one stroke. It
    dims with its button when the button is disabled."""
    draw, flip = _DRAWINGS[name]
    icon = QIcon(_pixmap(draw, colour, flip))
    icon.addPixmap(_pixmap(draw, TEXT_OFF, flip), QIcon.Mode.Disabled)
    return icon


def switch_icon(on_colour: str = MODE_TEXT) -> QIcon:
    """The mark of a switch: an empty ring when it is off, a tick when it is on. It takes the same room in both,
    so the button does not move, and says the state without leaning on colour."""
    icon = QIcon()
    icon.addPixmap(_pixmap(_ring, TEXT_QUIET), QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(_pixmap(_tick, on_colour), QIcon.Mode.Normal, QIcon.State.On)
    icon.addPixmap(_pixmap(_ring, TEXT_OFF), QIcon.Mode.Disabled, QIcon.State.Off)
    icon.addPixmap(_pixmap(_tick, TEXT_OFF), QIcon.Mode.Disabled, QIcon.State.On)
    return icon


def paint_chevron(widget: QWidget) -> None:
    """The mark of a menu, at the right edge of ``widget``: call it at the end of the widget's paintEvent. One
    drawing for the buttons that open a menu and for the lists of choices, so they cannot differ."""
    width, height = CHEVRON
    left = widget.width() - SPACE_S - width
    top = (widget.height() - height) / 2
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(TEXT_QUIET if widget.isEnabled() else TEXT_OFF), 1.5, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPolyline(QPolygonF([QPointF(left, top), QPointF(left + width / 2, top + height),
                                    QPointF(left + width, top)]))
    painter.end()


class MenuButton(QPushButton):
    """A button that opens a menu: it carries the chevron.

    Qt's own arrow is left out by drawing the button as one without a menu (the menu itself works as ever). A
    style rule for that arrow is not the way: with one, Qt lays the label out without the button's left padding."""

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.features &= ~QStyleOptionButton.ButtonFeature.HasMenu
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        painter.end()
        paint_chevron(self)


class Choice(QComboBox):
    """A list of choices with the bars' chevron. ``fit`` makes it as wide as its longest choice, so no choice
    is ever cut, whichever is shown."""

    def paintEvent(self, event):
        super().paintEvent(event)
        paint_chevron(self)

    def fit(self, least: int = 0) -> int:
        """Set (and return) the least width that shows every choice whole, not less than ``least``."""
        metrics = self.fontMetrics()
        longest = max((metrics.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        width = max(least, longest + 2 * SPACE_S + CHEVRON_ROOM + 2)        # padding and Qt's text margin, chevron
        self.setMinimumWidth(width)
        return width


# ----------------------------------------------------------------------------- layouts
class FlowLayout(QLayout):
    """Items left to right, wrapping onto a new line when the row is full: a bar's groups on a narrow window.
    ``align`` places each line: Qt.AlignLeft, AlignHCenter or AlignRight."""

    def __init__(self, parent=None, spacing=14, line_spacing=6, align=Qt.AlignmentFlag.AlignLeft):
        super().__init__(parent)
        self._items = []
        self._spacing, self._line_spacing, self._align = spacing, line_spacing, align
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, move=True)

    def sizeHint(self):
        """One line when there is room for it."""
        margins = self.contentsMargins()
        hints = [item.sizeHint() for item in self._items]
        width = sum(hint.width() for hint in hints) + self._spacing * max(len(hints) - 1, 0)
        height = max((hint.height() for hint in hints), default=0)
        return QSize(width + margins.left() + margins.right(), height + margins.top() + margins.bottom())

    def minimumSize(self):
        """The widest item: everything else can go onto other lines."""
        margins = self.contentsMargins()
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    @staticmethod
    def _is_separator(item) -> bool:
        return item.widget() is not None and item.widget().objectName() == "separator"

    def _lines(self, width: int, hidden: list) -> list:
        """The items of each line for a width: [[item, its width, its height], ...] per line.

        An item has the width it asks for whenever the line has room. When it has not, the items that can give way
        (a group whose field holds a long name) are narrowed, down to their least width, before anything goes onto
        another line: a name is cut before a whole group moves. A separator stays only between two items of one
        line; the others are put in ``hidden``."""
        lines, line, least_used = [], [], 0

        def close():
            while line and self._is_separator(line[-1][0]):
                hidden.append(line.pop()[0])
            if not line:
                return
            over = sum(entry[1] for entry in line) + self._spacing * (len(line) - 1) - width
            for entry in line:                       # too wide at the widths asked: those that can, give way
                if over <= 0:
                    break
                give = min(over, entry[1] - entry[2])
                entry[1] -= give
                over -= give
            lines.append([(item, wide, hint.height()) for item, wide, _least, hint in line])

        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            least = min(item.minimumSize().width(), hint.width())
            if line and least_used + self._spacing + least > width:
                close()
                line, least_used = [], 0
            if not line and self._is_separator(item):
                hidden.append(item)
                continue
            least_used += least + (self._spacing if line else 0)
            line.append([item, hint.width(), least, hint])
        close()
        return lines

    def _place(self, rect, move):
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        hidden = []
        lines = self._lines(area.width(), hidden)
        if move:
            for item in hidden:
                item.setGeometry(QRect())
        y = area.y()
        for line in lines:
            used = sum(wide for _, wide, _ in line) + self._spacing * (len(line) - 1)
            spare = max(area.width() - used, 0)
            x = area.x() + (spare if self._align & Qt.AlignmentFlag.AlignRight
                            else spare // 2 if self._align & Qt.AlignmentFlag.AlignHCenter else 0)
            height = max(tall for _, _, tall in line)
            for item, wide, tall in line:
                if move and self._is_separator(item):
                    item.setGeometry(QRect(x, y, wide, height))                     # as tall as its line
                elif move:
                    item.setGeometry(QRect(x, y + (height - tall) // 2, wide, tall))
                x += wide + self._spacing
            y += height + self._line_spacing
        return y - self._line_spacing - area.y() + margins.top() + margins.bottom() if lines else 0


def separator() -> QWidget:
    """A thin vertical line between two groups of a bar. In a FlowLayout it shows only between two groups that
    share a line."""
    line = QWidget()
    line.setObjectName("separator")
    line.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    line.setFixedWidth(1)
    return line


def label_width(button: QPushButton) -> int:
    """The least width at which a button shows its whole label (with its icon): a button is never narrower.
    Only the LUT's name may be cut (FittedButton)."""
    icon = ICON + SPACE_XS if not button.icon().isNull() else 0
    chevron = CHEVRON_ROOM - SPACE_S if isinstance(button, MenuButton) else 0
    return button.fontMetrics().horizontalAdvance(button.text()) + icon + chevron + 2 * SPACE_S + 2 + SPACE_S


def plain() -> QWidget:
    """A container that only holds controls together: it draws nothing of its own (the window's style sheet would
    otherwise paint its background over the bar's)."""
    box = QWidget()
    box.setObjectName("plain")
    return box


def group(title: str, *rows) -> QWidget:
    """A titled group of a bar: its rows of controls under an upper-case title. It wraps as one piece."""
    box = QWidget()
    box.setObjectName("group")
    box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    column = QVBoxLayout(box)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(SPACE_S)
    label = QLabel(title)
    label.setFont(title_font())
    label.setStyleSheet(title_style())
    column.addWidget(label)
    for row in rows:
        column.addLayout(row)
    column.addStretch()
    return box


def field(title: str, control: QWidget) -> QWidget:
    """A label and its control, kept together when a bar wraps (the label is the control's accessible name)."""
    box = plain()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(SPACE_S)
    label = QLabel(title)
    label.setFont(title_font())
    label.setStyleSheet(title_style())
    label.setBuddy(control)
    control.setAccessibleName(title.title())
    row.addWidget(label)
    row.addWidget(control)
    return box


def together(*widgets, spacing: int = SPACE_S) -> QWidget:
    """Controls that wrap as one."""
    box = plain()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    for widget in widgets:
        row.addWidget(widget)
    return box


# ----------------------------------------------------------------------------- texts that keep their width
class _Fitted:
    """A label or button whose text changes while you work, in a width that does not: text that is too long
    ends in "…" on screen (``text()`` still gives all of it). The window's layout never moves with it."""

    def __init__(self, text="", *args):
        super().__init__(text, *args)
        self._full = text

    def setText(self, text):
        self._full = text
        self._fit()

    def text(self):
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        room = max(self.width() - self.fit_margin, 8)
        super().setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, room))


class FittedButton(_Fitted, MenuButton):
    """A button that holds a name (a LUT, a profile) and opens a menu. It asks for the room its whole text takes,
    up to ``widest``: the name shows whole whenever there is room for it. Only a longer name ends in "…", and
    the tooltip then has all of it."""
    fit_margin = SPACE_S + SPACE_XS + CHEVRON_ROOM + 2 + SPACE_XS     # the padding, the chevron's room, the border
    least, widest = 96, 300

    def _asked(self) -> int:
        # two points to spare: the font's advances are fractions, and a width that is a fraction short would
        # cut a name that fits
        return self.fontMetrics().horizontalAdvance(self._full) + self.fit_margin + 2

    def sizeHint(self):
        return QSize(max(self.least, min(self._asked(), self.widest)), super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(self.least, super().minimumSizeHint().height())

    def setText(self, text):
        super().setText(text)
        self.updateGeometry()                    # another name: another width, and the row makes room

    def is_cut(self) -> bool:
        """The name does not fit: it is shown ending in "…"."""
        return QPushButton.text(self) != self._full


class FittedLabel(_Fitted, QLabel):
    """The line of settings under the pictures. ``setGroups`` takes groups of (text, kind) pairs: related values
    sit together, a thin bar parts the groups; what is at its default is dim, what was changed stands out, and
    marks (HOLD ON, CLIPPING) are small tags. On a narrow window the end of the line goes first."""
    fit_margin = 24
    separator, divider = "   ", "    │    "
    _groups = ()

    def minimumSizeHint(self):
        return QSize(40, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(40, super().sizeHint().height())

    def setText(self, text):
        self._groups = ()
        super().setText(text)

    def setGroups(self, groups):
        self._groups = tuple(tuple(parts) for parts in groups if parts)
        self._full = self.divider.join(self.separator.join(text for text, _ in parts) for parts in self._groups)
        self.setAccessibleName(self._full)
        self._fit()

    def _fit(self):
        if not self._groups:
            QLabel.setTextFormat(self, Qt.TextFormat.PlainText)
            return super()._fit()
        room, measure = max(self.width() - self.fit_margin, 8), self.fontMetrics().horizontalAdvance
        flat = [(text, kind, number) for number, parts in enumerate(self._groups) for text, kind in parts]
        total = len(flat)

        def plain(items):
            out, last = "", None
            for text, _, number in items:
                out += ("" if last is None else self.divider if number != last else self.separator) + text
                last = number
            return out

        while len(flat) > 1 and measure(plain(flat) + "  …") > room:
            flat.pop()                               # the end of the line goes first, the frame's name last

        def span(text, kind):
            text = text.replace("&", "&amp;").replace("<", "&lt;")
            if kind == "tag":
                return f'<span style="background:#3A2A12; color:#F5A742; font-weight:600;">&nbsp;{text}&nbsp;</span>'
            weight = "font-weight:600;" if kind == "name" else ""
            return f'<span style="color:{INFO_COLOURS[kind]};{weight}">{text}</span>'

        def gap(text, colour):
            return f'<span style="color:{colour};">{text.replace(" ", "&nbsp;")}</span>'

        html, last = "", None
        for text, kind, number in flat:
            if last is not None:
                html += gap(self.divider, "#3A4047") if number != last else gap(self.separator, "#4A5258")
            html += span(text, kind)
            last = number
        QLabel.setTextFormat(self, Qt.TextFormat.RichText)
        QLabel.setText(self, html + (gap("  …", "#8C969D") if len(flat) < total else ""))
