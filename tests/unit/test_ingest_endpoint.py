from __future__ import annotations

import io
import json
from typing import Any

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from fastapi.testclient import TestClient

from fr_core.settings import AppSettings
from fastapi import HTTPException

from fr_ingest.app import _assert_device_claim, create_app, get_jwt_claims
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
        self.delivery_error = None
        self.records: list[tuple[str, str]] = []

    def produce(self, topic: str, value: str, key: bytes | None = None, on_delivery=None):
        _ = key
        self.records.append((topic, value))
        on_delivery(self.delivery_error, None)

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
def test_jwt_device_id_claim_must_match_form() -> None:
    _assert_device_claim(None, "doorbell-01")
    _assert_device_claim({"sub": "user-1"}, "doorbell-01")
    _assert_device_claim({"device_id": "doorbell-01"}, "doorbell-01")
    with pytest.raises(HTTPException) as exc:
        _assert_device_claim({"device_id": "other"}, "doorbell-01")
    assert exc.value.status_code == 403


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

@pytest.mark.unit
def test_rejected_delivery_is_retried_with_same_frame_id() -> None:
    producer = _FakeProducer()
    producer.delivery_error = "broker rejected message"
    client = _client_with_overrides(
        fake_s3=_FakeS3(), fake_kafka=producer, store=InMemoryIdempotencyStore(),
    )
    upload = {
        "headers": {"Idempotency-Key": "retry-delivery"},
        "data": {"device_id": "d1", "camera_name": "front", "timestamp_ms": 1710000000000},
        "files": {"frame": ("x.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    }
    assert client.post("/ingest/frame", **upload).status_code == 502

    producer.delivery_error = None
    response = client.post("/ingest/frame", **upload)
    assert response.status_code == 202
    assert producer.records[0] == producer.records[1]
    assert response.json()["request_id"] == json.loads(producer.records[0][1])["request_id"]


@pytest.mark.unit
def test_retry_after_completion_cache_failure_reuses_frame_id(monkeypatch: pytest.MonkeyPatch) -> None:
    producer = _FakeProducer()
    store = InMemoryIdempotencyStore()
    put = store.put

    def fail_completion(scope, key, result, ttl):
        if result.complete:
            raise RedisConnectionError("cache unavailable")
        put(scope, key, result, ttl)

    monkeypatch.setattr(store, "put", fail_completion)
    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=producer, store=store)
    upload = {
        "headers": {"Idempotency-Key": "retry-completion"},
        "data": {"device_id": "d1", "camera_name": "front", "timestamp_ms": 1710000000000},
        "files": {"frame": ("x.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    }
    assert client.post("/ingest/frame", **upload).status_code == 503

    monkeypatch.setattr(store, "put", put)
    assert client.post("/ingest/frame", **upload).status_code == 202
    assert producer.records[0] == producer.records[1]
