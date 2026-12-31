# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Decoded previews kept on disk, so a project opens in seconds instead of decoding every RAW again.

A 45 MP RAW takes over a second to decode and measure; its 1600 px preview reads back in a few milliseconds.
The previews live in the project, in ``.smneg/previews`` (about 10 MB a frame; the folder can be deleted at any
time, it is rebuilt). A cached preview is used only for exactly the same input: the source file (its date and
size), the engine, the flat field (a fingerprint of its gain map) and this module's version.

Previews are stored in 16 bits (linear values 0..2). A freshly decoded frame is passed through the same
rounding before it is used, so a frame is bit for bit the same when it was just scanned and when the project is
opened again.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np

VERSION = 1                  # raise when decoding or the statistics change: older previews are then ignored
SCALE = 32767.5              # linear 0..2 in 16 bits (a flat field can lift values above 1)
FOLDER = Path(".smneg") / "previews"


def gain_id(gain) -> str:
    """A fingerprint of a flat-field gain map ("none" without one)."""
    return "none" if gain is None else hashlib.sha1(np.ascontiguousarray(gain).tobytes()).hexdigest()[:12]


def _prefix(source: Path) -> str:
    return f"{source.stem}-{hashlib.sha1(str(source.resolve()).encode()).hexdigest()[:8]}-"


def cache_file(project, path, engine: str, gain_fingerprint: str) -> Path | None:
    """Where the preview of ``path`` for this engine and flat field is kept (None: the file cannot be read)."""
    source = Path(path)
    try:
        stat = source.stat()
    except OSError:
        return None
    key = hashlib.sha1(f"{VERSION}|{stat.st_mtime_ns}|{stat.st_size}|{engine}|{gain_fingerprint}".encode())
    return Path(project) / FOLDER / f"{_prefix(source)}{key.hexdigest()[:16]}.npz"


def quantise(values: np.ndarray) -> np.ndarray:
    return np.clip(values * SCALE + 0.5, 0, 65535).astype(np.uint16)


def restore(quantised: np.ndarray) -> np.ndarray:
    return quantised.astype(np.float32) / np.float32(SCALE)


def write(file: Path, quantised: np.ndarray, stats=None) -> None:
    """Keep a preview (and its film statistics). Other previews of the same source (another flat field, an older
    version) are removed. Never raises: a cache that cannot be written is only a slower next opening."""
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        arrays = {"preview": quantised}
        if stats is not None:
            arrays.update(base=stats.base, hist=stats.hist, source=np.array(stats.source), mono=np.array(stats.mono))
            if stats.samples is not None:
                arrays["samples"] = stats.samples
        temporary = file.with_name(file.name + f".{os.getpid()}.tmp")
        with open(temporary, "wb") as handle:
            np.savez(handle, **arrays)
        temporary.replace(file)
        prefix = file.name[:-len("0123456789abcdef.npz")]
        for other in file.parent.glob(prefix + "*.npz"):
            if other != file:
                other.unlink(missing_ok=True)
    except OSError:
        pass


def read(file: Path):
    """(preview, statistics or None), or None when there is no usable preview."""
    from .scientific import FrameStats
    try:
        with np.load(file, allow_pickle=False) as data:
            preview = restore(data["preview"])
            stats = None
            if "base" in data:
                stats = FrameStats(base=data["base"], source=str(data["source"]), hist=data["hist"],
                                   mono=bool(data["mono"]), samples=data["samples"] if "samples" in data else None)
        return preview, stats
    except (OSError, ValueError, KeyError, EOFError):
        return None


def prune(project, paths) -> int:
    """Remove the previews of files that are no longer in the project. Returns how many were removed."""
    folder = Path(project) / FOLDER
    keep = {_prefix(Path(path)) for path in paths}
    removed = 0
    try:
        for file in folder.glob("*.npz"):
            if file.name[:-len("0123456789abcdef.npz")] not in keep:
                file.unlink(missing_ok=True)
                removed += 1
    except OSError:
        pass
    return removed


def gain_file(project, flat_path, version) -> Path | None:
    """Where the gain map built from the flat-field RAW ``flat_path`` is kept."""
    source = Path(flat_path)
    try:
        stat = source.stat()
    except OSError:
        return None
    key = hashlib.sha1(f"{version}|{source.resolve()}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:16]
    return Path(project) / FOLDER / f"flat-field-{key}.npy"


def read_gain(file: Path):
    try:
        return np.load(file, allow_pickle=False)
    except (OSError, ValueError, EOFError):
        return None


def write_gain(file: Path, gain: np.ndarray) -> None:
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        temporary = file.with_name(file.name + f".{os.getpid()}.tmp")
        with open(temporary, "wb") as handle:
            np.save(handle, gain)
        temporary.replace(file)
        for other in file.parent.glob("flat-field-*.npy"):
            if other != file:
                other.unlink(missing_ok=True)
    except OSError:
        pass
