"""Requests the API must refuse, and waiting for results."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from fr_ingest import results
from fr_ingest.app import _wait_for_visit_async, get_app_settings
from fr_ingest.idempotency import InMemoryIdempotencyStore
from test_ingest_endpoint import _client_with_overrides, _FakeProducer, _FakeS3

JPEG = b"\xff\xd8\xff\xd9"


def _client():
    return _client_with_overrides(
        fake_s3=_FakeS3(), fake_kafka=_FakeProducer(), store=InMemoryIdempotencyStore(),
    )


def _frame(client, data: bytes = JPEG, headers: dict[str, str] | None = None, **form: Any):
    return client.post(
        "/ingest/frame", data={"device_id": "d", "camera_name": "c", "timestamp_ms": 1, **form},
        files={"frame": ("f.jpg", data, "image/jpeg")}, headers=headers,
    )


@pytest.mark.unit
def test_incomplete_frames_are_refused() -> None:
    client = _client()
    assert _frame(client, device_id=" ").status_code == 422
    assert _frame(client, visit_end="true").status_code == 422
    assert _frame(client, headers={"Idempotency-Key": " "}).status_code == 422
    key = {"Idempotency-Key": "k"}
    assert _frame(client, headers=key).status_code == 202
    assert _frame(client, headers=key).status_code == 202


@pytest.mark.unit
def test_unusable_videos_are_refused() -> None:
    client = _client()
    settings = client.app.dependency_overrides[get_app_settings]()
    client.app.dependency_overrides[get_app_settings] = lambda: settings.model_copy(
        update={"video_max_upload_bytes": 3},
    )

    def post(device_id: str) -> int:
        return client.post(
            "/ingest/video", data={"device_id": device_id, "camera_name": "c", "timestamp_ms": 1},
            files={"video": ("v.mp4", b"1234", "video/mp4")},
        ).status_code

    assert (post(" "), post("d")) == (422, 413)


@pytest.mark.unit
def test_waiting_for_a_frame_result(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [None, {"match_status": "matched", "matched": True}]
    monkeypatch.setattr(results, "fetch_match_outcome", lambda _id: answers.pop(0) if answers else None)
    response = _frame(_client(), wait_seconds=5)
    assert (response.status_code, response.json()["match_status"]) == (200, "matched")
    response = _frame(_client(), wait_seconds=1)
    assert (response.status_code, response.json()["match_status"]) == (202, "timeout")

    answers[:] = [None, {"match_status": "unknown"}]
    assert results.wait_for_match_outcome("r", wait_seconds=5) == {"match_status": "unknown"}
    assert results.wait_for_match_outcome("r", wait_seconds=0.1)["match_status"] == "timeout"
    assert results.wait_for_match_outcome("r", wait_seconds=0)["match_status"] == "pending"
    assert asyncio.run(results.wait_for_match_outcome_async("r", wait_seconds=0))["match_status"] == "pending"
    no_wait = _wait_for_visit_async("v", device_id="d", request_id="r", visit_store=None, wait_seconds=0)
    assert asyncio.run(no_wait) == {"status": "pending"}
