# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The main window's bars: they wrap instead of squeezing, their switches follow the application, and every
state is said by more than a colour."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QRect, QSettings, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from smneg import session, toolbar, window
from smneg.models import FrameItem


@pytest.fixture
def gui(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])

    def private_settings():
        return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)

    monkeypatch.setattr(window, "app_settings", private_settings)
    monkeypatch.setattr(session, "app_settings", private_settings)
    monkeypatch.setattr(window.SMnegWindow, "restore_startup", lambda self: None)
    widget = window.SMnegWindow()
    widget.show()
    app.processEvents()
    yield widget
    widget.session_timer.stop()
    widget.hot_timer.stop()
    widget.close()
    app.processEvents()


def frames(gui, tmp_path, count=2):
    rng = np.random.default_rng(4)
    gui.items = [FrameItem(i, str(tmp_path / f"n{i}.tif"), rng.uniform(0.05, 0.6, (60, 90, 3)).astype(np.float32))
                 for i in range(count)]
    gui.refresh_current_view()
    return gui.items


def test_a_flow_layout_wraps_whole_items_and_centres_each_line():
    QApplication.instance() or QApplication([])
    host = QWidget()
    flow = toolbar.FlowLayout(host, spacing=10, line_spacing=6, align=Qt.AlignmentFlag.AlignHCenter)
    boxes = []
    for _ in range(3):
        box = QWidget()
        box.setFixedSize(100, 20)
        flow.addWidget(box)
        boxes.append(box)
    assert flow.sizeHint().width() == 320 and flow.minimumSize().width() == 100
    flow.setGeometry(QRect(0, 0, 400, 100))                 # room for all: one line, in the middle
    assert [box.geometry().x() for box in boxes] == [40, 150, 260] and len({box.y() for box in boxes}) == 1
    flow.setGeometry(QRect(0, 0, 230, 100))                 # room for two: the third goes under, centred
    assert [box.geometry().getRect()[:2] for box in boxes] == [(10, 0), (120, 0), (65, 26)]
    assert all(box.width() == 100 for box in boxes)         # nothing is ever squeezed
    assert flow.heightForWidth(230) == 46 and flow.heightForWidth(400) == 20


def test_the_switches_show_what_the_application_holds(gui, tmp_path):
    for button in (gui.btn_hold, gui.btn_pass, gui.btn_auto_print, gui.chk_gpu, gui.chk_auto_rotate):
        assert button.isCheckable() and not button.icon().isNull()      # a ring or a tick, not a colour alone
    QTest.mouseClick(gui.btn_pass, Qt.MouseButton.LeftButton)           # no frame: nothing to pass
    assert not gui.btn_pass.isChecked()
    item = frames(gui, tmp_path)[0]
    assert gui.btn_auto_print.isChecked() and not gui.btn_pass.isChecked() and not gui.btn_hold.isChecked()
    QTest.mouseClick(gui.btn_pass, Qt.MouseButton.LeftButton)
    assert item.is_passed and gui.btn_pass.isChecked()
    gui.toggle_pass()                                                   # the P key's way
    assert not item.is_passed and not gui.btn_pass.isChecked()
    gui.toggle_hold()
    assert gui.btn_hold.isChecked() and "HOLD ON" in gui.lbl_info.text()
    QTest.mouseClick(gui.btn_auto_print, Qt.MouseButton.LeftButton)
    assert not item.auto_print and not gui.btn_auto_print.isChecked()
    assert "Auto print: Off (Flat master)" in gui.lbl_info.text()
    gui.current_idx = 1                                                 # another frame: its own state
    gui.refresh_current_view()
    assert gui.btn_auto_print.isChecked()


def test_undo_and_redo_are_off_when_there_is_nothing_to_step_to(gui, tmp_path):
    frames(gui, tmp_path)
    assert not gui.btn_undo.isEnabled() and not gui.btn_redo.isEnabled()
    gui.adjust_density(1)
    assert gui.btn_undo.isEnabled() and not gui.btn_redo.isEnabled()
    gui.undo()
    assert not gui.btn_undo.isEnabled() and gui.btn_redo.isEnabled()


def test_the_settings_line_keeps_everything_and_parts_its_groups(gui, tmp_path):
    item = frames(gui, tmp_path)[0]
    item.cyan, item.tone_profile = 3, "Print"
    gui.refresh_current_view()
    text = gui.lbl_info.text()
    for piece in ("#01 n0.tif", "C+3 M+0 Y+0 D+0", "Contrast 1.00", "Sat 1.00", "Sharp 0", "Print", "No crop", "Undo 0"):
        assert piece in text
    assert text.count("│") >= 4                                         # the frame, its colour, its tone, ...
    gui.lbl_info.resize(260, gui.lbl_info.height())                     # a narrow window: the end goes first
    assert gui.lbl_info.text() == text and "n0.tif" in QWidget.accessibleName(gui.lbl_info)


