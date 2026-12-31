# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Names the main window and its parts share."""
from __future__ import annotations

from .flat_field import RAW_EXTENSIONS

SUPPORTED_EXTS = tuple(sorted(RAW_EXTENSIONS)) + ('.tif', '.tiff', '.jpg', '.jpeg', '.png')
_DEFAULT = object()          # "not given": None is a value of its own for a flat field


def fp_safe_name(name: str) -> str:
    """File name for a profile: keeps letters, digits, spaces, - and _."""
    cleaned = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in name).strip()
    return cleaned[:80] or "film_profile"
