"""The dashboard against the real database, queue, storage and worker."""

from __future__ import annotations

import io
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from fr_core.embeddings import enroll_identity, get_embedder
from fr_core.settings import get_settings
from fr_ingest.app import create_app
from fr_worker.db import session_scope
from fr_worker.worker import run as run_worker


def _jpeg(seed: int) -> bytes:
    return b"\xff\xd8" + bytes([seed % 256]) * 128 + b"\xff\xd9"


def _admin() -> dict[str, str]:
    token = (get_settings().admin_api_token or "").strip()
    return {"X-Admin-Token": token} if token else {}


def _work_off(request_id: str) -> None:
    group = f"pytest-dashboard-{time.time_ns()}"
    assert run_worker(max_messages=1, group_id=group, auto_offset_reset="earliest", idle_timeout_s=25.0,
                      request_id_filter=request_id) == 1


@pytest.mark.integration
def test_a_photo_tried_on_the_dashboard_is_recognised(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    photo = _jpeg(60 + int(suffix[:2], 16) % 60)
    with session_scope() as session:
        enroll_identity(session, display_name=f"pytest-dash-{suffix}", image_bytes=photo,
                        embedder=get_embedder(settings), model_name=settings.embedding_model_name)
    # No worker runs during the request, so the page has to ask again later.
    monkeypatch.setattr("fr_ingest.dashboard.PHOTO_WAIT_SECONDS", 0.3)
    client = TestClient(create_app())

    tried = client.post("/dashboard/api/photo", headers=_admin(), files={"frame": ("p.jpg", io.BytesIO(photo), "image/jpeg")})
    assert tried.status_code == 200, tried.text
    first = tried.json()
    assert first["match_status"] == "timeout" and first["timing_ms"]["recognition"] >= 300

    _work_off(first["request_id"])
    later = client.get(f"/dashboard/api/photo/{first['request_id']}", headers=_admin()).json()
    assert later["match_status"] == "matched" and later["display_name"] == f"pytest-dash-{suffix}"
    assert later["min_similarity"] == settings.match_min_similarity
    assert later["faces"][0]["bbox"]


@pytest.mark.integration
def test_the_history_shows_the_newest_visit_first() -> None:
    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    photo = _jpeg(130 + int(suffix[:2], 16) % 60)
    name = f"pytest-hist-{suffix}"
    with session_scope() as session:
        enroll_identity(session, display_name=name, image_bytes=photo,
                        embedder=get_embedder(settings), model_name=settings.embedding_model_name)
    client = TestClient(create_app())
    sent = client.post(
        "/ingest/frame",
        data={"device_id": f"dev-hist-{suffix}", "camera_name": "porch", "timestamp_ms": int(time.time() * 1000) + 60_000,
              "visit_id": "v1", "visit_end": "true"},
        files={"frame": ("p.jpg", io.BytesIO(photo), "image/jpeg")},
    )
    assert sent.status_code == 202, sent.text
    _work_off(sent.json()["request_id"])

    events = client.get("/dashboard/api/events?limit=5", headers=_admin()).json()
    newest = events[0]
    assert (newest["camera_name"], newest["kind"], newest["display_name"]) == ("porch", "visit", name)
    assert name in newest["summary"]
    times = [e["observed_at"] for e in events]
    assert times == sorted(times, reverse=True)


def _live(client: TestClient, photo: bytes) -> list[dict]:
    answer = client.post("/dashboard/api/live", headers=_admin(), files={"frame": ("l.jpg", io.BytesIO(photo), "image/jpeg")})
    assert answer.status_code == 200, answer.text
    assert answer.json()["timing_ms"]["total"] >= 0
    return answer.json()["faces"]


def _register(client: TestClient, photo: bytes, face: dict, **form: str):
    box = ",".join(str(x) for x in face["bbox"])
    return client.post("/dashboard/api/live/register", headers=_admin(), data={"box": box, **form},
                       files={"frame": ("l.jpg", io.BytesIO(photo), "image/jpeg")})


@pytest.mark.integration
def test_the_live_view_names_people_and_registers_a_clicked_face() -> None:
    from sqlalchemy import func, select

    from fr_core.db.models import AuditLog

    suffix = uuid.uuid4().hex[:8]
    known, new = _jpeg(130 + int(suffix[:2], 16) % 60), _jpeg(200 + int(suffix[2:4], 16) % 50)
    settings = get_settings()
    with session_scope() as session:
        enroll_identity(session, display_name=f"pytest-live-{suffix}", image_bytes=known,
                        embedder=get_embedder(settings), model_name=settings.embedding_model_name)
        written = session.scalar(select(func.count()).select_from(AuditLog))
    client = TestClient(create_app())

    [face] = _live(client, known)
    assert face["display_name"] == f"pytest-live-{suffix}" and face["similarity"] >= settings.match_min_similarity
    [stranger] = _live(client, new)
    assert not stranger["matched"]
    with session_scope() as session:  # nothing was kept
        assert session.scalar(select(func.count()).select_from(AuditLog)) == written

    made = _register(client, new, stranger, display_name=f"pytest-live-new-{suffix}")
    assert made.status_code == 200 and made.json()["created"], made.text
    assert _live(client, new)[0]["display_name"] == f"pytest-live-new-{suffix}"

    again = _register(client, new, stranger, display_name=f"pytest-live-other-{suffix}")
    assert again.status_code == 409 and "already registered" in again.text
    somebody_else = _register(client, new, stranger, identity_id=face["identity_id"])
    assert somebody_else.status_code == 409, somebody_else.text  # it is the new person's face
    more = _register(client, known, face, identity_id=face["identity_id"])
    assert more.status_code == 200 and more.json()["identity_id"] == face["identity_id"] and not more.json()["created"]
    gone = _register(client, known, {"bbox": [9000, 9000, 9100, 9100]}, display_name="x")
    assert gone.status_code == 422 and "not found in the picture" in gone.text

    for identity in (face["identity_id"], made.json()["identity_id"]):
        assert client.delete(f"/identities/{identity}", headers=_admin()).status_code == 200


def _picture() -> bytes:
    import cv2
    import numpy as np

    ok, encoded = cv2.imencode(".jpg", np.full((600, 900, 3), 128, np.uint8))
    assert ok
    return encoded.tobytes()


@pytest.mark.integration
def test_overview_activity_people_and_corrections_agree() -> None:
    from datetime import UTC, datetime, timedelta

    import cv2
    import numpy as np

    from fr_core.db.models import Event, EventType, RecognitionStatus
    from fr_ingest.deps import get_s3_client_cached

    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    s3 = get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)
    key = f"pytest/{suffix}.jpg"
    s3.put_object(Bucket=settings.s3_bucket_raw, Key=key, Body=_picture())
    # A day of its own, far in the past, so that other tests' events do not count.
    day = datetime(2001, 1, 1, tzinfo=UTC) + timedelta(days=int(suffix[:4], 16) % 3000)
    camera = f"pytest-cam-{suffix}"
    with session_scope() as session:
        person = enroll_identity(session, display_name=f"pytest-act-{suffix}", image_bytes=_jpeg(99),
                                 embedder=get_embedder(settings), model_name=settings.embedding_model_name)
        person_id = str(person)
        visit = Event(request_id=f"pytest-v-{suffix}", device_id="pytest", camera_name=camera, event_type=EventType.FACE_RECOGNITION,
                      observed_at=day + timedelta(hours=9, minutes=5), recognition_status=RecognitionStatus.MATCHED,
                      raw_s3_key=key, metadata_json={"visit_id": "v", "unknown_track_count": 0, "identities": [
                          {"identity_id": person_id, "display_name": f"pytest-act-{suffix}", "max_similarity": 0.97}]})
        stranger = Event(request_id=f"pytest-s-{suffix}", device_id="pytest", camera_name=camera, event_type=EventType.FACE_RECOGNITION,
                         observed_at=day + timedelta(hours=11), recognition_status=RecognitionStatus.UNKNOWN,
                         raw_s3_key=f"pytest/{suffix}-gone.jpg", metadata_json={"visit_id": "w", "unknown_track_count": 2})
        session.add_all([visit, stranger])
        session.flush()
        visit_id, stranger_id = str(visit.id), str(stranger.id)
    client = TestClient(create_app())

    def get(path: str, **params: str):
        answer = client.get(path, headers=_admin(), params=params)
        assert answer.status_code == 200, answer.text
        return answer.json()

    try:
        view = get("/dashboard/api/overview", since=day.isoformat(), hours="24")
        assert view["totals"] | {"people_registered": 0} == {
            "visits": 2, "known_visits": 1, "stranger_visits": 1, "strangers": 2, "people_seen": 1, "people_registered": 0}
        assert (view["hours"][9]["known"], view["hours"][11]["strangers"], sum(h["known"] for h in view["hours"])) == (1, 1, 1)

        assert [e["event_id"] for e in get("/dashboard/api/events", camera=camera)] == [stranger_id, visit_id]
        assert [e["event_id"] for e in get("/dashboard/api/events", camera=camera, who="strangers")] == [stranger_id]
        assert [e["event_id"] for e in get("/dashboard/api/events", identity_id=person_id)] == [visit_id]
        assert get("/dashboard/api/events", camera=camera, until=(day + timedelta(hours=10)).isoformat())[0]["event_id"] == visit_id
        assert camera in get("/dashboard/api/cameras")
        sheet = client.get("/dashboard/api/events.csv", headers=_admin(), params={"camera": camera}).text
        assert f"pytest-act-{suffix},0.97,0" in sheet and sheet.count("\n") == 3

        [mine] = [p for p in get("/dashboard/api/people") if p["identity_id"] == person_id]
        assert (mine["visits"], mine["photos"], mine["last_seen"]) == (1, 1, (day + timedelta(hours=9, minutes=5)).isoformat())

        # "Not this person": no longer seen there, until it is undone.
        wrong = client.put(f"/dashboard/api/events/{visit_id}/wrong/{person_id}", headers=_admin()).json()
        assert wrong["people"][0]["rejected"]
        assert [p["visits"] for p in get("/dashboard/api/people") if p["identity_id"] == person_id] == [0]
        assert get("/dashboard/api/overview", since=day.isoformat(), hours="24")["totals"]["people_seen"] == 0
        assert client.put(f"/dashboard/api/events/{visit_id}/wrong/{person_id}", headers=_admin()).status_code == 200  # twice is once
        assert not client.delete(f"/dashboard/api/events/{visit_id}/wrong/{person_id}", headers=_admin()).json()["people"][0]["rejected"]
        assert client.put(f"/dashboard/api/events/{stranger_id}/wrong/{person_id}", headers=_admin()).status_code == 422

        # Reviewed unknown visitors leave the list to review.
        assert client.put(f"/dashboard/api/events/{stranger_id}/done", headers=_admin()).json()["ignored"]
        assert get("/dashboard/api/events", camera=camera, who="strangers", new_only="true") == []
        client.delete(f"/dashboard/api/events/{stranger_id}/done", headers=_admin())
        assert len(get("/dashboard/api/events", camera=camera, who="strangers", new_only="true")) == 1

        # Photos: whole, small, and gone after the retention time.
        whole = client.get(f"/dashboard/api/events/{visit_id}/photo", headers=_admin())
        assert whole.headers["content-type"] == "image/jpeg" and whole.content == _picture()
        small = client.get(f"/dashboard/api/events/{visit_id}/photo?size=small", headers=_admin()).content
        assert cv2.imdecode(np.frombuffer(small, np.uint8), cv2.IMREAD_COLOR).shape[:2] == (320, 480)
        gone = client.get(f"/dashboard/api/events/{stranger_id}/photo", headers=_admin())
        assert gone.status_code == 404 and "kept" in gone.text
        assert client.get(f"/dashboard/api/events/{uuid.uuid4()}", headers=_admin()).status_code == 404
    finally:
        with session_scope() as session:
            for event in session.query(Event).filter(Event.camera_name == camera):
                session.delete(event)
        s3.delete_object(Bucket=settings.s3_bucket_raw, Key=key)
        client.delete(f"/identities/{person_id}", headers=_admin())


