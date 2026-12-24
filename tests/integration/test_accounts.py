"""Round C against the real database, queue, storage and worker: accounts and roles, the access record,
consent, search by photo, ZIP import, and deleting old unknown visitors."""

from __future__ import annotations

import io
import time
import uuid
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from fr_core import strangers
from fr_core.db.models import AccessLog, Event, EventFace, Identity, IdentityStatus, PersonConsent, User
from fr_core.embeddings import enroll_identity, get_embedder
from fr_core.settings import get_settings
from fr_ingest.app import create_app
from fr_ingest.deps import get_s3_client_cached
from fr_worker.db import session_scope
from fr_worker.worker import run as run_worker

FIRST = "First-pass-123"
OWN = "Own-pass-456789"


def _jpeg(seed: int, run: str = "") -> bytes:
    """A photo the stand-in model reads as one face; the run's own, so that no earlier run's people match."""
    return b"\xff\xd8" + run.encode() + bytes([seed % 256]) * 160 + b"\xff\xd9"


def _admin() -> dict[str, str]:
    token = (get_settings().admin_api_token or "").strip()
    return {"X-Admin-Token": token} if token else {}


def _work_off(request_id: str) -> None:
    group = f"pytest-accounts-{time.time_ns()}"
    assert run_worker(max_messages=1, group_id=group, auto_offset_reset="earliest", idle_timeout_s=25.0,
                      request_id_filter=request_id) == 1


def _signed_in(username: str) -> TestClient:
    """A browser of this person: signed in, with their own password chosen."""
    client = TestClient(create_app())
    first = client.post("/dashboard/api/sign-in", json={"username": username, "password": FIRST})
    assert first.status_code == 200, first.text
    assert first.json()["must_change_password"] is True
    cookie = first.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    # Nothing else is possible before a password of their own is chosen.
    assert client.get("/dashboard/api/people").status_code == 403
    changed = client.post("/dashboard/api/me/password", json={"current_password": FIRST, "new_password": OWN})
    assert changed.status_code == 200, changed.text
    assert client.get("/dashboard/api/me").json()["must_change_password"] is False
    return client


def _cleanup_accounts(prefix: str) -> None:
    with session_scope() as session:
        session.execute(delete(User).where(User.username.startswith(prefix)))
        session.execute(delete(AccessLog).where(AccessLog.actor.startswith(prefix)))


