# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
import uuid

from smneg import settings


def test_legacy_settings_are_imported_once(monkeypatch):
    # private files (conftest's private_settings: settings.QSettings opens them in the test's own folder)
    unique = uuid.uuid4().hex
    monkeypatch.setattr(settings, "ORGANIZATION", f"new-{unique}")
    monkeypatch.setattr(settings, "APPLICATION", f"new-{unique}")
    monkeypatch.setattr(settings, "LEGACY_ORGANIZATION", f"old-{unique}")
    monkeypatch.setattr(settings, "LEGACY_APPLICATION", f"old-{unique}")

    legacy = settings.QSettings(settings.LEGACY_ORGANIZATION, settings.LEGACY_APPLICATION)
    legacy.setValue("export/photographer", "Said")
    legacy.sync()

    assert settings.migrate_legacy_settings() == 1
    assert settings.app_settings().value("export/photographer", "", type=str) == "Said"

    legacy.setValue("export/photographer", "Changed")
    legacy.sync()
    assert settings.migrate_legacy_settings() == 0
    assert settings.app_settings().value("export/photographer", "", type=str) == "Said"
