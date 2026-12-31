# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""The camera log: what was asked of the camera and what came back, kept after the status line has moved on."""
import sys
import time
from pathlib import Path

import pytest

from smneg import camera_log
from smneg.camera_client import HelperCamera
from smneg.tether import TetherError

FAKE = Path(__file__).with_name("fake_camera_helper.py")


def lines(path):
    """The log's lines without their date and time."""
    return [line.split("  ", 1)[1] for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def wait_for(condition, seconds=5):
    deadline = time.time() + seconds
    while not condition() and time.time() < deadline:
        time.sleep(0.02)
    return condition()


def test_lines_are_dated_and_a_repeated_line_is_written_once(camera_log_file):
    camera_log.camera_log("shoot -> FAILED after 8.02 s: The camera is not ready")
    for _ in range(4):
        camera_log.camera_log("event settings_changed")
    camera_log.camera_log("two\nlines   of the library")          # always one line each
    text = camera_log_file.read_text(encoding="utf-8").splitlines()
    assert len(text) == 4 and all(line[:4].isdigit() and line[19] == "." for line in text)   # 2026-11-20 15:04:05.123
    assert lines(camera_log_file) == ["shoot -> FAILED after 8.02 s: The camera is not ready",
                                      "event settings_changed", "(the line above came 3 more times)",
                                      "two lines of the library"]


def test_the_log_starts_a_new_file_when_it_is_full(camera_log_file, monkeypatch):
    monkeypatch.setattr(camera_log, "MAX_BYTES", 200)
    for number in range(12):
        camera_log.camera_log(f"line {number} " + "x" * 40)
    older = camera_log_file.with_name("camera.log.1")
    assert older.exists() and camera_log_file.stat().st_size <= 200 + 80        # one older file is kept, no more
    assert lines(camera_log_file)[-1].startswith("line 11")
    assert not camera_log_file.with_name("camera.log.1.1").exists()


def test_the_log_can_be_switched_off_and_never_stops_the_camera(tmp_path, monkeypatch):
    monkeypatch.setenv("SMNEG_CAMERA_LOG", "")
    assert camera_log.log_path() is None
    camera_log.camera_log("nothing is written")
    blocked = tmp_path / "a file"
    blocked.write_text("not a folder")
    monkeypatch.setenv("SMNEG_CAMERA_LOG", str(blocked / "camera.log"))        # cannot be created
    camera_log.camera_log("a log that cannot be written is not an error")
    monkeypatch.delenv("SMNEG_CAMERA_LOG")
    if sys.platform == "darwin":
        assert camera_log.log_path() == Path.home() / "Library" / "Logs" / "SMneg" / "camera.log"


def test_brief_keeps_an_answer_on_one_short_line():
    answer = {"name": "shutterspeed", "current": "1/13", "choices": [str(n) for n in range(60)]}
    assert camera_log.brief(answer) == '{"name": "shutterspeed", "current": "1/13", "choices": "60 choices"}'
    assert camera_log.brief(list(range(20))).endswith('"… 12 more"]')
    assert len(camera_log.brief({"text": "y" * 900})) == 241


@pytest.fixture
def cam():
    camera = HelperCamera(command=[sys.executable, str(FAKE)])
    yield camera
    camera.close()


def test_every_command_is_logged_with_its_answer(cam, tmp_path, camera_log_file):
    cam.connect()
    cam.set_config("iso", "200")
    files = cam.capture(tmp_path, "Roll_0001")
    assert files == [tmp_path / "Roll_0001.nef"]
    with pytest.raises(TetherError):
        cam.call("no_such_command")
    log = lines(camera_log_file)
    assert log[0].startswith("helper started: ") and "fake_camera_helper.py (pid " in log[0]
    assert any(line.startswith("connect -> ok in ") and '"model": "Nikon Z8"' in line for line in log)
    assert any(line.startswith('set_config {"name": "iso", "value": "200"} -> ok in ') for line in log)
    assert any(line.startswith("capture {") and ".smneg-incoming" in line and "-> ok in" in line for line in log)
    refused = [line for line in log if line.startswith("no_such_command -> FAILED after ")]
    assert len(refused) == 1 and "s: unknown operation" in refused[0]
    cam.close()
    assert wait_for(lambda: any(line.startswith("helper ended (pid ") for line in lines(camera_log_file)))


def test_reads_made_all_the_time_are_logged_only_when_they_change_or_fail(cam, tmp_path, camera_log_file):
    cam.connect()
    for _ in range(5):                                    # the info strip and live view: many a minute
        cam.preview(tmp_path / "live.jpg")
        assert cam.get_config("iso").current == "100"
    cam.set_config("iso", "64")                           # as a change made on the camera itself would show
    assert cam.get_config("iso").current == "64"
    for _ in range(3):                                    # a setting this camera does not have, asked again
        with pytest.raises(TetherError):
            cam.get_config("shutterspeed")
    log = lines(camera_log_file)
    assert not any(line.startswith("preview") for line in log)
    assert [line for line in log if line.startswith("ISO Speed")] == ["ISO Speed: 100", "ISO Speed: 64 (was 100)"]
    assert len([line for line in log if line.startswith('get_config {"name": "shutterspeed"} -> FAILED')]) == 1


def test_what_the_helper_sends_and_says_is_logged(cam, tmp_path, camera_log_file):
    cam.connect()
    arrived = []
    cam.on_file = arrived.append
    cam.shoot(tmp_path)
    assert wait_for(lambda: len(arrived) == 1)
    log = lines(camera_log_file)
    assert any(line.startswith("shoot {") and '"pending": 1' in line for line in log)
    assert any(line.startswith('event file_ready {"path": ') and arrived[0].name in line for line in log)
