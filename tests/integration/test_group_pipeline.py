"""Groups of people through the real API, Kafka, worker, Redis and Postgres."""

from __future__ import annotations

import tempfile
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, text

from fr_core.db.models import AuditLog, Event, EventFace, Identity
from fr_core.embeddings.embedder import DeterministicEmbedder, FaceEmbedding, FaceNotFoundError
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import get_settings
from fr_core.voting.factory import build_voter
from fr_core.voting.types import SeenFace
from fr_ingest.app import create_app
from fr_ingest.deps import reset_cached_clients_for_tests
from fr_ingest.results import STAGE_FETCH
from fr_worker import worker
from fr_worker.db import session_scope


class GroupEmbedder(DeterministicEmbedder):
    """Reads a "photo" that lists the people in it, largest first: b"..[zoe,alice].."."""

    def embed_all(self, image_bytes: bytes, *, max_faces: int = 5) -> list[FaceEmbedding]:
        names = image_bytes.split(b"[")[1].split(b"]")[0].split(b",")
        faces = [
            FaceEmbedding(bbox=[i * 100, 0, i * 100 + 90 - i, 90], embedding=self.embed(name), quality=0.9)
            for i, name in enumerate(n for n in names if n)
        ]
        if not faces:
            raise FaceNotFoundError("nobody")
        return faces[:max_faces]


@pytest.fixture
def door(stack, monkeypatch: pytest.MonkeyPatch):
    suffix, settings = stack
    embedder = GroupEmbedder()
    monkeypatch.setattr(worker, "get_embedder", lambda _s: embedder)
    monkeypatch.setattr("fr_ingest.identities.get_embedder", lambda _s: embedder)
    monkeypatch.setenv("ADMIN_API_TOKEN", "test-admin")
    reset_cached_clients_for_tests()  # read the settings again
    http = TestClient(create_app(), headers={"X-Admin-Token": "test-admin"})

    class Door:
        client = http
        device = f"dev-{suffix}"
        clock = 1_710_000_000_000
        pending = 0

        def photo(self, *people: str) -> bytes:
            return b"\xff\xd8[" + ",".join(f"{p}-{suffix}" for p in people).encode() + b"]\xff\xd9"

        def register(self, name: str):
            response = self.client.post(
                "/identities/register", data={"display_name": f"pytest-{name}-{suffix}"},
                files={"frame": ("f.jpg", self.photo(name), "image/jpeg")},
            )
            assert response.status_code == 201, response.text
            return response.json()["identity_id"]

        def see(self, *people: str, **form: str) -> str:
            self.clock += 500
            response = self.client.post(
                "/ingest/frame",
                data={"device_id": self.device, "camera_name": "front", "timestamp_ms": self.clock, **form},
                files={"frame": ("f.jpg", self.photo(*people), "image/jpeg")},
            )
            assert response.status_code == 202, response.text
            self.pending += 1
            return response.json()["request_id"]

        def embedder(self, embedder) -> None:
            monkeypatch.setattr(worker, "get_embedder", lambda _s: embedder)

        def visit(self, visit_id: str, **params: str) -> dict:
            return self.client.get(f"/ingest/visit/{visit_id}", params={"device_id": self.device, **params}).json()

        def process(self) -> None:
            assert worker.run(max_messages=self.pending, group_id=f"pytest-{suffix}", idle_timeout_s=30) == self.pending
            self.pending = 0

        def result(self, request_id: str) -> dict:
            return self.client.get(f"/ingest/result/{request_id}").json()

        def events(self) -> list[tuple]:
            with create_engine(settings.database_url).connect() as conn:
                return conn.execute(
                    text(
                        "SELECT e.matched_identity_id::text, (e.metadata_json->>'people_count')::int, count(n.id), "
                        "min(n.payload_json->>'summary') FROM events e LEFT JOIN notifications n ON n.event_id = e.id "
                        "WHERE e.device_id = :d GROUP BY e.id ORDER BY e.created_at, 1"
                    ),
                    {"d": self.device},
                ).all()

    result = Door()
    result.suffix = suffix
    yield result
    with session_scope() as session:
        session.execute(delete(Identity).where(Identity.display_name.like(f"pytest-%-{suffix}")))


