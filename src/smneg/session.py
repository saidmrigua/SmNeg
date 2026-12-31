# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
import json
import os
import math
from dataclasses import fields
from pathlib import Path

from PySide6.QtCore import QSettings

from .settings import app_settings
from .models import FrameItem

SETTINGS_OK = QSettings.Status.NoError
ENGINES = ("scientific", "classic")
METERS = ("frame", "balanced", "roll")


FRAME_FIELDS = tuple(
    field.name for field in fields(FrameItem) if field.name not in {"index", "base_positive", "stats"}
)


# what an edit, undo or reset of a frame touches: which roll it belongs to is not an edit of the picture
EDIT_FIELDS = tuple(name for name in FRAME_FIELDS if name != "roll")

_FRAME_TYPES = {
    "cyan": int, "magenta": int, "yellow": int, "density": int, "rotation": int, "sharpness": int, "roll": int,
    "shadows": int, "highlights": int, "skin": int,
    "contrast": float, "saturation": float, "straighten": float,
    "mirror": bool, "auto_crop": bool, "show_clipping": bool, "is_passed": bool,
    "processed_date": str, "tone_profile": str, "auto_print": bool,
}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check(condition, message):
    if not condition:
        raise ValueError(f"Invalid session file: {message}")


def _is_film_base(value):
    """A roll's film base reference: the scans it was measured on and the base (see window.set_base_reference)."""
    return (isinstance(value, dict) and isinstance(value.get("files", []), list)
            and all(isinstance(path, str) for path in value.get("files", [])) and _is_rgb(value.get("base")))


def _is_rgb(value):
    """Three positive linear values (a film base or a grey pick measured on the scan)."""
    return (isinstance(value, (list, tuple)) and len(value) == 3
            and all(_is_number(v) and math.isfinite(v) and 0 < v <= 2 for v in value))


def _is_print_lock(value):
    """Print settings pasted from another frame: see FrameItem.print_lock."""
    def numbers(item, count):
        return (isinstance(item, (list, tuple)) and len(item) == count
                and all(_is_number(v) and math.isfinite(v) for v in item))
    if not isinstance(value, dict) or not _is_number(value.get("anchor")) or not math.isfinite(value["anchor"]):
        return False
    bounds, balance = value.get("bounds"), value.get("balance")
    return ((bounds is None or (isinstance(bounds, (list, tuple)) and len(bounds) == 2
                                and all(numbers(row, 3) for row in bounds)))
            and (balance is None or numbers(balance, 4)))


