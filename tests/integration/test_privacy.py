"""Deleting people and old photos, and keeping devices apart, against the real stack."""

from __future__ import annotations

import json
import threading
import time
import uuid

import jwt
import pytest
import redis
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, text

from fr_core.db.models import Identity
from fr_core import live_settings
from fr_core.embeddings import erasure
from fr_core.embeddings.erasure import ERASED_NAME
from fr_core.embeddings.ledger import read_removals
from fr_core.embeddings.registration import RegistrationConflict, add_photo
from fr_core.retention import apply_frame_retention
from fr_core.settings import get_settings
from fr_core.visit.aggregate import build_visit_store
from fr_ingest.app import create_app
from fr_ingest.deps import get_app_settings, get_s3_client_cached, reset_cached_clients_for_tests
from fr_worker import worker
from fr_worker.db import session_scope
from test_group_pipeline import GroupEmbedder, door  # noqa: F401  (door is a fixture)

HISTORY = ("events", "metadata_json"), ("notifications", "payload_json"), ("audit_log", "detail_json")


def _s3():
    settings = get_settings()
    return get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)


def _photos(device: str) -> set[str]:
    listed = _s3().list_objects_v2(Bucket=get_settings().s3_bucket_raw, Prefix=f"raw/{device}/")
    return {entry["Key"].rsplit("/", 1)[1].removesuffix(".jpg") for entry in listed.get("Contents", [])}


def _rows_with(needle: str) -> int:
    with create_engine(get_settings().database_url).connect() as conn:
        return sum(
            conn.scalar(text(f"SELECT count(*) FROM {table} WHERE {column}::text LIKE :n"), {"n": f"%{needle}%"})
            for table, column in HISTORY
        )


def _face_count(identity_id: str) -> int:
    with create_engine(get_settings().database_url).connect() as conn:
        return conn.scalar(text("SELECT count(*) FROM identity_embeddings WHERE identity_id = :i"), {"i": identity_id})


@pytest.mark.integration
def test_deleting_a_person_deletes_their_face_data(door) -> None:  # noqa: F811
    alice = door.register("alice")
    assert _face_count(alice) == 1
    door.see("alice")
    door.process()
    assert door.client.delete(f"/identities/{alice}").json()["display_name"].startswith("pytest-alice")
    assert _face_count(alice) == 0
    assert len(_photos(door.device)) == 1 and _rows_with(f"pytest-alice-{door.suffix}") > 0  # history stays
    seen = door.see("alice")
    door.process()
    assert door.result(seen)["match_status"] == "unknown"


@pytest.mark.integration
def test_erasing_a_person_removes_every_trace(door, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    alice, bob = door.register("alice"), door.register("bob")
    name = f"pytest-alice-{door.suffix}"
    votes = [door.see("zoe", "alice", "bob") for _ in range(3)]
    visit = [door.see("zoe", visit_id="v"), door.see("alice", "bob", visit_id="v")]
    visit.append(door.see("alice", "bob", visit_id="v", visit_end="true"))
    others = [door.see("bob") for _ in range(3)]
    still_open = door.see("alice", visit_id="open")
    door.process()
    assert door.visit("v")["summary"].count(name) == 1
    cameras = redis.from_url(get_settings().redis_url)
    assert any(alice in cameras.get(k).decode() for k in cameras.scan_iter("fr:camera:*"))
    assert _rows_with(name) > 0

    # The object store fails half-way: she is no longer recognised, and trying again finishes it.
    def fail(*_args: object) -> None:
        raise RuntimeError("storage down")

    with session_scope() as session:
        live_settings.set_groups(session, uuid.UUID(alice), ["blocked"])
    path = f"/identities/{alice}?erase=true"
    with monkeypatch.context() as broken:
        broken.setattr("fr_core.embeddings.erasure.delete_photos", fail)
        assert door.client.delete(path).status_code == 502
    assert _face_count(alice) == 0 and _rows_with(name) > 0
    response = door.client.delete(path)
    assert (response.status_code, response.json()["display_name"], response.json()["status"]) == (200, ERASED_NAME, "inactive")

    assert _rows_with(name) == 0
    with session_scope() as session:
        assert live_settings.groups_of(session, [alice]) == {alice: []}  # no "Blocked" next to "Erased person"
    assert _photos(door.device) == set(others)  # every frame with her, and the whole visit, is gone
    assert not any(name in cameras.get(k).decode() for k in cameras.scan_iter("fr:camera:*"))
    assert not any(alice in cameras.get(k).decode() for k in cameras.scan_iter("fr:visit:*"))
    assert all(cameras.ttl(k) > 0 for k in cameras.scan_iter("fr:[cv]*:*") if k != b"fr:visits:open")
    result = door.visit("v")
    assert (ERASED_NAME in result["summary"], f"pytest-bob-{door.suffix}" in result["summary"]) == (True, True)
    assert {p["display_name"] for p in result["identities"]} == {ERASED_NAME, f"pytest-bob-{door.suffix}"}
    assert door.result(votes[0])["faces"][2]["identity_id"] == bob

    # A visit that was still open saves its event later; it must not bring the name back.
    door.see("zoe", visit_id="open", visit_end="true")
    door.process()
    event = door.visit("open", request_id=still_open)
    assert (event["status"], event["summary"]) == ("finalized", "1 unknown at front")
    assert _rows_with(name) == 0
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id == uuid.UUID(alice)))