@pytest.mark.integration
def test_roles_decide_what_people_may_do_and_everything_is_recorded() -> None:
    suffix = uuid.uuid4().hex[:8]
    prefix = f"pytest-{suffix}"
    key = TestClient(create_app())
    try:
        ids = {}
        for role in ("viewer", "operator", "admin"):
            made = key.post("/dashboard/api/users", headers=_admin(), json={
                "username": f"{prefix}-{role}", "display_name": f"Test {role}", "role": role, "password": FIRST})
            assert made.status_code == 201, made.text
            ids[role] = made.json()["user_id"]
        refused = key.post("/dashboard/api/users", headers=_admin(), json={
            "username": f"{prefix}-x", "display_name": "x", "role": "viewer", "password": "short"})
        assert refused.status_code == 422 and "10 characters" in refused.json()["detail"]
        taken = key.post("/dashboard/api/users", headers=_admin(), json={
            "username": f"{prefix}-viewer", "display_name": "x", "role": "viewer", "password": FIRST})
        assert taken.status_code == 422

        # Nobody signed in, and wrong passwords.
        stranger = TestClient(create_app())
        assert stranger.get("/dashboard/api/people").status_code == 401
        wrong = stranger.post("/dashboard/api/sign-in", json={"username": f"{prefix}-viewer", "password": "nope-nope-nope"})
        assert wrong.status_code == 401 and wrong.json()["detail"] == "wrong user name or password"
        unknown = stranger.post("/dashboard/api/sign-in", json={"username": f"{prefix}-nobody", "password": FIRST})
        assert unknown.status_code == 401 and unknown.json()["detail"] == wrong.json()["detail"]

        viewer = _signed_in(f"{prefix}-viewer")
        assert viewer.get("/dashboard/api/me").json()["role"] == "viewer"
        assert viewer.get("/dashboard/api/people").status_code == 200
        assert viewer.get("/dashboard/api/events.csv").status_code == 403
        assert viewer.get("/dashboard/api/access-log").status_code == 403
        assert viewer.put("/dashboard/api/settings", json={"unknown_retention_days": 3}).status_code == 403
        assert viewer.post("/dashboard/api/search", files={"frame": ("a.jpg", _jpeg(1), "image/jpeg")}).status_code == 403
        assert viewer.delete(f"/identities/{uuid.uuid4()}").status_code == 403

        operator = _signed_in(f"{prefix}-operator")
        assert operator.get("/dashboard/api/events.csv").status_code == 200
        assert operator.put("/dashboard/api/settings", json={"unknown_retention_days": 3}).status_code == 403
        assert operator.delete(f"/identities/{uuid.uuid4()}").status_code == 403
        assert operator.get("/dashboard/api/users").status_code == 403

        admin = _signed_in(f"{prefix}-admin")
        assert admin.delete(f"/identities/{uuid.uuid4()}").status_code == 404  # allowed; nobody there
        assert any(u["username"] == f"{prefix}-viewer" for u in admin.get("/dashboard/api/users").json())

        # A new role applies at once: the browsers of that account have to sign in again.
        demoted = admin.patch(f"/dashboard/api/users/{ids['operator']}", json={"role": "viewer"})
        assert demoted.status_code == 200 and demoted.json()["role"] == "viewer"
        assert operator.get("/dashboard/api/people").status_code == 401
        # Switched off: cannot sign in any more.
        assert admin.patch(f"/dashboard/api/users/{ids['viewer']}", json={"active": False}).status_code == 200
        assert viewer.get("/dashboard/api/people").status_code == 401
        assert TestClient(create_app()).post(
            "/dashboard/api/sign-in", json={"username": f"{prefix}-viewer", "password": OWN}).status_code == 401
        # A forgotten password: a new first one, to be changed again.
        reset = admin.post(f"/dashboard/api/users/{ids['viewer']}/password", json={"password": FIRST})
        assert reset.status_code == 200 and reset.json()["must_change_password"] is True

        # The last administrator cannot be switched off or demoted.
        with session_scope() as session:
            others = session.query(User).filter(User.role == "admin", User.active, ~User.username.startswith(prefix)).count()
        if others == 0:
            last = admin.patch(f"/dashboard/api/users/{ids['admin']}", json={"active": False})
            assert last.status_code == 422 and "last administrator" in last.json()["detail"]

        signed_out = admin.post("/dashboard/api/sign-out")
        assert signed_out.status_code == 200
        assert admin.get("/dashboard/api/me").status_code == 401

        # The access record: who did what, refusals included, and never a password.
        log = key.get("/dashboard/api/access-log", headers=_admin(), params={"limit": 500}).json()
        mine = [row for row in log if row["actor"].startswith(prefix)]
        actions = {(row["actor"].rsplit("-", 1)[-1], row["action"], row["outcome"]) for row in mine}
        assert ("viewer", "sign in", "ok") in actions
        assert ("viewer", "sign in", "refused: wrong name or password") in actions
        assert ("viewer", "GET /dashboard/api/access-log", "refused: role") in actions
        assert ("operator", "GET /dashboard/api/events.csv", "ok") in actions
        assert ("admin", "PATCH /dashboard/api/users/{user_id}", "ok") in actions
        assert ("admin", "sign out", "ok") in actions
        created = [row for row in log if row["action"] == "POST /dashboard/api/users" and row["outcome"] == "ok"
                   and (row["detail"] or {}).get("username", "").startswith(prefix)]
        assert len(created) == 3 and all(row["actor"] == "access key" for row in created)
        assert FIRST not in str(log) and OWN not in str(log)
        only_changes = key.get("/dashboard/api/access-log", headers=_admin(), params={"changes_only": True, "limit": 500}).json()
        assert all(not row["action"].startswith("GET ") for row in only_changes)
    finally:
        _cleanup_accounts(prefix)
        with session_scope() as session:
            session.execute(delete(AccessLog).where(AccessLog.detail_json["username"].astext.startswith(prefix)))


