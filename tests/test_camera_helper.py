# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The camera helper process and its client, against a simulated camera (and the real library when installed)."""
import io
import os
import sys
import time
from pathlib import Path

import pytest

from smneg import camera_client, camera_helper
from smneg.camera_client import HelperCamera
from smneg.tether import TetherError

FAKE = Path(__file__).with_name("fake_camera_helper.py")


@pytest.fixture
def cam():
    camera = HelperCamera(command=[sys.executable, str(FAKE)])
    yield camera
    camera.close()


def test_frames_round_trip():
    buffer = io.BytesIO()
    camera_helper.write_frame(buffer, {"id": 3, "result": {"a": 1}}, b"\x00\x01jpeg")
    camera_helper.write_frame(buffer, {"event": "file_ready", "data": {}})
    buffer.seek(0)
    assert camera_helper.read_frame(buffer) == ({"id": 3, "result": {"a": 1}}, b"\x00\x01jpeg")
    assert camera_helper.read_frame(buffer) == ({"event": "file_ready", "data": {}}, b"")
    assert camera_helper.read_frame(buffer) is None


def test_connect_and_settings(cam):
    assert [c.model for c in cam.detect()] == ["Nikon Z8"]
    camera = cam.connect()
    assert (camera.model, cam.port) == ("Nikon Z8", "usb:020,007")
    assert cam.find_setting(("isospeed", "iso")).current == "100"     # first name is refused, second found
    cam.set_config("iso", "200")
    assert cam.get_config("iso").current == "200"


def test_capture_keeps_the_raw_under_the_projects_name(cam, tmp_path):
    cam.connect()
    files = cam.capture(tmp_path, "Roll_0001")
    assert files == [tmp_path / "Roll_0001.nef"]
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == ["Roll_0001.nef"]
    assert list((tmp_path / ".smneg-incoming").iterdir()) == []         # the JPEG is not kept


def test_a_service_shot_is_not_kept_on_the_cameras_card(cam, tmp_path, monkeypatch):
    cam.connect()
    asked = []
    call = cam.call
    monkeypatch.setattr(cam, "call", lambda op, **args: asked.append((op, args.get("card"))) or call(op, **args))
    cam.capture(tmp_path, "Roll_0001")                                  # a frame of the roll: card and computer
    cam.capture(tmp_path / ".smneg" / "exposure", "auto_1")             # a test shot: the computer only
    assert asked == [("capture", True), ("capture", False)]


def test_live_view_frame(cam, tmp_path):
    cam.connect()
    target = cam.preview(tmp_path / "live.jpg")
    assert target.read_bytes().startswith(b"\xff\xd8")


def test_watch_reports_pictures_taken_on_the_camera(cam, tmp_path):
    cam.connect()
    arrived = []
    cam.on_file = arrived.append
    cam.watch(True, tmp_path / ".smneg-incoming")
    deadline = time.time() + 5
    while len(arrived) < 4 and time.time() < deadline:
        time.sleep(0.02)
    cam.watch(False)
    assert [p.suffix for p in arrived] == [".NEF", ".JPG", ".NEF", ".JPG"]


def test_a_crash_in_the_library_does_not_take_smneg_down(cam):
    from smneg.tether import Camera
    with pytest.raises(TetherError, match="camera library stopped"):
        cam.connect(Camera(model="CRASH", port="usb:1"))
    assert cam.lost
    assert cam.connect().model == "Nikon Z8"       # the next call starts a fresh helper


def test_connect_right_after_a_crash_does_not_reach_the_helper_that_is_going(cam):
    from smneg.tether import Camera
    with pytest.raises(TetherError, match=r"camera library stopped \(exit 11\)"):
        cam.connect(Camera(model="SLOW CRASH", port="usb:1"))
    assert cam.connect().model == "Nikon Z8"


def test_a_helper_closed_a_moment_ago_does_not_disturb_the_next_one(cam, monkeypatch):
    ended = HelperCamera._ended

    def slowly(process):
        code = ended(process)
        time.sleep(0.5)                                # its reader is late to notice, as on a busy machine
        return code
    monkeypatch.setattr(HelperCamera, "_ended", staticmethod(slowly))
    cam.connect()
    cam.close()
    assert cam.connect().model == "Nikon Z8"
    time.sleep(1.0)
    assert cam.lost is None                            # the last word of the old helper is not about the new one


def test_helper_exits_when_smneg_goes_away(cam):
    cam.connect()
    process = cam.process
    cam.close()
    assert process.wait(timeout=5) == 0


def test_best_camera_prefers_the_helper_when_python_gphoto2_is_installed(monkeypatch):
    monkeypatch.setattr(camera_client, "python_gphoto2_available", lambda: True)
    assert isinstance(camera_client.best_camera(), HelperCamera)
    monkeypatch.setattr(camera_client, "python_gphoto2_available", lambda: False)
    monkeypatch.delenv("SMNEG_CAMERA_HELPER", raising=False)
    from smneg.tether import GPhoto
    assert isinstance(camera_client.best_camera(), GPhoto)


@pytest.mark.skipif(not camera_client.python_gphoto2_available(), reason="python-gphoto2 not installed")
def test_real_helper_starts_and_lists_cameras():
    """The real helper with the real library: it starts, and detect() answers (no camera needed)."""
    cam = HelperCamera()
    try:
        cameras = cam.detect()
        assert isinstance(cameras, list)
        assert os.getpid() != cam.process.pid
    finally:
        cam.close()


def test_nikon_driver_is_offered_only_when_its_helper_is_built(tmp_path, monkeypatch):
    monkeypatch.setenv("SMNEG_NIKON_HELPER", str(tmp_path / "missing"))
    monkeypatch.setattr(camera_client.Path, "home", lambda: tmp_path)
    assert camera_client.available_drivers() == ["gphoto2"]
    helper = tmp_path / "smneg-nikon-helper"
    helper.write_text("#!/bin/sh\n")
    helper.chmod(0o755)
    monkeypatch.setenv("SMNEG_NIKON_HELPER", str(helper))
    if sys.platform == "darwin":
        assert camera_client.available_drivers() == ["nikon", "gphoto2"]
        assert camera_client.make_camera("nikon").command == [str(helper)]


def test_nikon_helper_speaks_the_same_protocol_as_the_python_helper():
    """The real native Nikon helper, when it is built here: it starts, loads Nikon's SDK and answers."""
    path = camera_client.nikon_helper_path()
    if path is None:
        pytest.skip("Nikon helper not built (native/nikon-helper/build.sh)")
    cam = camera_client.NikonCamera()
    try:
        result, _ = cam.call("ping", timeout=15)
        assert result["pid"] != os.getpid()
        assert isinstance(cam.detect(), list)
    finally:
        cam.close()
