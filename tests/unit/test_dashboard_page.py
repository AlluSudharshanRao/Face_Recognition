"""The page for trying out recognition: who may use it, and that it goes the way of a camera."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fr_core.settings import AppSettings
from fr_core.visit.aggregate import InMemoryVisitStore, VisitAggregate
from fr_ingest.app import create_app
from fr_ingest.deps import (
    get_app_settings,
    get_idempotency_store,
    get_kafka_producer,
    get_s3_client,
    get_visit_store,
)
from fr_ingest.idempotency import InMemoryIdempotencyStore
from fr_ingest.video import VideoSample
from test_ingest_endpoint import _FakeProducer, _FakeS3, _settings

TOKEN = "dashboard-test-token"
ADMIN = {"X-Admin-Token": TOKEN}
JPEG = b"\xff\xd8" + b"\x00" * 10 + b"\xff\xd9"


class _Setup:
    def __init__(self, **settings: Any) -> None:
        self.s3, self.producer, self.visits = _FakeS3(), _FakeProducer(), InMemoryVisitStore()
        values = {"ADMIN_API_TOKEN": TOKEN, **settings}
        self.settings = _settings().model_copy(update={k.lower(): v for k, v in values.items()})
        app = create_app()
        app.dependency_overrides[get_app_settings] = lambda: self.settings
        app.dependency_overrides[get_s3_client] = lambda: self.s3
        app.dependency_overrides[get_kafka_producer] = lambda: self.producer
        app.dependency_overrides[get_idempotency_store] = InMemoryIdempotencyStore
        app.dependency_overrides[get_visit_store] = lambda: self.visits
        self.client = TestClient(app)

    def queued(self) -> list[dict[str, Any]]:
        return [json.loads(value) for _, value in self.producer.records]


@pytest.mark.unit
def test_the_page_only_loads_its_own_files() -> None:
    client = _Setup().client
    page = client.get("/dashboard")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy and "unsafe" not in policy
    assert page.headers["x-frame-options"] == "DENY"
    for name, kind in (("app.js", "text/javascript"), ("app.css", "text/css")):
        answer = client.get(f"/dashboard/{name}")
        assert answer.status_code == 200 and answer.headers["content-type"].startswith(kind)
    home = client.get("/", follow_redirects=False)
    assert (home.status_code, home.headers["location"]) == (307, "/dashboard")
    for name in ("missing.js", "..%2Fdashboard.py", "%2E%2E", "index.html%00.js", "APP.JS", "%2Fetc%2Fpasswd",
                 "..%5Cdashboard.py"):
        assert client.get(f"/dashboard/{name}").status_code == 404, name


@pytest.mark.unit
def test_it_can_be_switched_off() -> None:
    client = _Setup(DASHBOARD_ENABLED=False).client
    assert client.get("/dashboard").status_code == 404
    assert client.get("/", follow_redirects=False).status_code == 404
    assert client.get("/dashboard/api/events", headers=ADMIN).status_code == 404


@pytest.mark.unit
@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/dashboard/api/photo"), ("GET", "/dashboard/api/photo/x"), ("POST", "/dashboard/api/video"),
    ("GET", "/dashboard/api/video/v?request_id=x"), ("GET", "/dashboard/api/events"),
    ("POST", "/dashboard/api/live"), ("POST", "/dashboard/api/live/register"), ("POST", "/dashboard/api/live/record"),
    ("GET", "/dashboard/api/overview?since=2026-01-01T00:00:00Z"), ("GET", "/dashboard/api/events.csv"),
    ("GET", "/dashboard/api/cameras"), ("GET", "/dashboard/api/people"),
    ("GET", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55"), ("GET", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/photo"),
    ("GET", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/faces"), ("POST", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/register"),
    ("PUT", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/wrong/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55"), ("DELETE", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/wrong/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55"),
    ("PUT", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/done"), ("DELETE", "/dashboard/api/events/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/done"),
    ("PUT", "/dashboard/api/people/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/group"), ("GET", "/dashboard/api/people/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/photo"),
    ("GET", "/dashboard/api/alerts?since=2026-01-01T00:00:00Z"),
    ("GET", "/dashboard/api/settings"), ("PUT", "/dashboard/api/settings"), ("DELETE", "/dashboard/api/settings"),
    ("GET", "/dashboard/api/me"), ("POST", "/dashboard/api/me/password"), ("GET", "/dashboard/api/users"),
    ("POST", "/dashboard/api/users"), ("PATCH", "/dashboard/api/users/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55"),
    ("POST", "/dashboard/api/users/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/password"), ("GET", "/dashboard/api/access-log"),
    ("GET", "/dashboard/api/people/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/consent"),
    ("POST", "/dashboard/api/people/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55/consent"),
    ("POST", "/dashboard/api/search"), ("POST", "/dashboard/api/people/import"), ("GET", "/dashboard/api/people/consent-missing"),
    ("GET", "/identities"), ("DELETE", "/identities/6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55"),
])
def test_everything_but_the_page_needs_the_admin_token(method: str, path: str) -> None:
    setup = _Setup()
    for headers in ({}, {"X-Admin-Token": "wrong"}):
        assert setup.client.request(method, path, headers=headers).status_code == 401
    assert setup.producer.records == []


@pytest.mark.unit
def test_other_websites_cannot_sign_in_or_out() -> None:
    setup = _Setup()
    cross = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}
    assert setup.client.post("/dashboard/api/sign-in", headers=cross, json={"username": "a", "password": "b"}).status_code == 403
    assert setup.client.post("/dashboard/api/sign-out", headers=cross).status_code == 403


@pytest.mark.unit
def test_other_websites_cannot_send_photos_even_with_a_signed_in_browser() -> None:
    setup = _Setup()
    answer = setup.client.post(
        "/dashboard/api/photo", headers={**ADMIN, "Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
        files={"frame": ("x.jpg", io.BytesIO(JPEG), "image/jpeg")},
    )
    assert answer.status_code == 403 and setup.producer.records == []


@pytest.mark.unit
def test_a_photo_goes_the_way_of_a_camera_and_the_times_are_given(monkeypatch: pytest.MonkeyPatch) -> None:
    waited: list[str] = []

    async def result(request_id: str, *, wait_seconds: float) -> dict[str, Any]:
        waited.append(request_id)
        return {"match_status": "matched", "matched": True, "display_name": "Alice", "faces": []}

    monkeypatch.setattr("fr_ingest.dashboard.wait_for_match_outcome_async", result)
    setup = _Setup()
    answer = setup.client.post("/dashboard/api/photo", headers=ADMIN, files={"frame": ("x.jpg", io.BytesIO(JPEG), "image/jpeg")})
    body = answer.json()
    assert answer.status_code == 200, body
    [queued] = setup.queued()
    assert (queued["device_id"], queued["camera_name"]) == ("dashboard", "Dashboard")
    assert waited == [body["request_id"]] == [queued["request_id"]]
    assert setup.s3.uploads[0]["bytes"] == JPEG
    assert body["display_name"] == "Alice" and set(body["timing_ms"]) == {"upload", "recognition", "total"}
    assert body["timing_ms"]["total"] >= body["timing_ms"]["upload"]


@pytest.mark.unit
def test_a_photo_is_checked_like_a_camera_one(monkeypatch: pytest.MonkeyPatch) -> None:
    async def result(_request_id: str, *, wait_seconds: float) -> dict[str, Any]:
        return {"match_status": "no_face", "matched": False}

    monkeypatch.setattr("fr_ingest.dashboard.wait_for_match_outcome_async", result)
    setup = _Setup(RATE_LIMIT_PHOTOS=2)  # a refused upload counts too, as for a camera
    not_a_photo = setup.client.post("/dashboard/api/photo", headers=ADMIN, files={"frame": ("x.png", b"\x89PNG\r\n", "image/png")})
    assert not_a_photo.status_code == 415
    files = {"frame": ("x.jpg", io.BytesIO(JPEG), "image/jpeg")}
    assert setup.client.post("/dashboard/api/photo", headers=ADMIN, files=files).status_code == 200
    assert setup.client.post("/dashboard/api/photo", headers=ADMIN, files=files).status_code == 429


@pytest.mark.unit
def test_a_late_result_is_only_shown_for_dashboard_photos(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []
    monkeypatch.setattr("fr_ingest.dashboard.fetch_match_outcome", lambda rid, device_id: asked.append((rid, device_id)))
    body = _Setup().client.get("/dashboard/api/photo/abc", headers=ADMIN).json()
    assert asked == [("abc", "dashboard")] and body["match_status"] == "pending"


@pytest.mark.unit
def test_a_video_is_one_visit_and_its_progress_can_be_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = VideoSample(frames=[(0, JPEG), (500, JPEG), (1000, JPEG)], duration_ms=1500, interval_ms=500, complete=True)
    monkeypatch.setattr("fr_ingest.app.sample_video", lambda _raw, **_options: sample)
    setup = _Setup()
    answer = setup.client.post("/dashboard/api/video", headers=ADMIN, files={"video": ("clip.mp4", b"x", "video/mp4")})
    body = answer.json()
    assert answer.status_code == 202, body
    assert "s3_keys" not in body and body["frame_count"] == 3 and "upload" in body["timing_ms"]
    queued = setup.queued()
    assert {m["device_id"] for m in queued} == {"dashboard"} and {m["visit_id"] for m in queued} == {body["visit_id"]}
    assert [m["visit_end"] for m in queued] == [False, False, True]

    setup.visits.save(VisitAggregate(device_id="dashboard", camera_name="Dashboard", visit_id=body["visit_id"], frame_count=2), ttl_seconds=60)
    monkeypatch.setattr("fr_ingest.dashboard.fetch_visit_outcome", lambda vid, **_k: {"visit_id": vid, "status": "pending"})
    progress = setup.client.get(f"/dashboard/api/video/{body['visit_id']}", params={"request_id": body["request_ids"][0]}, headers=ADMIN)
    assert progress.json() == {"visit_id": body["visit_id"], "status": "pending", "frames_done": 2}


@pytest.mark.unit
def test_live_pictures_wait_for_nobody_when_the_server_is_busy() -> None:
    from fr_ingest import dashboard

    client = _Setup().client
    taken = [dashboard._LIVE_AT_ONCE.acquire(blocking=False) for _ in range(2)]
    try:
        assert all(taken)
        busy = client.post("/dashboard/api/live", headers=ADMIN, files={"frame": ("l.jpg", io.BytesIO(JPEG), "image/jpeg")})
        assert busy.status_code == 503 and busy.headers["retry-after"] == "1" and "busy" in busy.text
    finally:
        for _ in taken:
            dashboard._LIVE_AT_ONCE.release()
    not_a_photo = client.post("/dashboard/api/live", headers=ADMIN, files={"frame": ("l.jpg", io.BytesIO(b"GIF89a"), "image/jpeg")})
    assert not_a_photo.status_code == 415


@pytest.mark.unit
@pytest.mark.parametrize(("form", "problem"), [
    ({"box": "1,2,3,4"}, "either a name or the person"),
    ({"box": "1,2,3,4", "display_name": "A", "identity_id": "6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55"}, "either a name"),
    ({"box": "1,2,3", "display_name": "A"}, "x1,y1,x2,y2"),
    ({"box": "5,2,3,4", "display_name": "A"}, "x1 < x2"),
    ({"box": "a,b,c,d", "display_name": "A"}, "x1,y1,x2,y2"),
])
def test_registering_from_a_live_picture_says_what_is_missing(form: dict[str, str], problem: str) -> None:
    answer = _Setup().client.post("/dashboard/api/live/register", headers=ADMIN, data=form,
                                  files={"frame": ("l.jpg", io.BytesIO(JPEG), "image/jpeg")})
    assert answer.status_code == 422 and problem in answer.text


@pytest.mark.unit
def test_the_clicked_face_is_found_again_by_its_box() -> None:
    from fr_ingest.dashboard import _SAME_FACE_OVERLAP, _overlap

    assert _overlap([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert _overlap([0, 0, 10, 10], [20, 20, 30, 30]) == 0.0
    assert _overlap([0, 0, 10, 10], [1, 1, 11, 11]) > _SAME_FACE_OVERLAP  # moved a little
    assert _overlap([0, 0, 10, 10], [5, 0, 15, 10]) < 0.34  # half of it: another face beside it


@pytest.mark.unit
def test_a_recorded_live_picture_goes_the_way_of_a_camera_of_its_own() -> None:
    setup = _Setup()
    answer = setup.client.post("/dashboard/api/live/record", headers=ADMIN, files={"frame": ("x.jpg", io.BytesIO(JPEG), "image/jpeg")})
    assert answer.status_code == 202, answer.text
    [queued] = setup.queued()
    assert (queued["device_id"], queued["camera_name"]) == ("dashboard-live", "Live view")
    assert answer.json() == {"request_id": queued["request_id"], "camera_name": "Live view"}
    assert setup.s3.uploads[0]["bytes"] == JPEG
    assert setup.client.post("/dashboard/api/live/record", headers=ADMIN,
                             files={"frame": ("x.jpg", io.BytesIO(b"not a photo"), "image/jpeg")}).status_code == 415


@pytest.mark.unit
def test_a_spreadsheet_cannot_run_what_a_name_says() -> None:
    from fr_ingest.history import as_csv

    row = {"observed_at": "2026-12-22T10:00:00+00:00", "camera_name": "=HYPERLINK(\"x\")", "strangers": 1,
           "event_id": "e1", "people": [
               {"display_name": "+cmd", "similarity": 0.91, "rejected": False},
               {"display_name": "Bob", "similarity": 0.95, "rejected": True}],
           "things": [{"name": "dog", "most_at_once": 2}, {"name": "car", "most_at_once": 1}]}
    lines = as_csv([row]).splitlines()
    assert lines[0].startswith("time,camera,recognised") and lines[0].endswith(",event id,animals and things")
    assert lines[1] == "2026-12-22T10:00:00+00:00,\"'=HYPERLINK(\"\"x\"\")\",'+cmd,0.91,1,Bob,e1,dog x2; car"


@pytest.mark.unit
def test_a_visit_names_everybody_in_it_and_counts_its_strangers() -> None:
    import uuid as uuid_module
    from datetime import UTC, datetime

    from fr_core.db.models import Event, RecognitionStatus
    from fr_ingest.history import _row

    alice, bob = str(uuid_module.uuid4()), str(uuid_module.uuid4())
    visit = Event(id=uuid_module.uuid4(), observed_at=datetime(2026, 1, 1, tzinfo=UTC), camera_name="door", device_id="d",
                  recognition_status=RecognitionStatus.MATCHED, raw_s3_key="k", metadata_json={
                      "visit_id": "v", "unknown_track_count": 2, "summary": "Alice, Bob and 2 unknowns at door",
                      "identities": [{"identity_id": alice, "display_name": "Alice", "max_similarity": 0.9},
                                     {"identity_id": bob, "display_name": "Bob", "max_similarity": 0.8}]})
    row = _row(visit, None, {"rejected": {bob}, "ignored": True})
    assert [(p["display_name"], p["rejected"]) for p in row["people"]] == [("Alice", False), ("Bob", True)]
    assert (row["kind"], row["strangers"], row["ignored"], row["has_photo"]) == ("visit", 2, True, True)

    photo = Event(id=uuid_module.uuid4(), observed_at=datetime(2026, 1, 1, tzinfo=UTC), camera_name="door", device_id="d",
                  recognition_status=RecognitionStatus.UNKNOWN, raw_s3_key="", metadata_json={"people_count": 1})
    row = _row(photo, None, None)
    assert (row["kind"], row["people"], row["strangers"], row["has_photo"]) == ("photo", [], 1, False)


@pytest.mark.unit
def test_wrong_filters_are_refused() -> None:
    client = _Setup().client
    for query in ("who=everyone", "since=yesterday", "limit=0", "limit=201", "offset=-1"):
        assert client.get(f"/dashboard/api/events?{query}", headers=ADMIN).status_code == 422, query
    assert client.get("/dashboard/api/events/x/photo", headers=ADMIN).status_code == 422
    assert client.get("/dashboard/api/overview?since=2026-01-01T00:00:00Z&hours=745", headers=ADMIN).status_code == 422


@pytest.mark.unit
def test_wrong_settings_and_groups_are_refused_before_anything_is_saved() -> None:
    client = _Setup().client
    for body in ({"match_min_similarity": 2}, {"frame_retention_days": -3}, {"alerts": {"Boss!": {}}}, {"x": 1}):
        answer = client.put("/dashboard/api/settings", headers=ADMIN, json=body)
        assert answer.status_code == 422, body
    assert "between" in client.put("/dashboard/api/settings", headers=ADMIN, json={"match_min_similarity": 2}).text
    person = "6f1c1a44-3f0b-4b39-9d55-3f0b4b399d55"
    assert client.put(f"/dashboard/api/people/{person}/group", headers=ADMIN, json={"group": "Boss!"}).status_code == 422
    assert client.get("/dashboard/api/alerts?since=yesterday", headers=ADMIN).status_code == 422
    assert client.get("/dashboard/api/events?group=Boss!", headers=ADMIN).status_code == 422
    assert client.put(f"/dashboard/api/people/{person}/groups", headers=ADMIN, json={"groups": ["ok", "Boss!"]}).status_code == 422
    assert client.patch("/dashboard/api/groups/Boss!", headers=ADMIN, json={"name": "x"}).status_code == 422
    assert client.put(f"/dashboard/api/people/{person}/groups", headers=ADMIN, json={"groups": ["g"] * 51}).status_code == 422


@pytest.mark.unit
def test_open_home_pages_share_one_overview_for_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    import contextlib

    from fr_ingest import dashboard

    counted: list[tuple] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(dashboard, "session_scope", contextlib.nullcontext)
    monkeypatch.setattr(dashboard.history, "overview", lambda _s, since, hours: counted.append((since, hours)) or {"n": len(counted)})
    monkeypatch.setattr(dashboard.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(dashboard, "_overviews", {})
    client = _Setup().client
    ask = lambda since="2026-12-22T00:00:00Z": client.get("/dashboard/api/overview", params={"since": since}, headers=ADMIN).json()  # noqa: E731

    assert ask()["n"] == 1 and ask()["n"] == 1 and len(counted) == 1  # the second screen gets the same answer
    assert ask("2026-12-21T18:30:00Z")["n"] == 2  # another midnight is counted for itself
    clock["now"] += dashboard.OVERVIEW_SECONDS + 0.1
    assert ask()["n"] == 3  # after 10 s it is counted again


@pytest.mark.unit
def test_the_frames_of_a_visit_are_found_where_the_worker_fetched_them() -> None:
    from fr_ingest.results import STAGE_FETCH
    from fr_worker.worker import STAGE_FETCH as WORKERS

    assert STAGE_FETCH == WORKERS


@pytest.mark.unit
def test_a_face_is_cut_out_of_its_frame_with_some_room_around_it() -> None:
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    from fr_ingest.dashboard import _face_of

    picture = np.zeros((400, 600, 3), np.uint8)
    ok, jpeg = cv2.imencode(".jpg", picture)
    assert ok
    face = cv2.imdecode(np.frombuffer(_face_of(jpeg.tobytes(), [100, 100, 200, 200]), np.uint8), cv2.IMREAD_COLOR)
    assert face.shape[:2] == (180, 180)  # 100 pixels and 40 on each side
    edge = cv2.imdecode(np.frombuffer(_face_of(jpeg.tobytes(), [0, 0, 50, 50]), np.uint8), cv2.IMREAD_COLOR)
    assert edge.shape[:2] == (70, 70)  # not beyond the picture
    big = cv2.imdecode(np.frombuffer(_face_of(jpeg.tobytes(), [200, 100, 400, 300]), np.uint8), cv2.IMREAD_COLOR)
    assert big.shape[:2] == (240, 240)  # 200 pixels and 80 on each side, made smaller
    outside = cv2.imdecode(np.frombuffer(_face_of(jpeg.tobytes(), [700, 500, 800, 600]), np.uint8), cv2.IMREAD_COLOR)
    assert outside.shape[:2] == (320, 480)  # a box off the picture: the whole frame, smaller
    assert _face_of(b"not a photo", [0, 0, 10, 10]) == b"not a photo"


@pytest.mark.unit
def test_a_search_that_found_nothing_looks_up_no_times() -> None:
    from fr_ingest.dashboard_people import _visit_times

    assert _visit_times(None, []) == {}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("photos", "labels", "problem"),
    [
        (21, ["A"] * 21, "at most 20 photos"),
        (2, ["A"], "one label for each photo"),
        (1, ["   "], "each label is 1 to 100 characters"),
        (1, ["x" * 101], "each label is 1 to 100 characters"),
    ],
)
def test_photos_to_look_for_are_checked_before_anything_is_compared(photos: int, labels: list[str], problem: str) -> None:
    setup = _Setup()
    answer = setup.client.post(
        "/dashboard/api/events/00000000-0000-0000-0000-000000000001/compare", headers=ADMIN,
        files=[("photos", (f"{i}.jpg", JPEG, "image/jpeg")) for i in range(photos)], data={"labels": labels},
    )
    assert answer.status_code == 422 and problem in answer.text


@pytest.mark.unit
def test_a_file_that_is_not_a_photo_is_named_in_the_answer() -> None:
    setup = _Setup()
    answer = setup.client.post(
        "/dashboard/api/events/00000000-0000-0000-0000-000000000001/compare", headers=ADMIN,
        files=[("photos", ("notes.jpg", b"not a photo", "image/jpeg"))], data={"labels": ["Asha"]},
    )
    assert answer.status_code == 415 and "notes.jpg" in answer.text


@pytest.mark.unit
def test_people_of_hidden_groups_are_left_out_of_the_live_view(monkeypatch: pytest.MonkeyPatch) -> None:
    import contextlib

    from fr_core import live_settings
    from fr_ingest import dashboard

    rows = [{"bbox": [0, 0, 9, 9], "matched": True, "identity_id": "shown"},
            {"bbox": [10, 0, 19, 9], "matched": True, "identity_id": "hidden"},
            {"bbox": [20, 0, 29, 9], "matched": False}]
    monkeypatch.setattr(dashboard, "_faces_in", lambda photo, settings: ([object()] * 3, "m"))
    monkeypatch.setattr(dashboard, "_things_in", lambda photo, settings, faces: [])
    monkeypatch.setattr(dashboard, "match_faces", lambda session, faces, **kw: [dict(r) for r in rows])
    monkeypatch.setattr(dashboard, "session_scope", contextlib.nullcontext)
    monkeypatch.setattr(live_settings, "hidden_people", lambda session: {"hidden"})
    answer = dashboard._recognise(JPEG, _settings())
    assert [face.get("identity_id") for face in answer["faces"]] == ["shown", None]  # strangers still shown


@pytest.mark.unit
def test_a_group_of_one_person_is_given_by_its_key() -> None:
    client = _Setup().client
    person = "00000000-0000-0000-0000-000000000001"
    for method in ("PUT", "DELETE"):
        answer = client.request(method, f"/dashboard/api/people/{person}/groups/Not%20a%20key", headers=ADMIN)
        assert answer.status_code == 422, answer.text
