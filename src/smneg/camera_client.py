# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""SMneg's side of the camera helper (camera_helper.py): same interface as ``tether.GPhoto``, one open session.

The helper is started on first use and lives as long as SMneg (it exits when its stdin closes). Calls block the
calling thread (the Camera window's camera thread) until the helper answers. If the helper dies (a crash inside
libgphoto2) or stops answering, the call fails with a readable ``TetherError``, ``lost`` says why, and the next
connect starts a fresh helper.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from .camera_helper import read_frame
from .camera_log import brief, camera_log
from .flat_field import RAW_EXTENSIONS
from .tether import Camera, ConfigValue, TetherError, WATCH_STAGING, next_frame_name

CALL_TIMEOUT = 30.0
CAPTURE_TIMEOUT = 90.0          # a 45 MP RAW over USB, plus the camera's own processing
PREVIEW_TIMEOUT = 10.0
STDERR_LINES = 40
QUIET_OPS = ("preview", "info", "get_config")   # many a second, or every few seconds: the camera log keeps only
#                                                 their failures (and a setting's value when it changes)


def python_gphoto2_available() -> bool:
    return importlib.util.find_spec("gphoto2") is not None


def helper_command() -> list[str]:
    """How to start the helper: the packaged app with a flag, or this Python on the helper's file."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--camera-helper"]
    return [sys.executable, str(Path(__file__).with_name("camera_helper.py"))]


class HelperCamera:
    """A camera through the helper process. Thread-safe for one caller at a time plus the event callback."""

    supports_events = True          # Watch and live view can run together
    live_interval_ms = 30
    focus_point = False             # can focus at a point of the live view (focus_at)
    zoom_levels = ("2", "4", "8")   # Magnify menu: a digital crop of the live-view frame
    fast_shutter = False            # shoot(): the press returns at once, the picture arrives as a file event

    def __init__(self, command: list[str] | None = None):
        self.command = command or helper_command()
        self.process: subprocess.Popen | None = None
        self.port: str | None = None
        self.model: str = ""
        self.lost: str | None = None
        self.on_file = None          # callback(Path) for pictures taken on the camera while watching
        self.on_event = None         # callback(name, data) for other helper events
        self.last_timing = None      # {"shutter": s, "transfer": s} of the last capture, when the helper says
        self.live_info = None        # geometry of the last live-view frame (shown area, AF frame), when known
        self._replies: dict[int, tuple[threading.Event, list]] = {}
        self._next_id = 0
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None     # reads the helper's answers, and says when it ended
        self._stderr = deque(maxlen=STDERR_LINES)
        self._failing: dict[tuple, str] = {}       # quiet commands failing now: logged once, and when they work again
        self._logged_values: dict[str, str] = {}   # each setting's value as the camera log last wrote it

    # ------------------------------------------------------------------ process
    @property
    def available(self) -> bool:
        return python_gphoto2_available() or bool(os.environ.get("SMNEG_CAMERA_HELPER"))

    def _start(self):
        if self.process is not None and self.process.poll() is None:
            return
        self._settle()
        command = list(self.command)
        override = os.environ.get("SMNEG_CAMERA_HELPER")
        if override:
            command = [sys.executable, override]
        try:
            self.process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=True,      # SMneg's quit closes stdin; the helper then closes the camera
            )
        except OSError as error:
            camera_log(f"helper could not start ({Path(command[0]).name}): {error}")
            raise TetherError(f"The camera helper could not start: {error}")
        camera_log(f"helper started: {' '.join(Path(part).name for part in command)} (pid {self.process.pid})")
        self.lost = None
        self._failing.clear()
        self._logged_values.clear()
        self._reader = threading.Thread(target=self._read_stdout, args=(self.process,), daemon=True)
        self._reader.start()
        threading.Thread(target=self._read_stderr, args=(self.process,), daemon=True).start()

    def _read_stdout(self, process):
        while True:
            try:
                frame = read_frame(process.stdout)
            except (OSError, ValueError):
                frame = None
            if frame is None:
                break
            message, binary = frame
            if "id" in message:
                with self._lock:
                    waiting = self._replies.pop(message["id"], None)
                if waiting:
                    waiting[1].extend([message, binary])
                    waiting[0].set()
            else:
                self._dispatch(message.get("event"), message.get("data") or {})
        # the helper ended: every caller still waiting gets an error, once the process is gone, so that a connect
        # made right after it starts a fresh helper instead of writing to this one
        code = self._ended(process)
        self.lost = "The camera library stopped" + (f" (exit {code})" if code not in (None, 0) else "")
        camera_log(f"helper ended (pid {process.pid}, exit {code})")
        with self._lock:
            waiting, self._replies = list(self._replies.values()), {}
        for event, slot in waiting:
            slot.extend([None, b""])
            event.set()

    def _settle(self):
        """Wait for the last word of the helper that has just ended: it must not reach the next one's callers."""
        if self._reader is not None and self._reader is not threading.current_thread():
            self._reader.join(timeout=2)

    @staticmethod
    def _ended(process) -> int | None:
        """The exit code of a helper that has closed its output (it is stopped if it does not go by itself)."""
        for patience in (3, 2):
            try:
                return process.wait(timeout=patience)
            except subprocess.TimeoutExpired:
                process.kill()
        return None

    def _read_stderr(self, process):
        for line in iter(process.stderr.readline, b""):
            said = line.decode(errors="replace").rstrip()
            self._stderr.append(said)
            camera_log(f"helper says: {said}")

    def _dispatch(self, name, data):
        camera_log(f"event {name}" + (f" {brief(data)}" if data else ""))
        if name == "file_ready" and self.on_file is not None:
            self.on_file(Path(data["path"]))
        elif self.on_event is not None:
            self.on_event(name, data)

    def call(self, op: str, timeout: float = CALL_TIMEOUT, **args):
        """One command and its answer. The camera log gets a line for each, with the time it took: a shot the
        camera refused is explained there after the status line has moved on."""
        asked = f"{op} {brief(args)}" if args else op
        key = (op, asked)
        started = time.monotonic()
        try:
            answer = self._exchange(op, timeout, args)
        except TetherError as error:
            if op not in QUIET_OPS or self._failing.get(key) != str(error):
                camera_log(f"{asked} -> FAILED after {time.monotonic() - started:.2f} s: {error}")
            if op in QUIET_OPS:
                self._failing[key] = str(error)
            raise
        if op not in QUIET_OPS:
            result = answer[0]
            camera_log(f"{asked} -> ok in {time.monotonic() - started:.2f} s"
                       + (f": {brief(result)}" if result not in (None, {}, []) else ""))
        elif self._failing.pop(key, None) is not None:
            camera_log(f"{asked} -> ok again")
        return answer

    def _exchange(self, op: str, timeout: float, args: dict):
        self._start()
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            event, slot = threading.Event(), []
            self._replies[request_id] = (event, slot)
        line = json.dumps({"id": request_id, "op": op, "args": args}) + "\n"
        try:
            self.process.stdin.write(line.encode("utf-8"))
            self.process.stdin.flush()
        except (OSError, ValueError):
            with self._lock:
                self._replies.pop(request_id, None)
            raise TetherError(self.lost or "The camera helper is not running.")
        if not event.wait(timeout):
            with self._lock:
                self._replies.pop(request_id, None)
            self.close(kill=True)        # a wedged library call: only a new process gets the camera back
            self.lost = "The camera stopped answering"
            raise TetherError("The camera stopped answering. Check the cable, then Connect again.")
        message, binary = slot
        if message is None:
            detail = next((line for line in reversed(self._stderr) if line.strip()), "")
            raise TetherError((self.lost or "The camera library stopped") + (f": {detail}" if detail else "")
                              + ". Connect again.")
        if "error" in message:
            raise TetherError(message["error"].get("message") or "camera error")
        return message.get("result"), binary

    def close(self, kill: bool = False):
        process, self.process = self.process, None
        self.port, self.model = None, ""
        if process is None:
            return
        try:
            process.stdin.close()          # the helper closes the camera and exits
        except OSError:
            pass
        try:
            process.wait(timeout=0.5 if kill else 3)
        except subprocess.TimeoutExpired:
            process.kill()
        self._settle()

    # ------------------------------------------------------------------ same interface as tether.GPhoto
    def detect(self) -> list[Camera]:
        result, _ = self.call("detect")
        return [Camera(model=c["model"], port=c["port"]) for c in result]

    def connect(self, camera: Camera | None = None) -> Camera:
        args = {"port": camera.port, "model": camera.model} if camera else {}
        result, _ = self.call("connect", **args)
        self.port, self.model = result["port"], result["model"]
        return Camera(model=self.model, port=self.port)

    def disconnect(self):
        if self.process is not None and self.process.poll() is None:
            try:
                self.call("disconnect", timeout=5)
            except TetherError:
                pass
        self.port, self.model = None, ""

    def get_config(self, name: str) -> ConfigValue:
        result, _ = self.call("get_config", name=name)
        value = ConfigValue(**result)
        if self._logged_values.get(name) != value.current:     # also what was changed on the camera itself
            before = self._logged_values.get(name)
            self._logged_values[name] = value.current
            camera_log(f"{value.label or name}: {value.current or 'none'}"
                       + (f" (was {before or 'none'})" if before is not None else ""))
        return value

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
        self.call("set_config", name=name, value=value)

    def list_settings(self) -> list[ConfigValue]:
        result, _ = self.call("list_settings", timeout=60)
        return [ConfigValue(**item) for item in result]

    def autofocus(self) -> None:
        self.call("autofocus", timeout=20)

    def info(self, keys=None) -> dict:
        result, _ = self.call("info", timeout=20, keys=list(keys) if keys else None)
        return result or {}

    def focus_drive(self, direction: str, steps: float) -> None:
        self.call("focus_drive", timeout=20, direction=direction, steps=steps)

    def zoom(self, x: float, y: float, level: str) -> None:
        self.call("zoom", timeout=15, x=x, y=y, level=level)

    def capture(self, folder: Path, stem: str) -> list[Path]:
        """Shoot; the RAW becomes ``folder/stem.ext``. Other files of the shot (a JPEG) are not kept.
        A service shot (test exposure, film base, flat field: anything under the project's ``.smneg`` folder)
        is not kept on the camera's card, where test shots by the hundred would fill it."""
        folder = Path(folder)
        result, _ = self.call("capture", timeout=CAPTURE_TIMEOUT, incoming=str(folder / WATCH_STAGING),
                              card=".smneg" not in folder.parts)
        self.last_timing = result.get("timing")
        placed = []
        for staged in map(Path, result["files"]):
            if staged.suffix.lower() not in RAW_EXTENSIONS:
                staged.unlink(missing_ok=True)
                continue
            name = stem if not placed else next_frame_name(folder, stem.rsplit("_", 1)[0])
            target = folder / f"{name}{staged.suffix.lower()}"
            if target.exists():
                target = folder / f"{next_frame_name(folder, stem.rsplit('_', 1)[0])}{staged.suffix.lower()}"
            staged.replace(target)
            placed.append(target)
        if not placed:
            raise TetherError("The camera sent no RAW file: set its image quality to RAW.")
        return placed

    def shoot(self, folder: Path) -> dict:
        """Press the shutter and return as soon as it has fired ({"shutter": seconds, "pending": pictures on
        their way}). The picture arrives through ``on_file``, like a shot made on the camera while watching."""
        result, _ = self.call("shoot", timeout=30, incoming=str(Path(folder) / WATCH_STAGING))
        return result or {}

    def preview(self, target: Path) -> Path:
        result, jpeg = self.call("preview", timeout=PREVIEW_TIMEOUT)
        self.live_info = (result or {}).get("live") or None
        Path(target).write_bytes(jpeg)
        return Path(target)

    def focus_at(self, x: float, y: float, af: bool = True) -> None:
        """Move the camera's focus point to (x, y), 0..1 of the live-view picture shown, and focus there."""
        result, _ = self.call("focus_at", timeout=20, x=x, y=y, af=af)
        if (result or {}).get("live"):
            self.live_info = result["live"]

    def watch(self, on: bool, staging: Path | None = None):
        self.call("watch", on=on, incoming=str(staging) if staging else None)

    def release_mac_camera_service(self) -> bool:
        return False                 # the helper does it itself, right before opening the camera


