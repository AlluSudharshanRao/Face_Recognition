"""The rules of things and animals set on the dashboard: watch, keep or ignore, per category and per kind."""

from __future__ import annotations

import contextlib
import uuid
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest

from fr_core import live_settings
from fr_core.detection.detector import DeterministicDetector
from fr_core.detection.kinds import BY_KEY, CATEGORIES
from fr_core.detection.voting import ThingVoter
from fr_core.embeddings.embedder import FaceNotFoundError
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_core.visit.aggregate import InMemoryVisitStore
from fr_core.voting.engine import TemporalVoter
from fr_core.voting.store import THINGS, InMemoryVotingStore
from fr_worker import db
from fr_worker.worker import process_incoming

OWN_CAT = {"ignore": True, "popup": False, "sound": False, "send": False}


@pytest.fixture(autouse=True)
def _fresh() -> None:
    live_settings.forget()


def _rules(change: dict[str, Any] | None = None) -> dict[str, dict[str, bool]]:
    """The rules in force after ``change`` was saved over nothing."""
    if not change:
        return live_settings.thing_rules({})
    clean = live_settings.validate({"thing_alerts": change})["thing_alerts"]
    return live_settings.thing_rules({"thing_alerts": live_settings._merged_thing_alerts(None, clean)})


@pytest.mark.unit
def test_animals_and_people_pop_up_vehicles_and_bags_are_kept_the_rest_ignored() -> None:
    assert set(live_settings.DEFAULT_THING_ALERTS) == set(CATEGORIES)
    rules = _rules()
    assert set(rules) == set(BY_KEY)  # every kind the model knows
    assert rules["dog"] == rules["person"] == {"ignore": False, "popup": True, "sound": False, "send": True}
    assert rules["car"] == rules["backpack"] == {"ignore": False, "popup": False, "sound": False, "send": True}
    assert all(rules[kind]["ignore"] for kind in ("chair", "potted_plant", "tv", "bottle", "traffic_light", "kite"))


@pytest.mark.unit
def test_a_kind_s_own_rules_win_over_its_category_and_null_follows_it_again() -> None:
    rules = _rules({"categories": {"animal": {"sound": True}}, "kinds": {"cat": OWN_CAT, "potted_plant": {
        "ignore": False, "popup": True, "sound": False, "send": False}}})
    assert rules["dog"]["sound"] and rules["cow"]["sound"]  # the category changed
    assert rules["cat"] == OWN_CAT
    assert not rules["potted_plant"]["ignore"] and rules["potted_plant"]["popup"] and rules["chair"]["ignore"]

    before = live_settings._merged_thing_alerts(None, {"kinds": {"cat": OWN_CAT}})
    after = live_settings._merged_thing_alerts(before, {"categories": {"vehicle": {"ignore": True}}, "kinds": {"cat": None}})
    assert after == {"categories": {"vehicle": {**live_settings.DEFAULT_THING_ALERTS["vehicle"], "ignore": True}}, "kinds": {}}
    shown = live_settings.thing_alerts({"thing_alerts": after})
    assert shown["kinds"] == {} and shown["categories"]["vehicle"]["ignore"] and not shown["categories"]["animal"]["ignore"]


@pytest.mark.unit
def test_wrong_rules_of_things_are_refused() -> None:
    for bad in ([], {"people": {}}, {"categories": []}, {"categories": {"plants": {"ignore": True}}},
                {"categories": {"animal": {"ignore": "yes"}}}, {"categories": {"animal": {"email": True}}},
                {"kinds": {"unicorn": None}}, {"kinds": {"cat": {"ignore": True}}},  # a kind gives all four
                {"kinds": {"cat": {**OWN_CAT, "email": False}}}):
        with pytest.raises(live_settings.InvalidSetting):
            live_settings.validate({"thing_alerts": bad})


@pytest.mark.unit
def test_a_visit_is_alerted_by_its_people_or_its_things() -> None:
    rules = _rules({"kinds": {"cat": OWN_CAT}})
    people = {"staff": {"popup": False, "sound": False, "send": False}, "vip": {"popup": True, "sound": True, "send": True}}

    def decide(found: list[str], *kinds: str) -> dict[str, bool]:
        return live_settings.decide(found, people, [{"kind": kind} for kind in kinds], rules)

    assert decide([], "dog") == {"popup": True, "sound": False, "send": True}  # a stray dog at night
    assert decide([], "car") == {"popup": False, "sound": False, "send": True}  # kept: tagged and sent, no pop-up
    assert decide(["staff"], "dog") == {"popup": True, "sound": False, "send": True}  # the dog asks, staff do not
    assert decide(["staff"], "car") == {"popup": False, "sound": False, "send": True}
    assert decide(["staff"], "cat", "chair") == {"popup": False, "sound": False, "send": False}  # ignored: nothing
    assert decide(["vip"], "car")["sound"]
    # Nobody and nothing left (only ignored things, or unclear faces): sent as before, without a pop-up.
    assert decide([], "cat", "chair") == decide([]) == {"popup": False, "sound": False, "send": True}
    assert [t["kind"] for t in live_settings.alerting_things([{"kind": "dog"}, {"kind": "car"}, {"kind": "cat"}], rules, "popup")] == ["dog"]
    assert live_settings.ignored({"kind": "cat"}, rules) and not live_settings.ignored({"kind": "unicorn"}, rules)