def test_the_bars_are_walked_with_tab_and_left_with_escape(gui):
    assert gui.focusWidget() is gui
    QTest.keyClick(gui, Qt.Key.Key_Tab)
    assert isinstance(gui.focusWidget(), QPushButton)
    QTest.keyClick(gui.focusWidget(), Qt.Key.Key_Escape)
    assert gui.focusWidget() is gui
    for bar in (gui.keypad, gui.setup_bar):                             # every control says what it is
        for button in bar.findChildren(QPushButton):
            assert button.accessibleName() and button.toolTip(), button.text()
    QTest.mouseClick(gui.btn_curve, Qt.MouseButton.LeftButton)          # a click never takes the keys away
    assert gui.focusWidget() is gui


def test_a_button_is_never_narrower_than_its_label(gui):
    """Only the LUT's name may be cut; every other button keeps its whole label at any window width."""
    for width in (1700, 1100, 700):
        gui.resize(width, 900)
        QApplication.processEvents()
        for bar in (gui.keypad, gui.setup_bar):
            for button in bar.findChildren(QPushButton):
                if isinstance(button, toolbar.FittedButton):
                    continue
                needed = button.fontMetrics().horizontalAdvance(button.text()) + 2 * toolbar.SPACE_S
                assert button.width() >= needed, (width, button.text(), button.width(), needed)


def test_separators_show_only_between_two_groups_of_one_line():
    QApplication.instance() or QApplication([])
    host = QWidget()
    flow = toolbar.FlowLayout(host, spacing=10, line_spacing=6)
    first, line, second = QWidget(), toolbar.separator(), QWidget()
    for box in (first, second):
        box.setFixedSize(100, 20)
    for widget in (first, line, second):
        flow.addWidget(widget)
    flow.setGeometry(QRect(0, 0, 400, 100))
    assert line.geometry().width() == 1 and line.geometry().height() == 20
    flow.setGeometry(QRect(0, 0, 150, 100))                 # the groups part: the line between them goes
    assert line.geometry().isEmpty() and second.y() > first.y()


def bar_buttons(gui):
    """Every button of the header, the control bar and the set-up bar."""
    header = gui.btn_projects.parent()
    return [button for bar in (header, gui.keypad, gui.setup_bar) for button in bar.findChildren(QPushButton)]


def test_dots_mean_a_name_was_cut_and_nothing_else(gui):
    """A label never ends in "…": that reads as a label that was cut. Only a name too long for its field does."""
    gui.resize(2400, 1000)
    QApplication.processEvents()
    for button in bar_buttons(gui):
        shown = QPushButton.text(button)                # what is on screen
        cut = isinstance(button, toolbar.FittedButton) and button.is_cut()
        assert cut or not shown.rstrip().endswith(("…", "...")), shown


def test_buttons_that_open_an_editor_say_so_with_a_sign(gui):
    opens = {button.text(): button for button in bar_buttons(gui)
             if button.text() in ("Curve", "Manual Crop", "Sharpness", "Export Image")}
    assert len(opens) == 4
    for text, button in opens.items():
        assert not button.icon().isNull(), text
        assert button.layoutDirection() == Qt.LayoutDirection.RightToLeft, text       # the sign after the words
        assert button.toolTip().startswith("Opens"), text
    plain = {button.text(): button for button in bar_buttons(gui) if button.text() in ("Reset Frame", "Reset Color")}
    assert len(plain) == 2 and all(button.icon().isNull() for button in plain.values())


def settle():
    """A new name is laid out in two steps (its group makes room, then the bar does): a few turns of the loop."""
    for _ in range(4):
        QApplication.processEvents()


