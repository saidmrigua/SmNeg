# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua

import pytest

from smneg import tether
from smneg.flat_field import RAW_EXTENSIONS
from smneg.tether import GPhoto, TetherError

AUTO_DETECT = """Model                          Port
----------------------------------------------------------
Nikon Z8                       usb:020,007
Fuji Fujifilm X-T5             usb:020,011
"""

ISO = """Label: ISO Speed
Readonly: 0
Type: RADIO
Current: 100
Choice: 0 64
Choice: 1 100
Choice: 2 200
END
"""


def test_parse_auto_detect():
    cams = tether.parse_auto_detect(AUTO_DETECT)
    assert [(c.model, c.port) for c in cams] == [("Nikon Z8", "usb:020,007"), ("Fuji Fujifilm X-T5", "usb:020,011")]
    assert tether.parse_auto_detect("Model    Port\n------------\n") == []


def test_parse_config():
    v = tether.parse_config("iso", ISO)
    assert (v.label, v.kind, v.current, v.choices, v.readonly) == ("ISO Speed", "RADIO", "100", ["64", "100", "200"], False)


def test_parse_saved_files_and_raw_first(tmp_path):
    out = ("New file is in location /capt0000.nef on the camera\n"
           f"Saving file as {tmp_path}/Roll_0001.nef\n"
           "New file is in location /capt0001.jpg on the camera\n"
           f"Saving file as {tmp_path}/Roll_0001.jpg\n")
    files = tether.parse_saved_files(out)
    assert files == [tmp_path / "Roll_0001.nef", tmp_path / "Roll_0001.jpg"]
    assert tether.pick_raw(files, RAW_EXTENSIONS) == [tmp_path / "Roll_0001.nef"]
    assert tether.pick_raw([tmp_path / "x.jpg"], RAW_EXTENSIONS) == [tmp_path / "x.jpg"]


def test_next_frame_name_continues_after_existing_files(tmp_path):
    assert tether.next_frame_name(tmp_path, "Hot Saad") == "Hot_Saad_0001"
    (tmp_path / "Hot_Saad_0001.nef").touch()
    (tmp_path / "Hot_Saad_0007.jpg").touch()
    (tmp_path / "Other_0099.nef").touch()
    assert tether.next_frame_name(tmp_path, "Hot Saad") == "Hot_Saad_0008"
    assert tether.next_frame_name(tmp_path, "  ") == "Frame_0001"


