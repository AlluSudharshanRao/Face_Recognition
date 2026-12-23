"""Visits must not vanish, merge across devices, or be lost by a failed commit."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest

from fr_core.schemas import FrameIncomingMessage
from fr_core.visit import aggregate as visits
from fr_core.visit.aggregate import InMemoryVisitStore, mark_finalized, record_frame_faces
from fr_worker import db, worker
from test_visit_worker import _FakeS3, _settings


def _record(store: InMemoryVisitStore, request_id: str, *, device: str = "d1", ts: int = 1000, **kwargs: Any):
    return record_frame_faces(
        store, visit_id="v", device_id=device, camera_name="front", location=None,
        request_id=request_id, s3_key=f"{request_id}.jpg", timestamp_ms=ts,
        faces=[{"matched": False, "bbox": [0, 0, 5, 5]}], ttl_seconds=60, **kwargs,
    )


@pytest.mark.unit
def test_same_visit_id_on_two_devices_stays_separate() -> None:
    store = InMemoryVisitStore()
    a, b = _record(store, "a1", device="d1"), _record(store, "b1", device="d2")
    assert (a.request_ids, b.request_ids) == (["a1"], ["b1"])
    assert a.event_request_id != b.event_request_id


@pytest.mark.unit
def test_retried_frame_is_counted_once() -> None:
    store = InMemoryVisitStore()
    _record(store, "r1")
    agg = _record(store, "r1")
    assert (agg.frame_count, agg.unknown_face_sightings) == (1, 1)
    assert [t["hits"] for t in agg.tracks.values()] == [1]


@pytest.mark.unit
def test_reused_visit_id_starts_a_new_visit_but_late_frames_do_not() -> None:
    store = InMemoryVisitStore()
    first = mark_finalized(store, _record(store, "r1", ts=1000), ttl_seconds=60)
    assert _record(store, "late", ts=2000, idle_seconds=60).finalized
    second = _record(store, "r2", ts=1000 + 60_001, idle_seconds=60)
    assert not second.finalized
    assert second.request_ids == ["r2"]
    assert second.event_request_id != first.event_request_id


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Fake Postgres: events are kept only if the session commits."""
    state: dict[str, Any] = {"events": [], "fail_commits": 0}
    pending: list[str] = []

    @contextmanager
    def _scope():
        pending.clear()
        yield MagicMock()
        if pending and state["fail_commits"]:
            state["fail_commits"] -= 1
            raise RuntimeError("commit failed")
        state["events"] += pending

    def _persist(_session, _incoming, *, aggregate):
        pending.append(aggregate.event_request_id)
        return uuid.uuid4(), True

    monkeypatch.setattr(db, "session_scope", _scope)
    monkeypatch.setattr(db, "already_succeeded", lambda *_a, **_k: False)
    monkeypatch.setattr(db, "write_audit", lambda *_a, **_k: None)
    monkeypatch.setattr(db, "successful_audit_detail", lambda *_a, **_k: {"faces": []})
    monkeypatch.setattr(worker, "persist_visit_event", _persist)
    monkeypatch.setattr(worker, "_dispatch_notification", lambda *_a, **_k: None)
    monkeypatch.setattr("fr_core.embeddings.matching.search_matches", lambda *_a, **_k: [])
    return state


def _process(store: InMemoryVisitStore, *, visit_end: bool, partition: int | None = None) -> None:
    embedder = MagicMock(model_name="m")
    embedder.embed_all.return_value = []
    worker.process_incoming(
        FrameIncomingMessage(
            request_id="r1", device_id="d1", camera_name="front", timestamp_ms=1000, s3_key="k",
            visit_id="v", visit_end=visit_end,
        ),
        settings=_settings(), s3=_FakeS3(b"x"), embedder=embedder, voter=MagicMock(),
        visit_store=store, partition=partition,
    )


@pytest.mark.unit
def test_failed_commit_does_not_lose_the_visit(saved: dict[str, Any]) -> None:
    store = InMemoryVisitStore()
    saved["fail_commits"] = 1
    with pytest.raises(RuntimeError, match="commit failed"):
        _process(store, visit_end=True)
    assert saved["events"] == []
    _process(store, visit_end=True)
    assert saved["events"] == ["visit:r1"]
    assert store.load("d1", "v").finalized


@pytest.mark.unit
def test_quiet_visit_is_closed_once(saved: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryVisitStore()
    _process(store, visit_end=False, partition=2)
    settings = _settings()

    def sweep(partitions: set[int]) -> int:
        return worker.finalize_idle_visits(settings=settings, visit_store=store, partitions=partitions)

    assert sweep({2}) == 0  # still active
    now = visits.time.time()
    monkeypatch.setattr(worker.time, "time", lambda: now + settings.visit_idle_timeout_seconds + 1)
    assert sweep({0, 1}) == 0  # this worker is still behind on partition 2
    assert sweep({2}) == 1
    assert sweep({2}) == 0
    assert saved["events"] == ["visit:r1"]


@pytest.mark.unit
def test_worker_behind_on_a_partition_does_not_sweep_it() -> None:
    def tp(partition: int, offset: int) -> MagicMock:
        return MagicMock(partition=partition, offset=offset)

    consumer = MagicMock()
    consumer.position.return_value = [tp(0, 10), tp(1, 4), tp(2, -1001), tp(3, -1001)]
    consumer.get_watermark_offsets.side_effect = lambda p, timeout: (0, 10)
    consumer.committed.side_effect = lambda ps, timeout: [tp(ps[0].partition, 10 if ps[0].partition == 2 else -1001)]
    assert worker._unread(consumer) == {0: 0, 1: 6, 2: 0, 3: 10}
