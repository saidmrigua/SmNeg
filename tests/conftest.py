# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
import pytest
from PySide6.QtCore import QSettings


@pytest.fixture(autouse=True)
def camera_log_file(tmp_path_factory, monkeypatch):
    """Each test writes its camera log into a file of its own (in a folder of its own, away from the test's
    files), never into the user's."""
    path = tmp_path_factory.mktemp("camera-log") / "camera.log"
    monkeypatch.setenv("SMNEG_CAMERA_LOG", str(path))
    return path


@pytest.fixture(autouse=True)
def private_settings(tmp_path_factory, monkeypatch):
    """No test reads or writes this computer's own SMneg settings. Every store the application opens by name
    (settings.app_settings, and the legacy store it imports from) is a file in a folder of the test's own.

    Without this, a window test that replaced `app_settings` in some modules only left the others on the real
    settings (the user's Projects list filled with test folders), and the settings test left two files in the
    user's preferences folder at every run."""
    from smneg import settings
    folder = tmp_path_factory.mktemp("settings")

    def store(organization, application):
        return QSettings(str(folder / f"{organization}.{application}.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(settings, "QSettings", store)
    return folder
