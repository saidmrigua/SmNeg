# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The project file is copied before it is replaced, so a wrong step can be gone back on."""
import json

import numpy as np
import pytest

from smneg import session
from smneg.models import FrameItem


def project(folder, frames, when=None):
    items = [FrameItem(i, str(folder / f"f{i:03d}.nef"), np.ones((2, 2, 3))) for i in range(frames)]
    if when is None:
        session.write_project(folder, items, 0, 0, {})
    else:                                               # a save at a chosen time
        session.keep_backup(folder, len(items), now=when)
        data = session.session_data(items, 0, 0)
        (folder / session.PROJECT_FILE).write_text(json.dumps(data), encoding="utf-8")
    return items


def test_a_save_that_drops_most_of_the_frames_keeps_what_was_there(tmp_path):
    project(tmp_path, 152)
    assert session.list_backups(tmp_path) == []                 # the first save: nothing to keep yet
    project(tmp_path, 6)                                        # 146 frames gone in one save
    backups = session.list_backups(tmp_path)
    assert [(frames, drop) for _path, _when, frames, drop in backups] == [(152, True)]
    assert session.frame_count(tmp_path / session.PROJECT_FILE) == 6
    # and it can be put back; what was there (6 frames) is kept in turn
    session.restore_backup(tmp_path, backups[0][0])
    assert session.frame_count(tmp_path / session.PROJECT_FILE) == 152
    assert sorted(frames for _p, _w, frames, _d in session.list_backups(tmp_path)) == [6, 152]


def test_a_timed_copy_is_kept_every_few_minutes_not_at_every_save(tmp_path):
    start = 1_800_000_000.0
    project(tmp_path, 10, when=start)
    project(tmp_path, 11, when=start + 5)                       # the first copy: none existed
    assert len(session.list_backups(tmp_path)) == 1
    for seconds in (20, 60, 300):
        project(tmp_path, 12, when=start + seconds)             # saved often: no new copy
    assert len(session.list_backups(tmp_path)) == 1
    project(tmp_path, 13, when=start + 5 + session.BACKUP_EVERY_S)
    assert len(session.list_backups(tmp_path)) == 2
    # removing a frame or two is ordinary work, not a drop
    project(tmp_path, 12, when=start + 5 + session.BACKUP_EVERY_S + 30)
    assert not any(drop for _p, _w, _f, drop in session.list_backups(tmp_path))


def test_old_timed_copies_go_and_the_ones_before_a_drop_are_counted_apart(tmp_path):
    start = 1_800_000_000.0
    project(tmp_path, 40, when=start)
    for index in range(session.BACKUP_KEEP + 8):
        project(tmp_path, 40, when=start + (index + 1) * session.BACKUP_EVERY_S)
    project(tmp_path, 2, when=start + 10 ** 6)                  # a drop, much later
    backups = session.list_backups(tmp_path)
    assert sum(1 for entry in backups if not entry[3]) == session.BACKUP_KEEP
    assert sum(1 for entry in backups if entry[3]) == 1
    assert backups[0][3] and backups[0][2] == 40                # newest first: the copy made before the drop


def test_a_backup_that_cannot_be_written_never_stops_the_save(tmp_path, monkeypatch):
    project(tmp_path, 30)

    def refuse(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(session, "keep_backup", refuse)
    project(tmp_path, 3)
    assert session.frame_count(tmp_path / session.PROJECT_FILE) == 3


def test_a_file_that_is_not_a_project_is_not_restored(tmp_path):
    project(tmp_path, 8)
    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError):
        session.restore_backup(tmp_path, broken)
    assert session.frame_count(tmp_path / session.PROJECT_FILE) == 8
    assert session.frame_count(broken) is None
