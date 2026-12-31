# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""Direct camera control (tethering) through gPhoto2.

SMneg runs the ``gphoto2`` command-line program (libgphoto2: Nikon Z8/Z9/Zf/Z6 III, Fujifilm X/GFX, Canon, Sony and
many more) to detect the camera, read and change its settings, shoot straight into the project folder and fetch
live-view frames. Nothing here talks to the network. The parsing functions are pure, so they are tested without a
camera; ``GPhoto`` only adds the process calls.

macOS: the system's camera service (``ptpcamerad`` / ``PTPCamera``) opens every camera that is plugged in, and
then gPhoto2 cannot. When a command fails with "Could not claim the USB device", SMneg stops that service for
the current user (it restarts by itself when needed) and tries again once.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

SEARCH_PATHS = ("/opt/homebrew/bin/gphoto2", "/usr/local/bin/gphoto2", "/usr/bin/gphoto2")
CLAIM_ERRORS = ("Could not claim the USB device", "Could not claim interface", "PTP I/O Error",
                "An error occurred in the io-library")
MAC_CAMERA_SERVICES = ("ptpcamerad", "PTPCamera")

# Settings shown in the Camera window, by gPhoto2 config name (first name that exists wins)
SETTINGS = (
    ("ISO", ("iso", "isospeed")),
    ("Shutter", ("shutterspeed", "shutterspeed2")),
    ("Aperture", ("f-number", "aperture")),
    ("Quality", ("imagequality", "imageformat")),
    ("White balance", ("whitebalance",)),
)

WATCH_STAGING = ".smneg-incoming"   # hidden folder in the project where watched shots land first

DEFAULT_TIMEOUT = 30.0
CAPTURE_TIMEOUT = 60.0


class TetherError(RuntimeError):
    """A camera command failed; the message is meant for the user."""


@dataclass
class Camera:
    model: str
    port: str


@dataclass
class ConfigValue:
    name: str
    label: str = ""
    kind: str = ""                 # RADIO, MENU, TEXT, RANGE, TOGGLE …
    current: str = ""
    choices: list[str] = field(default_factory=list)
    readonly: bool = False


# ----------------------------------------------------------------------------- parsing (pure)
def parse_auto_detect(output: str) -> list[Camera]:
    """``gphoto2 --auto-detect``: a header, a dashed line, then "Model   port" rows."""
    cameras = []
    rows = output.splitlines()
    start = next((i + 1 for i, line in enumerate(rows) if set(line.strip()) == {"-"}), 0)
    for line in rows[start:]:
        line = line.rstrip()
        if not line.strip():
            continue
        match = re.match(r"^(.*?)\s{2,}(\S+:\S*)\s*$", line)
        if match:
            cameras.append(Camera(model=match.group(1).strip(), port=match.group(2)))
    return cameras


def parse_config(name: str, output: str) -> ConfigValue:
    """``gphoto2 --get-config NAME``: Label / Readonly / Type / Current / Choice lines."""
    value = ConfigValue(name=name)
    for line in output.splitlines():
        if line.startswith("Label:"):
            value.label = line.split(":", 1)[1].strip()
        elif line.startswith("Readonly:"):
            value.readonly = line.split(":", 1)[1].strip() == "1"
        elif line.startswith("Type:"):
            value.kind = line.split(":", 1)[1].strip()
        elif line.startswith("Current:"):
            value.current = line.split(":", 1)[1].strip()
        elif line.startswith("Choice:"):
            parts = line.split(":", 1)[1].strip().split(" ", 1)
            value.choices.append(parts[1].strip() if len(parts) == 2 else parts[0])
    return value


def parse_all_config(output: str) -> list[ConfigValue]:
    """``gphoto2 --list-all-config``: blocks that start with the setting's path (/main/capturesettings/iso)
    and end with END."""
    values, block, name = [], [], None
    for line in output.splitlines():
        if line.startswith("/"):
            name, block = line.strip().rsplit("/", 1)[-1], []
        elif line.strip() == "END":
            if name:
                values.append(parse_config(name, "\n".join(block)))
            name, block = None, []
        elif name:
            block.append(line)
    return values


