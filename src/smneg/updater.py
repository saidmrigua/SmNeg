# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""New versions of SMneg: look for one, download it, put it in place of the running app.

When SMneg opens it asks GitHub once which release is the latest (one request to the project's public releases,
nothing about you or your pictures is sent). A newer one is announced; with your yes it is downloaded, checked
against the checksum GitHub publishes for it, and installed in place of the app, which then starts again.
Nothing is installed without that yes, and the check can be switched off.

Installing by itself works for the macOS app (Apple Silicon); elsewhere, and when SMneg runs from its source,
the release page is opened instead.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

LATEST = "https://api.github.com/repos/saidmrigua/SmNeg/releases/latest"
RELEASES = "https://github.com/saidmrigua/SmNeg/releases"
MAC_ASSET = "SMneg-macOS-arm64.dmg"
TIMEOUT = 10.0
CHUNK = 1 << 18


class UpdateError(RuntimeError):
    """An update could not be looked for, downloaded or installed; the message is meant for the user."""


@dataclass
class Update:
    version: str
    page: str                 # the release's page, to read about it or download by hand
    notes: str = ""
    url: str = ""             # the download that can be installed here ("": none, see the page)
    size: int = 0
    sha256: str = ""


def version_key(text: str) -> tuple:
    """"v0.10.2" -> (0, 10, 2); what is not a plain version sorts before everything."""
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", str(text).strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def is_newer(candidate: str, current: str) -> bool:
    new, old = version_key(candidate), version_key(current)
    return bool(new) and new > old


def app_bundle() -> Path | None:
    """The .app this SMneg runs from, when it is the packaged macOS app (None otherwise)."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    for parent in Path(sys.executable).resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def can_install() -> bool:
    """SMneg can replace itself here: the packaged app on an Apple Silicon Mac, in a folder it may write to."""
    bundle = app_bundle()
    return bundle is not None and platform.machine() == "arm64" and os.access(bundle.parent, os.W_OK)


def fetch_latest(url: str = LATEST, timeout: float = TIMEOUT) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "SMneg"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return json.loads(answer.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        raise UpdateError(f"The latest version could not be read: {error}") from error


def find_update(current: str, release: dict | None = None) -> Update | None:
    """The newer release, if there is one. ``release`` is GitHub's description of the latest (fetched when None)."""
    release = fetch_latest() if release is None else release
    version = str(release.get("tag_name", "")).lstrip("v")
    if release.get("draft") or release.get("prerelease") or not is_newer(version, current):
        return None
    update = Update(version=version, page=str(release.get("html_url") or RELEASES),
                    notes=str(release.get("body") or "").strip())
    for asset in release.get("assets") or []:
        if asset.get("name") == MAC_ASSET and str(asset.get("browser_download_url", "")).startswith("https://"):
            digest = str(asset.get("digest") or "")
            update.url = asset["browser_download_url"]
            update.size = int(asset.get("size") or 0)
            update.sha256 = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
    return update


def download(update: Update, folder: Path, progress=None, cancelled=None, opener=urllib.request.urlopen) -> Path:
    """Fetch the update into ``folder`` and check it (size, and the checksum GitHub publishes).
    ``progress(done, total)`` is called as it comes in; ``cancelled()`` returning True stops it."""
    if not update.url:
        raise UpdateError("This version has no download that SMneg can install here.")
    target = Path(folder) / MAC_ASSET
    digest = hashlib.sha256()
    done = 0
    try:
        request = urllib.request.Request(update.url, headers={"User-Agent": "SMneg"})
        with opener(request, timeout=30) as answer, open(target, "wb") as out:
            while True:
                if cancelled is not None and cancelled():
                    raise UpdateError("Cancelled.")
                block = answer.read(CHUNK)
                if not block:
                    break
                out.write(block)
                digest.update(block)
                done += len(block)
                if progress is not None:
                    progress(done, update.size)
    except OSError as error:
        target.unlink(missing_ok=True)
        raise UpdateError(f"The download failed: {error}") from error
    except UpdateError:
        target.unlink(missing_ok=True)
        raise
    if (update.size and done != update.size) or (update.sha256 and digest.hexdigest() != update.sha256.lower()):
        target.unlink(missing_ok=True)
        raise UpdateError("The download is not the file that was published (size or checksum differs): "
                          "nothing was installed.")
    return target


def _run(*command) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise UpdateError(f"{Path(command[0]).name} failed: {(result.stderr or result.stdout).strip()[:200]}")
    return result.stdout


def stage(image: Path, bundle: Path) -> Path:
    """Copy the new app out of the disk image, next to the one in use (same disk, so the swap is one rename).
    The copy is checked: it must be an app whose program is there. Returns the staged app."""
    staged = bundle.with_name(f".{bundle.stem}-update.app")
    mount = Path(tempfile.mkdtemp(prefix="smneg-update-"))
    _run("/usr/bin/hdiutil", "attach", str(image), "-nobrowse", "-readonly", "-mountpoint", str(mount))
    try:
        found = sorted(mount.glob("*.app"))
        if not found:
            raise UpdateError("The download holds no app.")
        _run("/bin/rm", "-rf", str(staged))
        _run("/usr/bin/ditto", str(found[0]), str(staged))
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", str(mount), "-quiet"], capture_output=True, timeout=120)
        try:
            mount.rmdir()
        except OSError:
            pass
    if not (staged / "Contents" / "MacOS" / "SMneg").is_file():
        _run("/bin/rm", "-rf", str(staged))
        raise UpdateError("The downloaded app is incomplete: nothing was installed.")
    return staged


SWAP = """#!/bin/sh
# Waits for SMneg to close, puts the new app in its place and starts it. The old app is kept until the new one
# is in place, and put back if that fails.
while kill -0 "$1" 2>/dev/null; do sleep 0.3; done
rm -rf "$3.previous"
if mv "$3" "$3.previous" && mv "$2" "$3"; then
    rm -rf "$3.previous"
else
    [ -e "$3" ] || mv "$3.previous" "$3"
fi
"$4" "$3"
rm -f "$0"
"""


def swap_when_closed(staged: Path, bundle: Path, pid: int | None = None, opener: str = "/usr/bin/open") -> None:
    """Start the small script that replaces the app once this SMneg has closed, then opens the new one."""
    script = Path(tempfile.mkdtemp(prefix="smneg-swap-")) / "swap.sh"
    script.write_text(SWAP)
    script.chmod(0o700)
    subprocess.Popen(["/bin/sh", str(script), str(pid or os.getpid()), str(staged), str(bundle), opener],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
