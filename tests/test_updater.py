# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
"""New versions: told from the running one, downloaded whole or not at all, put in place of the app."""
import hashlib
import io
import os
import plistlib
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from smneg import update_ui, updater

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def release(tag="v0.3.0", payload=b"disk image", **extra):
    asset = {"name": updater.MAC_ASSET, "size": len(payload), "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
             "browser_download_url": "https://github.com/saidmrigua/SmNeg/releases/download/" + tag + "/" + updater.MAC_ASSET}
    return {"tag_name": tag, "html_url": "https://github.com/saidmrigua/SmNeg/releases/tag/" + tag,
            "body": "What is new.", "assets": [{"name": "SMneg-Windows-x64.zip", "size": 3}, asset], **extra}


def test_versions_are_compared_as_numbers():
    assert updater.is_newer("0.10.0", "0.9.3") and updater.is_newer("v0.2.2", "0.2.1") and updater.is_newer("1.0", "0.9.9")
    assert not updater.is_newer("0.2.1", "0.2.1") and not updater.is_newer("0.2.0", "0.2.1")
    assert not updater.is_newer("nightly", "0.2.1") and not updater.is_newer("", "0.2.1")


def test_only_a_newer_published_release_is_an_update():
    found = updater.find_update("0.2.1", release())
    assert found.version == "0.3.0" and found.url.endswith(updater.MAC_ASSET) and found.size == 10
    assert found.sha256 == hashlib.sha256(b"disk image").hexdigest() and found.notes == "What is new."
    assert updater.find_update("0.3.0", release()) is None
    assert updater.find_update("0.2.1", release(prerelease=True)) is None
    assert updater.find_update("0.2.1", release(draft=True)) is None
    bare = updater.find_update("0.2.1", {"tag_name": "v0.4.0"})              # a release without the Mac app
    assert bare.version == "0.4.0" and bare.url == "" and bare.page == updater.RELEASES


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_a_download_is_kept_only_when_it_is_the_published_file(tmp_path):
    payload = b"x" * 700_000
    update = updater.find_update("0.2.1", release(payload=payload))
    seen = []
    target = updater.download(update, tmp_path, lambda done, total: seen.append((done, total)),
                              opener=lambda request, timeout: Answer(payload))
    assert target.read_bytes() == payload and seen[-1] == (len(payload), len(payload)) and len(seen) >= 2
    target.unlink()
    with pytest.raises(updater.UpdateError, match="not the file that was published"):
        updater.download(update, tmp_path, opener=lambda request, timeout: Answer(payload[:-1] + b"y"))
    with pytest.raises(updater.UpdateError, match="not the file that was published"):
        updater.download(update, tmp_path, opener=lambda request, timeout: Answer(payload[:1000]))
    with pytest.raises(updater.UpdateError, match="Cancelled"):
        updater.download(update, tmp_path, cancelled=lambda: True, opener=lambda request, timeout: Answer(payload))

    def offline(request, timeout):
        raise OSError("no network")
    with pytest.raises(updater.UpdateError, match="download failed"):
        updater.download(update, tmp_path, opener=offline)
    assert list(tmp_path.iterdir()) == []                                  # nothing half-made is left behind
    with pytest.raises(updater.UpdateError, match="no download"):
        updater.download(updater.Update("0.4.0", updater.RELEASES), tmp_path)


def _app(folder, name, marker):
    program = folder / name / "Contents" / "MacOS" / "SMneg"
    program.parent.mkdir(parents=True)
    program.write_text(marker)
    return folder / name


def _disk_image(folder, image):
    """A disk image of ``folder``. ``hdiutil create`` now and then leaves the image it has just made attached, without
    a mount point, and macOS then refuses to attach it again: it is let go here."""
    subprocess.run(["hdiutil", "create", "-volname", "SMneg", "-srcfolder", str(folder), "-ov", "-format", "UDZO",
                    str(image)], check=True, capture_output=True)
    listing = subprocess.run(["hdiutil", "info", "-plist"], check=True, capture_output=True).stdout
    for attached in plistlib.loads(listing)["images"]:
        if os.path.realpath(attached["image-path"]) == os.path.realpath(image):
            disk = min((part["dev-entry"] for part in attached["system-entities"]), key=len)
            subprocess.run(["hdiutil", "detach", disk, "-force"], check=True, capture_output=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="the macOS app replaces itself; elsewhere the page opens")
