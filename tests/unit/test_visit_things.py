from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest

from fr_core.detection.detector import DeterministicDetector
from fr_core.detection.voting import ThingVoter
from fr_core.embeddings.embedder import FaceNotFoundError
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_core.visit.aggregate import (
    InMemoryVisitStore,
    VisitAggregate,
    mark_finalized,
    record_frame_faces,
    summary_text,
    thing_sightings,
    things_for_event,
    visit_summary,
)
from fr_core.voting.engine import TemporalVoter
from fr_core.voting.store import THINGS, InMemoryVotingStore
from fr_worker import db
from fr_worker.worker import STAGE_THINGS, process_incoming


def _thing(kind: str, confidence: float, x: float = 0.0, category: str = "animal") -> dict[str, Any]:
    return {"kind": kind, "category": category, "confidence": confidence, "bbox": [x, 0.0, x + 10, 10.0]}


def _frame(store: InMemoryVisitStore, n: int, things: list[dict[str, Any]]) -> VisitAggregate:
    return record_frame_faces(
        store, visit_id="v1", device_id="d", camera_name="Porch", location=None, request_id=f"r{n}",
        s3_key=f"k{n}", timestamp_ms=1_000 + n * 500, faces=[], things=things, ttl_seconds=60,
    )


@pytest.mark.unit
def test_a_visit_keeps_each_kind_with_its_surest_sighting_and_its_times() -> None:
    store = InMemoryVisitStore()
    _frame(store, 0, [_thing("dog", 0.7)])
    _frame(store, 1, [_thing("dog", 0.9, 5), _thing("dog", 0.6, 50), _thing("car", 0.8, category="vehicle")])
    _frame(store, 2, [])
    visit = _frame(store, 3, [_thing("dog", 0.8)])

    rows = {row["kind"]: row for row in things_for_event(visit)}
    assert list(rows) == ["dog", "car"]  # animals first
    dog = rows["dog"]
    assert (dog["most_at_once"], dog["frames"], dog["best_confidence"], dog["best_frame"]) == (2, 3, 0.9, 1)
    assert dog["best_bbox"] == [5.0, 0.0, 15.0, 10.0]
    assert (dog["first_ts_ms"], dog["last_ts_ms"]) == (1_000, 2_500)
    assert [row[1] for row in thing_sightings(visit)["dog"]] == [0, 1, 3]  # the frames it was in
    assert visit_summary(visit) == "2 dogs and a car at Porch"

    again = VisitAggregate.from_dict(visit.to_dict())
    assert things_for_event(again) == things_for_event(visit)
    assert mark_finalized(store, visit, ttl_seconds=60).things == {}


@pytest.mark.unit
def test_summaries_with_things() -> None:
    alice = {"identity_id": "a", "display_name": "Alice"}
    assert summary_text("Gate", {"identities": [alice], "things": [{"kind": "dog"}]}) == "Alice with a dog at Gate"
    assert summary_text("Gate", {"unknown_track_count": 1, "things": [{"kind": "cow", "most_at_once": 3}]}) == (
        "1 unknown with 3 cows at Gate"
    )
    many = [{"kind": k} for k in ("dog", "cat", "car", "bus")]
    assert summary_text("Gate", {"things": many}) == "A dog, a cat, a car +1 more at Gate"
    assert summary_text("Gate", {"things": [{"kind": "person"}]}) == "Somebody whose face was not seen at Gate"
    assert summary_text("Gate", {}) == "Visit at Gate (no faces)"  # as before


def _settings() -> AppSettings:
    return AppSettings(
        DATABASE_URL="postgresql+psycopg://app:app@localhost:5432/app", REDIS_URL="redis://localhost:6379/0",
        KAFKA_BROKERS="localhost:19092", S3_ENDPOINT="http://localhost:9000", S3_ACCESS_KEY="a", S3_SECRET_KEY="b",
        S3_BUCKET_RAW="r", S3_BUCKET_CROPS="c", S3_BUCKET_EVENTS="e", S3_BUCKET_MODELS="m", AUTH_MODE="disabled",
    )


