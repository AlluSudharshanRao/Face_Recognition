from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest

from fr_core.db.models import AuditStatus
from fr_core.embeddings.embedder import FaceEmbedding
from fr_core.embeddings.match import MatchResult
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_core.visit.aggregate import InMemoryVisitStore, visit_event_request_id
from fr_core.voting.engine import TemporalVoter
from fr_core.voting.store import InMemoryVotingStore
from fr_worker import db
from fr_worker.worker import STAGE_MATCH, STAGE_NOTIFY, STAGE_VOTING, process_incoming


class _FakeS3:
    def __init__(self, data: bytes):
        self.data = data

    def get_object(self, *, Bucket: str, Key: str):  # noqa: N803
        return {"Body": _Body(self.data)}


class _Body:
    def __init__(self, data: bytes):
        self._data = data

    def read(self) -> bytes:
        return self._data


def _settings(**overrides: object) -> AppSettings:
    data = {
        "DATABASE_URL": "postgresql+psycopg://app:app@localhost:5432/app",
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
        "VISIT_MAX_FRAMES": 60,
    }
    data.update(overrides)
    return AppSettings(**data)


@pytest.mark.unit
def test_visit_defers_then_finalizes_once(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings()
    visit_id = "wake-unit-1"
    alice = uuid.uuid4()
    writes: list[dict[str, Any]] = []
    notify_calls: list[str] = []
    events: list[str] = []

    @contextmanager
    def _scope():
        yield MagicMock()

    monkeypatch.setattr(db, "session_scope", _scope)
    monkeypatch.setattr(db, "already_succeeded", lambda *_a, **_k: False)
    monkeypatch.setattr(db, "write_audit", lambda _s, **kwargs: writes.append(kwargs))
    monkeypatch.setattr(
        db,
        "successful_audit_detail",
        lambda *_a, **_k: next(
            w["detail_json"]
            for w in reversed(writes)
            if w["stage"] == STAGE_MATCH and w["status"] == AuditStatus.SUCCEEDED
        ),
    )

    def _persist_visit(session, incoming, *, aggregate):
        eid = uuid.uuid4()
        events.append(aggregate.visit_id)
        return eid, True

    monkeypatch.setattr("fr_worker.worker.persist_visit_event", _persist_visit)
    monkeypatch.setattr(
        "fr_worker.worker._dispatch_notification",
        lambda incoming, *, settings, session, event_id, dispatcher=None: notify_calls.append(
            incoming.request_id
        ),
    )
    monkeypatch.setattr(
        "fr_core.embeddings.matching.search_matches",
        lambda *_a, **_k: [MatchResult(identity_id=alice, display_name="Alice", similarity=0.9)],
    )

    embedder = MagicMock()
    embedder.model_name = "deterministic-v1"
    embedder.embed_all.return_value = [
        FaceEmbedding(bbox=[0, 0, 10, 10], embedding=[0.0] * 8, quality=1.0),
    ]
    voter = TemporalVoter(InMemoryVotingStore(), window_size=5, window_seconds=60, min_matches=3, cooldown_seconds=60)
    visit_store = InMemoryVisitStore()
    s3 = _FakeS3(b"\xff\xd8\xff\xd9")

    frame1 = FrameIncomingMessage(
        request_id="req_v1",
        device_id="dev1",
        camera_name="front",
        timestamp_ms=1710000000000,
        s3_key="raw/a.jpg",
        visit_id=visit_id,
        visit_end=False,
    )
    process_incoming(
        frame1, settings=settings, s3=s3, embedder=embedder, voter=voter, visit_store=visit_store,
    )
    assert events == []
    assert notify_calls == []
    vote1 = [w for w in writes if w["stage"] == STAGE_VOTING][-1]
    assert vote1["detail_json"]["vote_result"] == "visit_deferred"

    writes.clear()
    frame2 = FrameIncomingMessage(
        request_id="req_v2",
        device_id="dev1",
        camera_name="front",
        timestamp_ms=1710000001000,
        s3_key="raw/b.jpg",
        visit_id=visit_id,
        visit_end=True,
    )
    process_incoming(
        frame2, settings=settings, s3=s3, embedder=embedder, voter=voter, visit_store=visit_store,
    )
    assert events == [visit_id]
    assert notify_calls == [visit_event_request_id("req_v1")]
    vote2 = [w for w in writes if w["stage"] == STAGE_VOTING][-1]
    assert vote2["detail_json"]["finalize_visit"] is True
    assert not any(w["stage"] == STAGE_NOTIFY and w["request_id"] == "req_v2" for w in writes)
