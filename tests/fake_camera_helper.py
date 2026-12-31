# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The real helper loop (camera_helper.serve) around a simulated camera, for the tests. Run as a script."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from smneg.camera_helper import HelperError, main  # noqa: E402
import smneg.camera_helper as helper  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"live" * 10 + b"\xff\xd9"


class FakeSession:
    def __init__(self):
        self.camera = None
        self.watching = False
        self.incoming = None
        self.iso = "100"
        self.watched = 0
        self.presses = 0             # shoot(): pictures whose shutter fired and whose file is still to come
        self.shots = 0

    def detect(self):
        return [{"model": "Nikon Z8", "port": "usb:020,007"}]

    def connect(self, port=None, model=None):
        if model == "CRASH":
            os._exit(11)                     # a native crash inside the camera library
        if model == "SLOW CRASH":
            os.closerange(3, 64)             # the answers' channel is closed, but the process takes a moment to be gone
            time.sleep(0.7)
            os._exit(11)
        self.camera = object()
        return {"model": "Nikon Z8", "port": port or "usb:020,007"}

    def disconnect(self):
        self.camera = None
        self.watching = False

    def get_config(self, name):
        if name != "iso":
            raise HelperError(f"{name} not found", -2)
        return {"name": "iso", "label": "ISO Speed", "kind": "RADIO", "current": self.iso,
                "choices": ["64", "100", "200"], "readonly": False}

    def set_config(self, name, value):
        self.iso = value
        return self.get_config(name)

    def capture(self, incoming, card=True):
        folder = Path(incoming)
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for ext in ("NEF", "JPG"):
            path = folder / f"1_0001_DSC_0001.{ext}"
            path.write_bytes(b"shot")
            files.append(str(path))
        return {"files": files}

    def preview(self):
        return JPEG

    @property
    def expecting(self):
        return self.presses > 0

    def shoot(self, incoming):
        self.incoming = Path(incoming)
        self.presses += 1
        return {"shutter": 0.01, "pending": self.presses}

    def watch(self, on, incoming=None):
        if incoming:
            self.incoming = Path(incoming)
        self.watching = bool(on)
        return {"watching": self.watching}

    def poll_events(self, send_event):
        if self.presses:                               # the picture of a press arrives a moment later
            import time
            time.sleep(0.05)
            self.incoming.mkdir(parents=True, exist_ok=True)
            path = self.incoming / f"5_{self.shots:04d}_DSC_{self.shots:04d}.NEF"
            path.write_bytes(b"pressed")
            self.shots += 1
            self.presses -= 1
            send_event("file_ready", {"path": str(path)})
            return True
        if not self.watching or self.watched >= 4:     # two shots: RAW + JPEG each
            return False
        self.incoming.mkdir(parents=True, exist_ok=True)
        shot, ext = divmod(self.watched, 2)
        path = self.incoming / f"9_{self.watched:04d}_DSC_{shot:04d}.{'NEF' if ext == 0 else 'JPG'}"
        path.write_bytes(b"cable release")
        self.watched += 1
        send_event("file_ready", {"path": str(path)})
        return True


helper.CameraSession = FakeSession
if __name__ == "__main__":
    # main() uses serve(..., session_factory=CameraSession) as its default: rebind it to the fake
    helper.serve.__defaults__ = (FakeSession,)
    sys.exit(main())
