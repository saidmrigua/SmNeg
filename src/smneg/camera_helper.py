# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The camera helper: libgphoto2 (python-gphoto2) in a process of its own.

libgphoto2 is a native library: if it crashes on a camera (it has, on some bodies), only this process ends and
SMneg carries on; the Camera window reports the camera as lost. The helper keeps ONE camera session open, which
is what makes live view fast and lets the camera's own shutter (or a cable release) be noticed as it fires.

Standard library + gphoto2 only, so it starts without loading the app: ``python camera_helper.py`` from a
source checkout, ``SMneg --camera-helper`` in a packaged build.

Wire protocol (also used by ``camera_client``):

* stdin: one JSON object per line, ``{"id": 7, "op": "preview", "args": {}}``.
* stdout: frames ``uint32 json_len | uint32 bin_len | json | bin`` (little endian). A reply has the request's
  ``id`` and ``result`` or ``error`` (``{"code", "message"}``); an event has ``event`` and ``data`` and no id.
  The binary part is a live-view JPEG. Nothing else ever goes to stdout (prints are moved to stderr).
* The helper exits when stdin closes, so it never outlives SMneg while holding the camera.
"""
from __future__ import annotations

import json
import os
import queue
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

HEADER = struct.Struct("<II")
MAC_CAMERA_SERVICES = ("ptpcamerad", "mscamerad-xpc", "PTPCamera")
CLAIM_CODES = (-53, -60)          # GP_ERROR_IO_USB_CLAIM, GP_ERROR_IO_LOCK
GONE_CODES = (-5, -52, -105)      # unknown port, USB device not found, unknown model: re-enumerating
CONNECT_ATTEMPTS = 8
EVENT_WAIT_MS = 40                # one look at the camera's events between commands
EXTRA_FILES_S = 1.2               # after a capture, how long to wait for a second file (RAW+JPEG)


# ----------------------------------------------------------------------------- framing (shared with the client)
def write_frame(stream, message: dict, binary: bytes = b"") -> None:
    data = json.dumps(message, separators=(",", ":")).encode("utf-8")
    stream.write(HEADER.pack(len(data), len(binary)) + data + binary)
    stream.flush()


def read_exact(stream, size: int) -> bytes | None:
    chunks, left = [], size
    while left:
        chunk = stream.read(left)
        if not chunk:
            return None
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def read_frame(stream):
    """(message, binary), or None at the end of the stream."""
    head = read_exact(stream, HEADER.size)
    if head is None:
        return None
    json_len, bin_len = HEADER.unpack(head)
    body = read_exact(stream, json_len + bin_len)
    if body is None:
        return None
    return json.loads(body[:json_len].decode("utf-8")), body[json_len:]


# ----------------------------------------------------------------------------- the camera
class HelperError(Exception):
    def __init__(self, message: str, code: int = 0):
        super().__init__(message)
        self.code = code


class CameraSession:
    """Everything that touches libgphoto2. Called from the helper's main thread only."""

    def __init__(self):
        import gphoto2 as gp      # imported here: the protocol functions above must not need it
        self.gp = gp
        self.camera = None
        self.model = ""
        self.port = ""
        self.incoming: Path | None = None
        self.watching = False
        self.sequence = 0

    # -------------------------------------------------------------- helpers
    def _error(self, error) -> HelperError:
        code = getattr(error, "code", 0)
        text = str(error)
        if code == -10:              # GP_ERROR_TIMEOUT: opened, but the camera does not answer
            text += (" (the camera does not answer: quit Nikon Webcam Utility and NX Tether, switch the camera off"
                     " and on, then Connect again)")
        elif code in CLAIM_CODES:
            text += (" (another program holds the camera: quit Nikon Webcam Utility, NX Tether, Image Capture"
                     " or Photos, then Connect again)")
        return HelperError(text, code)

    @staticmethod
    def release_mac_camera_service():
        """macOS: its camera services claim every PTP camera and launchd starts them again at once, so they are
        stopped right before opening the camera (only when a claim failed)."""
        if sys.platform != "darwin":
            return
        for name in MAC_CAMERA_SERVICES:
            try:
                subprocess.run(["/usr/bin/killall", "-9", name], capture_output=True, timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def _require(self):
        if self.camera is None:
            raise HelperError("No camera connected")

    # -------------------------------------------------------------- operations
    def detect(self):
        gp = self.gp
        cameras = gp.Camera.autodetect()
        return [{"model": name, "port": port} for name, port in cameras.items()]

    def connect(self, port: str | None = None, model: str | None = None):
        """Open the camera. When something holds it (macOS's camera services), release them and try again;
        the camera then drops off the bus for a moment and comes back, possibly at another address, so each
        retry finds it again by model before opening."""
        gp = self.gp
        self.disconnect()
        if not port:
            found = self.detect()
            if not found:
                raise HelperError("No camera found. Connect it by USB, switch it on, and close other tether apps.")
            port, model = found[0]["port"], found[0]["model"]
        last = None
        for attempt in range(CONNECT_ATTEMPTS):
            camera = gp.Camera()
            try:
                ports = gp.PortInfoList()
                ports.load()
                camera.set_port_info(ports.get_info(ports.lookup_path(port)))
                if model:
                    abilities = gp.CameraAbilitiesList()
                    abilities.load()
                    camera.set_abilities(abilities.get_abilities(abilities.lookup_model(model)))
                camera.init()
            except gp.GPhoto2Error as error:
                last = error
                if error.code not in CLAIM_CODES + GONE_CODES or attempt == CONNECT_ATTEMPTS - 1:
                    break
                if error.code in CLAIM_CODES:
                    self.release_mac_camera_service()
                time.sleep(0.3 + 0.15 * attempt)        # let it re-enumerate (and race launchd's restart)
                again = [c for c in self.detect() if not model or c["model"] == model]
                if again:
                    port = again[0]["port"]
                continue
            self.camera, self.port, self.model = camera, port, model or ""
            if not self.model:
                try:
                    self.model = camera.get_abilities().model
                except gp.GPhoto2Error:
                    pass
            return {"model": self.model, "port": self.port}
        raise self._error(last)

    def disconnect(self):
        self.watching = False
        if self.camera is not None:
            try:
                self.camera.exit()
            except Exception:      # closing a camera that is already gone
                pass
        self.camera = None

    def get_config(self, name: str):
        gp = self.gp
        self._require()
        try:
            widget = self.camera.get_single_config(name)
        except gp.GPhoto2Error as error:
            raise self._error(error)
        kind = widget.get_type()
        kinds = {gp.GP_WIDGET_RADIO: "RADIO", gp.GP_WIDGET_MENU: "MENU", gp.GP_WIDGET_TEXT: "TEXT",
                 gp.GP_WIDGET_RANGE: "RANGE", gp.GP_WIDGET_TOGGLE: "TOGGLE", gp.GP_WIDGET_DATE: "DATE"}
        choices = []
        if kind in (gp.GP_WIDGET_RADIO, gp.GP_WIDGET_MENU):
            choices = [widget.get_choice(i) for i in range(widget.count_choices())]
        value = widget.get_value()
        return {"name": name, "label": widget.get_label(), "kind": kinds.get(kind, str(kind)),
                "current": "" if value is None else str(value), "choices": [str(c) for c in choices],
                "readonly": bool(widget.get_readonly())}

    def set_config(self, name: str, value: str):
        gp = self.gp
        self._require()
        try:
            widget = self.camera.get_single_config(name)
            widget.set_value(value)
            self.camera.set_single_config(name, widget)
        except gp.GPhoto2Error as error:
            raise self._error(error)
        return self.get_config(name)

    def list_settings(self):
        """Every choice-type setting in the camera's configuration tree (radio buttons and menus)."""
        gp = self.gp
        self._require()
        try:
            root = self.camera.get_config()
        except gp.GPhoto2Error as error:
            raise self._error(error)
        out = []

        def walk(widget):
            for i in range(widget.count_children()):
                child = widget.get_child(i)
                kind = child.get_type()
                if kind in (gp.GP_WIDGET_SECTION, gp.GP_WIDGET_WINDOW):
                    walk(child)
                elif kind in (gp.GP_WIDGET_RADIO, gp.GP_WIDGET_MENU) and child.count_choices():
                    value = child.get_value()
                    out.append({"name": child.get_name(), "label": child.get_label(), "kind": "RADIO",
                                "current": "" if value is None else str(value),
                                "choices": [str(child.get_choice(c)) for c in range(child.count_choices())],
                                "readonly": bool(child.get_readonly())})
        walk(root)
        return out

    def autofocus(self):
        """Focus once (the body's AF must be on): the usual config names on Nikon / Canon / Sony bodies."""
        last = None
        for name in ("autofocusdrive", "autofocus"):
            try:
                self.set_config(name, "1")
                return {}
            except HelperError as error:
                last = error
        raise HelperError(f"This camera cannot focus from the computer ({last})")

    def focus_drive(self, direction: str = "near", steps: float = 100):
        """Move the focus ring: Nikon's manualfocusdrive (negative = closer), Canon's manualfocusdrive menu."""
        amount = int(steps) * (-1 if direction == "near" else 1)
        try:
            self.set_config("manualfocusdrive", str(amount))
        except HelperError:
            canon = ("Near 3" if direction == "near" else "Far 3") if steps >= 300 else \
                    ("Near 2" if direction == "near" else "Far 2") if steps >= 80 else \
                    ("Near 1" if direction == "near" else "Far 1")
            self.set_config("manualfocusdrive", canon)
        return {}

    INFO_NAMES = {          # info key -> gPhoto2 config names, first that exists wins
        "battery": ("batterylevel",), "shots_left": ("availableshots", "remainingshots"),
        "lens": ("lensname", "lenstype"), "focal_length": ("focallength",),
        "exposure_status": ("lightmeter", "exposuremeter"), "exposure_mode": ("expprogram", "exposureprogram", "autoexposuremode"),
        "shutter": ("shutterspeed", "shutterspeed2"), "aperture": ("f-number", "aperture"), "iso": ("iso",),
        "exposure_comp": ("exposurecompensation",), "white_balance": ("whitebalance",),
        "quality": ("imagequality",), "metering": ("exposuremetermode", "meteringmode"),
        "picture_control": ("picturecontrol", "picturestyle", "filmsimulation"),
    }

    def info(self, keys=None):
        """What the camera reports about itself, for the Camera window's info strip."""
        self._require()
        out = {"model": self.model}
        for key, names in self.INFO_NAMES.items():
            if keys and key not in keys:
                continue
            for name in names:
                try:
                    widget = self.camera.get_single_config(name)
                except self.gp.GPhoto2Error:
                    continue
                value = widget.get_value()
                if value not in (None, ""):
                    out[key] = str(value).replace("%", "").strip()
                    break
        return out

    def _download(self, folder: str, name: str) -> str:
        """One file from the camera into the incoming folder; the card keeps its copy."""
        gp = self.gp
        if self.incoming is None:
            raise HelperError("No folder to download into")
        self.incoming.mkdir(parents=True, exist_ok=True)
        self.sequence += 1
        target = self.incoming / f"{int(time.time() * 1000)}_{self.sequence:04d}_{name}"
        partial = target.with_name("." + target.name + ".part")
        camera_file = self.camera.file_get(folder, name, gp.GP_FILE_TYPE_NORMAL)
        camera_file.save(str(partial))
        partial.replace(target)
        return str(target)

    def capture(self, incoming: str, card: bool = True):    # card: only the Nikon helper can skip it
        """Shoot, download every file the shot makes (two for RAW+JPEG), return their paths in order."""
        gp = self.gp
        self._require()
        self.incoming = Path(incoming)
        try:
            first = self.camera.capture(gp.GP_CAPTURE_IMAGE)
            files = [self._download(first.folder, first.name)]
            quiet_until = time.monotonic() + EXTRA_FILES_S
            while time.monotonic() < quiet_until:
                kind, data = self.camera.wait_for_event(100)
                if kind == gp.GP_EVENT_FILE_ADDED and data.name != first.name:
                    files.append(self._download(data.folder, data.name))
                    quiet_until = time.monotonic() + EXTRA_FILES_S
                elif kind == gp.GP_EVENT_CAPTURE_COMPLETE and len(files) >= 1:
                    quiet_until = min(quiet_until, time.monotonic() + 0.3)
        except gp.GPhoto2Error as error:
            raise self._error(error)
        return {"files": files}

    def preview(self):
        gp = self.gp
        self._require()
        try:
            camera_file = self.camera.capture_preview()
            data = camera_file.get_data_and_size()
        except gp.GPhoto2Error as error:
            raise self._error(error)
        return bytes(memoryview(data))

    def watch(self, on: bool, incoming: str | None = None):
        self._require()
        if incoming:
            self.incoming = Path(incoming)
        self.watching = bool(on) and self.incoming is not None
        return {"watching": self.watching}

    def poll_events(self, send_event):
        """Between commands while watching: pictures taken on the camera (shutter button, cable release)."""
        gp = self.gp
        if self.camera is None or not self.watching:
            return False
        try:
            kind, data = self.camera.wait_for_event(EVENT_WAIT_MS)
        except gp.GPhoto2Error as error:
            self.watching = False
            send_event("watch_stopped", {"message": str(self._error(error))})
            return False
        if kind == gp.GP_EVENT_FILE_ADDED:
            try:
                path = self._download(data.folder, data.name)
            except (gp.GPhoto2Error, OSError) as error:
                send_event("download_failed", {"name": data.name, "message": str(error)})
                return True
            send_event("file_ready", {"path": path})
            return True
        return kind != gp.GP_EVENT_TIMEOUT


# ----------------------------------------------------------------------------- main loop
def serve(stdin, stdout, session_factory=CameraSession) -> int:
    commands: "queue.Queue[dict | None]" = queue.Queue()

    def reader():
        for line in stdin:
            line = line.strip()
            if line:
                try:
                    commands.put(json.loads(line))
                except ValueError:
                    pass
        commands.put(None)            # stdin closed: SMneg is gone

    threading.Thread(target=reader, daemon=True).start()
    lock = threading.Lock()

    def send(message, binary=b""):
        with lock:
            write_frame(stdout, message, binary)

    def send_event(name, data):
        send({"event": name, "data": data})

    try:
        session = session_factory()
    except ImportError as error:
        send_event("unavailable", {"message": f"python-gphoto2 is not installed: {error}"})
        session = None

    while True:
        # events are polled while watching, and while pictures of non-waiting presses are on their way
        watching = session is not None and (session.watching or getattr(session, "expecting", False))
        try:
            command = commands.get(timeout=0.0 if watching else 0.5)
        except queue.Empty:
            if watching:
                session.poll_events(send_event)
            continue
        if command is None:
            break
        request_id, op, args = command.get("id"), command.get("op"), command.get("args") or {}
        if session is None:
            send({"id": request_id, "error": {"code": 0, "message": "python-gphoto2 is not installed"}})
            continue
        try:
            if op == "ping":
                send({"id": request_id, "result": {"pid": os.getpid()}})
            elif op == "preview":
                send({"id": request_id, "result": {"jpeg": True}}, session.preview())
            elif op in ("detect", "connect", "disconnect", "get_config", "set_config", "capture", "watch",
                        "list_settings", "autofocus", "focus_drive", "info") or (op == "shoot" and hasattr(session, "shoot")):
                result = getattr(session, op)(**args)
                send({"id": request_id, "result": result})
            else:
                send({"id": request_id, "error": {"code": 0, "message": f"unknown operation {op!r}"}})
        except HelperError as error:
            send({"id": request_id, "error": {"code": error.code, "message": str(error)}})
        except Exception as error:      # a bug here must not end the camera session silently
            send({"id": request_id, "error": {"code": 0, "message": f"{type(error).__name__}: {error}"}})
    if session is not None:
        session.disconnect()
    return 0


def main() -> int:
    # stdout carries frames only: keep the real one for them and send every print to stderr
    frames = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    return serve(sys.stdin, frames)


if __name__ == "__main__":
    sys.exit(main())
