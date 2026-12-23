"""Every face in a frame is matched, voted on, reported and audited."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from fr_core.db.models import AuditStatus
from fr_core.embeddings.embedder import FaceEmbedding
from fr_core.embeddings.match import MatchResult
from fr_core.schemas import FrameIncomingMessage
from fr_core.visit.aggregate import InMemoryVisitStore
from fr_core.voting.engine import TemporalVoter
from fr_core.voting.store import InMemoryVotingStore
from fr_worker import db, worker
from test_visit_worker import _FakeS3, _settings

ALICE, BOB = uuid.uuid4(), uuid.uuid4()
LOOKS = {"alice": [1.0, 0, 0, 0], "bob": [0, 1.0, 0, 0], "x": [0, 0, 1.0, 0], "y": [0, 0, 0, 1.0]}
PEOPLE = {"alice": (ALICE, "Alice", 0.9), "bob": (BOB, "Bob", 0.8), "alice-ish": (ALICE, "Alice", 0.5), "bob-ish": (BOB, "Bob", 0.48)}


def _face(who: str, size: int = 100, sharpness: float | None = None) -> FaceEmbedding:
    look = LOOKS[who.removesuffix("-ish")]
    return FaceEmbedding(bbox=[0, 0, size, size], embedding=[*look, PEOPLE.get(who, (0, 0, 0))[2]], quality=0.9, sharpness=sharpness)


class Pipeline:
    """process_incoming with Postgres replaced by lists that only keep committed rows."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.notified: list[str] = []
        self.audit: list[dict[str, Any]] = []
        self.fail_commit = False
        self.metrics: list[str] = []
        self.voter = TemporalVoter(
            InMemoryVotingStore(), window_size=5, window_seconds=30, min_matches=3, cooldown_seconds=60,
        )
        self.visits = InMemoryVisitStore()
        self.settings = _settings(VISIT_MIN_MATCHES=2)

        @contextmanager
        def scope():
            session = SimpleNamespace(events={}, notified=[], audit=[])
            yield session
            if self.fail_commit and session.events:
                self.fail_commit = False
                raise RuntimeError("commit failed")
            self.events |= session.events
            self.notified += session.notified
            self.audit += session.audit

        def rows(session, request_id: str, stage: str) -> list[dict[str, Any]]:
            return [
                a for a in [*self.audit, *session.audit]
                if (a["request_id"], a["stage"], a["status"]) == (request_id, stage, AuditStatus.SUCCEEDED)
            ]

        def save(session, event_request_id: str, **event: Any):
            known = {**self.events, **session.events}
            if event_request_id in known:
                return known[event_request_id]["id"], False
            session.events[event_request_id] = {"id": uuid.uuid4(), **event}
            return session.events[event_request_id]["id"], True

        def search(_session, embedding, **_kwargs):
            if embedding == _face("bob-ish").embedding:  # Bob looks a little more like Alice's photo
                return [MatchResult(ALICE, "Alice", 0.5), MatchResult(BOB, "Bob", 0.48)]
            return [
                MatchResult(identity_id=identity, display_name=name, similarity=similarity)
                for key, (identity, name, similarity) in PEOPLE.items()
                if embedding == _face(key).embedding
            ]

        def notify(session, *, event_id, settings, dispatcher):
            if str(event_id) in [*self.notified, *session.notified]:
                return None
            session.notified.append(str(event_id))
            return uuid.uuid4()

        monkeypatch.setattr(db, "session_scope", scope)
        monkeypatch.setattr(worker, "lock_history_for_saving", lambda s: s.audit)  # must have a session
        monkeypatch.setattr(db, "already_succeeded", lambda s, *, request_id, stage: bool(rows(s, request_id, stage)))
        monkeypatch.setattr(
            db, "successful_audit_detail", lambda s, *, request_id, stage: rows(s, request_id, stage)[-1]["detail_json"],
        )
        monkeypatch.setattr(db, "write_audit", lambda s, **row: s.audit.append(row))
        monkeypatch.setattr("fr_core.embeddings.matching.search_matches", search)
        monkeypatch.setattr(worker, "persist_and_dispatch_notification", notify)
        monkeypatch.setattr(worker, "build_dispatcher", lambda _s: None)
        monkeypatch.setattr(worker, "record_worker_event_committed", lambda result, _s: self.metrics.append(result))
        monkeypatch.setattr(
            worker, "persist_committed_event",
            lambda s, _incoming, *, decision: save(s, decision.event_request_id, who=decision.identity_id),
        )
        monkeypatch.setattr(
            worker, "persist_visit_event",
            lambda s, _incoming, *, aggregate: save(s, aggregate.event_request_id, who=worker.primary_identity(aggregate)[2]),
        )
        # The faces kept for search by photo, by event.
        self.kept: list[tuple[Any, int]] = []
        monkeypatch.setattr(worker.event_faces, "save_for_vote",
                            lambda s, event_id, decision, faces, **_k: self.kept.append((event_id, len(faces))))
        monkeypatch.setattr(worker.event_faces, "save_for_visit",
                            lambda s, event_id, visit, **_k: self.kept.append((event_id, len(visit.tracks))))

    def frame(self, request_id: str, *faces: FaceEmbedding, **fields: Any) -> dict[str, Any]:
        worker.process_incoming(
            FrameIncomingMessage(
                request_id=request_id, device_id="d", camera_name="c", timestamp_ms=int(request_id[1:]) * 1000,
                s3_key="k", **fields,
            ),
            settings=self.settings, s3=_FakeS3(b"x"), voter=self.voter, visit_store=self.visits,
            embedder=SimpleNamespace(model_name="m", embed_all=lambda _b, max_faces: list(faces)),
        )
        return {a["stage"]: a["detail_json"] for a in self.audit if a["request_id"] == request_id}


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch) -> Pipeline:
    return Pipeline(monkeypatch)


