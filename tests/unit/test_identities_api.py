from __future__ import annotations

import io
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from fr_core.settings import AppSettings
from fr_ingest.app import create_app
from fr_ingest.deps import get_app_settings


def _settings(**overrides: object) -> AppSettings:
    data: dict[str, Any] = {
        "DATABASE_URL": "postgresql+psycopg://app:app@localhost:5433/app",
        "REDIS_URL": "redis://localhost:6379/0",
        "KAFKA_BROKERS": "localhost:19092",
        "S3_ENDPOINT": "http://localhost:9000",
        "S3_ACCESS_KEY": "minioadmin",
        "S3_SECRET_KEY": "minioadmin",
        "S3_BUCKET_RAW": "frames-raw",
        "S3_BUCKET_CROPS": "frames-crops",
        "S3_BUCKET_EVENTS": "frames-events",
        "S3_BUCKET_MODELS": "models",
        "AUTH_MODE": "disabled",
        "ADMIN_API_TOKEN": "test-admin",
    }
    data.update(overrides)
    return AppSettings(**data)


def _client(settings: AppSettings | None = None) -> TestClient:
    app = create_app()
    s = settings or _settings()
    app.dependency_overrides[get_app_settings] = lambda: s
    return TestClient(app)


@pytest.mark.unit
def test_identities_require_admin_token() -> None:
    client = _client()
    resp = client.get("/identities")
    assert resp.status_code == 401


@pytest.mark.unit
def test_identities_list_with_admin_token(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()

    fake_identity = MagicMock()
    fake_identity.id = "00000000-0000-0000-0000-000000000001"
    fake_identity.display_name = "Alice"
    fake_identity.status.value = "active"

    class _Sess:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("fr_ingest.identities.session_scope", lambda: _Sess())
    monkeypatch.setattr("fr_ingest.identities.list_identities", lambda session, include_inactive=False: [fake_identity])

    resp = client.get("/identities", headers={"X-Admin-Token": "test-admin"})
    assert resp.status_code == 200
    assert resp.json()[0]["display_name"] == "Alice"


@pytest.mark.unit
def test_register_rejects_non_jpeg() -> None:
    client = _client()
    resp = client.post(
        "/identities/register",
        headers={"X-Admin-Token": "test-admin"},
        data={"display_name": "Bob"},
        files={"frame": ("x.png", b"\x89PNG\r\n\x1a\n", "image/png")},
    )
    assert resp.status_code == 415


@pytest.mark.unit
def test_tools_register_respects_enabled_flag() -> None:
    disabled = _client(_settings(TOOLS_REGISTER_ENABLED=False))
    assert disabled.get("/tools/register").status_code == 403
    assert disabled.post(
        "/tools/register",
        data={"display_name": "X"},
        files={"frame": ("x.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    ).status_code == 403

    enabled = _client(_settings(AUTH_MODE="disabled", TOOLS_REGISTER_ENABLED=None))
    assert enabled.get("/tools/register").status_code == 200


@pytest.mark.unit
def test_register_succeeds_with_info_logging(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Log extras must not reuse LogRecord attribute names (e.g. ``created``)."""
    identity_id = "00000000-0000-0000-0000-000000000001"
    module = "fr_ingest.identities"
    monkeypatch.setattr(f"{module}.session_scope", MagicMock())
    monkeypatch.setattr(f"{module}.get_embedder", lambda settings: MagicMock())
    monkeypatch.setattr(f"{module}.find_active_identity_by_name", lambda session, display_name: None)
    monkeypatch.setattr(f"{module}.create_identity", lambda session, display_name: MagicMock())
    monkeypatch.setattr(
        f"{module}.upsert_embedding", lambda session, **kwargs: {"identity_id": identity_id}
    )
    client = _client()
    caplog.set_level("INFO", logger=module)

    resp = client.post(
        "/identities/register",
        headers={"X-Admin-Token": "test-admin"},
        data={"display_name": "Alice"},
        files={"frame": ("a.jpg", io.BytesIO(b"\xff\xd8\xff\xd9"), "image/jpeg")},
    )

    assert resp.status_code == 201
    assert resp.json()["created"] is True
    assert "identity registered" in caplog.messages
