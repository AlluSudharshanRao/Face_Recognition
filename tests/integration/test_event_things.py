"""Things and animals saved with events: the event's label, the event_things rows, and Activity's lists."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from fr_core.db.models import Event, EventThing, EventType, RecognitionStatus
from fr_core.detection.kinds import BY_KEY
from fr_core.schemas import FrameIncomingMessage
from fr_core.visit.aggregate import InMemoryVisitStore, record_frame_faces
from fr_ingest import history
from fr_worker.db import session_scope
from fr_worker.events import persist_thing_event, persist_visit_event


def _dog(confidence: float = 0.9) -> dict:
    return {"kind": "dog", "category": "animal", "confidence": confidence, "bbox": [0.0, 0.0, 50.0, 50.0]}


@pytest.mark.integration
def test_a_visit_with_only_a_dog_is_no_unknown_visitor_and_is_found_by_its_kind() -> None:
    device = f"pytest-things-{uuid.uuid4().hex[:8]}"
    store = InMemoryVisitStore()
    for n in range(3):
        visit = record_frame_faces(
            store, visit_id="v", device_id=device, camera_name="Porch", location=None, request_id=f"{device}-{n}",
            s3_key=f"raw/{n}.jpg", timestamp_ms=1_766_000_000_000 + n * 500, faces=[], ttl_seconds=60,
            things=[_dog(0.8 + n / 100), _dog(0.6) | {"bbox": [100.0, 0.0, 150.0, 50.0]}]
            + ([{"kind": "car", "category": "vehicle", "confidence": 0.7, "bbox": [0, 0, 9, 9]}] if n == 1 else []),
        )
    frame = FrameIncomingMessage(request_id=f"{device}-2", device_id=device, camera_name="Porch",
                                 timestamp_ms=1_766_000_001_000, s3_key="raw/2.jpg", visit_id="v")
    single = FrameIncomingMessage(request_id=f"{device}-single", device_id=device, camera_name="Gate",
                                  timestamp_ms=1_766_000_002_000, s3_key="raw/s.jpg")
    try:
        with session_scope() as session:
            event_id, created = persist_visit_event(session, frame, aggregate=visit)
            single_id, _ = persist_thing_event(session, single, things=[
                {"kind": "cow", "category": "animal", "most_at_once": 2, "frames": 1, "best_confidence": 0.8,
                 "best_frame": 0, "best_bbox": [0, 0, 1, 1], "first_ts_ms": 1, "last_ts_ms": 1},
            ])
            assert created
        with session_scope() as session:
            event = session.get(Event, event_id)
            assert event.recognition_status == RecognitionStatus.NO_FACE
            assert event.metadata_json["summary"] == "2 dogs and a car at Porch"
            assert [t["kind"] for t in event.metadata_json["things"]] == ["dog", "car"]
            assert len(event.metadata_json["thing_sightings"]["dog"]) == 3
            rows = session.execute(
                select(EventThing.event_id, EventThing.kind, EventThing.category, EventThing.most_at_once)
                .where(EventThing.event_id.in_([event_id, single_id])).order_by(EventThing.kind)
            ).all()
            assert [(r.event_id == event_id, r.kind, r.category, r.most_at_once) for r in rows] == [
                (True, "car", "vehicle", 1), (False, "cow", "animal", 2), (True, "dog", "animal", 2),
            ]
            cow = session.get(Event, single_id)
            assert (cow.event_type, cow.recognition_status) == (EventType.OBJECT_DETECTION, RecognitionStatus.NO_FACE)
            assert cow.metadata_json["summary"] == "2 cows at Gate"

            # Not among the unknown visitors, but in Activity with everyone.
            mine = Event.device_id == device
            strangers = set(session.scalars(history.event_ids(history.Filters(who="strangers")).where(mine)))
            everyone = set(session.scalars(history.event_ids(history.Filters()).where(mine)))
            assert strangers == set() and everyone == {event_id, single_id}

            # Activity's filter: any thing, a category, a kind; and the kinds seen, for its choices.
            def found(thing: str) -> set:
                return set(session.scalars(history.event_ids(history.Filters(thing=thing)).where(mine)))

            assert found("any") == found("animal") == {event_id, single_id}
            assert (found("dog"), found("cow"), found("vehicle"), found("cat")) == ({event_id}, {single_id}, {event_id}, set())
            seen = {row["kind"]: row for row in history.things_seen(session)}
            assert seen["dog"]["visits"] >= 1 and seen["dog"]["category_name"] == "Animals"
            assert list(seen).index("cow") < list(seen).index("car")  # animals first
            # The visit's own answer has each kind's times; the photo of a camera without visits has none.
            detail = history.get_event(session, event_id)[1]
            assert [(t["kind"], t["frames"]) for t in detail["things_seen"]] == [("dog", 3), ("car", 1)]
            assert [t["kind"] for t in detail["things"]] == ["dog", "car"]
            assert history.get_event(session, single_id)[1]["things_seen"] == []

            # Changing what the event says changes its rows.
            event.metadata_json = {**event.metadata_json, "things": [{"kind": "cat", "category": "animal"}]}
        with session_scope() as session:
            kinds = session.scalars(select(EventThing.kind).where(EventThing.event_id == event_id)).all()
            assert kinds == ["cat"]
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == device))
            assert not session.scalars(select(EventThing.event_id).where(EventThing.event_id == event_id)).all()


@pytest.mark.integration
def test_a_visit_with_an_unclear_face_and_a_dog_stays_an_unknown_visit() -> None:
    device = f"pytest-things-{uuid.uuid4().hex[:8]}"
    store = InMemoryVisitStore()
    visit = record_frame_faces(
        store, visit_id="v", device_id=device, camera_name="Porch", location=None, request_id=f"{device}-0",
        s3_key="raw/0.jpg", timestamp_ms=1_766_000_000_000, faces=[], ttl_seconds=60, things=[_dog()],
    )
    visit.unclear_face_sightings = 1
    frame = FrameIncomingMessage(request_id=f"{device}-0", device_id=device, camera_name="Porch",
                                 timestamp_ms=1_766_000_000_000, s3_key="raw/0.jpg", visit_id="v")
    try:
        with session_scope() as session:
            event_id, _ = persist_visit_event(session, frame, aggregate=visit)
        with session_scope() as session:
            assert session.get(Event, event_id).recognition_status == RecognitionStatus.UNKNOWN
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == device))


@pytest.mark.integration
def test_a_visit_in_which_nothing_was_recognised_is_kept_but_not_an_unknown_visit() -> None:
    """The camera's sensor fired, but no face and nothing the models know was seen: the wind, a chair."""
    device = f"pytest-things-{uuid.uuid4().hex[:8]}"
    store = InMemoryVisitStore()
    visit = record_frame_faces(
        store, visit_id="v", device_id=device, camera_name="Porch", location=None, request_id=f"{device}-0",
        s3_key="raw/0.jpg", timestamp_ms=1_766_000_000_000, faces=[], ttl_seconds=60,
    )
    frame = FrameIncomingMessage(request_id=f"{device}-0", device_id=device, camera_name="Porch",
                                 timestamp_ms=1_766_000_000_000, s3_key="raw/0.jpg", visit_id="v")
    try:
        with session_scope() as session:
            event_id, _ = persist_visit_event(session, frame, aggregate=visit)
        with session_scope() as session:
            event = session.get(Event, event_id)
            assert event.recognition_status == RecognitionStatus.NO_FACE
            assert event.metadata_json["summary"] == "Visit at Porch (no faces)"
            mine = Event.device_id == device
            assert not set(session.scalars(history.event_ids(history.Filters(who="strangers")).where(mine)))
            assert set(session.scalars(history.event_ids(history.Filters()).where(mine))) == {event_id}
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == device))


