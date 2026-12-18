"""Logs, metrics, the admin token, and staying responsive while an upload is stuck."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import nullcontext
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from fr_core.notifications import LogNotificationDispatcher
from fr_core.observability import metrics
from fr_ingest import app as app_module
from fr_ingest import results
from fr_ingest.app import create_app, get_jwt_claims
from fr_ingest.deps import get_app_settings
from fr_ingest.idempotency import InMemoryIdempotencyStore
from fr_ingest.logging_setup import JsonLogFormatter
from test_identities_api import _client as _identities_client
from test_identities_api import _settings
from test_ingest_endpoint import _client_with_overrides, _FakeProducer, _FakeS3

JPEG = b"\xff\xd8\xff\xd9"
FRAME = {
    "data": {"device_id": "d", "camera_name": "c", "timestamp_ms": 1},
    "files": {"frame": ("f.jpg", JPEG, "image/jpeg")},
}


@pytest.mark.unit
def test_notification_log_says_who_and_where(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        LogNotificationDispatcher().dispatch(destination="phone", payload={"summary": "Zoë at front"})
    line = json.loads(JsonLogFormatter().format(caplog.records[-1]))
    assert (line["destination"], line["payload"]) == ("phone", {"summary": "Zoë at front"})
    assert line["message"] == "notification dispatched"
    assert set(line) == {"ts", "level", "logger", "message", "destination", "provider_message_id", "payload"}


@pytest.mark.unit
def test_extra_fields_cannot_replace_the_standard_ones() -> None:
    record = logging.makeLogRecord({"name": "n", "levelname": "INFO", "msg": "real", "level": "fake", "logger": "fake"})
    line = json.loads(JsonLogFormatter().format(record))
    assert (line["level"], line["logger"], line["message"]) == ("INFO", "n", "real")


@pytest.mark.unit
@pytest.mark.parametrize("token", ["plain", "café-à", "ключ"])
def test_admin_token_with_any_characters(token: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("fr_ingest.identities.session_scope", nullcontext)
    monkeypatch.setattr("fr_ingest.identities.list_identities", lambda *_a, **_k: [])
    client = _identities_client(_settings(ADMIN_API_TOKEN=token))
    sent = token.encode()
    assert client.get("/identities", headers={b"X-Admin-Token": sent}).status_code == 200
    assert client.get("/identities", headers={b"Authorization": b"Bearer " + sent}).status_code == 200
    for wrong in (b"caf\xe9", "naïve".encode(), b"\xff", b"x", b" "):
        assert client.get("/identities", headers={b"X-Admin-Token": wrong}).status_code == 401
        assert client.get("/identities", headers={b"Authorization": b"Bearer " + wrong}).status_code == 401


def _labels(name: str, label: str) -> set[str]:
    from prometheus_client import REGISTRY

    return {s.labels[label] for m in REGISTRY.collect() for s in m.samples if s.name == name}


@pytest.mark.unit
def test_metrics_do_not_grow_with_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_module, "fetch_match_outcome", lambda _id, **_k: None)
    client = _identities_client(_settings(METRICS_ENABLED=True, ADMIN_API_TOKEN=None))
    for i in range(20):
        client.get(f"/ingest/result/id-{i}")
        client.get(f"/no/such/page-{i}")
        client.request(f"ODD{i}", "/healthz")
        client.get(f"/identities/not-a-uuid-{i}")
    paths = _labels("fr_ingest_http_requests_total", "path")
    assert {"/ingest/result/{request_id}", "/identities/{identity_id}", "unmatched"} <= paths
    assert not [p for p in paths if "id-" in p or "page-" in p]
    assert not [m for m in _labels("fr_ingest_http_requests_total", "method") if m.startswith("ODD")]


@pytest.mark.unit
def test_crashes_are_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(_id: str, **_k: Any) -> None:
        raise ValueError("bug")

    monkeypatch.setattr(app_module, "fetch_match_outcome", crash)
    app = create_app()
    app.dependency_overrides[get_app_settings] = lambda: _settings(METRICS_ENABLED=True)
    assert TestClient(app, raise_server_exceptions=False).get("/ingest/result/x").status_code == 500
    assert "500" in _labels("fr_ingest_http_requests_total", "status")


@pytest.mark.unit
def test_worker_metrics_stop_adding_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics, "_device_labels", set())
    for i in range(metrics.MAX_DEVICE_LABELS + 20):
        metrics.record_worker_processed(f"cam-{i}", _settings(METRICS_ENABLED=True))
    metrics.record_worker_processed("cam-0", _settings(METRICS_ENABLED=True))
    labels = _labels("fr_worker_messages_processed_total", "device_id")
    assert len([d for d in labels if d.startswith("cam-")]) == metrics.MAX_DEVICE_LABELS
    assert "other" in labels


@pytest.mark.unit
def test_a_token_for_one_device_only_sees_its_own_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = {
        ("mine", "stage5.match"): {"device_id": "a", "matched": False},
        ("theirs", "stage5.match"): {"device_id": "b", "matched": True, "display_name": "Alice"},
        ("theirs-failed", "worker.failed"): {"device_id": "b", "error": "x"},
        ("mine-failed", "worker.failed"): {"device_id": "a", "error": "x"},
        ("before-upgrade", "stage5.match"): {"matched": True, "display_name": "Alice"},
    }
    monkeypatch.setattr(results, "session_scope", lambda: _NoSession())
    monkeypatch.setattr(results, "latest_audit_detail", lambda _s, *, request_id, stage, status: rows.get((request_id, stage)))
    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=_FakeProducer())

    def statuses(claims: dict | None) -> list[str]:
        client.app.dependency_overrides[get_jwt_claims] = lambda: claims
        ids = ("mine", "theirs", "theirs-failed", "mine-failed", "before-upgrade", "none")
        return [client.get(f"/ingest/result/{i}").json()["match_status"] for i in ids]

    everything = ["unknown", "matched", "failed", "failed", "matched", "pending"]
    assert statuses({"device_id": "a"}) == ["unknown", "pending", "pending", "failed", "pending", "pending"]
    assert statuses({"sub": "operator"}) == everything
    assert statuses(None) == everything
    client.app.dependency_overrides[get_jwt_claims] = lambda: {"device_id": "a"}
    other = client.get("/ingest/result/theirs").json()
    assert other == {"request_id": "theirs", "match_status": "pending", "matched": False}


class _NoSession:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_args: object) -> None:
        return None


@pytest.mark.unit
@pytest.mark.parametrize("slow", ["storage", "queue", "cache"])
def test_a_stuck_upload_does_not_stop_the_api(slow: str, monkeypatch: pytest.MonkeyPatch) -> None:
    class SlowS3(_FakeS3):
        def upload_fileobj(self, **kwargs: Any) -> None:
            time.sleep(0.6 if slow == "storage" else 0)
            super().upload_fileobj(**kwargs)

    class SlowProducer(_FakeProducer):
        def flush(self, timeout: float) -> int:
            time.sleep(0.6 if slow == "queue" else 0)
            return 0

    class SlowStore(InMemoryIdempotencyStore):
        def lock(self, *_args: Any):
            return nullcontext()  # like Redis, where uploads with other keys do not wait

        def get(self, *args: Any):
            time.sleep(0.3 if slow == "cache" else 0)
            return super().get(*args)

    app = _client_with_overrides(fake_s3=SlowS3(), fake_kafka=SlowProducer(), store=SlowStore()).app

    async def scenario() -> tuple[list[int], float]:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            uploads = [
                asyncio.create_task(client.post("/ingest/frame", headers={"Idempotency-Key": str(i)}, **FRAME))
                for i in range(5)
            ]
            longest, last = 0.0, time.monotonic()
            while not all(u.done() for u in uploads):
                await asyncio.sleep(0.01)
                longest, last = max(longest, time.monotonic() - last), time.monotonic()
            return [(await u).status_code for u in uploads], longest

    started = time.monotonic()
    statuses, longest_pause = asyncio.run(scenario())
    assert statuses == [202] * 5
    assert longest_pause < 0.25
    assert time.monotonic() - started < 2.5  # side by side, not one after the other


@pytest.mark.unit
def test_delivery_reported_by_another_upload_counts() -> None:
    import threading

    class Shared(_FakeProducer):
        def produce(self, topic: str, value: str, key: bytes | None = None, on_delivery=None) -> None:
            self.records.append((topic, value))
            threading.Timer(0.1, on_delivery, (None, None)).start()

    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=Shared())
    assert client.post("/ingest/frame", **FRAME).status_code == 202


@pytest.mark.unit
def test_undelivered_frame_is_an_error() -> None:
    class Stuck(_FakeProducer):
        def produce(self, *_args: Any, **_kwargs: Any) -> None:
            return None

        def flush(self, timeout: float) -> int:
            return 1

    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=Stuck())
    assert client.post("/ingest/frame", **FRAME).status_code == 502


@pytest.mark.unit
def test_video_size_is_checked_without_reading_it(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=_FakeProducer())
    settings = client.app.dependency_overrides[get_app_settings]()
    client.app.dependency_overrides[get_app_settings] = lambda: settings.model_copy(update={"video_max_upload_bytes": 10})
    sampled = []
    monkeypatch.setattr(app_module, "sample_video", lambda raw, **_k: sampled.append(raw))
    response = client.post("/ingest/video", data=FRAME["data"], files={"video": ("v.mp4", b"x" * 11, "video/mp4")})
    assert (response.status_code, sampled) == (413, [])


@pytest.mark.unit
def test_mlflow_gets_neither_name_nor_photo(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import uuid
    from unittest.mock import MagicMock

    from fr_core.observability import mlflow_tracking

    mlflow = MagicMock()
    monkeypatch.setitem(sys.modules, "mlflow", mlflow)
    monkeypatch.setattr(mlflow_tracking, "_configure_mlflow_env", lambda _s: None)
    person = uuid.uuid4()
    mlflow_tracking.log_enroll_run(settings=_settings(MLFLOW_ENABLED=True), identity_id=person, image_bytes=5)
    mlflow.start_run.assert_called_once_with(run_name=f"enroll-{person}")
    assert [c.args[0] for c in mlflow.log_param.call_args_list] == ["identity_id", "embedding_model", "embedding_dim"]
    mlflow.log_artifact.assert_not_called()