@pytest.mark.unit
def test_the_rules_are_read_with_the_other_settings_at_most_every_few_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int] = []

    def stored(session: Any) -> dict[str, Any]:
        reads.append(1)
        return {"thing_alerts": {"kinds": {"cat": OWN_CAT}}}

    monkeypatch.setattr(live_settings, "stored", stored)
    assert live_settings.cached_thing_rules(contextlib.nullcontext)["cat"]["ignore"]
    assert not live_settings.cached_thing_rules(contextlib.nullcontext)["dog"]["ignore"]
    assert len(reads) == 1


@pytest.mark.unit
def test_the_live_view_does_not_show_ignored_kinds(monkeypatch: pytest.MonkeyPatch) -> None:
    from fr_ingest import dashboard

    monkeypatch.setattr(dashboard, "_faces_in", lambda photo, settings: ([], "m"))
    monkeypatch.setattr(dashboard, "match_faces", lambda session, faces, **kw: [])
    monkeypatch.setattr(dashboard, "session_scope", contextlib.nullcontext)
    monkeypatch.setattr(live_settings, "hidden_people", lambda session: set())
    monkeypatch.setattr(dashboard, "get_detector", lambda settings: DeterministicDetector())
    monkeypatch.setattr(live_settings, "cached_thing_rules", lambda open_session: _rules({"kinds": {"cat": OWN_CAT}}))
    settings = type("S", (), {"match_min_similarity": 0.5})()
    answer = dashboard._recognise(b"\xff\xd8 FR-THINGS:dog,cat,chair,car; \xff\xd9", settings)  # type: ignore[arg-type]
    assert [t["kind"] for t in answer["things"]] == ["dog", "car"]


class _S3:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def get_object(self, **_kwargs: Any) -> dict[str, Any]:
        return {"Body": MagicMock(read=lambda: self.body)}


def _settings() -> AppSettings:
    return AppSettings(
        DATABASE_URL="postgresql+psycopg://app:app@localhost:5432/app", REDIS_URL="redis://localhost:6379/0",
        KAFKA_BROKERS="localhost:19092", S3_ENDPOINT="http://localhost:9000", S3_ACCESS_KEY="k", S3_SECRET_KEY="s",
        S3_BUCKET_RAW="raw", S3_BUCKET_CROPS="crops", S3_BUCKET_EVENTS="events", S3_BUCKET_MODELS="models",
        AUTH_MODE="disabled",
    )


@pytest.mark.unit
def test_the_worker_saves_and_reports_no_ignored_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    audits: list[dict[str, Any]] = []
    events: list[list[dict[str, Any]]] = []

    @contextmanager
    def scope():
        yield MagicMock()

    monkeypatch.setattr(db, "session_scope", scope)
    monkeypatch.setattr(db, "already_succeeded", lambda *_a, **_k: False)
    monkeypatch.setattr(db, "write_audit", lambda _s, **kwargs: audits.append(kwargs))
    monkeypatch.setattr(live_settings, "effective", lambda settings, open_session: settings)
    monkeypatch.setattr(live_settings, "cached_thing_rules", lambda open_session: _rules({"kinds": {"cat": OWN_CAT}}))

    def persist(_session: Any, incoming: Any, *, things: list[dict[str, Any]]) -> tuple[uuid.UUID, bool]:
        events.append(things)
        return uuid.uuid4(), True

    monkeypatch.setattr("fr_worker.worker.persist_thing_event", persist)
    monkeypatch.setattr("fr_worker.worker._dispatch_notification", lambda *_a, **_k: None)
    embedder = MagicMock(model_name="deterministic-v1")
    embedder.embed_all.side_effect = FaceNotFoundError("no face")
    voter = TemporalVoter(InMemoryVotingStore(), window_size=5, window_seconds=60, min_matches=3, cooldown_seconds=60)
    things = ThingVoter(InMemoryVotingStore(prefix=THINGS), window_size=5, window_seconds=30, min_frames=2,
                        quiet_seconds=300)
    for n in (1, 2):
        incoming = FrameIncomingMessage(request_id=f"r{n}", device_id="d", camera_name="Porch",
                                        timestamp_ms=1_710_000_000_000 + n * 1000, s3_key=f"raw/{n}.jpg")
        process_incoming(incoming, settings=_settings(), s3=_S3(b"\xff\xd8 FR-THINGS:dog,cat,chair; \xff\xd9"),
                         embedder=embedder, voter=voter, visit_store=InMemoryVisitStore(),
                         detector=DeterministicDetector(), thing_voter=things)
    assert [[row["kind"] for row in rows] for rows in events] == [["dog"]]  # the cat and the chair: not reported
    saved = [a for a in audits if a["detail_json"].get("no_face")]
    assert all([t["kind"] for t in a["detail_json"]["things"]] == ["dog"] for a in saved) and saved  # nor saved


@pytest.mark.unit
def test_a_reference_photo_of_somebody_else_is_pointed_out() -> None:
    from fr_ingest.dashboard_people import _flag_other_people

    def face(*vector: float) -> Any:
        return type("Face", (), {"embedding": list(vector)})()

    same, alike, other = face(1, 0, 0), face(0.95, 0.31, 0), face(0, 1, 0)
    person: dict[str, Any] = {"photos": []}
    entries = [{"file": name, "used": True, "problem": None} for name in ("a.jpg", "b.jpg", "c.jpg")]
    _flag_other_people([(person, same, entries[0]), (person, alike, entries[1]), (person, other, entries[2])], 0.5)
    assert [e["problem"] for e in entries[:2]] == [None, None]
    assert "check it is the same person" in entries[2]["problem"] and entries[2]["used"]
    alone = {"file": "x.jpg", "used": True, "problem": "2 faces in it; the largest was used"}
    _flag_other_people([({"photos": []}, other, alone)], 0.5)  # one photo: nothing to compare with
    assert alone["problem"] == "2 faces in it; the largest was used"
