from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest

from fr_core.embeddings.embedder import FaceEmbedding
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_core.voting.engine import TemporalVoter, VoteDecision, VoteResult
from fr_core.voting.store import InMemoryVotingStore
from fr_worker import db
from fr_worker.worker import STAGE_NOTIFY, STAGE_VOTING, process_incoming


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


@pytest.mark.unit
def test_notify_runs_even_when_event_already_existed(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings()
    event_id = uuid.uuid4()
    incoming = FrameIncomingMessage(
        request_id="req_notify_existing",
        device_id="dev1",
        camera_name="front",
        timestamp_ms=1710000000000,
        s3_key="raw/dev1/front/2024/03/09/req_notify_existing.jpg",
    )

    writes: list[dict[str, Any]] = []
    notify_calls: list[uuid.UUID] = []

    @contextmanager
    def _scope():
        yield MagicMock()

    def _already_succeeded(_session, *, request_id: str, stage: str) -> bool:
        return False

    monkeypatch.setattr(db, "session_scope", _scope)
    monkeypatch.setattr(db, "already_succeeded", _already_succeeded)
    monkeypatch.setattr(db, "write_audit", lambda _s, **kwargs: writes.append(kwargs))
    monkeypatch.setattr(
        "fr_worker.worker.persist_committed_event",
        lambda *_a, **_k: (event_id, False),
    )
    monkeypatch.setattr(
        "fr_worker.worker._dispatch_notification",
        lambda incoming, *, settings, session, event_id, dispatcher=None: notify_calls.append(event_id),
    )
    monkeypatch.setattr("fr_worker.worker.search_best_match", lambda *_a, **_k: None)

    voter = MagicMock(spec=TemporalVoter)
    voter.record.return_value = VoteDecision(
        result=VoteResult.COMMIT_UNKNOWN,
        identity_id=None,
        request_id=incoming.request_id,
        vote_count=3,
        source=incoming,
    )
    voter.finalize = MagicMock()

    embedder = MagicMock()
    embedder.model_name = "deterministic-v1"
    embedder.embed_all.return_value = [
        FaceEmbedding(bbox=[0.0, 0.0, 1.0, 1.0], embedding=[0.0] * 8, quality=1.0),
    ]

    process_incoming(
        incoming,
        settings=settings,
        s3=MagicMock(get_object=lambda **_k: {"Body": MagicMock(read=lambda: b"\xff\xd8\xff\xd9")}),
        voter=voter,
        embedder=embedder,
    )

    assert notify_calls == [event_id]
    vote = [w for w in writes if w["stage"] == STAGE_VOTING][-1]
    assert vote["detail_json"]["event_created"] is False


@pytest.mark.unit
def test_skip_path_heals_missing_notification(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings()
    event_id = uuid.uuid4()
    incoming = FrameIncomingMessage(
        request_id="req_heal_notify",
        device_id="dev1",
        camera_name="front",
        timestamp_ms=1710000000000,
        s3_key="raw/dev1/front/2024/03/09/req_heal_notify.jpg",
    )
    notify_calls: list[uuid.UUID] = []

    @contextmanager
    def _scope():
        yield MagicMock()

    def _already_succeeded(_session, *, request_id: str, stage: str) -> bool:
        return stage == STAGE_VOTING

    def _detail(_session, *, request_id: str, stage: str) -> dict[str, Any]:
        assert stage == STAGE_VOTING
        return {
            "finalize_vote": True,
            "vote_result": "commit_unknown",
            "event_id": str(event_id),
            "identity_id": None,
        }

    monkeypatch.setattr(db, "session_scope", _scope)
    monkeypatch.setattr(db, "already_succeeded", _already_succeeded)
    monkeypatch.setattr(db, "successful_audit_detail", _detail)
    monkeypatch.setattr(
        "fr_worker.worker._dispatch_notification",
        lambda incoming, *, settings, session, event_id, dispatcher=None: notify_calls.append(event_id),
    )

    voter = TemporalVoter(
        InMemoryVotingStore(),
        window_size=5,
        window_seconds=60,
        min_matches=3,
        cooldown_seconds=60,
    )

    process_incoming(
        incoming,
        settings=settings,
        s3=MagicMock(),
        voter=voter,
        embedder=MagicMock(),
    )

    assert notify_calls == [event_id]