def test_the_lut_name_shows_whole_when_there_is_room_and_is_cut_only_when_too_long(gui, tmp_path, monkeypatch):
    from smneg import cineon
    assert gui.btn_lut.text() == "LUT: None"
    short, long_name = "DCI-P3 Kodak 2383 D65", "A look " + "with a very long name " * 6 + "made at home"
    for name in (short, long_name):
        cineon.write_cube(cineon.identity_cube(5), tmp_path / f"{name}.cube")
    # room for the short name in this machine's font (a Windows without fonts draws every letter as a wide box)
    asked = gui.btn_lut.fontMetrics().horizontalAdvance(f"LUT: {short}") + gui.btn_lut.fit_margin + 2
    monkeypatch.setattr(toolbar.FittedButton, "widest", max(toolbar.FittedButton.widest, asked))
    gui.resize(2400, 1000)

    assert gui.set_lut(str(tmp_path / f"{short}.cube"))
    settle()
    assert QPushButton.text(gui.btn_lut) == f"LUT: {short}" and not gui.btn_lut.is_cut()      # all of it, no dots
    assert gui.btn_lut.toolTip().splitlines()[0] == short

    assert gui.set_lut(str(tmp_path / f"{long_name}.cube"))
    settle()
    assert gui.btn_lut.is_cut() and QPushButton.text(gui.btn_lut).endswith("…")
    assert gui.btn_lut.width() <= toolbar.FittedButton.widest
    assert gui.btn_lut.text() == f"LUT: {long_name}"                    # the name itself is kept whole
    assert gui.btn_lut.toolTip().splitlines()[0] == long_name           # and the tooltip shows it

    assert gui.set_lut(None)
    settle()
    assert QPushButton.text(gui.btn_lut) == "LUT: None" and not gui.btn_lut.is_cut()


class Stretchy(QWidget):
    """Asks for 200 points and can live with 120: a field that holds a name."""

    def sizeHint(self):
        return QSize(200, 20)

    def minimumSizeHint(self):
        return QSize(120, 20)


def test_a_name_gives_way_before_a_group_goes_to_another_line():
    QApplication.instance() or QApplication([])
    host = QWidget()
    flow = toolbar.FlowLayout(host, spacing=10, line_spacing=6)
    left, name, right = QWidget(), Stretchy(), QWidget()
    for box in (left, right):
        box.setFixedSize(100, 20)
    for widget in (left, name, right):
        flow.addWidget(widget)
    flow.setGeometry(QRect(0, 0, 420, 100))                 # room for all: the name has what it asks for
    assert name.width() == 200 and right.y() == left.y()
    flow.setGeometry(QRect(0, 0, 380, 100))                 # tighter: the name narrows, nothing wraps
    assert name.width() == 160 and right.y() == left.y() and right.width() == 100
    flow.setGeometry(QRect(0, 0, 340, 100))                 # its least width, still one line
    assert name.width() == 120 and right.y() == left.y()
    flow.setGeometry(QRect(0, 0, 330, 100))                 # no room even so: the last one wraps, the name is whole
    assert right.y() > left.y() and name.width() == 200
    assert flow.heightForWidth(380) == 20 and flow.heightForWidth(330) == 46


def test_a_list_of_choices_is_as_wide_as_its_longest_choice(gui):
    QApplication.instance() or QApplication([])
    box = toolbar.Choice()
    box.setFont(toolbar.setting_font())
    box.addItems(["Flat", "Natural"])
    narrow = box.fit()
    box.addItem("A profile with a much longer name")
    box.setCurrentIndex(0)                                  # whichever is shown: the longest decides
    wide = box.fit()
    longest = box.fontMetrics().horizontalAdvance("A profile with a much longer name")
    assert wide > narrow and wide >= longest + toolbar.CHEVRON_ROOM + toolbar.SPACE_S
    assert box.fit(least=wide + 50) == wide + 50            # never less than the width asked for
    for menu in (gui.tone_profile, gui.engine_box, gui.meter_box):
        needed = max(menu.fontMetrics().horizontalAdvance(menu.itemText(i)) for i in range(menu.count()))
        assert menu.width() >= needed + toolbar.CHEVRON_ROOM + toolbar.SPACE_S, menu.itemText(0)


def test_three_kinds_of_type_say_what_a_word_is(gui):
    """Actions in Title Case and bold; settings and the values of fields in regular weight; one size for both."""
    settings = (gui.chk_gpu, gui.chk_auto_rotate, gui.chk_auto_crop, gui.btn_profile, gui.btn_film, gui.btn_lut,
                gui.tone_profile, gui.engine_box, gui.meter_box)
    size = toolbar.action_font().pointSize()
    for control in settings:
        assert not control.font().bold() and control.font().pointSize() == size
    assert gui.chk_auto_rotate.text() == "Rotate on import" and gui.chk_gpu.text() == "GPU"
    actions = [button for button in bar_buttons(gui) if button not in settings]
    assert len(actions) > 30
    for button in actions:
        assert button.font().bold() and button.font().pointSize() == size, button.text()
        assert button.text() == button.text().title(), button.text()     # Rotate, Auto Rotate, Export Image


def test_no_style_rule_for_qt_s_menu_arrow():
    """A rule for the menu arrow makes Qt lay a menu button's label out without its left padding (the text then
    touches the border). The chevron is drawn by MenuButton instead."""
    for role in ("secondary", "quiet", "primary", "menu", "field", "option"):
        assert "menu-indicator" not in toolbar.button_style(role), role