def parse_saved_files(output: str) -> list[Path]:
    """Files written by a capture/download: every "Saving file as PATH" line, in order."""
    files = []
    for line in output.splitlines():
        match = re.search(r"Saving file as (.+?)\s*$", line)
        if match:
            files.append(Path(match.group(1)))
    return files


def is_claim_error(text: str) -> bool:
    return any(marker in text for marker in CLAIM_ERRORS)


def friendly_error(text: str) -> str:
    """The useful line of a gPhoto2 error."""
    text = text.strip()
    for line in text.splitlines():
        if "*** Error" in line or line.startswith("ERROR"):
            detail = line.split("Error", 1)[-1].strip(" :*()")
            if detail:
                return detail
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "unknown error"


def next_frame_name(folder: Path, prefix: str, digits: int = 4) -> str:
    """``PREFIX_0001`` with the first number not used by any file in ``folder`` (any extension)."""
    prefix = re.sub(r"[^\w\-]+", "_", prefix.strip()).strip("_") or "Frame"
    pattern = re.compile(rf"^{re.escape(prefix)}_(\d+)$")
    highest = 0
    try:
        for path in Path(folder).iterdir():
            match = pattern.match(path.stem)
            if match:
                highest = max(highest, int(match.group(1)))
    except OSError:
        pass
    return f"{prefix}_{highest + 1:0{digits}d}"


def pick_raw(files: list[Path], raw_extensions) -> list[Path]:
    """RAW+JPEG captures: import the RAW only (the JPEG is the camera's own rendering of the negative)."""
    raws = [f for f in files if f.suffix.lower() in raw_extensions]
    return raws or files


def place_incoming(staged: Path, folder: Path, prefix: str, raw_extensions) -> Path | None:
    """A shot that arrived in the staging folder during Watch: a RAW gets the project's next name and moves into
    the project folder; anything else (the JPEG of a RAW+JPEG pair) is dropped from staging. The camera's own
    copy on its card is never touched. Returns the new path, or None when the file was not kept."""
    staged = Path(staged)
    if staged.suffix.lower() not in raw_extensions:
        try:
            staged.unlink()
        except OSError:
            pass
        return None
    target = Path(folder) / f"{next_frame_name(Path(folder), prefix)}{staged.suffix.lower()}"
    staged.replace(target)
    return target


# ----------------------------------------------------------------------------- the program
def find_gphoto2() -> str | None:
    env = os.environ.get("SMNEG_GPHOTO2")
    if env and Path(env).is_file():
        return env
    found = shutil.which("gphoto2")
    if found:
        return found
    return next((p for p in SEARCH_PATHS if Path(p).is_file()), None)