class FakeRunner:
    """Records gphoto2 calls and answers from a script of (returncode, stdout, stderr)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, args, timeout):
        self.calls.append(args)
        return self.answers.pop(0)


def test_connect_uses_first_camera_and_its_port():
    runner = FakeRunner((0, AUTO_DETECT, ""), (0, "Camera summary", ""))
    cam = GPhoto(program="gphoto2", runner=runner)
    c = cam.connect()
    assert c.model == "Nikon Z8" and cam.port == "usb:020,007"
    assert runner.calls[1][:3] == ["gphoto2", "--port", "usb:020,007"]


def test_no_camera_is_a_clear_error():
    cam = GPhoto(program="gphoto2", runner=FakeRunner((0, "Model  Port\n-----\n", "")))
    with pytest.raises(TetherError, match="No camera found"):
        cam.connect()


def test_capture_downloads_into_the_folder(tmp_path):
    out = f"Saving file as {tmp_path}/R_0001.nef\n"
    runner = FakeRunner((0, out, ""))
    cam = GPhoto(program="gphoto2", runner=runner)
    cam.port = "usb:1"
    assert cam.capture(tmp_path, "R_0001") == [tmp_path / "R_0001.nef"]
    args = runner.calls[0]
    assert "--capture-image-and-download" in args and str(tmp_path / "R_0001.%C") in args and "--force-overwrite" in args


def test_gphoto_error_text_becomes_the_message():
    err = "*** Error (-53: 'Could not claim the USB device') ***"
    cam = GPhoto(program="gphoto2", runner=FakeRunner((1, "", err), (1, "", err)))
    cam._released_mac_service = True          # do not touch the real system service in tests
    with pytest.raises(TetherError, match="Could not claim the USB device"):
        cam.get_config("iso")


def test_claim_error_releases_the_mac_service_and_retries(monkeypatch):
    err = "*** Error (-53: 'Could not claim the USB device') ***"
    runner = FakeRunner((1, "", err), (0, ISO, ""))
    cam = GPhoto(program="gphoto2", runner=runner)
    released = []
    monkeypatch.setattr(cam, "release_mac_camera_service", lambda: released.append(1) or True)
    assert cam.get_config("iso").current == "100"
    assert released == [1] and len(runner.calls) == 2


def test_missing_gphoto2_is_reported():
    cam = GPhoto(program=None, runner=FakeRunner())
    cam.program = None
    assert not cam.available
    with pytest.raises(TetherError, match="brew install gphoto2"):
        cam.detect()


def test_find_setting_takes_the_first_name_the_camera_has():
    runner = FakeRunner((1, "", "*** Error: not found ***"), (0, ISO, ""))
    cam = GPhoto(program="gphoto2", runner=runner)
    value = cam.find_setting(("isospeed", "iso"))
    assert value.name == "iso" and value.current == "100"


def test_place_incoming_names_raws_and_drops_the_rest(tmp_path):
    staging = tmp_path / tether.WATCH_STAGING
    staging.mkdir()
    (tmp_path / "Roll_0003.nef").touch()                       # numbering continues after existing frames
    raw = staging / "DSC_0001_0.NEF"
    raw.write_bytes(b"raw")
    jpeg = staging / "DSC_0001_1.JPG"
    jpeg.write_bytes(b"jpg")
    placed = tether.place_incoming(raw, tmp_path, "Roll", RAW_EXTENSIONS)
    assert placed == tmp_path / "Roll_0004.nef" and placed.read_bytes() == b"raw" and not raw.exists()
    assert tether.place_incoming(jpeg, tmp_path, "Roll", RAW_EXTENSIONS) is None and not jpeg.exists()


def test_watch_command_keeps_files_on_the_card(tmp_path):
    cam = GPhoto(program="gphoto2", runner=FakeRunner())
    cam.port = "usb:020,007"
    cmd = cam.watch_command(tmp_path)
    assert cmd[:3] == ["gphoto2", "--port", "usb:020,007"]
    assert "--capture-tethered" in cmd and "--keep" in cmd and "--no-keep" not in cmd
    assert cmd[cmd.index("--filename") + 1] == str(tmp_path / "%f_%n.%C")


ALL_CONFIG = """/main/capturesettings/iso
Label: ISO Speed
Readonly: 0
Type: RADIO
Current: 100
Choice: 0 100
Choice: 1 200
END
/main/capturesettings/exposurecompensation
Label: Exposure Compensation
Readonly: 0
Type: RADIO
Current: 0
Choice: 0 -1
Choice: 1 0
Choice: 2 1
END
/main/status/serialnumber
Label: Serial Number
Readonly: 1
Type: TEXT
Current: 123
END
"""


def test_list_settings_from_the_command_line():
    cam = GPhoto(program="gphoto2", runner=FakeRunner((0, ALL_CONFIG, "")))
    values = cam.list_settings()
    assert [(v.name, v.label, v.current, v.choices) for v in values] == [
        ("iso", "ISO Speed", "100", ["100", "200"]),
        ("exposurecompensation", "Exposure Compensation", "0", ["-1", "0", "1"]),
    ]


def test_autofocus_tries_the_usual_names():
    runner = FakeRunner((1, "", "*** Error: autofocusdrive not found ***"), (0, "", ""))
    cam = GPhoto(program="gphoto2", runner=runner)
    cam.autofocus()
    assert runner.calls[1][-1] == "autofocus=1"


def test_nikon_labels_are_made_readable():
    from smneg.camera_dialogs import pretty_label
    assert pretty_label("kNkMAIDCapability_AFModeAtLiveView") == "AFMode At Live View"
    assert pretty_label("Exposure Compensation") == "Exposure Compensation"
