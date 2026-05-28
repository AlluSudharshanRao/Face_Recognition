from __future__ import annotations

import pytest

from fr_core.settings import AppSettings, _host_only


@pytest.mark.unit
def test_host_only_masks_userinfo() -> None:
    assert _host_only("postgresql+psycopg://user:pass@localhost:5432/app") == "postgresql+psycopg://localhost:5432/app"
    assert _host_only("redis://:secret@localhost:6379/0") == "redis://localhost:6379/0"


@pytest.mark.unit
def test_appsettings_requires_jwt_when_auth_required(monkeypatch: pytest.MonkeyPatch) -> None:
    # Minimal required fields
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://app:app@localhost:5432/app")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("KAFKA_BROKERS", "localhost:19092")
    monkeypatch.setenv("S3_ENDPOINT", "http://localhost:9000")
    monkeypatch.setenv("S3_ACCESS_KEY", "minioadmin")
    monkeypatch.setenv("S3_SECRET_KEY", "minioadmin")
    monkeypatch.setenv("S3_BUCKET_RAW", "frames-raw")
    monkeypatch.setenv("S3_BUCKET_CROPS", "frames-crops")
    monkeypatch.setenv("S3_BUCKET_EVENTS", "frames-events")
    monkeypatch.setenv("S3_BUCKET_MODELS", "models")

    monkeypatch.setenv("AUTH_MODE", "required")
    monkeypatch.delenv("JWT_PUBLIC_KEY_PEM", raising=False)

    with pytest.raises(ValueError, match="JWT_PUBLIC_KEY_PEM is required"):
        AppSettings()


@pytest.mark.unit
def test_redacted_summary_does_not_include_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://app:app@localhost:5432/app")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("KAFKA_BROKERS", "localhost:19092")
    monkeypatch.setenv("S3_ENDPOINT", "http://localhost:9000")
    monkeypatch.setenv("S3_ACCESS_KEY", "AKIA_TEST")
    monkeypatch.setenv("S3_SECRET_KEY", "SECRET_TEST")
    monkeypatch.setenv("S3_BUCKET_RAW", "frames-raw")
    monkeypatch.setenv("S3_BUCKET_CROPS", "frames-crops")
    monkeypatch.setenv("S3_BUCKET_EVENTS", "frames-events")
    monkeypatch.setenv("S3_BUCKET_MODELS", "models")
    monkeypatch.setenv("AUTH_MODE", "disabled")

    summary = AppSettings().redacted_summary()
    as_str = repr(summary)
    assert "AKIA_TEST" not in as_str
    assert "SECRET_TEST" not in as_str