@pytest.mark.unit
def test_person_behind_a_stranger_is_recognised(pipeline: Pipeline) -> None:
    for i in range(1, 4):
        audit = pipeline.frame(f"r{i}", _face("x", 300), _face("alice", 60))
    match = audit[worker.STAGE_MATCH]
    assert (match["matched"], match["display_name"], match["face_count"], match["unknown_count"]) == (True, "Alice", 2, 1)
    assert {e["who"] for e in pipeline.events.values()} == {ALICE, None}
    assert len(pipeline.notified) == 2
    vote = audit[worker.STAGE_VOTING]
    assert vote["identity_id"] == str(ALICE) and len(vote["events"]) == 2
    assert sorted(pipeline.metrics) == ["commit_match", "commit_unknown"]


@pytest.mark.unit
def test_nobody_is_named_twice_in_one_frame(pipeline: Pipeline) -> None:
    faces = pipeline.frame("r1", _face("alice-ish", 300), _face("alice", 100))[worker.STAGE_MATCH]["faces"]
    assert [(f["matched"], f.get("similarity")) for f in faces] == [(False, None), (True, 0.9)]
    faces = pipeline.frame("r2", _face("alice", 300), _face("alice-ish", 100))[worker.STAGE_MATCH]["faces"]
    assert [f["matched"] for f in faces] == [True, False]


@pytest.mark.unit
def test_unclear_faces_are_counted_apart_from_strangers(pipeline: Pipeline) -> None:
    match = pipeline.frame("r1", _face("x", 100, 50.0), _face("y", 100, 1.0), _face("bob", 100, 1.0))[worker.STAGE_MATCH]
    assert (match["unknown_count"], match["unclear_count"], match["display_name"]) == (1, 1, "Bob")
    assert [(f["clear"], f["sharpness"]) for f in match["faces"]] == [(True, 50.0), (False, 1.0), (False, 1.0)]


@pytest.mark.unit
def test_failed_commit_loses_and_repeats_nothing(pipeline: Pipeline) -> None:
    group = _face("x", 300), _face("alice", 60)
    pipeline.frame("r1", *group)
    pipeline.frame("r2", *group)
    pipeline.fail_commit = True
    with pytest.raises(RuntimeError, match="commit failed"):
        pipeline.frame("r3", *group)
    assert pipeline.events == {}
    pipeline.frame("r3", *group)
    assert len(pipeline.events) == len(pipeline.notified) == 2
    for i in range(4, 9):
        pipeline.frame(f"r{i}", *group)
    assert len(pipeline.events) == 2


@pytest.mark.unit
def test_crash_after_saving_still_starts_the_cooldown(pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch) -> None:
    group = _face("x", 300), _face("alice", 60)
    with monkeypatch.context() as crash:
        crash.setattr(pipeline.voter, "finalize", lambda *_a: (_ for _ in ()).throw(SystemExit("killed")))
        pipeline.frame("r1", *group)
        pipeline.frame("r2", *group)
        with pytest.raises(SystemExit):
            pipeline.frame("r3", *group)
    assert len(pipeline.events) == 2
    for i in range(3, 9):  # the third frame is delivered again
        pipeline.frame(f"r{i}", *group)
    assert len(pipeline.events) == len(pipeline.notified) == 2