@pytest.mark.integration
def test_zip_import_consent_and_search_by_photo() -> None:
    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    name_a, name_b = f"pytest-zip-{suffix} Asha", f"pytest-zip-{suffix} Bala"
    photo_a, photo_a2, photo_b = _jpeg(11, suffix), _jpeg(12, suffix), _jpeg(13, suffix)
    client = TestClient(create_app())
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(f"people/{name_a}/1.jpg", photo_a)
        z.writestr(f"people/{name_a}/2.jpg", photo_a2)
        z.writestr(f"people/{name_b}/b.jpg", photo_b)
        z.writestr(f"people/{name_b}/broken.jpg", b"not a photo")
        z.writestr("people/readme.txt", "hello")
        z.writestr("__MACOSX/people/._1.jpg", "junk")
    ids: list[str] = []
    device = f"pytest-search-{suffix}"
    try:
        refused = client.post("/dashboard/api/people/import", headers=_admin(), data={
            "consent_method": "written", "consent_confirmed": "false"},
            files={"archive": ("people.zip", archive.getvalue(), "application/zip")})
        assert refused.status_code == 422 and "consent" in refused.json()["detail"]
        assert client.post("/dashboard/api/people/import", headers=_admin(), data={
            "consent_method": "written", "consent_confirmed": "true"},
            files={"archive": ("people.zip", b"PK nothing", "application/zip")}).status_code == 422
        unknown_group = client.post("/dashboard/api/people/import", headers=_admin(), data={
            "consent_method": "written", "consent_confirmed": "true", "group": "g-nothere"},
            files={"archive": ("people.zip", archive.getvalue(), "application/zip")})
        assert unknown_group.status_code == 422 and "no group" in unknown_group.json()["detail"]

        done = client.post("/dashboard/api/people/import", headers=_admin(), data={
            "consent_method": "written", "consent_confirmed": "true", "group": "vip"},
            files={"archive": ("people.zip", archive.getvalue(), "application/zip")})
        assert done.status_code == 200, done.text
        answer = done.json()
        report = {entry["display_name"]: entry for entry in answer["people"]}
        assert set(report) == {name_a, name_b}
        # With the stand-in model a different photo is a different face: it is refused, not added to her.
        assert (report[name_a]["created"], report[name_a]["photos_added"]) == (True, 1)
        assert "does not look like the photos of" in report[name_a]["problems"][0]["problem"]
        assert report[name_b]["photos_added"] == 1 and report[name_b]["problems"][0]["file"].endswith("broken.jpg")
        assert answer["skipped"] == [{"file": "people/readme.txt", "reason": "not a JPEG or PNG photo"}]
        assert answer["totals"] == {"people": 2, "created": 2, "photos_added": 2, "problems": 3}
        ids = [report[name_a]["identity_id"], report[name_b]["identity_id"]]

        people = {p["display_name"]: p for p in client.get("/dashboard/api/people", headers=_admin()).json()}
        assert people[name_a]["group"] == "vip" and people[name_a]["photos"] == 1
        assert people[name_a]["consent"]["action"] == "given" and people[name_a]["consent"]["method"] == "written"
        assert people[name_a]["consent"]["recorded_by"] == "access key"

        # Importing the same ZIP again adds nothing twice, and says why.
        again = client.post("/dashboard/api/people/import", headers=_admin(), data={
            "consent_method": "written", "consent_confirmed": "true"},
            files={"archive": ("people.zip", archive.getvalue(), "application/zip")}).json()
        assert again["totals"]["created"] == 0

        # Search by photo: a camera sees Asha; her photo finds her, and the visit.
        sent = client.post("/ingest/frame", data={
            "device_id": device, "camera_name": "Search door", "timestamp_ms": int(time.time() * 1000),
            "visit_id": "v1", "visit_end": "true"}, files={"frame": ("p.jpg", io.BytesIO(photo_a), "image/jpeg")})
        assert sent.status_code == 202, sent.text
        _work_off(sent.json()["request_id"])
        found = client.post("/dashboard/api/search", headers=_admin(),
                            files={"frame": ("a.jpg", photo_a, "image/jpeg")})
        assert found.status_code == 200, found.text
        result = found.json()
        assert result["people"][0]["display_name"] == name_a and result["people"][0]["likely"] is True
        visits = [e for e in result["events"] if e["camera_name"] == "Search door"]
        assert visits and visits[0]["similarity"] >= settings.match_min_similarity and visits[0]["likely"]
        nothing = client.post("/dashboard/api/search", headers=_admin(),
                              files={"frame": ("x.png", b"not a png", "image/png")})
        assert nothing.status_code == 415

        # Consent: a record of what was agreed; withdrawing removes the person and their faces.
        consent = client.post(f"/dashboard/api/people/{ids[1]}/consent", headers=_admin(), json={"action": "given"})
        assert consent.status_code == 422
        withdrawn = client.post(f"/dashboard/api/people/{ids[0]}/consent", headers=_admin(),
                                json={"action": "withdrawn", "notes": f"asked at reception, {name_a}"})
        assert withdrawn.status_code == 201, withdrawn.text
        assert withdrawn.json()["removed"]["status"] == "inactive"
        record = client.get(f"/dashboard/api/people/{ids[0]}/consent", headers=_admin()).json()
        assert [e["action"] for e in record["entries"]] == ["withdrawn", "given"]
        assert all(e["notes"] is None or name_a not in e["notes"] for e in record["entries"])  # erased with them
        assert record["active"] is False
        with session_scope() as session:
            assert session.query(EventFace).filter(EventFace.identity_id == uuid.UUID(ids[0])).count() == 0
            assert session.get(Identity, uuid.UUID(ids[0])).display_name == "erased person"
        assert name_a not in {p["display_name"] for p in client.get("/dashboard/api/people", headers=_admin()).json()}
        missing = client.get("/dashboard/api/people/consent-missing", headers=_admin()).json()["missing"]
        assert isinstance(missing, int)
    finally:
        with session_scope() as session:
            ids = [str(i.id) for i in session.query(Identity).filter(Identity.display_name.startswith(f"pytest-zip-{suffix}"))]
        for identity_id in ids:
            client.delete(f"/identities/{identity_id}?erase=true", headers=_admin())
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == device))