NIKON_HELPER_NAME = "smneg-nikon-helper"


def nikon_helper_path() -> Path | None:
    """The Nikon helper built from Nikon's SDK (native/nikon-helper/build.sh), if there is one."""
    env = os.environ.get("SMNEG_NIKON_HELPER")
    candidates = [Path(env)] if env else []
    candidates.append(Path.home() / "Library" / "Application Support" / "SMneg" / "nikon-helper" / "bin"
                      / NIKON_HELPER_NAME)
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / "nikon-helper" / "bin" / NIKON_HELPER_NAME)
    return next((p for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)


class NikonCamera(HelperCamera):
    """A Nikon Z body through Nikon's own SDK (Remote SDK, MAID), run by the native Nikon helper."""

    live_interval_ms = 15            # the SDK pushes live-view frames; the window only picks the latest
    camera_zoom = True               # the camera magnifies its own live view (sharper than a digital crop)
    focus_point = True               # click to focus: the SDK moves the AF point (ContrastAFArea)
    zoom_levels = ("4", "8", "16", "32")   # the camera's own magnified windows, against the whole frame
    fast_shutter = True              # the SDK tells when the shutter fired, apart from the file's arrival

    def __init__(self, command: list[str] | None = None):
        path = nikon_helper_path()
        super().__init__(command or ([str(path)] if path else ["false"]))

    @property
    def available(self) -> bool:
        return sys.platform == "darwin" and nikon_helper_path() is not None


DRIVERS = {"nikon": "Nikon SDK", "gphoto2": "gPhoto2"}


def available_drivers() -> list[str]:
    """Drivers that can run here, best first."""
    out = []
    if NikonCamera().available:
        out.append("nikon")
    out.append("gphoto2")
    return out


def make_camera(driver: str):
    if driver == "nikon":
        return NikonCamera()
    return best_camera()


def best_camera():
    """python-gphoto2 in a helper process when it is installed; the gphoto2 command-line program otherwise."""
    from .tether import GPhoto
    helper = HelperCamera()
    return helper if helper.available else GPhoto()
