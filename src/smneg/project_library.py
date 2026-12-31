# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The Projects window: every roll SMneg knows about, with its cover, film, date and frame count."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QVBoxLayout,
)

from . import projects
from .export import DIALOG_STYLE

CARD = QSize(240, 160)
SORTS = ("Recently opened", "Newest", "Title")


def _placeholder(text: str) -> QPixmap:
    pix = QPixmap(CARD)
    pix.fill(QColor("#22262A"))
    painter = QPainter(pix)
    painter.setPen(QColor("#5A6268"))
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return pix


def _cover(summary: projects.ProjectSummary) -> QIcon:
    if not summary.exists:
        return QIcon(_placeholder("Folder not found"))
    pix = QPixmap(str(summary.cover)) if summary.cover.is_file() else QPixmap()
    if pix.isNull():
        return QIcon(_placeholder("No cover yet"))
    pix = pix.scaled(CARD, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    canvas = QPixmap(CARD)
    canvas.fill(QColor("#141517"))
    painter = QPainter(canvas)
    painter.drawPixmap((CARD.width() - pix.width()) // 2, (CARD.height() - pix.height()) // 2, pix)
    painter.end()
    return QIcon(canvas)


def _caption(s: projects.ProjectSummary) -> str:
    second = " · ".join(x for x in (s.film, s.created) if x)
    frames = f"{s.frames} frame{'s' if s.frames != 1 else ''}" + (f" · {s.passed} passed" if s.passed else "")
    if not s.exists:
        frames = "folder not found"
    elif s.error:
        frames = "unreadable project file"
    return "\n".join(x for x in (s.title, second, frames) if x)


class ProjectsDialog(QDialog):
    """Pick a project to open, start a new one, or add existing session folders to the library.

    After ``exec()``: ``choice`` is ("open", folder), ("new", None) or None."""

    def __init__(self, parent=None, current: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle("Projects")
        self.setStyleSheet(DIALOG_STYLE + """
            QListWidget { background: #141517; }
            QListWidget::item { color: #E0E6EA; border-radius: 6px; padding: 6px; margin: 4px; }
            QListWidget::item:selected { background: #00515A; color: #FFFFFF; }
            QListWidget::item:hover { background: #22303A; }
        """)
        self.resize(1080, 720)
        self.current = Path(current).resolve() if current else None
        self.choice = None
        self.summaries: list[projects.ProjectSummary] = []

        root = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel("Projects")
        title.setStyleSheet("color: #00E5FF; font-size: 18px; font-weight: bold;")
        head.addWidget(title)
        head.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search title, film, place, date…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(280)
        self.search.textChanged.connect(self.populate)
        head.addWidget(self.search)
        self.sort = QComboBox()
        self.sort.addItems(SORTS)
        self.sort.currentIndexChanged.connect(self.populate)
        head.addWidget(self.sort)
        root.addLayout(head)

        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setIconSize(CARD)
        self.grid.setGridSize(QSize(CARD.width() + 28, CARD.height() + 84))
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.itemDoubleClicked.connect(lambda _: self.open_selected())
        self.grid.currentItemChanged.connect(lambda *_: self.update_buttons())
        root.addWidget(self.grid, 1)

        self.empty = QLabel("No projects yet. Start a new project, or add the session folders you already have.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet("color: #8A9399; padding: 20px;")
        root.addWidget(self.empty)

        buttons = QHBoxLayout()
        new = QPushButton("New project…")
        new.setObjectName("primary")
        new.clicked.connect(self.new_project)
        buttons.addWidget(new)
        add = QPushButton("Add existing…")
        add.setToolTip("Add a session folder, or a parent folder: every project inside it is added.")
        add.clicked.connect(self.add_existing)
        buttons.addWidget(add)
        buttons.addStretch()
        self.btn_reveal = QPushButton("Show in Finder" if sys.platform == "darwin" else "Show folder")
        self.btn_reveal.clicked.connect(self.reveal_selected)
        buttons.addWidget(self.btn_reveal)
        self.btn_forget = QPushButton("Remove from list")
        self.btn_forget.setToolTip("The folder and its files are not deleted.")
        self.btn_forget.clicked.connect(self.forget_selected)
        buttons.addWidget(self.btn_forget)
        self.btn_open = QPushButton("Open")
        self.btn_open.setObjectName("primary")
        self.btn_open.setDefault(True)
        self.btn_open.clicked.connect(self.open_selected)
        buttons.addWidget(self.btn_open)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        root.addLayout(buttons)

        self.reload()

    # ------------------------------------------------------------------ data
    def reload(self):
        self.summaries = projects.library()
        self.populate()

    def sorted_summaries(self):
        items = [s for s in self.summaries if s.matches(self.search.text())]
        mode = self.sort.currentText()
        if mode == "Newest":
            return sorted(items, key=lambda s: (s.created, s.modified), reverse=True)
        if mode == "Title":
            return sorted(items, key=lambda s: s.title.lower())
        return sorted(items, key=lambda s: (s.opened, s.modified), reverse=True)

    def populate(self):
        selected = self.selected()
        self.grid.clear()
        for s in self.sorted_summaries():
            item = QListWidgetItem(_cover(s), _caption(s))
            item.setData(Qt.ItemDataRole.UserRole, str(s.folder))
            when = datetime.fromtimestamp(s.opened).strftime("%Y-%m-%d %H:%M") if s.opened else "never"
            item.setToolTip(f"{s.folder}\nLast opened: {when}" + (f"\n{s.error}" if s.error else "")
                            + ("\n(the project open now)" if self.current and s.folder == self.current else ""))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            if not s.exists or s.error:
                item.setForeground(QColor("#8A6A6A"))
            self.grid.addItem(item)
            if selected and s.folder == selected:
                self.grid.setCurrentItem(item)
        if self.grid.currentItem() is None and self.grid.count():
            self.grid.setCurrentRow(0)
        self.empty.setVisible(not self.summaries)
        self.update_buttons()

    def selected(self) -> Path | None:
        item = self.grid.currentItem()
        return Path(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def summary_of(self, folder: Path | None):
        return next((s for s in self.summaries if s.folder == folder), None)

    def update_buttons(self):
        s = self.summary_of(self.selected())
        self.btn_open.setEnabled(bool(s and s.exists and not s.error))
        self.btn_reveal.setEnabled(bool(s and s.exists))
        self.btn_forget.setEnabled(s is not None)

    # ------------------------------------------------------------------ actions
    def open_selected(self):
        s = self.summary_of(self.selected())
        if s is None:
            return
        if not s.exists or s.error:
            QMessageBox.warning(self, "Projects", f"{s.folder}\n\n{s.error or 'Folder not found'}")
            return
        self.choice = ("open", s.folder)
        self.accept()

    def new_project(self):
        self.choice = ("new", None)
        self.accept()

    def add_existing(self):
        folder = QFileDialog.getExistingDirectory(self, "Session folder, or a folder of sessions")
        if not folder:
            return
        found = projects.find_projects(Path(folder))
        if not found:
            QMessageBox.information(self, "Projects", "No SMneg session was found in this folder.")
            return
        for path in found:
            projects.remember(path, opened=False)
        self.reload()
        added = self.summary_of(found[0])
        if added:
            for row in range(self.grid.count()):
                if Path(self.grid.item(row).data(Qt.ItemDataRole.UserRole)) == added.folder:
                    self.grid.setCurrentRow(row)
                    break

    def reveal_selected(self):
        folder = self.selected()
        if folder and folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def forget_selected(self):
        folder = self.selected()
        if folder is None:
            return
        answer = QMessageBox.question(
            self, "Remove from list",
            f"Remove “{folder.name}” from the list?\n\nThe folder and its files stay where they are.")
        if answer == QMessageBox.StandardButton.Yes:
            projects.forget(folder)
            self.reload()