@pytest.mark.integration
def test_old_unknown_visitors_are_deleted_with_their_photos() -> None:
    settings = get_settings()
    suffix = uuid.uuid4().hex[:8]
    device = f"pytest-strangers-{suffix}"
    s3 = get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)
    client = TestClient(create_app())
    known_photo = _jpeg(200, suffix)
    with session_scope() as session:
        known = enroll_identity(session, display_name=f"pytest-known-{suffix}", image_bytes=known_photo,
                                embedder=get_embedder(settings), model_name=settings.embedding_model_name)

    def visit(photo: bytes, visit_id: str) -> uuid.UUID:
        sent = client.post("/ingest/frame", data={
            "device_id": device, "camera_name": "Old door", "timestamp_ms": int(time.time() * 1000),
            "visit_id": visit_id, "visit_end": "true"}, files={"frame": ("p.jpg", io.BytesIO(photo), "image/jpeg")})
        assert sent.status_code == 202, sent.text
        _work_off(sent.json()["request_id"])
        with session_scope() as session:
            return session.query(Event).filter(Event.device_id == device, Event.metadata_json["visit_id"].astext == visit_id).one().id

    try:
        old_stranger, new_stranger, old_known = visit(_jpeg(201, suffix), "a"), visit(_jpeg(202, suffix), "b"), visit(known_photo, "c")
        with session_scope() as session:
            for event_id in (old_stranger, old_known):
                event = session.get(Event, event_id)
                event.observed_at = datetime.now(UTC) - timedelta(days=40)
            session.query(EventFace).filter(EventFace.event_id == old_stranger).update(
                {"created_at": datetime.now(UTC) - timedelta(days=40)})
            old_key = session.get(Event, old_stranger).raw_s3_key
            assert session.query(EventFace).filter(EventFace.event_id == old_stranger).count() >= 1
        assert s3.head_object(Bucket=settings.s3_bucket_raw, Key=old_key)

        with session_scope() as session:
            assert strangers.delete_old(session, days=0, s3=s3, bucket=settings.s3_bucket_raw)["events"] == 0
        with session_scope() as session:
            done = strangers.delete_old(session, days=30, s3=s3, bucket=settings.s3_bucket_raw)
        assert done["events"] >= 1 and done["photos"] >= 1
        with session_scope() as session:
            assert session.get(Event, old_stranger) is None
            assert session.get(Event, new_stranger) is not None  # too recent
            assert session.get(Event, old_known) is not None  # somebody was recognised
            assert session.query(EventFace).filter(EventFace.event_id == old_stranger).count() == 0
        with pytest.raises(Exception):
            s3.head_object(Bucket=settings.s3_bucket_raw, Key=old_key)

        # The setting: stored, limited, and given to the worker.
        changed = client.put("/dashboard/api/settings", headers=_admin(), json={"unknown_retention_days": 30})
        assert changed.status_code == 200 and changed.json()["unknown_retention_days"] == 30
        assert client.put("/dashboard/api/settings", headers=_admin(),
                          json={"unknown_retention_days": -1}).status_code == 422
    finally:
        client.delete("/dashboard/api/settings", headers=_admin())
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == device))
            session.execute(delete(PersonConsent).where(PersonConsent.identity_id == known))
        client.delete(f"/identities/{known}?erase=true", headers=_admin())
        with session_scope() as session:
            leftover = session.get(Identity, known)
            assert leftover is None or leftover.status == IdentityStatus.INACTIVE


@pytest.mark.integration
def test_the_first_administrator_is_added_on_the_command_line(monkeypatch: pytest.MonkeyPatch) -> None:
    from fr_ingest import accounts

    name = f"pytest-{uuid.uuid4().hex[:8]}-boss"
    answers = iter([FIRST, FIRST, FIRST, "different-one-1"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(answers))
    try:
        assert accounts.main(["add-admin", name, "--name", "The boss"]) == 0
        with session_scope() as session:
            user = session.query(User).filter(User.username == name).one()
            assert (user.role, user.must_change_password, user.display_name) == ("admin", True, "The boss")
        assert accounts.main(["add-admin", name]) == 1  # the two passwords differ: nothing changes
        client = TestClient(create_app())
        assert client.post("/dashboard/api/sign-in", json={"username": name, "password": FIRST}).status_code == 200
    finally:
        _cleanup_accounts(name)
        with session_scope() as session:
            session.execute(delete(AccessLog).where(AccessLog.target == f"username={name}"))
