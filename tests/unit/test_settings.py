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


_VALID = {
    "DATABASE_URL": "postgresql+psycopg://app:app@localhost:5432/app",
    "REDIS_URL": "redis://localhost:6379/0",
    "KAFKA_BROKERS": "localhost:19092",
    "S3_ENDPOINT": "http://localhost:9000",
    "S3_ACCESS_KEY": "k",
    "S3_SECRET_KEY": "s",
    "S3_BUCKET_RAW": "frames-raw",
    "S3_BUCKET_CROPS": "frames-crops",
    "S3_BUCKET_EVENTS": "frames-events",
    "S3_BUCKET_MODELS": "models",
    "AUTH_MODE": "disabled",
}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("VOTE_MIN_MATCHES", 6), ("VOTE_WINDOW_SIZE", 2), ("VISIT_MIN_MATCHES", 0),
        ("TRUSTED_HOSTS", "a.example,https://b.example"), ("TRUSTED_HOSTS", "b.example:80"), ("TRUSTED_HOSTS", "*.b.example"),
        ("EMBEDDING_DIM", 128), ("EMBEDDING_DET_SIZE", 100), ("EMBEDDING_DET_SIZE", 0), ("EMBEDDING_BACKEND", "magic"),
        ("MATCH_MIN_SIMILARITY", 0), ("MATCH_MIN_SIMILARITY", 40), ("INGEST_MAX_UPLOAD_BYTES", 0),
        ("WORKER_METRICS_PORT", 0), ("WORKER_METRICS_PORT", 70000), ("LOG_LEVEL", "LOUD"), ("FRAME_RETENTION_DAYS", -1),
        ("NOTIFICATION_CHANNEL", "sms"), ("KAFKA_TOPIC_FRAMES_FAILED", "frames.incoming"), ("KAFKA_BROKERS", " "),
        ("S3_BUCKET_RAW", ""), ("DATABASE_URL", ""),
    ],
)
def test_settings_that_cannot_work_are_refused(setting: str, value: object) -> None:
    with pytest.raises(ValueError, match=setting):
        AppSettings(**{**_VALID, setting: value})


@pytest.mark.unit
def test_settings_at_their_limits_are_accepted() -> None:
    settings = AppSettings(
        **_VALID, VOTE_MIN_MATCHES=5, VOTE_WINDOW_SIZE=5, MATCH_MIN_SIMILARITY=1, FRAME_RETENTION_DAYS=0,
        EMBEDDING_BACKEND=" InsightFace ", LOG_LEVEL="debug", TRUSTED_HOSTS=" Door.example ,,",
    )
    assert (settings.embedding_backend, settings.log_level) == ("insightface", "DEBUG")
    assert settings.trusted_host_names() == {"door.example"}
    # Short visits need fewer matches, so this combination works; and Python knows these levels.
    AppSettings(**_VALID, VISIT_MAX_FRAMES=1, VISIT_MIN_MATCHES=2)
    for level in ("warn", "FATAL", "NOTSET"):
        assert AppSettings(**_VALID, LOG_LEVEL=level).log_level == level.upper()


@pytest.mark.unit
def test_jwt_key_has_to_be_usable() -> None:
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    def pem(private_key) -> str:
        return private_key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()

    def load(key: str) -> str | None:
        return AppSettings(**{**_VALID, "AUTH_MODE": "required", "JWT_PUBLIC_KEY_PEM": key}).jwt_public_key_pem

    rsa_key = pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    assert load(rsa_key) == rsa_key
    assert load(rsa_key.replace("\n", "\\n")) == rsa_key  # one line, as in many .env files
    with pytest.raises(ValueError, match="not a valid PEM"):
        load("-----BEGIN PUBLIC KEY-----\nnonsense\n-----END PUBLIC KEY-----")
    with pytest.raises(ValueError, match="RSA"):
        load(pem(ec.generate_private_key(ec.SECP256R1())))