def test_the_new_app_takes_the_place_of_the_old_one_once_it_has_closed(tmp_path):
    source = tmp_path / "image"
    _app(source, "SMneg.app", "new")
    image = tmp_path / "SMneg-macOS-arm64.dmg"
    _disk_image(source, image)
    bundle = _app(tmp_path / "Applications", "SMneg 0.2.1.app", "old")
    staged = updater.stage(image, bundle)
    assert staged.parent == bundle.parent and (staged / "Contents" / "MacOS" / "SMneg").read_text() == "new"
    assert (bundle / "Contents" / "MacOS" / "SMneg").read_text() == "old"       # nothing replaced yet
    # the SMneg that is still open: it closes when the test says so, not after a time a busy machine can outrun
    running = subprocess.Popen(["sleep", "600"])
    updater.swap_when_closed(staged, bundle, pid=running.pid, opener="/usr/bin/true")
    time.sleep(1.0)
    assert (bundle / "Contents" / "MacOS" / "SMneg").read_text() == "old"       # it waits for SMneg to close
    running.terminate()
    running.wait()
    previous = bundle.with_name(bundle.name + ".previous")          # the old app, removed last by the swap
    deadline = time.time() + 60
    while time.time() < deadline and (staged.exists() or previous.exists()
                                      or (bundle / "Contents" / "MacOS" / "SMneg").read_text() != "new"):
        time.sleep(0.1)
    assert (bundle / "Contents" / "MacOS" / "SMneg").read_text() == "new" and not staged.exists()
    assert not previous.exists()
    empty = tmp_path / "empty.dmg"
    (tmp_path / "nothing").mkdir()
    (tmp_path / "nothing" / "readme.txt").write_text("no app")
    _disk_image(tmp_path / "nothing", empty)
    with pytest.raises(updater.UpdateError, match="holds no app"):
        updater.stage(empty, bundle)


@pytest.fixture
def flow(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(update_ui, "app_settings", lambda: store)
    window = QWidget()
    shown = []
    monkeypatch.setattr(update_ui.UpdateFlow, "announce", lambda self, update: shown.append(update.version))
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[2])))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: told.append(a[2])))
    return app, update_ui.UpdateFlow(window, current="0.2.1"), shown, told, store


def _settle(app, flow):
    deadline = time.time() + 5
    while flow.busy and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)


def test_a_new_version_is_announced_when_smneg_opens(flow, monkeypatch):
    app, updates, shown, told, store = flow
    real = updater.find_update
    monkeypatch.setattr(updater, "find_update", lambda current: real(current, release()))
    updates.check()
    _settle(app, updates)
    assert shown == ["0.3.0"] and not told
    store.setValue(update_ui.SKIP_KEY, "0.3.0")                    # "Skip this version": not at start any more …
    updates.check()
    _settle(app, updates)
    assert shown == ["0.3.0"]
    updates.check(manual=True)                                     # … but when asked
    _settle(app, updates)
    assert shown == ["0.3.0", "0.3.0"]
    update_ui.set_checks_at_start(False)                           # switched off: nothing is asked of the network
    monkeypatch.setattr(updater, "find_update", lambda current: pytest.fail("no check when it is switched off"))
    updates.check()
    assert not updates.busy


def test_no_news_and_no_network_are_quiet_unless_asked(flow, monkeypatch):
    app, updates, shown, told, _store = flow
    monkeypatch.setattr(updater, "find_update", lambda current: None)
    updates.check()
    _settle(app, updates)
    assert not shown and not told
    updates.check(manual=True)
    _settle(app, updates)
    assert told == ["SMneg 0.2.1 is the latest version."]

    def offline(current):
        raise updater.UpdateError("The latest version could not be read: no network")
    monkeypatch.setattr(updater, "find_update", offline)
    updates.check()
    _settle(app, updates)
    assert len(told) == 1                                          # at start: silence
    updates.check(manual=True)
    _settle(app, updates)
    assert "could not be read" in told[-1]