def validate_session(data):
    """Check the structure and types of a session before it is used; raises ValueError with a clear message.
    Unknown keys are ignored so that newer files still open."""
    _check(isinstance(data, dict), "the top level must be an object")
    frames = data.get("frames", [])
    _check(isinstance(frames, list), '"frames" must be a list')
    for number, frame in enumerate(frames, start=1):
        _check(isinstance(frame, dict), f"frame {number} must be an object")
        _check(isinstance(frame.get("path"), str) and frame["path"], f'frame {number} needs a "path" text')
        for key, kind in _FRAME_TYPES.items():
            if key not in frame:
                continue
            value = frame[key]
            ok = (_is_number(value) if kind is float
                  else isinstance(value, int) and not isinstance(value, bool) if kind is int
                  else isinstance(value, kind))
            _check(ok, f'frame {number}: "{key}" has the wrong type')
        _check(frame.get("rotation", 0) % 90 == 0, f'frame {number}: "rotation" must be a multiple of 90')
        base_pick = frame.get("base_pick")
        _check(base_pick is None or _is_rgb(base_pick), f'frame {number}: "base_pick" must be three positive numbers')
        _check(all(-100 <= frame.get(key, 0) <= 100 for key in ("shadows", "highlights")),
               f'frame {number}: "shadows" and "highlights" go from -100 to 100')
        curve = frame.get("curve")
        _check(curve is None or (isinstance(curve, list) and 2 <= len(curve) <= 16 and all(
            isinstance(p, (list, tuple)) and len(p) == 2 and all(_is_number(v) and 0 <= v <= 1 for v in p)
            for p in curve)), f'frame {number}: "curve" must be 2 to 16 points [x, y] between 0 and 1')
        balance = frame.get("balance")
        _check(balance is None or (isinstance(balance, list) and len(balance) == 9
                                   and all(_is_number(v) and -100 <= v <= 100 for v in balance)),
               f'frame {number}: "balance" must be nine numbers from -100 to 100')
        _check(0 <= frame.get("skin", 0) <= 100, f'frame {number}: "skin" goes from 0 to 100')
        black = frame.get("black")
        _check(black is None or (isinstance(black, list) and len(black) == 3
                                 and all(_is_number(v) and 0 <= v <= 1 for v in black)),
               f'frame {number}: "black" must be three numbers between 0 and 1')
        area = frame.get("analysis")
        _check(area is None or (isinstance(area, list) and len(area) == 4
                                and all(_is_number(v) and 0 <= v <= 1 for v in area)),
               f'frame {number}: "analysis" must be four numbers between 0 and 1')
        at = frame.get("base_pick_at")
        _check(at is None or (isinstance(at, (list, tuple)) and len(at) == 4
                              and all(_is_number(v) and 0 <= v <= 1 for v in at)),
               f'frame {number}: "base_pick_at" must be four numbers between 0 and 1')
        picks = frame.get("grey_picks")
        _check(picks is None or (isinstance(picks, list) and len(picks) <= 8 and all(map(_is_rgb, picks))),
               f'frame {number}: "grey_picks" must be a short list of RGB values')
        lock = frame.get("print_lock")
        _check(lock is None or _is_print_lock(lock), f'frame {number}: "print_lock" is not valid')
        crop = frame.get("manual_crop")
        _check(crop is None or (isinstance(crop, (list, tuple)) and len(crop) == 4 and all(map(_is_number, crop))),
               f'frame {number}: "manual_crop" must be four numbers')
    current = data.get("current_idx", 0)
    _check(isinstance(current, int) and not isinstance(current, bool), '"current_idx" must be an integer')
    for key in ("session_info", "camera_reference"):
        _check(isinstance(data.get(key, {}), dict), f'"{key}" must be an object')
    reference = data.get("flat_field_reference")
    _check(reference is None or isinstance(reference, str), '"flat_field_reference" must be text')
    _check(data.get("engine", "classic") in ENGINES, '"engine" is unknown')
    _check(data.get("meter", "balanced") in METERS, '"meter" is unknown')
    for key in ("camera_profile", "film_profile"):
        _check(isinstance(data.get(key, ""), str), f'"{key}" must be a file path')
    film_base = data.get("film_base_reference")
    _check(film_base is None or _is_film_base(film_base), '"film_base_reference" is invalid')
    rolls = data.get("film_rolls")
    _check(rolls is None or (
        isinstance(rolls, dict) and isinstance(rolls.get("current", 0), int) and rolls.get("current", 0) >= 0
        and isinstance(rolls.get("bases", {}), dict)
        and all(str(key).isdigit() and _is_film_base(value) for key, value in rolls.get("bases", {}).items())
    ), '"film_rolls" is invalid')
    for number, frame in enumerate(frames, start=1):
        _check(frame.get("roll", 0) >= 0, f'frame {number}: "roll" must not be negative')
    return data


def session_data(items, current_idx, view, unread=()):
    """``unread``: (place, frame) of the frames whose file is there but could not be read, as they were in the
    session: they go back to their places, so nothing of them is lost."""
    frames = [{key: getattr(item, key) for key in FRAME_FIELDS} for item in items]
    for place, frame in unread:
        if place <= current_idx and frames:
            current_idx += 1
        frames.insert(place, frame)
    return {
        "frames": frames,
        "current_idx": current_idx,
        "view": view,
    }


def save_session(items, current_idx, view, flat_reference="", info=None, engine=None, camera_profile=None,
                 film_profile=None, film_base_reference=None, meter=None, rolls=None, unread=()):
    settings = app_settings()
    data = session_data(items, current_idx, view, unread)
    if rolls is not None:
        data["film_rolls"] = rolls
    if engine:
        data["engine"] = engine
    if camera_profile is not None:
        data["camera_profile"] = camera_profile
    if film_profile is not None:
        data["film_profile"] = film_profile
    if film_base_reference is not None:
        data["film_base_reference"] = film_base_reference
    if meter:
        data["meter"] = meter
    data["flat_field_reference"] = flat_reference
    data["session_info"] = info or {}
    settings.setValue("last_session", json.dumps(data))
    settings.sync()
    return settings.status() == SETTINGS_OK


def load_session():
    settings = app_settings()
    try:
        return validate_session(json.loads(settings.value("last_session", "{}", type=str)))
    except ValueError:
        return {}


def create_session_folder(parent):
    from datetime import date

    prefix = date.today().isoformat()
    for sequence in range(1, 10000):
        folder = parent / f"{prefix}_Session-{sequence:03d}"
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder
    raise OSError("Unable to create a unique session folder.")


PROJECT_FILE = "smneg-session.json"
LEGACY_PROJECT_FILE = "frontier-session.json"   # sessions created by earlier versions


def project_path(folder):
    legacy = folder / LEGACY_PROJECT_FILE
    return folder / PROJECT_FILE if (folder / PROJECT_FILE).is_file() or not legacy.is_file() else legacy