@pytest.mark.integration
def test_group_photo_reports_each_person_once(door) -> None:
    alice, bob = door.register("alice"), door.register("bob")
    for _ in range(3):
        last = door.see("zoe", "alice", "bob")
    door.process()
    result = door.result(last)
    assert (result["match_status"], result["face_count"], result["unknown_count"]) == ("matched", 3, 1)
    assert [f["matched"] for f in result["faces"]] == [False, True, True]
    assert sorted(door.events(), key=str) == sorted([(alice, 1, 1, None), (bob, 1, 1, None), (None, 1, 1, None)], key=str)

    for _ in range(3):
        door.see("zoe", "yan", "alice")  # only Yan is new
    door.process()
    assert len(door.events()) == 4


@pytest.mark.integration
def test_visit_is_not_named_after_one_frame(door) -> None:
    alice = door.register("alice")
    for _ in range(4):
        door.see("zoe", visit_id="one")
    door.see("alice", visit_id="one", visit_end="true")
    for i in range(3):
        door.see("zoe", "alice", visit_id="two", visit_end=str(i == 2))
    door.process()
    (first, second) = door.events()
    assert first[0] is None and first[3].startswith("2 unknowns (possibly pytest-alice")
    assert second[0] == alice and second[3].endswith(" and 1 unknown at front")


