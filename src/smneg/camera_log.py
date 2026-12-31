# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""A plain text log of what the Camera window asked the camera, and what came back.

When the camera refuses a shot, the reason is on the Camera window's status line for a moment and gone with the
next line. This file keeps it: every command sent to the camera helper with its answer and how long it took,
every event the helper sent, the helper's own messages, each change of a camera setting and every line the status
line showed. Live-view frames and the info strip's reads are too many to keep: only their failures are written.
A line that repeats is written once, with a count.

macOS: ``~/Library/Logs/SMneg/camera.log`` (it opens in Console); one older file is kept beside it as
``camera.log.1``. ``SMNEG_CAMERA_LOG`` names another file, or switches the log off when it is empty.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

MAX_BYTES = 1_000_000              # then the file becomes camera.log.1 and a new one starts

_lock = threading.Lock()           # written from the UI thread, the camera thread and the helper's reader threads
_last = None                       # the last line written, without its time
_repeats = 0                       # how many times it came again since


def log_path() -> Path | None:
    """Where the camera log is; None when it is switched off."""
    override = os.environ.get("SMNEG_CAMERA_LOG")
    if override is not None:
        return Path(override).expanduser() if override.strip() else None
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Logs" / "SMneg" / "camera.log"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "SMneg" / "camera.log"
    return Path(os.environ.get("XDG_STATE_HOME") or home / ".local" / "state") / "smneg" / "camera.log"


def _stamp() -> str:
    now = time.time()
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + f".{int(now * 1000) % 1000:03d}"


def _append(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > MAX_BYTES:
            path.replace(path.with_name(path.name + ".1"))
    except OSError:
        pass                       # no file yet
    with open(path, "a", encoding="utf-8") as stream:
        stream.write(line)


def camera_log(text) -> None:
    """Write one line. Never raises: a log that cannot be written must not stop the camera."""
    global _last, _repeats
    path = log_path()
    if path is None:
        return
    text = " ".join(str(text).split())             # one line, whatever the camera library printed
    if not text:
        return
    with _lock:
        try:
            if text == _last:
                _repeats += 1
                return
            if _repeats:
                _append(path, f"{_stamp()}  (the line above came {_repeats} more time{'s' if _repeats > 1 else ''})\n")
            _last, _repeats = text, 0
            _append(path, f"{_stamp()}  {text}\n")
        except OSError:
            pass


def brief(value, limit: int = 240) -> str:
    """A command's arguments or its answer on one line: lists of choices as their count, long text cut."""
    import json

    def shorten(item):
        if isinstance(item, dict):
            return {key: (f"{len(v)} choices" if key == "choices" and isinstance(v, list) else shorten(v))
                    for key, v in item.items()}
        if isinstance(item, list):
            return [shorten(v) for v in item[:8]] + ([f"… {len(item) - 8} more"] if len(item) > 8 else [])
        return item
    try:
        text = json.dumps(shorten(value), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"