def write_project(folder, items, current_idx, view, camera_reference, flat_reference="", info=None, engine=None,
                  camera_profile=None, film_profile=None, film_base_reference=None, meter=None, rolls=None, unread=()):
    data = session_data(items, current_idx, view, unread)
    if rolls is not None:       # every roll's film base (film_base_reference stays for older versions of SMneg)
        data["film_rolls"] = rolls
    if engine:
        data["engine"] = engine
    if camera_profile is not None:
        data["camera_profile"] = camera_profile
    if film_profile is not None:
        data["film_profile"] = film_profile
    if film_base_reference is not None:
        data["film_base_reference"] = film_base_reference
    if meter:
        data["meter"] = meter
    data["camera_reference"] = camera_reference
    data["flat_field_reference"] = flat_reference
    data["session_info"] = info or {}
    try:
        keep_backup(folder, len(data["frames"]))
    except OSError:
        pass                        # a backup that cannot be written never stops the project being saved
    temporary = folder / ".smneg-session.tmp"
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(folder / PROJECT_FILE)


# ----------------------------------------------------------------------------- backups of the project file
# The project file holds what cannot be had again from the scans: every frame's crop, turn, colour and tone, the
# rolls and their film bases. It is replaced at every save, so one wrong step (most of the frames removed, a
# project emptied) would be kept at once and for good. Copies of it are therefore kept in the project:
# one every few minutes of work, and one each time a save would drop many frames.
BACKUP_FOLDER = Path(".smneg") / "backups"
BACKUP_EVERY_S = 600            # at most one timed copy in this long
BACKUP_KEEP = 30                # timed copies kept (the oldest go)
BACKUP_KEEP_DROPS = 15          # copies made before many frames were dropped
DROP_FRAMES = 5                 # a save with this many frames fewer is a drop ...
DROP_SHARE = 0.25               # ... when that is also this share of the frames there were


def frame_count(path) -> int | None:
    """How many frames a project file lists (None: it cannot be read)."""
    try:
        frames = json.loads(Path(path).read_text(encoding="utf-8")).get("frames")
        return len(frames) if isinstance(frames, list) else None
    except (OSError, ValueError, AttributeError):
        return None


def keep_backup(folder, new_frames: int | None = None, now: float | None = None, force: bool = False):
    """Copy the project file as it is on disk into the project's backups, before it is replaced: when the last
    timed copy is old enough, when the save about to be made drops many frames (``new_frames`` is how many it
    will list), or always (``force``). Returns the copy's path, or None when none was needed."""
    import shutil
    import time
    folder = Path(folder)
    current = folder / PROJECT_FILE
    if not current.is_file():
        return None
    now = time.time() if now is None else now
    backups = folder / BACKUP_FOLDER
    there = frame_count(current)
    lost = (there - new_frames) if there is not None and new_frames is not None else 0
    drop = lost >= DROP_FRAMES and lost >= DROP_SHARE * there
    timed = sorted(backups.glob("session-*.json")) if backups.is_dir() else []
    timed = [path for path in timed if not path.stem.endswith("-drop")]
    due = not timed or now - timed[-1].stat().st_mtime >= BACKUP_EVERY_S
    if not (drop or due or force):
        return None
    backups.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    target = backups / f"session-{stamp}{'-drop' if drop else ''}.json"
    number = 1
    while target.exists():                              # two in the same second
        number += 1
        target = backups / f"session-{stamp}-{number}{'-drop' if drop else ''}.json"
    shutil.copy2(current, target)
    os.utime(target, (now, now))
    for pattern, keep in (("-drop", BACKUP_KEEP_DROPS), ("", BACKUP_KEEP)):
        copies = sorted(path for path in backups.glob("session-*.json") if path.stem.endswith("-drop") == bool(pattern))
        for old in copies[:-keep]:
            old.unlink(missing_ok=True)
    return target


def list_backups(folder) -> list:
    """The project's backups, newest first: (path, time it was made, frames it lists, made before a drop)."""
    backups = Path(folder) / BACKUP_FOLDER
    if not backups.is_dir():
        return []
    found = [(path, path.stat().st_mtime, frame_count(path), path.stem.endswith("-drop"))
             for path in backups.glob("session-*.json")]
    return sorted((entry for entry in found if entry[2] is not None), key=lambda entry: entry[1], reverse=True)


def restore_backup(folder, backup) -> None:
    """Put a backup back as the project file. What is there now is kept as a backup first, so restoring can be
    undone the same way. Raises ValueError when the backup is not a project file."""
    import shutil
    folder = Path(folder)
    validate_session(json.loads(Path(backup).read_text(encoding="utf-8")))
    keep_backup(folder, force=True)
    temporary = folder / ".smneg-session.tmp"
    shutil.copy2(backup, temporary)
    temporary.replace(folder / PROJECT_FILE)


def read_project(folder):
    return validate_session(json.loads(project_path(folder).read_text(encoding="utf-8")))
