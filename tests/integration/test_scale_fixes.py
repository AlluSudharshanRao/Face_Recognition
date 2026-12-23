"""What the load test with a million visits found, against the real database: the People page a page at a
time, old unknown faces deleted a batch at a time, and the database warmed up when a worker starts."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text

from fr_core import strangers
from fr_core.db.models import Event, EventFace, EventType, Identity, IdentityStatus, PersonConsent, RecognitionStatus
from fr_core.db.warm_up import RELATIONS, warm_up
from fr_core.settings import get_settings
from fr_ingest.app import create_app
from fr_ingest.deps import get_s3_client_cached
from fr_worker.db import session_scope

pytestmark = pytest.mark.integration


def _admin() -> dict[str, str]:
    token = (get_settings().admin_api_token or "").strip()
    return {"X-Admin-Token": token} if token else {}


def _event(identity_id: uuid.UUID | None, at: datetime, device: str) -> Event:
    return Event(
        request_id=f"{device}-{uuid.uuid4().hex}", device_id=device, camera_name="pytest", observed_at=at,
        event_type=EventType.FACE_RECOGNITION, raw_s3_key=f"raw/{device}/{uuid.uuid4().hex}.jpg",
        recognition_status=RecognitionStatus.MATCHED if identity_id else RecognitionStatus.UNKNOWN,
        matched_identity_id=identity_id, metadata_json={},
    )


def test_the_people_page_comes_a_page_at_a_time_and_is_searched_by_the_server() -> None:
    tag = f"pytest-page-{uuid.uuid4().hex[:8]}"
    names = [f"{tag} Carol", f"{tag} alice", f"{tag} Bob", f"{tag} 50%_off", f"{tag} 50 off"]
    seen_at = datetime.now(UTC) - timedelta(hours=1)
    with session_scope() as session:
        people = {name: Identity(display_name=name, status=IdentityStatus.ACTIVE) for name in names}
        session.add_all(people.values())
        session.flush()
        ids = {name: person.id for name, person in people.items()}
        session.add(PersonConsent(identity_id=ids[f"{tag} Bob"], action="given", method="written", recorded_by="pytest"))
        session.add_all([_event(ids[f"{tag} Bob"], seen_at, tag), _event(ids[f"{tag} Bob"], seen_at - timedelta(days=2), tag)])
    client = TestClient(create_app())
    try:
        def page(**params: object) -> tuple[list[dict], int]:
            answer = client.get("/dashboard/api/people", headers=_admin(), params=params)
            assert answer.status_code == 200, answer.text
            return answer.json(), int(answer.headers["x-total-count"])

        everybody, total = page(search=tag)
        assert total == 5 and [p["display_name"] for p in everybody] == sorted(names, key=str.lower)
        first, total = page(search=tag, limit=2)
        second, _ = page(search=tag, limit=2, offset=2)
        last, _ = page(search=tag, limit=2, offset=4)
        assert total == 5 and [len(first), len(second), len(last)] == [2, 2, 1]
        # A page has the same rows as the whole list: photos, visits and consent are counted for its people.
        assert first + second + last == everybody
        [bob] = [p for p in everybody if p["display_name"].endswith("Bob")]
        assert (bob["visits"], bob["consent"]["method"]) == (2, "written")
        assert bob["last_seen"] == seen_at.isoformat()
        # Searching ignores capitals; % and _ are letters like the others.
        assert [p["display_name"] for p in page(search=f"{tag} ALICE")[0]] == [f"{tag} alice"]
        assert [p["display_name"] for p in page(search=f"{tag} 50%_")[0]] == [f"{tag} 50%_off"]
        assert page(search=f"{tag} nobody", limit=10) == ([], 0)
        # Without a search or a page, everybody, as before.
        assert {p["identity_id"] for p in page()[0]} >= {str(i) for i in ids.values()}
        for wrong in ({"limit": 0}, {"limit": 501}, {"offset": -1}, {"search": "x" * 101}, {"search": "a\x00"}):
            assert client.get("/dashboard/api/people", headers=_admin(), params=wrong).status_code == 422, wrong
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == tag))
            session.execute(delete(Identity).where(Identity.id.in_(list(ids.values()))))


def test_old_unknown_faces_of_visits_that_stay_go_a_batch_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    device = f"pytest-faces-{uuid.uuid4().hex[:8]}"
    old = datetime.now(UTC) - timedelta(days=40)
    with session_scope() as session:
        person = Identity(display_name=device, status=IdentityStatus.ACTIVE)
        session.add(person)
        session.flush()
        visit = _event(person.id, old, device)  # somebody was recognised: the visit stays
        session.add(visit)
        session.flush()
        vector = [0.0] * 512
        vector[0] = 1.0
        session.add_all([EventFace(event_id=visit.id, identity_id=None, model_name="pytest", embedding=vector,
                                   created_at=old) for _ in range(5)])
        session.add(EventFace(event_id=visit.id, identity_id=person.id, model_name="pytest", embedding=vector, created_at=old))
        person_id, visit_id = person.id, visit.id

    def unknown_faces() -> int:
        with session_scope() as session:
            return session.scalar(select(text("count(*)")).select_from(EventFace).where(
                EventFace.event_id == visit_id, EventFace.identity_id.is_(None)))

    settings = get_settings()
    s3 = get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)
    monkeypatch.setattr(strangers, "FACE_BATCH", 2)
    try:
        rounds = []
        while True:
            with session_scope() as session:
                done = strangers.delete_old(session, days=30, s3=s3, bucket=settings.s3_bucket_raw)
            rounds.append(done["faces"])
            if not strangers.more_left(done):
                break
            assert len(rounds) < 50, "never finished"
        assert unknown_faces() == 0 and rounds[-1] < 2 and max(rounds) == 2
        with session_scope() as session:
            assert session.get(Event, visit_id) is not None  # the visit and the recognised face stay
            assert session.scalar(select(text("count(*)")).select_from(EventFace).where(EventFace.event_id == visit_id)) == 1
            # Found through the index of migration 0011, not by reading every face. This test's tables are
            # small, where reading all of them is cheaper; with a million visits it is not.
            session.execute(text("SET LOCAL enable_seqscan = off"))
            session.execute(text("SET LOCAL enable_sort = off"))
            plan = "\n".join(session.execute(text(
                "EXPLAIN SELECT id FROM event_faces WHERE identity_id IS NULL AND created_at < now() - interval '30 days'"
                " ORDER BY created_at LIMIT 2000")).scalars())
            assert "ix_event_faces_unknown_created_at" in plan, plan
            plan = "\n".join(session.execute(text(
                "EXPLAIN SELECT id FROM events WHERE recognition_status = 'unknown' AND observed_at < now() - interval"
                " '30 days' ORDER BY observed_at LIMIT 500")).scalars())
            assert "ix_events_unknown_observed_at" in plan, plan
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == device))
            session.execute(delete(Identity).where(Identity.id == person_id))


def test_a_starting_worker_warms_up_the_database() -> None:
    done = warm_up(session_scope)
    # Pages of 8 kB: a small test database can be well under 1 MB, but every index has some.
    assert done["warmed"] is True and done["pages"] > 0 and done["mb"] == round(done["pages"] * 8192 / 1e6)
    with session_scope() as session:
        # Every name on the list is one the schema has: a renamed index would silently not be warmed.
        missing = [name for name, _mode in RELATIONS
                   if session.scalar(text("SELECT to_regclass(:name)"), {"name": name}) is None]
    assert missing == []
    # A name the schema does not have is left out; a failure never stops the worker.
    assert warm_up(session_scope, (("no_such_index", "buffer"),))["warmed"] is True
    assert warm_up(session_scope, (("identities", "no such mode"),)) == {"warmed": False}
