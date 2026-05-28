from __future__ import annotations

import io
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fr_core.settings import AppSettings
from fr_ingest.app import create_app, get_jwt_claims
from fr_ingest.deps import get_app_settings, get_idempotency_store, get_kafka_producer, get_s3_client
from fr_ingest.idempotency import InMemoryIdempotencyStore


class _FakeS3:
    def __init__(self):
        self.uploads: list[dict[str, Any]] = []

    def upload_fileobj(self, Fileobj, Bucket: str, Key: str, ExtraArgs=None):  # noqa: N803
        data = Fileobj.read()
        self.uploads.append({"bucket": Bucket, "key": Key, "bytes": data, "extra": ExtraArgs})


class _FakeProducer:
    def __init__(self):
        self.records: list[tuple[str, str]] = []

    def produce(self, topic: str, value: str, key: bytes | None = None):
        _ = key
        self.records.append((topic, value))

    def flush(self, timeout: float):
        return 0


def _settings() -> AppSettings:
    return AppSettings(
        DATABASE_URL="postgresql+psycopg://app:app@localhost:5432/app",
        REDIS_URL="redis://localhost:6379/0",
        KAFKA_BROKERS="localhost:19092",
        S3_ENDPOINT="http://localhost:9000",
        S3_ACCESS_KEY="minioadmin",
        S3_SECRET_KEY="minioadmin",
        S3_BUCKET_RAW="frames-raw",
        S3_BUCKET_CROPS="frames-crops",
        S3_BUCKET_EVENTS="frames-events",
        S3_BUCKET_MODELS="models",
        AUTH_MODE="disabled",
    )


def _client_with_overrides(
    *,
    fake_s3: _FakeS3,
    fake_kafka: _FakeProducer,
    store: InMemoryIdempotencyStore | None = None,
) -> TestClient:
    app = create_app()
    settings = _settings()
    app.dependency_overrides[get_app_settings] = lambda: settings
    app.dependency_overrides[get_s3_client] = lambda: fake_s3
    app.dependency_overrides[get_kafka_producer] = lambda: fake_kafka
    app.dependency_overrides[get_jwt_claims] = lambda: None
    if store is not None:
        app.dependency_overrides[get_idempotency_store] = lambda: store
    return TestClient(app)


@pytest.mark.unit
def test_ingest_rejects_non_jpeg() -> None:
    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=_FakeProducer())
    resp = client.post(
        "/ingest/frame",
        data={"device_id": "d1", "camera_name": "c1", "timestamp_ms": 1710000000000},
        files={"frame": ("x.png", b"\x89PNG\r\n\x1a\n", "image/png")},
    )
    assert resp.status_code == 415


@pytest.mark.unit
def test_ingest_uploads_and_publishes() -> None:
    fake_s3 = _FakeS3()
    fake_kafka = _FakeProducer()
    client = _client_with_overrides(fake_s3=fake_s3, fake_kafka=fake_kafka, store=InMemoryIdempotencyStore())

    jpeg_bytes = b"\xff\xd8" + b"\x00" * 10 + b"\xff\xd9"
    resp = client.post(
        "/ingest/frame",
        data={"device_id": "dev1", "camera_name": "front", "timestamp_ms": 1710000000000, "location": "home"},
        files={"frame": ("x.jpg", io.BytesIO(jpeg_bytes), "image/jpeg")},
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert "request_id" in body
    assert body["s3_key"].endswith(".jpg")

    assert len(fake_s3.uploads) == 1
    assert fake_kafka.records[0][0] == "frames.incoming"


@pytest.mark.unit
def test_idempotency_key_replays_response() -> None:
    fake_s3 = _FakeS3()
    fake_kafka = _FakeProducer()
    store = InMemoryIdempotencyStore()
    client = _client_with_overrides(fake_s3=fake_s3, fake_kafka=fake_kafka, store=store)

    jpeg_bytes = b"\xff\xd8" + b"\x00" * 10 + b"\xff\xd9"
    headers = {"Idempotency-Key": "abc123"}

    r1 = client.post(
        "/ingest/frame",
        headers=headers,
        data={"device_id": "dev1", "camera_name": "front", "timestamp_ms": 1710000000000},
        files={"frame": ("x.jpg", io.BytesIO(jpeg_bytes), "image/jpeg")},
    )
    assert r1.status_code == 202
    body1 = r1.json()

    r2 = client.post(
        "/ingest/frame",
        headers=headers,
        data={"device_id": "dev1", "camera_name": "front", "timestamp_ms": 1710000000000},
        files={"frame": ("x.jpg", io.BytesIO(jpeg_bytes), "image/jpeg")},
    )
    assert r2.status_code == 202
    assert r2.json() == body1
    assert len(fake_s3.uploads) == 1
    assert len(fake_kafka.records) == 1
