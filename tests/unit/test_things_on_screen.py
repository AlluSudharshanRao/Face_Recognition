"""Things and animals on the dashboard: names, times on screen, the quick check, and what is read back."""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from fr_core.db.models import Event, EventType, RecognitionStatus
from fr_core.detection.detector import DeterministicDetector
from fr_core.detection.kinds import (
    BY_KEY,
    CATEGORIES,
    CATEGORY_NAMES,
    KINDS,
    name,
    phrase,
    shown,
)
from fr_core.visit.aggregate import (
    InMemoryVisitStore,
    record_frame_faces,
    thing_sightings,
    thing_times,
    things_for_event,
)


@pytest.mark.unit
def test_every_kind_the_model_knows_has_a_category_and_a_name() -> None:
    assert sorted(KINDS) == list(range(80))
    assert {kind.category for kind in KINDS.values()} == set(CATEGORIES) == set(CATEGORY_NAMES)
    assert len(BY_KEY) == 80  # no key twice
    assert all(key.replace("_", "").isalpha() and key.islower() for key in BY_KEY)
    assert (phrase("knife", 2), phrase("traffic_light", 1), phrase("umbrella", 1), phrase("tv", 3)) == \
        ("2 knives", "a traffic light", "an umbrella", "3 TVs")
    assert (name("mobile_phone"), name("person"), name("no_such_thing")) == ("mobile phone", "person, face not seen", "no such thing")
    assert shown({"kind": "dog", "category": "animal", "confidence": 0.9}) == \
        {"kind": "dog", "category": "animal", "confidence": 0.9, "name": "dog", "category_name": "Animals"}


def _visit() -> dict[str, Any]:
    store = InMemoryVisitStore()
    dog = {"kind": "dog", "category": "animal", "bbox": [10.0, 10.0, 50.0, 50.0]}
    frames = [  # frame: the things in it
        [{**dog, "confidence": 0.7}],
        [{**dog, "confidence": 0.9}, {**dog, "confidence": 0.6, "bbox": [60.0, 10.0, 90.0, 50.0]}],
        [],
        [],
        [{**dog, "confidence": 0.8}, {"kind": "car", "category": "vehicle", "confidence": 0.75, "bbox": [0.0, 0.0, 5.0, 5.0]}],
    ]
    for n, things in enumerate(frames):
        visit = record_frame_faces(
            store, visit_id="v", device_id="d", camera_name="Porch", location=None, request_id=f"r{n}",
            s3_key=f"k{n}", timestamp_ms=10_000 + n * 500, faces=[], things=things, ttl_seconds=60,
        )
    return {"visit_id": "v", "first_ts_ms": 10_000, "frame_count": 5,
            "things": things_for_event(visit), "thing_sightings": thing_sightings(visit)}


@pytest.mark.unit
def test_each_kind_has_its_times_on_screen_with_its_surest_sighting() -> None:
    dog, car = thing_times(_visit())
    assert (dog["kind"], dog["name"], dog["category_name"], dog["most_at_once"]) == ("dog", "dog", "Animals", 2)
    assert (dog["frames"], dog["first_ms"], dog["last_ms"], dog["visit_frames"]) == (3, 0, 2000, 5)
    # Frames 0-1, then gone for two frames: two times on screen.
    assert [(s["start_ms"], s["end_ms"], s["frames"]) for s in dog["segments"]] == [(0, 500, 2), (2000, 2000, 1)]
    first = dog["segments"][0]
    assert (first["best"]["frame"], first["best"]["confidence"], first["best"]["count"], first["most_at_once"]) == (1, 0.9, 2, 2)
    assert [s["frame"] for s in dog["sightings"]] == [0, 1, 4]
    assert (car["kind"], car["first_ms"], car["segments"][0]["best"]["bbox"]) == ("car", 2000, [0.0, 0.0, 5.0, 5.0])
    assert thing_times({"things": [{"kind": "dog"}]}) == []  # saved before times were kept


@pytest.mark.unit
def test_what_is_read_back_names_the_things() -> None:
    from fr_ingest.history import _row, thing_choice
    from fr_ingest.results import format_match_outcome
    from fr_ingest.visits import format_visit_outcome

    meta = _visit()
    event = Event(id=uuid.uuid4(), request_id="visit:v", device_id="d", camera_name="Porch", event_type=EventType.FACE_RECOGNITION,
                  recognition_status=RecognitionStatus.NO_FACE, raw_s3_key="k0", metadata_json=meta,
                  observed_at=datetime(2026, 12, 25, tzinfo=UTC))
    outcome = format_visit_outcome("v", event)
    assert [(t["kind"], t["name"]) for t in outcome["things"]] == [("dog", "dog"), ("car", "car")]
    assert [t["kind"] for t in outcome["thing_times"]] == ["dog", "car"]
    row = _row(event, None, None)
    assert row["things"] == [
        {"kind": "dog", "category": "animal", "most_at_once": 2, "name": "dog", "category_name": "Animals"},
        {"kind": "car", "category": "vehicle", "most_at_once": 1, "name": "car", "category_name": "Vehicles"},
    ]
    match = format_match_outcome({"no_face": True, "things": [{"kind": "cow", "category": "animal", "confidence": 0.8}]})
    assert (match["match_status"], match["things"][0]["name"]) == ("no_face", "cow")
    assert format_match_outcome({"matched": False})["things"] == []
    assert [thing_choice(v) for v in ("any", "animal", "dog", "mobile_phone", "unicorn", "")] == [True] * 4 + [False] * 2


@pytest.mark.unit
def test_the_quick_check_finds_things_besides_the_faces(monkeypatch: pytest.MonkeyPatch) -> None:
    from fr_core import live_settings
    from fr_ingest import dashboard

    face = type("Face", (), {"bbox": [30.0, 320.0, 70.0, 360.0]})()
    monkeypatch.setattr(dashboard, "_faces_in", lambda photo, settings: ([face], "m"))
    monkeypatch.setattr(dashboard, "match_faces", lambda session, faces, **kw: [{"bbox": face.bbox, "matched": False}])
    monkeypatch.setattr(dashboard, "session_scope", contextlib.nullcontext)
    monkeypatch.setattr(live_settings, "hidden_people", lambda session: set())
    monkeypatch.setattr(dashboard, "get_detector", lambda settings: DeterministicDetector())
    settings = type("S", (), {"match_min_similarity": 0.5})()
    # The stand-in puts the person at (10, 300)-(110, 400), around the face found: so only the dog stays.
    answer = dashboard._recognise(b"\xff\xd8 FR-THINGS:dog,person; \xff\xd9", settings)  # type: ignore[arg-type]
    assert [(t["kind"], t["name"]) for t in answer["things"]] == [("dog", "dog")]
    assert set(answer["timing_ms"]) == {"faces", "things", "names", "total"}

    def missing(settings: Any) -> None:
        raise FileNotFoundError("no model")

    monkeypatch.setattr(dashboard, "get_detector", missing)
    assert dashboard._recognise(b"\xff\xd8\xff\xd9", settings)["things"] == []  # type: ignore[arg-type]


@pytest.mark.unit
def test_a_frame_can_be_cut_to_one_kind_of_thing() -> None:
    from fastapi import HTTPException

    from fr_ingest.dashboard import _thing_box

    event = Event(metadata_json=_visit())
    assert _thing_box(event, 1, "dog") == [10.0, 10.0, 50.0, 50.0]
    with pytest.raises(HTTPException):
        _thing_box(event, 2, "dog")  # not in that frame
    with pytest.raises(HTTPException):
        _thing_box(event, 4, "cat")