@pytest.mark.integration
def test_the_rules_of_things_decide_their_alerts_and_are_kept_with_the_settings() -> None:
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient

    from fr_core import live_settings
    from fr_core.db.models import AppSetting, Notification
    from fr_core.notifications import persist_and_dispatch_notification
    from fr_core.notifications.dispatcher import LogNotificationDispatcher
    from fr_core.settings import get_settings
    from fr_ingest.app import create_app

    settings = get_settings()
    token = (settings.admin_api_token or "").strip()
    admin = {"X-Admin-Token": token} if token else {}
    client = TestClient(create_app())
    camera = f"pytest-thing-rules-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        kept = session.get(AppSetting, "thing_alerts")
        before = kept.value if kept is not None else None

    def visit(minute: int, *kinds: str) -> uuid.UUID:
        with session_scope() as session:
            event = Event(request_id=f"{camera}-{minute}", device_id="pytest", camera_name=camera,
                          event_type=EventType.FACE_RECOGNITION, raw_s3_key="",
                          observed_at=datetime.now(UTC) - timedelta(minutes=60 - minute),
                          recognition_status=RecognitionStatus.NO_FACE,
                          metadata_json={"visit_id": f"{camera}-{minute}", "unknown_track_count": 0, "identities": [],
                                         "things": [{"kind": k, "category": BY_KEY[k].category, "most_at_once": 1}
                                                    for k in kinds]})
            session.add(event)
            session.flush()
            persist_and_dispatch_notification(session, event_id=event.id, settings=settings,
                                              dispatcher=LogNotificationDispatcher())
            return event.id

    def sent(event_id: uuid.UUID) -> str:
        with session_scope() as session:
            return session.query(Notification).filter(Notification.event_id == event_id).one().status.value

    started = client.get("/dashboard/api/alerts", headers=admin, params={"since": datetime.now(UTC).isoformat()}).json()["now"]
    try:
        answer = client.put("/dashboard/api/settings", headers=admin, json={"thing_alerts": {
            "categories": {"animal": {"popup": True, "sound": True, "send": True, "ignore": False},
                           "vehicle": {"send": False}},
            "kinds": {"cat": {"ignore": True, "popup": False, "sound": False, "send": False}}}})
        assert answer.status_code == 200, answer.text
        shown = answer.json()
        assert shown["thing_alerts"]["kinds"] == {"cat": {"ignore": True, "popup": False, "sound": False, "send": False}}
        assert shown["thing_alerts"]["categories"]["vehicle"] == {"ignore": False, "popup": False, "sound": False, "send": False}
        assert [c["key"] for c in shown["thing_catalogue"]][:3] == ["animal", "person", "vehicle"]
        assert sum(len(c["kinds"]) for c in shown["thing_catalogue"]) == 80
        assert client.put("/dashboard/api/settings", headers=admin, json={"thing_alerts": {"kinds": {"unicorn": None}}}).status_code == 422

        dog, car, cat = visit(1, "dog", "car"), visit(2, "car"), visit(3, "cat")
        assert (sent(dog), sent(car), sent(cat)) == ("sent", "suppressed", "sent")  # the cat: as an empty visit
        alerts = client.get("/dashboard/api/alerts", headers=admin, params={"since": started}).json()["alerts"]
        mine = [(uuid.UUID(a["event_id"]), a["alert_by"], a["sound"], [t["kind"] for t in a["thing_alerts"]])
                for a in alerts if a["camera_name"] == camera]
        assert mine == [(dog, "things", True, ["dog"])]

        # A kind back to its category: the cat pops up as the other animals do.
        client.put("/dashboard/api/settings", headers=admin, json={"thing_alerts": {"kinds": {"cat": None}}})
        alerts = client.get("/dashboard/api/alerts", headers=admin, params={"since": started}).json()["alerts"]
        assert [uuid.UUID(a["event_id"]) for a in alerts if a["camera_name"] == camera] == [cat, dog]
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.camera_name == camera))
            row = session.get(AppSetting, "thing_alerts")
            if before is None and row is not None:
                session.delete(row)
            elif row is not None:
                row.value = before
        live_settings.forget()