@pytest.mark.unit
def test_missing_notification_of_every_person_is_sent_later(pipeline: Pipeline) -> None:
    for i in range(1, 4):
        pipeline.frame(f"r{i}", _face("x", 300), _face("alice", 60))
    pipeline.notified.clear()
    pipeline.audit = [a for a in pipeline.audit if a["stage"] != worker.STAGE_NOTIFY]
    pipeline.frame("r3")
    assert len(pipeline.notified) == 2
    pipeline.frame("r1")  # reported nobody, so there is nothing to repair
    assert len(pipeline.notified) == 2


@pytest.mark.unit
def test_visit_needs_more_than_one_match(pipeline: Pipeline) -> None:
    for i in range(1, 10):
        pipeline.frame(f"r{i}", _face("x"), visit_id="v")
    pipeline.frame("r10", _face("alice"), visit_id="v", visit_end=True)
    assert [e["who"] for e in pipeline.events.values()] == [None]
    for i in range(101, 104):
        pipeline.frame(f"r{i}", _face("x", 300), _face("alice", 60), visit_id="w", visit_end=i == 103)
    assert [e["who"] for e in pipeline.events.values()] == [None, "Alice"]
    assert pipeline.metrics == ["visit_finalized"] * 2


@pytest.mark.unit
def test_frame_without_faces_is_recorded(pipeline: Pipeline) -> None:
    audit = pipeline.frame("r1")
    assert audit[worker.STAGE_MATCH]["no_face"] is True
    assert audit[worker.STAGE_VOTING]["vote_result"] == "no_face"
    pipeline.frame("r2", visit_id="v", visit_end=True)
    assert [e["who"] for e in pipeline.events.values()] == [None]


@pytest.mark.unit
def test_visit_closed_by_a_crashed_worker_is_finished_on_redelivery(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with monkeypatch.context() as crash:
        crash.setattr(worker, "mark_finalized", lambda *_a, **_k: (_ for _ in ()).throw(SystemExit("killed")))
        with pytest.raises(SystemExit):
            pipeline.frame("r1", _face("alice"), visit_id="v", visit_end=True)
    assert not pipeline.visits.load("d", "v").finalized
    pipeline.frame("r1", visit_id="v", visit_end=True)
    assert pipeline.visits.load("d", "v").finalized
    assert len(pipeline.events) == len(pipeline.notified) == 1
    late = pipeline.frame("r2", _face("x"), visit_id="v")
    assert late[worker.STAGE_VOTING]["vote_result"] == "visit_already_finalized"


@pytest.mark.unit
def test_quiet_visit_is_kept_through_an_outage_but_not_if_it_can_never_be_saved(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipeline.frame("r1", _face("x"), visit_id="v")
    monkeypatch.setattr(worker.time, "time", lambda: 9e9)

    def sweep(problem: Exception) -> int:
        def fail(*_args: Any, **_kwargs: Any):
            raise problem

        monkeypatch.setattr(worker, "persist_visit_event", fail)
        return worker.finalize_idle_visits(settings=pipeline.settings, visit_store=pipeline.visits)

    with pytest.raises(OperationalError):
        sweep(OperationalError("INSERT", {}, Exception("down")))
    assert not pipeline.visits.load("d", "v").finalized
    assert sweep(ValueError("never")) == 0
    assert pipeline.visits.load("d", "v").finalized


@pytest.mark.unit
def test_sweep_survives_outages_and_reports_bugs(monkeypatch: pytest.MonkeyPatch) -> None:
    def sweep(problem: Exception) -> None:
        def fail(_consumer: Any):
            raise problem

        monkeypatch.setattr(worker, "_unread", fail)
        worker._sweep_idle_visits(None, settings=None, visit_store=None, dispatcher=None)

    sweep(worker.KafkaException("broker down"))
    sweep(OperationalError("SELECT", {}, Exception("down")))
    with pytest.raises(ValueError, match="bug"):
        sweep(ValueError("bug"))


@pytest.mark.unit
def test_relatives_who_look_alike_are_both_recognised(pipeline: Pipeline) -> None:
    for i, faces in enumerate([(_face("bob-ish"), _face("alice")), (_face("alice"), _face("bob-ish"))], start=1):
        rows = pipeline.frame(f"r{i}", *faces)[worker.STAGE_MATCH]["faces"]
        assert {row["display_name"] for row in rows} == {"Alice", "Bob"}
    (alone,) = pipeline.frame("r3", _face("bob-ish"))[worker.STAGE_MATCH]["faces"]
    assert alone["display_name"] == "Alice"  # nothing else to go by
