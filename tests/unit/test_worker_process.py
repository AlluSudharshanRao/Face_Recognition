from __future__ import annotations

from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest

from fr_core.db.models import AuditStatus
from fr_core.embeddings.embedder import FaceEmbedding, FaceNotFoundError
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_worker import db
from fr_core.voting.store import InMemoryVotingStore
from fr_core.voting.engine import TemporalVoter
from fr_worker.worker import STAGE_FETCH, STAGE_MATCH, STAGE_VOTING, process_incoming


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


@pytest.mark.unit
@pytest.mark.parametrize("no_face", [False, True])
def test_process_incoming_writes_started_and_succeeded(
    monkeypatch: pytest.MonkeyPatch, no_face: bool,
) -> None:
    settings = AppSettings(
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

    incoming = FrameIncomingMessage(
        request_id="req_unit_1",
        device_id="dev1",
        camera_name="front",
        timestamp_ms=1710000000000,
        s3_key="raw/dev1/front/2024/03/09/req_unit_1.jpg",
    )

    writes: list[dict[str, Any]] = []

    @contextmanager
    def _scope():
        yield MagicMock()

    def _write_audit(session, **kwargs):
        writes.append(kwargs)

    def _already_succeeded(_session, *, request_id: str, stage: str) -> bool:
        return False

    monkeypatch.setattr(db, "session_scope", _scope)
    monkeypatch.setattr(db, "already_succeeded", _already_succeeded)
    monkeypatch.setattr(db, "write_audit", _write_audit)
    voter = TemporalVoter(
        InMemoryVotingStore(),
        window_size=5,
        window_seconds=60,
        min_matches=3,
        cooldown_seconds=60,
    )

    embedder = MagicMock()
    # Deliberately differs from settings.embedding_model_name default to catch regressions.
    embedder.model_name = "insightface-buffalo_l"
    if no_face:
        embedder.embed_all.side_effect = FaceNotFoundError("no face")
    else:
        embedder.embed_all.return_value = [
            FaceEmbedding(bbox=[0.0, 0.0, 1.0, 1.0], embedding=[0.0] * 512, quality=1.0),
        ]

    captured: dict[str, Any] = {}

    def _search(*_a, **kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr("fr_core.embeddings.matching.search_matches", _search)

    process_incoming(
        incoming,
        settings=settings,
        s3=_FakeS3(b"\xff\xd8\xff\xd9"),
        voter=voter,
        embedder=embedder,
    )

    fetch_writes = [w for w in writes if w["stage"] == STAGE_FETCH]
    match_writes = [w for w in writes if w["stage"] == STAGE_MATCH]

    assert fetch_writes[0]["status"] == AuditStatus.STARTED
    assert fetch_writes[-1]["status"] == AuditStatus.SUCCEEDED
    assert fetch_writes[-1]["detail_json"]["bytes"] == 4

    assert match_writes[-1]["status"] == AuditStatus.SUCCEEDED
    assert match_writes[-1]["detail_json"]["matched"] is False
    assert match_writes[-1]["detail_json"]["model_name"] == "insightface-buffalo_l"
    if no_face:
        assert match_writes[-1]["detail_json"].get("no_face") is True
    else:
        assert match_writes[0]["status"] == AuditStatus.STARTED
        assert captured.get("model_name") == "insightface-buffalo_l"

    vote_writes = [w for w in writes if w["stage"] == STAGE_VOTING]
    if not no_face:
        assert vote_writes[0]["status"] == AuditStatus.STARTED
    assert vote_writes[-1]["status"] == AuditStatus.SUCCEEDED
    assert vote_writes[-1]["detail_json"]["vote_result"] == ("no_face" if no_face else "pending")
