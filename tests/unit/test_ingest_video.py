from __future__ import annotations

import json
from typing import Any

import pytest

from fr_ingest.video import VideoSample, VideoSampleError
from test_ingest_endpoint import _client_with_overrides, _FakeProducer, _FakeS3

JPEG = b"\xff\xd8\xff\xd9"


def _post(monkeypatch: pytest.MonkeyPatch, sample: Any, **form: Any):
    def fake(_raw: bytes, **_options: Any) -> VideoSample:
        if isinstance(sample, Exception):
            raise sample
        return sample

    monkeypatch.setattr("fr_ingest.app.sample_video", fake)
    producer = _FakeProducer()
    response = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=producer).post(
        "/ingest/video",
        data={"device_id": "d", "camera_name": "c", "timestamp_ms": 1_000_000, **form},
        files={"video": ("clip.mp4", b"x", "video/mp4")},
    )
    return response, [json.loads(value) for _, value in producer.records]


@pytest.mark.unit
def test_every_sampled_frame_is_queued_with_its_real_time(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = VideoSample(frames=[(0, JPEG), (4000, JPEG), (8000, JPEG)], duration_ms=9000, interval_ms=4000, complete=True)
    response, queued = _post(monkeypatch, sample, visit_id="v")
    body = response.json()
    assert response.status_code == 202
    assert (body["frame_count"], body["duration_seconds"], body["sampled_every_seconds"]) == (3, 9.0, 4.0)
    assert "warning" not in body
    assert [m["timestamp_ms"] for m in queued] == [1_000_000, 1_004_000, 1_008_000]
    assert [m["visit_end"] for m in queued] == [False, False, True]
    assert [m["request_id"] for m in queued] == body["request_ids"]
    assert {m["visit_id"] for m in queued} == {"v"}


@pytest.mark.unit
def test_damaged_video_comes_with_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = VideoSample(frames=[(0, JPEG)], duration_ms=500, interval_ms=500, complete=False)
    response, _ = _post(monkeypatch, sample)
    assert "only the readable part" in response.json()["warning"]


@pytest.mark.unit
def test_nothing_is_queued_if_the_video_cannot_be_used(monkeypatch: pytest.MonkeyPatch) -> None:
    bad_frame = VideoSample(frames=[(0, JPEG), (500, b"no")], duration_ms=1000, interval_ms=500, complete=True)
    for sample in (VideoSampleError("broken"), bad_frame):
        response, queued = _post(monkeypatch, sample)
        assert (response.status_code, queued) == (415, [])
