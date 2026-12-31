# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
import json

import numpy as np
import pytest
from PySide6.QtCore import QSettings

from smneg import projects
from smneg.session import PROJECT_FILE


@pytest.fixture
def settings(tmp_path, monkeypatch):
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(projects, "app_settings", lambda: store)
    return store


def make_project(folder, title="", film="", frames=(), city=""):
    folder.mkdir(parents=True)
    data = {"frames": [{"path": str(folder / f), "is_passed": i == 0} for i, f in enumerate(frames)],
            "session_info": {"shoot_title": title, "film": film, "city": city}}
    (folder / PROJECT_FILE).write_text(json.dumps(data), encoding="utf-8")
    return folder


def test_summary_reads_title_film_frames_and_date(tmp_path):
    folder = make_project(tmp_path / "2026-11-11_Session-001", "Hot Saad", "Portra 400", ("a.nef", "b.nef"), "Rabat")
    s = projects.summarize(folder)
    assert (s.title, s.film, s.frames, s.passed, s.place, s.created) == \
        ("Hot Saad", "Portra 400", 2, 1, "Rabat", "2026-11-11")
    assert s.matches("portra rabat") and not s.matches("ektar")


def test_summary_of_missing_or_broken_project_never_raises(tmp_path):
    assert projects.summarize(tmp_path / "gone").exists is False
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / PROJECT_FILE).write_text("{not json", encoding="utf-8")
    s = projects.summarize(broken)
    assert s.exists and s.error and s.title == "broken"


def test_library_remember_orders_by_last_open_and_forget_keeps_files(tmp_path, settings, monkeypatch):
    a = make_project(tmp_path / "A", "Roll A")
    b = make_project(tmp_path / "B", "Roll B")
    clock = iter([100.0, 200.0, 300.0])
    monkeypatch.setattr(projects.time, "time", lambda: next(clock))
    projects.remember(a)
    projects.remember(b)
    assert [s.title for s in projects.library()] == ["Roll B", "Roll A"]
    projects.remember(a)                       # opened again: back on top, listed once
    assert [s.title for s in projects.library()] == ["Roll A", "Roll B"]
    projects.forget(a)
    assert [s.title for s in projects.library()] == ["Roll B"]
    assert (a / PROJECT_FILE).is_file()        # the folder is untouched


def test_remember_without_opening_keeps_previous_time(tmp_path, settings):
    a = make_project(tmp_path / "A", "Roll A")
    projects.remember(a, opened=False)
    assert projects.library()[0].opened == 0.0


def test_find_projects_in_a_parent_folder(tmp_path):
    make_project(tmp_path / "rolls" / "one")
    make_project(tmp_path / "rolls" / "two")
    (tmp_path / "rolls" / "not-a-project").mkdir()
    make_project(tmp_path / "rolls" / ".hidden")
    found = projects.find_projects(tmp_path / "rolls")
    assert sorted(p.name for p in found) == ["one", "two"]
    assert projects.find_projects(tmp_path / "rolls" / "one") == [(tmp_path / "rolls" / "one").resolve()]


def test_cover_is_written_small_inside_the_project(tmp_path):
    folder = make_project(tmp_path / "A")
    picture = np.zeros((1200, 1800, 3), np.uint8)
    picture[..., 0] = 200
    path = projects.write_cover(folder, picture)
    assert path == folder / ".smneg" / "cover.jpg" and path.is_file()
    import cv2
    cover = cv2.imread(str(path))
    assert max(cover.shape[:2]) == projects.COVER_EDGE
    assert projects.write_cover(folder, None) is None


def test_new_project_info_is_stamped_once():
    info = projects.project_info_with_created({"shoot_title": "x"})
    assert info["created"] and projects.project_info_with_created(info)["created"] == info["created"]