@pytest.mark.integration
def test_groups_decide_alerts_and_settings_apply_everywhere() -> None:
    from datetime import UTC, datetime, timedelta

    from fr_core import live_settings
    from fr_core.db.models import (
        AppSetting,
        Event,
        EventType,
        Identity,
        Notification,
        RecognitionStatus,
    )
    from fr_core.notifications import persist_and_dispatch_notification
    from fr_core.notifications.dispatcher import LogNotificationDispatcher
    from fr_ingest.deps import get_app_settings, get_s3_client_cached

    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    s3 = get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)
    client = TestClient(create_app())
    with session_scope() as session:
        before = {row.key: row.value for row in session.query(AppSetting)}
        person = str(enroll_identity(session, display_name=f"pytest-group-{suffix}", image_bytes=_jpeg(77),
                                     embedder=get_embedder(settings), model_name=settings.embedding_model_name))
    camera = f"pytest-alerts-{suffix}"

    def visit(minute: int, *, strangers: int = 0) -> str:
        with session_scope() as session:
            event = Event(request_id=f"pytest-{suffix}-{minute}", device_id="pytest", camera_name=camera,
                          event_type=EventType.FACE_RECOGNITION, raw_s3_key="",
                          observed_at=datetime.now(UTC) - timedelta(minutes=60 - minute),
                          recognition_status=RecognitionStatus.MATCHED,
                          metadata_json={"visit_id": str(minute), "unknown_track_count": strangers, "identities": [
                              {"identity_id": person, "display_name": f"pytest-group-{suffix}", "max_similarity": 0.9}]})
            session.add(event)
            session.flush()
            persist_and_dispatch_notification(session, event_id=event.id, settings=settings,
                                              dispatcher=LogNotificationDispatcher())
            return str(event.id)

    def sent(event_id: str) -> tuple[str, list[str]]:
        with session_scope() as session:
            note = session.query(Notification).filter(Notification.event_id == uuid.UUID(event_id)).one()
            return note.status.value, note.payload_json["categories"]

    def put(path: str, body: dict) -> dict:
        answer = client.put(path, headers=_admin(), json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    started = client.get("/dashboard/api/alerts", headers=_admin(), params={"since": datetime.now(UTC).isoformat()}).json()["now"]
    try:
        put("/dashboard/api/settings", {"alerts": live_settings.DEFAULT_ALERTS})
        plain = visit(1)
        assert sent(plain) == ("sent", ["known"])

        assert put(f"/dashboard/api/people/{person}/group", {"group": "blocked"})["group"] == "blocked"
        blocked = visit(2)
        assert sent(blocked) == ("sent", ["blocked"])

        put(f"/dashboard/api/people/{person}/group", {"group": "staff"})
        quiet = visit(3)
        assert sent(quiet) == ("suppressed", ["staff"])
        with_stranger = visit(4, strangers=1)
        assert sent(with_stranger) == ("sent", ["staff", "unknown"])  # the stranger is alerted

        # The pop-ups: only the blocked visit, with sound, still as blocked although they are staff now.
        alerts = client.get("/dashboard/api/alerts", headers=_admin(), params={"since": started}).json()["alerts"]
        mine = [(a["event_id"], a["categories"], a["sound"]) for a in alerts if a["camera_name"] == camera]
        assert mine == [(blocked, ["blocked"], True)]
        assert [p["group"] for p in alerts[0]["people"]] == ["staff"]  # their group now

        # A pop-up rule changed applies to the alerts still to be shown.
        put("/dashboard/api/settings", {"alerts": {"staff": {"popup": True}}})
        alerts = client.get("/dashboard/api/alerts", headers=_admin(), params={"since": started}).json()["alerts"]
        assert [a["event_id"] for a in alerts if a["camera_name"] == camera] == [with_stranger, quiet, blocked]

        rows = client.get("/dashboard/api/events", headers=_admin(), params={"camera": camera, "group": "staff"}).json()
        assert len(rows) == 4 and all(p["group"] == "staff" for r in rows for p in r["people"])
        assert client.get("/dashboard/api/events", headers=_admin(), params={"camera": camera, "group": "vip"}).json() == []
        [me] = [p for p in client.get("/dashboard/api/people", headers=_admin()).json() if p["identity_id"] == person]
        assert (me["group"], me["has_photo"]) == ("staff", False)

        # "Use the server's values" removes the changes instead of storing copies.
        assert client.delete("/dashboard/api/settings", headers=_admin()).json()["alerts"]["staff"]["popup"] is False
        with session_scope() as session:
            assert session.query(AppSetting).count() == 0

        # Strictness and photo retention: stored, read by every process, and given to the photo storage.
        changed = put("/dashboard/api/settings", {"match_min_similarity": 0.95, "frame_retention_days": 12})
        assert (changed["match_min_similarity"], changed["frame_retention_days"]) == (0.95, 12)
        live_settings.forget()
        assert get_app_settings().match_min_similarity == 0.95
        rules = s3.get_bucket_lifecycle_configuration(Bucket=settings.s3_bucket_raw)["Rules"]
        assert [r["Expiration"]["Days"] for r in rules if r["ID"] == "fr-delete-old-frames"] == [12]

        # The face photo is shown, and deleted with the person.
        key = f"people/{person}/face.jpg"
        s3.put_object(Bucket=settings.s3_bucket_raw, Key=key, Body=_picture())
        with session_scope() as session:
            session.get(Identity, uuid.UUID(person)).primary_s3_key = key
        shown = client.get(f"/dashboard/api/people/{person}/photo", headers=_admin())
        assert shown.status_code == 200 and shown.content == _picture()
        assert client.delete(f"/identities/{person}", headers=_admin()).status_code == 200
        with pytest.raises(Exception, match="Not Found|NoSuchKey|404"):
            s3.head_object(Bucket=settings.s3_bucket_raw, Key=key)
        with session_scope() as session:
            assert session.get(Identity, uuid.UUID(person)).primary_s3_key is None
        assert client.get(f"/dashboard/api/people/{person}/photo", headers=_admin()).status_code == 404
    finally:
        # Settings first, on their own: whatever else fails, no test value stays in force.
        with session_scope() as session:
            session.query(AppSetting).delete()
            for key, value in before.items():
                session.add(AppSetting(key=key, value=value))
        with session_scope() as session:
            for event in session.query(Event).filter(Event.camera_name == camera):
                session.query(Notification).filter(Notification.event_id == event.id).delete()
                session.delete(event)
        live_settings.forget()
        from fr_core.retention import apply_frame_retention

        apply_frame_retention(s3, get_app_settings())
        client.delete(f"/identities/{person}", headers=_admin())


@pytest.mark.integration
def test_the_overview_counts_in_the_database_as_the_rows_say() -> None:
    """The overview is counted by the database; it must agree with each row of Activity, also in unusual cases."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import delete

    from fr_core.db.models import (
        Event,
        EventType,
        Feedback,
        FeedbackType,
        Identity,
        RecognitionStatus,
    )
    from fr_ingest import history

    suffix = uuid.uuid4().hex[:8]
    day = datetime(2001, 6, 1, tzinfo=UTC) + timedelta(days=int(suffix[:4], 16) % 3000)
    camera = f"pytest-count-{suffix}"
    with session_scope() as session:
        people = [Identity(display_name=f"pytest-count-{suffix}-{n}") for n in range(3)]
        session.add_all(people)
        session.flush()
        a, b, c = (str(p.id) for p in people)

        def event(n: int, hour: int, status: RecognitionStatus, meta, matched=None) -> Event:
            return Event(request_id=f"pytest-count-{suffix}-{n}", device_id="pytest", camera_name=camera,
                         event_type=EventType.FACE_RECOGNITION, observed_at=day + timedelta(hours=hour, minutes=n),
                         recognition_status=status, raw_s3_key="", matched_identity_id=matched, metadata_json=meta)

        events = [
            event(1, 0, RecognitionStatus.MATCHED, {"visit_id": "v1", "unknown_track_count": 0,
                                                    "identities": [{"identity_id": a}, {"identity_id": b}]}),
            event(2, 0, RecognitionStatus.MATCHED, {"visit_id": "v2", "unknown_track_count": 3,
                                                    "identities": [{"identity_id": c}]}),  # known and strangers
            event(3, 5, RecognitionStatus.MATCHED, None, matched=people[0].id),  # an old single photo
            event(4, 5, RecognitionStatus.MATCHED, {"identities": "broken"}, matched=people[1].id),
            event(5, 6, RecognitionStatus.UNKNOWN, {}),  # a single photo of a stranger
            event(6, 6, RecognitionStatus.UNKNOWN, {"visit_id": "", "unknown_track_count": 4}),  # no visit: status counts
            event(7, 23, RecognitionStatus.MATCHED, {"visit_id": "v7", "identities": [{"identity_id": b}, {"x": 1}, "y"]}),
            event(8, 23, RecognitionStatus.MATCHED, {"visit_id": "v8", "identities": [{"identity_id": c}]}),  # rejected below
            event(9, 12, RecognitionStatus.MATCHED, {"visit_id": "v9", "identities": []}),  # nobody left
        ]
        session.add_all(events)
        session.flush()
        session.add(Feedback(event_id=events[7].id, identity_id=people[2].id, feedback_type=FeedbackType.REJECT_MATCH,
                             actor=history.ACTOR))
        session.add(Feedback(event_id=events[0].id, identity_id=people[1].id, feedback_type=FeedbackType.REJECT_MATCH,
                             actor="somebody else"))  # not the dashboard's: does not count
    try:
        with session_scope() as session:
            view = history.overview(session, day, 24)
            rows = history.list_events(session, history.Filters(camera=camera), limit=100)
        # What each row says, counted as the overview's rules say.
        want = {"visits": 0, "known_visits": 0, "stranger_visits": 0, "strangers": 0}
        hours = [{"known": 0, "strangers": 0} for _ in range(24)]
        seen: set[str] = set()
        for row in rows:
            hour = int((datetime.fromisoformat(row["observed_at"]) - day).total_seconds() // 3600)
            named = {p["identity_id"] for p in row["people"] if not p["rejected"]}
            want["visits"] += 1
            if row["strangers"]:
                want["stranger_visits"] += 1
                want["strangers"] += row["strangers"]
                hours[hour]["strangers"] += 1
            elif named:
                want["known_visits"] += 1
                hours[hour]["known"] += 1
            seen |= named
        assert len(rows) == 9
        assert {k: view["totals"][k] for k in want} == want == {"visits": 9, "known_visits": 4, "stranger_visits": 3, "strangers": 5}
        assert view["totals"]["people_seen"] == len(seen) == 3
        assert [{k: h[k] for k in ("known", "strangers")} for h in view["hours"]] == hours
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.camera_name == camera))
            session.execute(delete(Identity).where(Identity.display_name.like(f"pytest-count-{suffix}%")))


@pytest.mark.integration
def test_groups_can_be_added_moved_hidden_and_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import delete

    from fr_core import live_settings
    from fr_core.db.models import (
        Event,
        EventType,
        Identity,
        Notification,
        RecognitionStatus,
    )
    from fr_core.notifications import persist_and_dispatch_notification
    from fr_core.notifications.dispatcher import LogNotificationDispatcher

    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    client = TestClient(create_app())
    camera = f"pytest-groups-{suffix}"
    day = datetime(2031, 3, 4, tzinfo=UTC)  # a day of its own, for the overview's counts
    with session_scope() as session:
        asha, ravi = (str(enroll_identity(session, display_name=f"pytest-groups-{suffix}-{who}", image_bytes=_jpeg(seed),
                                          embedder=get_embedder(settings), model_name=settings.embedding_model_name))
                      for who, seed in (("asha", 31), ("ravi", 32)))

    def call(method: str, path: str, body: dict | None = None, status: int = 200) -> object:
        answer = client.request(method, path, headers=_admin(), json=body)
        assert answer.status_code == status, (path, answer.text)
        return answer.json()

    def visit(minute: int, *people: str, strangers: int = 0) -> str:
        with session_scope() as session:
            event = Event(request_id=f"pytest-{suffix}-{minute}", device_id="pytest", camera_name=camera,
                          event_type=EventType.FACE_RECOGNITION, raw_s3_key="", observed_at=day + timedelta(minutes=minute),
                          recognition_status=RecognitionStatus.MATCHED,
                          metadata_json={"visit_id": str(minute), "unknown_track_count": strangers, "identities": [
                              {"identity_id": p, "display_name": "x", "max_similarity": 0.9} for p in people]})
            session.add(event)
            session.flush()
            persist_and_dispatch_notification(session, event_id=event.id, settings=settings,
                                              dispatcher=LogNotificationDispatcher())
            return str(event.id)

    def sent(event_id: str) -> tuple[str, list[str]]:
        with session_scope() as session:
            note = session.query(Notification).filter(Notification.event_id == uuid.UUID(event_id)).one()
            return note.status.value, note.payload_json["categories"]

    def shown(**params: str) -> list[str]:
        rows = client.get("/dashboard/api/events", headers=_admin(), params={"camera": camera, **params}).json()
        return sorted(r["event_id"] for r in rows)

    def counted() -> dict:
        return call("GET", f"/dashboard/api/overview?since={day.isoformat().replace('+00:00', 'Z')}&hours=24")["totals"]

    made: list[str] = []
    try:
        groups = call("POST", "/dashboard/api/groups", {"name": f"  pytest Family {suffix} ", "popup": True}, status=201)
        family = groups[-1]
        assert (family["name"], family["popup"], family["send"], family["hidden"], family["members"]) == (
            f"pytest Family {suffix}", True, False, False, 0)
        made.append(family["key"])
        call("POST", "/dashboard/api/groups", {"name": f"PYTEST family {suffix}"}, status=422)  # the same name
        with monkeypatch.context() as racing:  # given twice at the same moment: both checks passed, the database refuses
            racing.setattr(live_settings, "_name_taken", lambda *args, **kwargs: False)
            assert "already" in call("POST", "/dashboard/api/groups", {"name": f"PYTEST family {suffix}"}, status=422)["detail"]
        ignored = call("POST", "/dashboard/api/groups", {"name": f"pytest Ignored {suffix}", "hidden": True}, status=201)[-1]
        made.append(ignored["key"])

        # Several groups; the first of them in the groups' order counts.
        answer = call("PUT", f"/dashboard/api/people/{asha}/groups", {"groups": [ignored["key"], family["key"]]})
        assert answer["groups"] == [family["key"], ignored["key"]] and answer["group"] == family["key"]
        call("PUT", f"/dashboard/api/people/{ravi}/groups", {"groups": ["nope"]}, status=422)
        # One group at a time keeps the others, even given twice.
        call("PUT", f"/dashboard/api/people/{ravi}/groups", {"groups": ["staff"]})
        assert call("PUT", f"/dashboard/api/people/{ravi}/groups/vip")["groups"] == ["vip", "staff"]
        assert call("PUT", f"/dashboard/api/people/{ravi}/groups/vip")["groups"] == ["vip", "staff"]
        call("PUT", f"/dashboard/api/people/{ravi}/groups/g-nothere", status=422)
        assert call("DELETE", f"/dashboard/api/people/{ravi}/groups/staff") == {
            "identity_id": ravi, "display_name": f"pytest-groups-{suffix}-ravi", "groups": ["vip"], "group": "vip"}
        assert call("DELETE", f"/dashboard/api/people/{ravi}/groups/vip")["groups"] == []
        call("DELETE", f"/dashboard/api/people/{uuid.uuid4()}/groups/vip", status=404)
        first = visit(1, asha)
        assert sent(first) == ("suppressed", [family["key"]])  # Family: a pop-up, nothing sent
        assert shown() == [first]  # also in a hidden group, but Family comes first: not hidden
        assert first in [a["event_id"] for a in call("GET", f"/dashboard/api/alerts?since={(datetime.now(UTC) - timedelta(minutes=1)).isoformat().replace('+00:00', 'Z')}")["alerts"]]

        # Ignored moved up, just after Blocked: it is Asha's first group now, and it is hidden.
        groups = call("PATCH", f"/dashboard/api/groups/{ignored['key']}", {"position": 1})
        assert [g["key"] for g in groups][:2] == ["blocked", ignored["key"]]
        assert [g["position"] for g in groups] == list(range(len(groups)))
        quiet = visit(2, asha)
        assert sent(quiet) == ("suppressed", [ignored["key"]])
        both = visit(3, asha, ravi)  # Ravi is in no group: the visit is shown and counted for him
        stranger = visit(4, asha, strangers=1)
        assert sent(stranger) == ("sent", [ignored["key"], "unknown"])
        made += [first, quiet, both, stranger]

        # Activity leaves out the visits of nobody but hidden people, unless asked for.
        assert shown() == sorted([both, stranger])
        assert shown(hidden="true") == sorted([first, quiet, both, stranger])
        assert shown(group=ignored["key"]) == sorted([first, quiet, both, stranger])
        assert shown(identity_id=asha) == sorted([first, quiet, both, stranger])
        totals = counted()
        assert (totals["visits"], totals["known_visits"], totals["stranger_visits"], totals["people_seen"]) == (2, 1, 1, 1)

        # Shown again: everything counts.
        call("PATCH", f"/dashboard/api/groups/{ignored['key']}", {"hidden": False, "name": f"pytest Quiet {suffix}"})
        assert shown() == sorted([first, quiet, both, stranger])
        totals = counted()
        assert (totals["visits"], totals["known_visits"], totals["people_seen"]) == (4, 3, 2)

        # The rules of a group are set with the others; "use the server's values" leaves a new group's alone.
        call("PUT", "/dashboard/api/settings", {"alerts": {family["key"]: {"send": True}, "known": {"popup": True}}})
        settings_now = call("GET", "/dashboard/api/settings")
        assert settings_now["alerts"][family["key"]] == {"popup": True, "sound": False, "send": True}
        assert settings_now["alerts"]["known"]["popup"] is True
        call("PUT", "/dashboard/api/settings", {"alerts": {"g-nothere": {"send": True}}}, status=422)
        reset = call("DELETE", "/dashboard/api/settings")
        assert reset["alerts"][family["key"]]["send"] is True and reset["alerts"]["known"]["popup"] is False

        # Wrong changes are refused, and change nothing.
        assert call("GET", "/dashboard/api/groups") == call("GET", "/dashboard/api/settings")["groups"]
        call("POST", "/dashboard/api/groups", {"name": "x", "popup": "yes"}, status=422)
        call("POST", "/dashboard/api/groups", {"name": "x", "colour": "red"}, status=422)
        call("PATCH", f"/dashboard/api/groups/{family['key']}", {"colour": "red"}, status=422)
        call("PATCH", f"/dashboard/api/groups/{family['key']}", {"name": "vip"}, status=422)  # VIP's, whatever the case
        call("DELETE", "/dashboard/api/groups/g-nothere", status=404)
        with session_scope() as session, pytest.raises(live_settings.InvalidSetting, match="no group"):
            live_settings.add_to_group(session, uuid.UUID(ravi), "g-nothere")

        # At most 50 groups.
        while len(groups := call("GET", "/dashboard/api/groups")) < live_settings.MAX_GROUPS:
            made.append(call("POST", "/dashboard/api/groups", {"name": f"pytest {suffix} {len(groups)}"}, status=201)[-1]["key"])
        refused = call("POST", "/dashboard/api/groups", {"name": f"pytest {suffix} one more"}, status=422)
        assert "at most 50" in refused["detail"]

        # Blocked stays first and cannot be deleted.
        call("PATCH", "/dashboard/api/groups/blocked", {"position": 2}, status=422)
        call("PATCH", f"/dashboard/api/groups/{family['key']}", {"position": 0}, status=422)
        call("DELETE", "/dashboard/api/groups/blocked", status=422)
        call("PATCH", "/dashboard/api/groups/blocked", {"hidden": True}, status=422)
        call("PATCH", "/dashboard/api/groups/g-nothere", {"name": "x"}, status=404)

        # Deleted: its people are left in their other groups, and alerts made with it lose it.
        groups = call("DELETE", f"/dashboard/api/groups/{ignored['key']}")
        made.remove(ignored["key"])
        assert ignored["key"] not in [g["key"] for g in groups]
        [me] = [p for p in call("GET", "/dashboard/api/people?search=" + f"pytest-groups-{suffix}-asha") if p["identity_id"] == asha]
        assert me["groups"] == [family["key"]]
    finally:
        with session_scope() as session:
            for event in session.query(Event).filter(Event.camera_name == camera):
                session.query(Notification).filter(Notification.event_id == event.id).delete()
                session.delete(event)
        for key in [m for m in made if m.startswith("g-")]:
            client.delete(f"/dashboard/api/groups/{key}", headers=_admin())
        for person in (asha, ravi):
            client.delete(f"/identities/{person}", headers=_admin())
        with session_scope() as session:
            session.execute(delete(Identity).where(Identity.display_name.like(f"pytest-groups-{suffix}%")))


@pytest.mark.integration
def test_people_can_be_shown_by_group_and_in_another_order() -> None:
    from datetime import UTC, datetime, timedelta

    from fr_core.db.models import Event, EventType, RecognitionStatus

    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    prefix = f"pytest-order-{suffix}"
    client = TestClient(create_app())
    ids: dict[str, str] = {}
    # Added in this order, so that each order puts them differently.
    for who, seed in (("bob", 41), ("cara", 42), ("anna", 43)):
        with session_scope() as session:
            ids[who] = str(enroll_identity(session, display_name=f"{prefix}-{who}", image_bytes=_jpeg(seed),
                                           embedder=get_embedder(settings), model_name=settings.embedding_model_name))
    day = datetime(2031, 5, 6, tzinfo=UTC)
    made: list[uuid.UUID] = []
    group = None

    def names(**params: str) -> tuple[list[str], int]:
        answer = client.get("/dashboard/api/people", headers=_admin(), params={"search": prefix, "limit": "10", **params})
        assert answer.status_code == 200, answer.text
        return [p["display_name"].rsplit("-", 1)[1] for p in answer.json()], int(answer.headers["X-Total-Count"])

    try:
        # Bob twice, early; Cara once, later; Anna never.
        for minute, who in ((1, "bob"), (2, "bob"), (30, "cara")):
            with session_scope() as session:
                event = Event(request_id=f"{prefix}-{minute}", device_id="pytest", camera_name=prefix,
                              event_type=EventType.FACE_RECOGNITION, raw_s3_key="", observed_at=day + timedelta(minutes=minute),
                              recognition_status=RecognitionStatus.MATCHED,
                              metadata_json={"visit_id": str(minute), "identities": [
                                  {"identity_id": ids[who], "display_name": who, "max_similarity": 0.9}]})
                session.add(event)
                session.flush()
                made.append(event.id)
        groups = client.post("/dashboard/api/groups", headers=_admin(), json={"name": f"pytest Order {suffix}"})
        assert groups.status_code == 201, groups.text
        group = groups.json()[-1]["key"]
        for who in ("anna", "cara"):
            assert client.put(f"/dashboard/api/people/{ids[who]}/groups/{group}", headers=_admin()).status_code == 200

        assert names() == (["anna", "bob", "cara"], 3)
        assert names(sort="recent") == (["cara", "bob", "anna"], 3)
        assert names(sort="visits") == (["bob", "cara", "anna"], 3)
        assert names(sort="added") == (["anna", "cara", "bob"], 3)
        assert names(group=group) == (["anna", "cara"], 2)
        assert names(group=group, sort="recent", limit="1") == (["cara"], 2)
        assert names(group="_none") == (["bob"], 1)
        for wrong in ({"sort": "age"}, {"group": "Not a key"}, {"group": "none!"}):
            assert client.get("/dashboard/api/people", headers=_admin(), params=wrong).status_code == 422, wrong
    finally:
        with session_scope() as session:
            for event_id in made:
                event = session.get(Event, event_id)
                if event is not None:
                    session.delete(event)
        if group:
            client.delete(f"/dashboard/api/groups/{group}", headers=_admin())


@pytest.mark.integration
def test_a_checked_photo_is_kept_in_activity_and_found_by_photo_with_the_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import delete, func, select

    from fr_core.db.models import Event

    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    name = f"pytest-kept-{suffix}"
    photo = _jpeg(70 + int(suffix[:2], 16) % 50)
    with session_scope() as session:
        identity = str(enroll_identity(session, display_name=name, image_bytes=photo, embedder=get_embedder(settings),
                                       model_name=settings.embedding_model_name))
    monkeypatch.setattr("fr_ingest.dashboard.PHOTO_WAIT_SECONDS", 0.3)
    client = TestClient(create_app())
    send = {"frame": ("p.jpg", io.BytesIO(photo), "image/jpeg")}

    def theirs(**params: str) -> list[dict]:
        answer = client.get("/dashboard/api/events", headers=_admin(), params={"identity_id": identity, **params})
        assert answer.status_code == 200, answer.text
        return answer.json()

    def search(**params: str) -> list[str]:
        answer = client.post("/dashboard/api/search", headers=_admin(), params=params,
                             files={"frame": ("s.jpg", io.BytesIO(photo), "image/jpeg")})
        assert answer.status_code == 200, answer.text
        return [e["event_id"] for e in answer.json()["events"]]

    try:
        # Not saved: recognised at once, and nothing is kept.
        tried = client.post("/dashboard/api/photo", headers=_admin(), data={"save": "false"}, files=send)
        assert tried.status_code == 200, tried.text
        assert tried.json()["saved"] is False and tried.json()["request_id"] is None
        assert tried.json()["match_status"] == "matched" and tried.json()["faces"][0]["display_name"] == name
        assert theirs() == []

        # Saved, as by default: a visit of one photo, in Activity under "Dashboard", as a photo check.
        kept = client.post("/dashboard/api/photo", headers=_admin(), files={"frame": ("p.jpg", io.BytesIO(photo), "image/jpeg")})
        assert kept.status_code == 200 and kept.json()["saved"] is True, kept.text
        _work_off(kept.json()["request_id"])
        done = client.get(f"/dashboard/api/photo/{kept.json()['request_id']}", headers=_admin()).json()
        assert done["match_status"] == "matched" and done["display_name"] == name
        [visit] = theirs()
        assert (visit["camera_name"], visit["source"], visit["kind"]) == ("Dashboard", "photo", "visit")
        assert theirs(source="photo") == [visit] and theirs(source="camera") == theirs(source="video") == []
        assert client.get("/dashboard/api/events", headers=_admin(), params={"source": "nothing"}).status_code == 422

        # Search by photo finds it; with Activity's filters, only where they allow.
        mine = visit["event_id"]
        assert mine in search() and mine in search(filtered="true", source="photo", identity_id=identity)
        assert mine not in search(filtered="true", source="camera")
        assert search(filtered="true", camera=f"Nowhere {suffix}") == []
        assert mine in search(source="camera")  # the filters count only when asked for

        # The person, for the head of their visits.
        person = client.get(f"/dashboard/api/people/{identity}", headers=_admin())
        assert person.status_code == 200, person.text
        assert (person.json()["display_name"], person.json()["visits"]) == (name, 1)
        assert person.json()["cameras"] == [{"camera": "Dashboard", "visits": 1}]
        assert client.get(f"/dashboard/api/people/{uuid.uuid4()}", headers=_admin()).status_code == 404
        assert client.get("/dashboard/api/people/consent-missing", headers=_admin()).status_code == 200
    finally:
        with session_scope() as session:
            ids = list(session.scalars(select(Event.id).where(
                Event.device_id == "dashboard", Event.metadata_json["identities"].astext.contains(identity))))
            if ids:
                session.execute(delete(Event).where(Event.id.in_(ids)))
            assert session.scalar(select(func.count()).select_from(Event).where(Event.id.in_(ids))) == 0
        assert client.delete(f"/identities/{identity}", headers=_admin()).status_code == 200


@pytest.mark.integration
def test_naming_an_unknown_visitor_names_their_visits(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import delete, select

    from fr_core.db.models import Event, EventFace

    suffix = uuid.uuid4().hex[:8]
    name = f"pytest-named-{suffix}"
    # The run's own photo, so that nobody from an earlier run looks like it.
    stranger = b"\xff\xd8" + f"named-{suffix}".encode() + bytes([77]) * 160 + b"\xff\xd9"
    monkeypatch.setattr("fr_ingest.dashboard.PHOTO_WAIT_SECONDS", 0.3)
    client = TestClient(create_app())
    events: list[str] = []
    identity = None

    def visit() -> str:
        sent = client.post("/dashboard/api/photo", headers=_admin(), files={"frame": ("s.jpg", io.BytesIO(stranger), "image/jpeg")})
        assert sent.status_code == 200, sent.text
        _work_off(sent.json()["request_id"])
        with session_scope() as session:
            [event_id] = session.scalars(select(Event.id).where(
                Event.metadata_json["request_ids"].astext.contains(sent.json()["request_id"])))
        events.append(str(event_id))
        return str(event_id)

    def event(event_id: str) -> dict:
        answer = client.get(f"/dashboard/api/events/{event_id}", headers=_admin())
        assert answer.status_code == 200, answer.text
        return answer.json()

    def strangers() -> set[str]:
        rows = client.get("/dashboard/api/events", headers=_admin(), params={"who": "strangers", "limit": "200"}).json()
        return {row["event_id"] for row in rows}

    try:
        first, second = visit(), visit()
        assert event(first)["strangers"] == 1 and {first, second} <= strangers()

        # Named from the first visit: that visit shows them, and the second is offered.
        named = client.post(f"/dashboard/api/events/{first}/register", headers=_admin(),
                            data={"box": "0,0,1,1", "display_name": name})
        assert named.status_code == 200, named.text
        answer = named.json()
        identity = answer["identity_id"]
        assert answer["created"] and answer["visit"] == {"event_id": first, "named": True, "track_id": "t1", "reason": None}
        offered = {row["event_id"]: row for row in answer["others"]}
        assert second in offered and first not in offered
        assert offered[second]["likely"] and offered[second]["track_id"] == "t1"
        assert answer["match_min_similarity"] == get_settings().match_min_similarity

        shown = event(first)
        assert shown["strangers"] == 0 and shown["recognition_status"] == "matched"
        assert [(p["display_name"], p["named"]) for p in shown["people"]] == [(name, True)]
        assert shown["summary"].startswith(name)
        assert first not in strangers() and second in strangers()
        with session_scope() as session:  # the face it kept is theirs now, for search by photo
            assert {str(f) for f in session.scalars(select(EventFace.identity_id).where(EventFace.event_id == first))} == {identity}

        # The second, as offered; asked again, nothing is named twice.
        body = {"visits": [{"event_id": second, "track_id": "t1"}]}
        done = client.post(f"/dashboard/api/people/{identity}/visits", headers=_admin(), json=body)
        assert done.status_code == 200 and done.json()["named"] == 1, done.text
        again = client.post(f"/dashboard/api/people/{identity}/visits", headers=_admin(), json=body).json()
        assert again["named"] == 0 and again["visits"][0]["reason"]
        assert second not in strangers()
        theirs = client.get("/dashboard/api/events", headers=_admin(), params={"identity_id": identity}).json()
        assert {row["event_id"] for row in theirs} == {first, second}
        assert client.get(f"/dashboard/api/people/{identity}", headers=_admin()).json()["visits"] == 2

        assert client.post(f"/dashboard/api/people/{uuid.uuid4()}/visits", headers=_admin(), json=body).status_code == 404
        assert client.post(f"/dashboard/api/people/{identity}/visits", headers=_admin(), json={"visits": []}).status_code == 422
    finally:
        with session_scope() as session:
            if events:
                session.execute(delete(Event).where(Event.id.in_([uuid.UUID(e) for e in events])))
        if identity:
            assert client.delete(f"/identities/{identity}", headers=_admin()).status_code == 200