@pytest.mark.integration
def test_a_removal_counts_only_when_it_is_remembered_for_backups(door, tmp_path) -> None:  # noqa: F811
    alice = door.register("alice")
    ledger = tmp_path / "missing" / "people.jsonl"
    settings = get_settings().model_copy(update={"erasure_ledger_file": str(ledger)})
    door.client.app.dependency_overrides[get_app_settings] = lambda: settings
    assert door.client.delete(f"/identities/{uuid.uuid4()}").status_code == 404
    refused = door.client.delete(f"/identities/{alice}?erase=true")
    assert refused.status_code == 502 and "backup would bring them back" in refused.json()["detail"]
    assert _face_count(alice) == 0  # no longer recognised all the same
    ledger.parent.mkdir()
    assert door.client.delete(f"/identities/{alice}?erase=true").json()["display_name"] == ERASED_NAME
    assert read_removals(ledger) == {uuid.UUID(alice): True}
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id == uuid.UUID(alice)))


def _erase(door, identity_id: str, answers: list) -> threading.Thread:  # noqa: F811
    def send() -> None:
        answers.append(door.client.delete(f"/identities/{identity_id}?erase=true").status_code)

    thread = threading.Thread(target=send)
    thread.start()
    return thread


def _redis_mentions(needle: str) -> bool:
    client = redis.from_url(get_settings().redis_url, decode_responses=True)
    return any(needle in (client.get(k) or "") for k in client.scan_iter("fr:*") if client.type(k) == "string")


@pytest.mark.integration
@pytest.mark.parametrize("moment", ["_write_match", "_dispatch_notification"])
def test_erasing_waits_for_results_being_saved(door, monkeypatch: pytest.MonkeyPatch, moment: str) -> None:  # noqa: F811
    alice = door.register("alice")
    door.see("alice", visit_id="v")
    door.see("alice", visit_id="v", visit_end="true")
    for _ in range(3):
        door.see("alice")
    real, answers, threads = getattr(worker, moment), [], []

    def erase_meanwhile(*args, **kwargs):
        if not threads:
            threads.append(_erase(door, alice, answers))
            time.sleep(0.7)
            assert answers == []  # waiting for this transaction
        return real(*args, **kwargs)

    monkeypatch.setattr(worker, moment, erase_meanwhile)
    door.process()
    threads[0].join(30)
    assert answers == [200]
    name = f"pytest-alice-{door.suffix}"
    assert (_rows_with(name), _face_count(alice), _redis_mentions(name), _redis_mentions(alice)) == (0, 0, False, False)
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id == uuid.UUID(alice)))


@pytest.mark.integration
def test_quiet_visit_read_before_an_erasure_does_not_bring_the_name_back(door) -> None:  # noqa: F811
    alice = door.register("alice")
    first = door.see("alice", visit_id="quiet")
    door.see("alice", visit_id="quiet")
    door.process()
    settings = get_settings()
    store = build_visit_store(settings)
    visit = store.load(door.device, "quiet")
    answers: list[int] = []

    class ReadEarlier:
        save = staticmethod(store.save)

        def list_idle(self, _before: float) -> list:
            _erase(door, alice, answers).join(30)
            return [visit]

    assert worker.finalize_idle_visits(settings=settings, visit_store=ReadEarlier()) == 1
    name = f"pytest-alice-{door.suffix}"
    assert (answers, _rows_with(name), _redis_mentions(name)) == ([200], 0, False)
    assert door.visit("quiet", request_id=first)["summary"] == f"{ERASED_NAME} at front"
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id == uuid.UUID(alice)))