@pytest.mark.integration
def test_video_end_to_end(door, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stranger who only appears at the end of a long clip is still found."""
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    class ReadsBrightness(GroupEmbedder):
        def embed_all(self, image_bytes: bytes, *, max_faces: int = 5) -> list[FaceEmbedding]:
            level = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE).mean()
            return super().embed_all(door.photo("alice" if level < 128 else "zoe"))

    alice = door.register("alice")
    door.embedder(ReadsBrightness())
    path = tmp_path / "clip.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5, (64, 64))
    for i in range(40 * 5):
        writer.write(np.full((64, 64, 3), 250 if i >= 37 * 5 else 5, np.uint8))
    writer.release()

    def post(**form: str):
        return door.client.post(
            "/ingest/video",
            data={"device_id": door.device, "camera_name": "front", "timestamp_ms": door.clock, **form},
            files={"video": ("clip.mp4", path.read_bytes(), "video/mp4")},
        )

    sent = post(visit_id="clip").json()
    assert (sent["frame_count"], sent["duration_seconds"]) == (80, 40.0)
    assert door.visit("clip", request_id=sent["request_ids"][0])["status"] == "pending"
    door.pending = 80
    door.process()
    result = door.visit("clip")
    assert (result["status"], result["matched_identity_id"], result["frame_count"]) == ("finalized", alice, 80)
    assert result["summary"].endswith(" and 1 unknown at front")
    assert [t["hits"] for t in result["tracks"]] == [74, 6]

    # When each was on screen, counted from the start of the clip, and the frames to show it.
    seen_alice, stranger = result["appearances"]
    assert (seen_alice["identity_id"], seen_alice["confirmed"], stranger["confirmed"]) == (alice, True, False)
    assert (len(seen_alice["sightings"]), len(stranger["sightings"])) == (74, 6)
    assert len(seen_alice["segments"]) == len(stranger["segments"]) == 1
    assert seen_alice["first_ms"] == 0 and 36_000 <= seen_alice["last_ms"] < stranger["first_ms"]
    assert 36_500 <= stranger["first_ms"] <= 37_500 and stranger["last_ms"] <= 40_000
    moment = stranger["sightings"][0]
    frame = f"/dashboard/api/events/{result['event_id']}/frames/{moment['frame']}/photo"
    whole, face = door.client.get(frame), door.client.get(frame, params={"track": stranger["track_id"]})
    assert (whole.status_code, face.status_code, whole.headers["content-type"]) == (200, 200, "image/jpeg")
    picture = cv2.imdecode(np.frombuffer(whole.content, np.uint8), cv2.IMREAD_GRAYSCALE)
    assert picture.shape == (64, 64) and picture.mean() > 128  # the bright part, where the stranger is
    assert door.client.get(frame, params={"track": seen_alice["track_id"]}).status_code == 404  # she is not in it
    assert door.client.get(f"/dashboard/api/events/{result['event_id']}/frames/80/photo").status_code == 404
    small = door.client.get(frame, params={"size": "small"})
    assert (small.status_code, small.headers["content-type"]) == (200, "image/jpeg")

    # Opened from Activity, the visit says the same, first seen first.
    opened = door.client.get(f"/dashboard/api/events/{result['event_id']}").json()
    assert [(t["track_id"], t["identity_id"], t["frames"]) for t in opened["seen"]] == [
        (seen_alice["track_id"], alice, 74), (stranger["track_id"], None, 6)]

    # Search by photo finds the stranger in the clip, with when they were on screen.
    # Under the model name the worker kept the faces with, as the real search uses the same model.
    searcher = GroupEmbedder(model_name=get_settings().embedding_model_name)
    monkeypatch.setattr("fr_ingest.dashboard_people.get_embedder", lambda _s: searcher)
    found = door.client.post("/dashboard/api/search", files={"frame": ("z.jpg", door.photo("zoe"), "image/jpeg")})
    assert found.status_code == 200, found.text
    (visit,) = [row for row in found.json()["events"] if row["event_id"] == result["event_id"]]
    seen = visit["seen"]
    assert (seen["track_id"], seen["identity_id"], seen["frames"], seen["visit_frames"]) == (stranger["track_id"], None, 6, 80)
    assert (seen["first_ms"], len(seen["segments"])) == (stranger["first_ms"], 1)
    assert seen["segments"][0]["best"]["frame"] in {s["frame"] for s in stranger["sightings"]}

    # Photos of people to look for: the stranger is found, somebody who is not there is not, and nothing is kept.
    events_before = len(door.events())
    with session_scope() as session:
        people_before = session.query(Identity).count()
    compared = door.client.post(
        f"/dashboard/api/events/{result['event_id']}/compare",
        files=[("photos", ("z1.jpg", door.photo("zoe"), "image/jpeg")), ("photos", ("z2.jpg", door.photo("zoe"), "image/jpeg")),
               ("photos", ("b.jpg", door.photo("bob"), "image/jpeg")), ("photos", ("none.jpg", b"\xff\xd8[]\xff\xd9", "image/jpeg"))],
        data={"labels": ["Zoe", "Zoe", "Bob", "Bob"]},
    )
    assert compared.status_code == 200, compared.text
    zoe, bob = compared.json()["people"]
    assert (zoe["label"], [m["track_id"] for m in zoe["matches"] if m["likely"]]) == ("Zoe", [stranger["track_id"]])
    assert [p["used"] for p in zoe["photos"]] == [True, True]
    assert (bob["label"], [m for m in bob["matches"] if m["likely"]]) == ("Bob", [])
    assert bob["photos"][1] == {"file": "none.jpg", "used": False, "problem": "no face was found in this photo"}
    assert len(door.events()) == events_before
    with session_scope() as session:
        assert session.query(Identity).count() == people_before  # nobody was added
    nowhere = door.client.post(
        f"/dashboard/api/events/{uuid.uuid4()}/compare",
        files=[("photos", ("z1.jpg", door.photo("zoe"), "image/jpeg"))], data={"labels": ["Zoe"]},
    )
    assert (nowhere.status_code, nowhere.json()["detail"]) == (404, "visit not found")

    # Once the camera photo is deleted, its frame says so.
    with session_scope() as session:
        request_id = session.get(Event, uuid.UUID(result["event_id"])).metadata_json["request_ids"][moment["frame"]]
        session.execute(delete(AuditLog).where(AuditLog.request_id == str(request_id), AuditLog.stage == STAGE_FETCH))
    gone = door.client.get(frame)
    assert gone.status_code == 404 and gone.json()["detail"].startswith("the photo was deleted")

    # A visit with nobody's faces kept (recorded before this was possible) cannot say "not found".
    with session_scope() as session:
        session.execute(delete(EventFace).where(EventFace.event_id == uuid.UUID(result["event_id"])))
    unknowable = door.client.post(
        f"/dashboard/api/events/{result['event_id']}/compare",
        files=[("photos", ("z1.jpg", door.photo("zoe"), "image/jpeg"))], data={"labels": ["Zoe"]},
    )
    assert unknowable.status_code == 409 and "no faces kept" in unknowable.json()["detail"]

    timed_out = post(visit_id="later", wait_seconds="1")  # nobody is processing now
    assert (timed_out.status_code, timed_out.json()["status"]) == (202, "timeout")


@pytest.mark.integration
def test_video_can_wait_for_its_result(door) -> None:
    pytest.importorskip("cv2")
    import cv2
    import numpy as np

    door.embedder(SimpleNamespace(model_name="m", embed_all=lambda _b, max_faces: []))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "clip.mp4"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5, (64, 64))
        for _ in range(5):
            writer.write(np.zeros((64, 64, 3), np.uint8))
        writer.release()
        data = path.read_bytes()
    door.pending = 2
    reader = threading.Thread(target=door.process)
    reader.start()
    response = door.client.post(
        "/ingest/video",
        data={"device_id": door.device, "camera_name": "front", "timestamp_ms": door.clock, "wait_seconds": "30"},
        files={"video": ("clip.mp4", data, "video/mp4")},
    )
    reader.join(30)
    assert (response.status_code, response.json()["status"]) == (200, "finalized")
    assert response.json()["summary"] == "Visit at front (no faces)"


@pytest.mark.integration
def test_people_can_be_managed_over_http(door) -> None:
    created = door.client.post("/identities", json={"display_name": f"pytest-carol-{door.suffix}"})
    carol = created.json()["identity_id"]
    path = f"/identities/{carol}"
    assert (created.status_code, door.client.get(path).json()["status"]) == (201, "active")

    def enroll(where: str, who: str, **form: str):
        return door.client.post(f"{where}/enroll", data=form, files={"frame": ("f.jpg", door.photo(who), "image/jpeg")})

    assert enroll(path, "carol").json()["photo_count"] == 1
    assert enroll(path, "dave").status_code == 409
    assert enroll(path, "dave", allow_mismatch="true").json()["photo_count"] == 2
    assert enroll(path, "dave", replace="true").json()["photo_count"] == 1
    nobody = f"/identities/{uuid.uuid4()}"
    assert enroll(nobody, "erin").status_code == 404
    assert door.client.get(nobody).status_code == door.client.delete(nobody).status_code == 404
    assert door.client.delete(path).json()["status"] == "inactive"
    listed = [p["identity_id"] for p in door.client.get("/identities").json()]
    everyone = [p["identity_id"] for p in door.client.get("/identities?include_inactive=true").json()]
    assert carol not in listed and carol in everyone


@pytest.mark.integration
def test_long_visit_goes_on_after_the_frame_limit(door, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VISIT_MAX_FRAMES", "3")
    reset_cached_clients_for_tests()
    alice, bob = door.register("alice"), door.register("bob")
    for person in ("alice", "bob"):
        for i in range(3):
            door.see(person, visit_id="v", visit_end=str(person == "bob" and i == 2))
    door.process()
    assert [e[0] for e in door.events()] == [alice, bob]


@pytest.mark.integration
def test_two_workers_do_not_lose_votes(stack) -> None:
    """A partition can briefly have two readers while Kafka moves it."""
    suffix, settings = stack
    people = [uuid.uuid4() for _ in range(2)]
    errors: list[BaseException] = []

    def vote(n: int) -> None:
        try:
            voter = build_voter(settings.model_copy(update={"vote_window_size": 100, "vote_min_matches": 100}))
            for i in range(20):
                message = FrameIncomingMessage(
                    request_id=f"{n}-{i}", device_id=suffix, camera_name="c", timestamp_ms=1000, s3_key="k",
                )
                voter.record(message, [SeenFace([1.0, 0.0], identity_id=people[n])])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=vote, args=(n,)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    voter = build_voter(settings.model_copy(update={"vote_window_size": 100, "vote_min_matches": 100}))
    last = FrameIncomingMessage(request_id="last", device_id=suffix, camera_name="c", timestamp_ms=1000, s3_key="k")
    decisions = voter.record(last, [SeenFace([1.0, 0.0], identity_id=p) for p in people])
    assert [d.vote_count for d in decisions] == [21, 21]