class GPhoto:
    """One camera through the gphoto2 program. Calls block: run them off the UI thread, one at a time."""

    def __init__(self, program: str | None = None, runner=None):
        self.program = program or find_gphoto2()
        self.port: str | None = None
        self.model: str = ""
        self._run = runner or self._subprocess
        self._released_mac_service = False

    @property
    def available(self) -> bool:
        return bool(self.program)

    # -------------------------------------------------------------- process
    @staticmethod
    def _subprocess(args, timeout):
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout, done.stderr

    def _call(self, *args, timeout=DEFAULT_TIMEOUT, use_port=True) -> str:
        if not self.program:
            raise TetherError("gPhoto2 is not installed. On macOS: brew install gphoto2")
        command = [self.program]
        if use_port and self.port:
            command += ["--port", self.port]
        command += list(args)
        for attempt in (1, 2):
            try:
                code, out, err = self._run(command, timeout)
            except subprocess.TimeoutExpired:
                raise TetherError("The camera did not answer in time. Check the cable and that it is switched on.")
            except OSError as error:
                raise TetherError(f"gPhoto2 could not start: {error}")
            text = (out or "") + (err or "")
            if code == 0 and "*** Error" not in text:
                return out or ""
            if attempt == 1 and is_claim_error(text) and self.release_mac_camera_service():
                continue
            raise TetherError(friendly_error(text))
        raise TetherError("The camera is busy.")

    def release_mac_camera_service(self) -> bool:
        """macOS only: stop the system camera service that holds the camera. Once per session."""
        if sys.platform != "darwin" or self._released_mac_service:
            return False
        self._released_mac_service = True
        for name in MAC_CAMERA_SERVICES:
            try:
                subprocess.run(["/usr/bin/killall", "-9", name], capture_output=True, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return True

    # -------------------------------------------------------------- commands
    def detect(self) -> list[Camera]:
        return parse_auto_detect(self._call("--auto-detect", use_port=False))

    def connect(self, camera: Camera | None = None) -> Camera:
        """Use ``camera``, or the first camera found."""
        if camera is None:
            cameras = self.detect()
            if not cameras:
                raise TetherError("No camera found. Connect it by USB, switch it on, and close other tether apps.")
            camera = cameras[0]
        self.port, self.model = camera.port, camera.model
        self._call("--summary", timeout=DEFAULT_TIMEOUT)   # opens the session; raises if the camera is held
        return camera

    def disconnect(self):
        self.port, self.model = None, ""

    def get_config(self, name: str) -> ConfigValue:
        return parse_config(name, self._call("--get-config", name))

    def find_setting(self, names) -> ConfigValue | None:
        for name in names:
            try:
                value = self.get_config(name)
            except TetherError:
                continue
            if value.current or value.choices:
                return value
        return None

    def set_config(self, name: str, value: str) -> None:
        self._call("--set-config-value", f"{name}={value}")

    def list_settings(self) -> list[ConfigValue]:
        """Every choice-type setting, from ``--list-all-config`` (one block per setting, a path line first)."""
        out = []
        for block in parse_all_config(self._call("--list-all-config", timeout=60)):
            if block.kind in ("RADIO", "MENU") and block.choices:
                out.append(block)
        return out

    def info(self, keys=None) -> dict:
        names = {"battery": ("batterylevel",), "shots_left": ("availableshots",), "lens": ("lensname",),
                 "exposure_status": ("lightmeter",), "exposure_mode": ("expprogram",)}
        out = {"model": self.model}
        for key, candidates in names.items():
            if keys and key not in keys:
                continue
            value = self.find_setting(candidates)
            if value and value.current:
                out[key] = value.current.replace("%", "").strip()
        return out

    def focus_drive(self, direction: str, steps: float) -> None:
        amount = int(steps) * (-1 if direction == "near" else 1)
        self.set_config("manualfocusdrive", str(amount))

    def autofocus(self) -> None:
        last = None
        for name in ("autofocusdrive", "autofocus"):
            try:
                self.set_config(name, "1")
                return
            except TetherError as error:
                last = error
        raise TetherError(f"This camera cannot focus from the computer ({last})")

    def capture(self, folder: Path, stem: str) -> list[Path]:
        """Shoot and download into ``folder`` as ``stem.<camera extension>`` (two files for RAW+JPEG).
        ``stem`` must be unused (``next_frame_name``): gPhoto2 is told to overwrite so it never stops to ask."""
        folder = Path(folder)
        out = self._call("--capture-image-and-download", "--filename", str(folder / f"{stem}.%C"),
                         "--force-overwrite", timeout=CAPTURE_TIMEOUT)
        files = [f if f.is_absolute() else folder / f for f in parse_saved_files(out)]
        if not files:
            raise TetherError("The camera took no picture (check focus mode: manual focus, or AF that can lock).")
        return files

    def watch_command(self, staging: Path) -> list[str]:
        """The long-running command for Watch: wait for pictures taken on the camera (its shutter button or a
        cable release) and download each into ``staging`` as it is taken. Files stay on the camera's card
        (``--keep``): deleting from a camera's buffer out of order can hang it."""
        if not self.program:
            raise TetherError("gPhoto2 is not installed. On macOS: brew install gphoto2")
        command = [self.program]
        if self.port:
            command += ["--port", self.port]
        return command + ["--capture-tethered", "--keep", "--force-overwrite",
                          "--filename", str(Path(staging) / "%f_%n.%C")]

    def preview(self, target: Path) -> Path:
        """One live-view frame (a JPEG from the camera's viewfinder) written to ``target``."""
        self._call("--capture-preview", "--filename", str(target), "--force-overwrite", timeout=15.0)
        return target
