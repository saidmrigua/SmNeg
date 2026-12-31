# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The project library: every roll (session folder) SMneg knows about.

A project is still an ordinary folder holding the scans and ``smneg-session.json``, so a project can be moved,
backed up or opened on another computer like any folder. The library only remembers WHERE the projects are
(a list of folders in the settings) and keeps a small cover picture inside each project
(``.smneg/cover.jpg``). Nothing here changes how a frame is converted.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .session import LEGACY_PROJECT_FILE, PROJECT_FILE, project_path
from .settings import app_settings

LIBRARY_KEY = "projects/library"     # JSON list of {"path": str, "opened": float}
LIBRARY_LIMIT = 500
COVER_DIR = ".smneg"
COVER_NAME = "cover.jpg"
COVER_EDGE = 360
_SESSION_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})_")


@dataclass
class ProjectSummary:
    folder: Path
    title: str
    film: str = ""
    place: str = ""
    created: str = ""            # ISO date
    frames: int = 0
    passed: int = 0              # frames marked PASS
    opened: float = 0.0          # last time it was opened in SMneg (epoch seconds), 0 = never
    modified: float = 0.0        # last change of its project file
    exists: bool = True
    error: str = ""

    @property
    def cover(self) -> Path:
        return cover_path(self.folder)

    def matches(self, text: str) -> bool:
        text = text.strip().lower()
        if not text:
            return True
        haystack = " ".join([self.title, self.film, self.place, self.created, self.folder.name]).lower()
        return all(word in haystack for word in text.split())


def is_project(folder: Path) -> bool:
    return (folder / PROJECT_FILE).is_file() or (folder / LEGACY_PROJECT_FILE).is_file()


def cover_path(folder: Path) -> Path:
    return Path(folder) / COVER_DIR / COVER_NAME


def _created(folder: Path, data: dict) -> str:
    info = data.get("session_info", {}) if isinstance(data, dict) else {}
    created = info.get("created") if isinstance(info, dict) else None
    if isinstance(created, str) and created:
        return created[:10]
    match = _SESSION_DATE.match(folder.name)
    if match:
        return match.group(1)
    try:
        return date.fromtimestamp(folder.stat().st_ctime).isoformat()
    except OSError:
        return ""


def summarize(folder: Path, opened: float = 0.0) -> ProjectSummary:
    """What the library shows for one project. Never raises: a missing or broken project is reported."""
    folder = Path(folder)
    if not folder.is_dir() or not is_project(folder):
        return ProjectSummary(folder, folder.name, opened=opened, exists=False, error="Folder not found")
    file = project_path(folder)
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as error:
        return ProjectSummary(folder, folder.name, opened=opened, error=f"Unreadable project: {error}")
    info = data.get("session_info") if isinstance(data.get("session_info"), dict) else {}
    frames = data.get("frames") if isinstance(data.get("frames"), list) else []
    title = str(info.get("shoot_title") or "").strip() or folder.name
    place = ", ".join(str(info.get(k) or "").strip() for k in ("location", "city") if str(info.get(k) or "").strip())
    try:
        modified = file.stat().st_mtime
    except OSError:
        modified = 0.0
    return ProjectSummary(
        folder=folder, title=title, film=str(info.get("film") or "").strip(), place=place,
        created=_created(folder, data), frames=len(frames),
        passed=sum(1 for f in frames if isinstance(f, dict) and f.get("is_passed")),
        opened=opened, modified=modified,
    )


# ----------------------------------------------------------------------------- the library (settings)
def _settings(settings=None):
    return settings if settings is not None else app_settings()


def _entries(settings=None) -> list[dict]:
    raw = _settings(settings).value(LIBRARY_KEY, "[]", type=str)
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    out, seen = [], set()
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        key = str(Path(entry["path"]))
        if key in seen:
            continue
        seen.add(key)
        opened = entry.get("opened", 0.0)
        out.append({"path": key, "opened": float(opened) if isinstance(opened, (int, float)) else 0.0})
    return out


def _store(entries: list[dict], settings=None) -> None:
    s = _settings(settings)
    entries = sorted(entries, key=lambda e: e["opened"], reverse=True)[:LIBRARY_LIMIT]
    s.setValue(LIBRARY_KEY, json.dumps(entries))
    s.sync()


def remember(folder: Path, opened: bool = True, settings=None) -> None:
    """Add a project to the library (or move it to the top when it is opened)."""
    key = str(Path(folder).resolve())
    entries = [e for e in _entries(settings) if e["path"] != key]
    previous = next((e for e in _entries(settings) if e["path"] == key), None)
    stamp = time.time() if opened else (previous["opened"] if previous else 0.0)
    entries.append({"path": key, "opened": stamp})
    _store(entries, settings)


def forget(folder: Path, settings=None) -> None:
    """Remove a project from the library. The folder and its files are left untouched."""
    key = str(Path(folder).resolve())
    _store([e for e in _entries(settings) if e["path"] != key], settings)


def find_projects(parent: Path, depth: int = 2) -> list[Path]:
    """Project folders inside ``parent`` (itself included), down to ``depth`` levels. Hidden folders are skipped."""
    parent = Path(parent)
    found = []

    def walk(folder: Path, level: int):
        if is_project(folder):
            found.append(folder.resolve())
            return
        if level >= depth:
            return
        try:
            children = sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            return
        for child in children:
            walk(child, level + 1)

    walk(parent, 0)
    return found


def library(settings=None) -> list[ProjectSummary]:
    """Every project in the library, most recently opened first."""
    return [summarize(Path(e["path"]), e["opened"]) for e in _entries(settings)]


def project_info_with_created(info: dict | None) -> dict:
    """Session information for a new project, stamped with its creation time."""
    info = dict(info or {})
    info.setdefault("created", datetime.now().isoformat(timespec="seconds"))
    return info


# ----------------------------------------------------------------------------- cover
def write_cover(folder: Path, rgb8) -> Path | None:
    """Save a small cover (an (h, w, 3) uint8 RGB picture, already converted) inside the project."""
    import cv2
    import numpy as np

    if rgb8 is None:
        return None
    image = np.asarray(rgb8)
    if image.ndim != 3 or image.shape[2] < 3 or image.size == 0:
        return None
    h, w = image.shape[:2]
    scale = min(1.0, COVER_EDGE / max(h, w))
    if scale < 1.0:
        image = cv2.resize(image, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    target = cover_path(folder)
    try:
        target.parent.mkdir(exist_ok=True)
        ok, encoded = cv2.imencode(".jpg", cv2.cvtColor(np.ascontiguousarray(image[:, :, :3]), cv2.COLOR_RGB2BGR),
                                   [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return None
        temporary = target.with_suffix(".tmp")
        temporary.write_bytes(encoded.tobytes())
        temporary.replace(target)
    except OSError:
        return None
    return target