@pytest.mark.integration
def test_results_saved_while_the_history_is_searched_are_erased_too(door, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The history is searched before the lock; a result committed between the search and the lock still counts."""
    alice = door.register("alice")
    door.see("alice", visit_id="v")
    door.see("alice", visit_id="v", visit_end="true")
    door.process()
    name, late = f"pytest-alice-{door.suffix}", f"late-{door.suffix}"
    saving = create_engine(get_settings().database_url).connect()  # a camera result, not committed yet
    saving.execute(text(
        "INSERT INTO audit_log (request_id, stage, status, message, detail_json)"
        " SELECT :late, stage, status, message, detail_json FROM audit_log"
        " WHERE stage = 'stage5.match' AND detail_json::text LIKE :alice LIMIT 1"
    ), {"late": late, "alice": f"%{alice}%"})
    saving.execute(text(
        "INSERT INTO events (id, request_id, device_id, camera_name, observed_at, event_type, recognition_status,"
        " matched_identity_id, confidence, raw_s3_key, location, quality_hints, metadata_json)"
        " SELECT gen_random_uuid(), :late, device_id, camera_name, observed_at, event_type, recognition_status,"
        " matched_identity_id, confidence, raw_s3_key, location, quality_hints, metadata_json FROM events"
        " WHERE metadata_json::text LIKE :alice LIMIT 1"
    ), {"late": late, "alice": f"%{alice}%"})
    real = erasure.lock_history_for_erasing

    def commit_first(session) -> None:
        saving.commit()  # after the search, before the lock
        real(session)

    monkeypatch.setattr(erasure, "lock_history_for_erasing", commit_first)
    assert door.client.delete(f"/identities/{alice}?erase=true").status_code == 200
    saving.close()
    with create_engine(get_settings().database_url).connect() as conn:
        assert conn.scalar(text(
            "SELECT (SELECT count(*) FROM audit_log WHERE request_id = :late)"
            " + (SELECT count(*) FROM events WHERE request_id = :late)"
        ), {"late": late}) == 2
    assert _rows_with(name) == 0
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id == uuid.UUID(alice)))


@pytest.mark.integration
def test_people_erased_at_the_same_time_all_stay_erased(door) -> None:  # noqa: F811
    names = ("alice", "bob", "carol")
    people = {name: door.register(name) for name in names}
    for i in range(6):
        for last in ("", "true"):
            door.see(*names, visit_id=f"v{i}", visit_end=last or "false")
    door.process()
    answers: list[int] = []
    for thread in [_erase(door, person, answers) for person in people.values()]:
        thread.join(60)
    assert answers == [200] * 3
    assert [_rows_with(f"pytest-{name}-{door.suffix}") for name in names] == [0, 0, 0]
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id.in_([uuid.UUID(p) for p in people.values()])))


@pytest.mark.integration
def test_a_photo_added_during_deletion_does_not_survive(door) -> None:  # noqa: F811
    alice = door.register("alice")

    def add(session) -> None:
        add_photo(
            session, identity_id=uuid.UUID(alice), vector=GroupEmbedder().embed(b"other"),
            model_name="deterministic-v1", min_similarity=0.9, max_photos=10, allow_mismatch=True,
        )

    answers: list[int] = []
    with session_scope() as session:
        add(session)
        thread = _erase(door, alice, answers)
        time.sleep(0.5)
        assert answers == []
    thread.join(30)
    assert (answers, _face_count(alice)) == ([200], 0)
    with pytest.raises(RegistrationConflict, match="inactive"), session_scope() as session:
        add(session)
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id == uuid.UUID(alice)))


@pytest.mark.integration
def test_erasing_leaves_other_peoples_records_alone(door) -> None:  # noqa: F811
    alice, bob = door.register("alice"), door.register("bob")
    for _ in range(6):
        door.see("bob", visit_id="bobs")
    mistaken = door.see("alice", visit_id="bobs", visit_end="true")  # one frame: only "possibly" her
    for _ in range(3):
        door.see("alice", "bob")
    door.see("bob", visit_id="open")
    door.see("alice", visit_id="open")
    door.process()
    assert [p["identity_id"] for p in door.visit("bobs")["possible_identities"]] == [alice]
    bobs_events = [e for e in door.events() if e[0] == bob]
    photos = _photos(door.device)
    answers: list[int] = []
    _erase(door, alice, answers).join(30)
    assert answers == [200]
    # Only frames that matched her are gone; six of Bob's visit and one of the open one remain.
    assert len(photos) == 12 and len(_photos(door.device)) == 7 and mistaken not in _photos(door.device)
    for _ in range(3):
        door.see("bob")  # still on cooldown, so nothing new is reported
    door.see("bob", visit_id="open", visit_end="true")
    door.process()
    assert len([e for e in door.events() if e[0] == bob]) == len(bobs_events) + 1  # the open visit
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.id == uuid.UUID(alice)))


@pytest.mark.integration
def test_photo_expiry_is_set_in_the_object_store(stack) -> None:
    suffix, settings = stack
    s3, bucket = _s3(), f"pytest-{suffix}"
    settings = settings.model_copy(update={"s3_bucket_raw": bucket})
    s3.create_bucket(Bucket=bucket)
    try:
        other = {"ID": "other", "Status": "Enabled", "Filter": {"Prefix": "tmp/"}, "Expiration": {"Days": 1}}
        apply_frame_retention(s3, settings)
        assert [r["Expiration"]["Days"] for r in s3.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]] == [30]
        s3.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={"Rules": [other]})
        for days, expected in ((7, {"other": 1, "fr-delete-old-frames": 7}), (0, {"other": 1})):
            apply_frame_retention(s3, settings.model_copy(update={"frame_retention_days": days}))
            rules = s3.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]
            assert {r["ID"]: r["Expiration"]["Days"] for r in rules} == expected
    finally:
        s3.delete_bucket(Bucket=bucket)


@pytest.mark.integration
def test_signed_in_devices_cannot_read_each_others_results(door, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    request_id, empty = door.see("zoe"), door.see()
    door.see("zoe", visit_id="v", visit_end="true")
    door.process()
    broken = door.see("zoe")
    _s3().delete_objects(
        Bucket=get_settings().s3_bucket_raw,
        Delete={"Objects": [{"Key": e["Key"]} for e in _s3().list_objects_v2(
            Bucket=get_settings().s3_bucket_raw, Prefix=f"raw/{door.device}/")["Contents"] if broken in e["Key"]]},
    )
    door.pending = 0
    worker.run(max_messages=1, group_id=f"pytest-{door.suffix}", idle_timeout_s=3)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    monkeypatch.setenv("AUTH_MODE", "required")
    monkeypatch.setenv("JWT_PUBLIC_KEY_PEM", pem)
    reset_cached_clients_for_tests()
    client = TestClient(create_app())

    def get(path: str, **claims: str):
        token = jwt.encode({"exp": time.time() + 60, **claims}, key, algorithm="RS256")
        return client.get(path, headers={"Authorization": f"Bearer {token}"}).json()

    for path, hidden in ((f"/ingest/result/{request_id}", "pending"), ("/ingest/visit/v", "pending")):
        field = "match_status" if "result" in path else "status"
        assert get(path, device_id=door.device)[field] != hidden
        assert get(path, device_id="other")[field] == hidden
    for frame, status in ((empty, "no_face"), (broken, "failed")):
        assert get(f"/ingest/result/{frame}", device_id=door.device)["match_status"] == status
        assert get(f"/ingest/result/{frame}", device_id="other")["match_status"] == "pending"
    assert get(f"/ingest/result/{request_id}", sub="operator")["match_status"] == "unknown"
    assert client.get(f"/ingest/result/{request_id}").status_code == 401
    assert client.get("/healthz").json() == {
        "status": "ok", "checks": dict.fromkeys(("database", "redis", "queue", "storage", "worker"), "ok"),
    }
    assert json.dumps(get("/ingest/visit/v", device_id="other")) == '{"visit_id": "v", "status": "pending"}'


@pytest.mark.integration
def test_old_audit_rows_are_deleted_in_batches_and_newer_ones_kept() -> None:
    """The audit log grows by about five rows a photo; rows older than the set days go, the rest stay."""
    import uuid as _uuid
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import delete, func, select

    from fr_core import retention
    from fr_core.db.models import AuditLog, AuditStatus
    from fr_worker.db import session_scope

    marker = f"pytest-audit-{_uuid.uuid4().hex[:8]}"
    now = datetime.now(UTC)
    with session_scope() as session:
        session.add_all([
            AuditLog(request_id=f"{marker}-old-{n}", stage="stage5.match", status=AuditStatus.SUCCEEDED,
                     created_at=now - timedelta(days=40)) for n in range(5)
        ] + [
            AuditLog(request_id=f"{marker}-new-{n}", stage="stage5.match", status=AuditStatus.SUCCEEDED,
                     created_at=now - timedelta(days=2)) for n in range(3)
        ])
    try:
        with session_scope() as session:
            # Some older rows of other tests may go too: only rows of this test are counted.
            while retention.delete_old_audit(session, days=31) == retention.BATCH:
                pass
        with session_scope() as session:
            left = session.scalars(select(AuditLog.request_id).where(AuditLog.request_id.like(f"{marker}%"))).all()
            assert sorted(left) == sorted(f"{marker}-new-{n}" for n in range(3))
            assert session.scalar(select(func.count()).select_from(AuditLog).where(
                AuditLog.created_at < now - timedelta(days=31))) == 0
    finally:
        with session_scope() as session:
            session.execute(delete(AuditLog).where(AuditLog.request_id.like(f"{marker}%")))
