from __future__ import annotations

import pytest

from fr_core.settings import AppSettings, DatabaseSettings


@pytest.fixture(autouse=True)
def ignore_local_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests must not depend on the developer's .env or shell: CI has neither."""
    for settings in (AppSettings, DatabaseSettings):
        monkeypatch.setitem(settings.model_config, "env_file", None)
    for field in AppSettings.model_fields.values():
        monkeypatch.delenv(str(field.validation_alias), raising=False)