class _S3:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": MagicMock(read=lambda: self.body)}


@pytest.mark.unit
def test_a_camera_without_visits_reports_a_dog_once_after_seeing_it_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    audits: list[dict[str, Any]] = []
    events: list[list[dict[str, Any]]] = []
    notified: list[str] = []

    @contextmanager
    def scope():
        yield MagicMock()

    monkeypatch.setattr(db, "session_scope", scope)
    monkeypatch.setattr(db, "already_succeeded", lambda *_a, **_k: False)
    monkeypatch.setattr(db, "write_audit", lambda _s, **kwargs: audits.append(kwargs))

    def persist(_session, incoming, *, things):
        events.append(things)
        return uuid.uuid4(), True

    monkeypatch.setattr("fr_worker.worker.persist_thing_event", persist)
    monkeypatch.setattr(
        "fr_worker.worker._dispatch_notification",
        lambda incoming, *, settings, session, event_id, dispatcher=None: notified.append(incoming.request_id),
    )
    embedder = MagicMock(model_name="deterministic-v1")
    embedder.embed_all.side_effect = FaceNotFoundError("no face")
    voter = TemporalVoter(InMemoryVotingStore(), window_size=5, window_seconds=60, min_matches=3, cooldown_seconds=60)
    things = ThingVoter(InMemoryVotingStore(prefix=THINGS), window_size=5, window_seconds=30, min_frames=2,
                        quiet_seconds=300)

    def photo(n: int) -> None:
        incoming = FrameIncomingMessage(request_id=f"p{n}", device_id="d", camera_name="Porch",
                                        timestamp_ms=1_710_000_000_000 + n * 1000, s3_key=f"raw/{n}.jpg")
        process_incoming(incoming, settings=_settings(), s3=_S3(b"\xff\xd8 FR-THINGS:dog,2*car; \xff\xd9"),
                         embedder=embedder, voter=voter, visit_store=InMemoryVisitStore(),
                         detector=DeterministicDetector(), thing_voter=things)

    photo(1)
    assert events == []
    photo(2)
    assert [[(row["kind"], row["most_at_once"]) for row in rows] for rows in events] == [[("dog", 1), ("car", 2)]]
    assert notified == ["things:p2"]
    assert [a["detail_json"]["kinds"] for a in audits if a["stage"] == STAGE_THINGS] == [["dog", "car"]]
    match = next(a for a in audits if a["detail_json"].get("no_face"))
    assert [t["kind"] for t in match["detail_json"]["things"]] == ["dog", "car", "car"]  # for the photo's result
    photo(3)
    assert len(events) == 1  # still there: not again


@pytest.mark.unit
def test_things_are_not_looked_for_when_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def scope():
        yield MagicMock()

    monkeypatch.setattr(db, "session_scope", scope)
    monkeypatch.setattr(db, "already_succeeded", lambda *_a, **_k: False)
    monkeypatch.setattr(db, "write_audit", lambda *_a, **_k: None)
    monkeypatch.setattr("fr_worker.worker.persist_thing_event", lambda *_a, **_k: pytest.fail("reported"))
    embedder = MagicMock(model_name="deterministic-v1")
    embedder.embed_all.side_effect = FaceNotFoundError("no face")
    for n in range(3):
        incoming = FrameIncomingMessage(request_id=f"q{n}", device_id="d", camera_name="Porch",
                                        timestamp_ms=1_710_000_000_000 + n, s3_key="raw/x.jpg")
        process_incoming(incoming, settings=_settings(), s3=_S3(b"FR-THINGS:dog;"), embedder=embedder,
                         voter=MagicMock(), visit_store=InMemoryVisitStore(), detector=None,
                         thing_voter=MagicMock(record=lambda *_a: pytest.fail("counted")))
