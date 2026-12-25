from __future__ import annotations

import uuid

import pytest

from fr_core.visit.aggregate import (
    InMemoryVisitStore,
    VisitAggregate,
    appearances,
    mark_finalized,
    primary_identity,
    record_frame_faces,
    sightings_for_event,
    times_of_track,
    tracks_for_event,
    visit_event_request_id,
    visit_summary,
)


@pytest.mark.unit
def test_visit_event_request_id() -> None:
    assert visit_event_request_id(" abc ") == "visit:abc"


@pytest.mark.unit
def test_record_and_finalize_aggregates_identities() -> None:
    store = InMemoryVisitStore()
    visit_id = "wake-1"
    alice = str(uuid.uuid4())
    bob = str(uuid.uuid4())

    agg = record_frame_faces(
        store,
        visit_id=visit_id,
        device_id="dev1",
        camera_name="front",
        location=None,
        request_id="req1",
        s3_key="raw/a.jpg",
        timestamp_ms=1000,
        faces=[
            {
                "matched": True,
                "identity_id": alice,
                "display_name": "Alice",
                "similarity": 0.7,
                "bbox": [0, 0, 10, 10],
            },
            {"matched": False, "bbox": [50, 50, 60, 60]},
        ],
        ttl_seconds=60,
    )
    assert agg.frame_count == 1
    assert agg.max_unknowns_in_one_frame == 1
    assert len(agg.tracks) == 2

    agg = record_frame_faces(
        store,
        visit_id=visit_id,
        device_id="dev1",
        camera_name="front",
        location="porch",
        request_id="req2",
        s3_key="raw/b.jpg",
        timestamp_ms=2000,
        faces=[
            {
                "matched": True,
                "identity_id": alice,
                "display_name": "Alice",
                "similarity": 0.9,
                "bbox": [1, 1, 11, 11],
            },
            {
                "matched": True,
                "identity_id": bob,
                "display_name": "Bob",
                "similarity": 0.8,
                "bbox": [80, 80, 90, 90],
            },
        ],
        ttl_seconds=60,
    )
    assert agg.frame_count == 2
    assert agg.identities[alice]["hits"] == 2
    assert agg.identities[alice]["max_similarity"] == 0.9
    assert "Bob" in visit_summary(agg)
    # Alice should stay on one track across frames
    alice_tracks = {t["track_id"] for t in agg.tracks.values() if t.get("identity_id") == alice}
    assert len(alice_tracks) == 1

    pid, sim, name = primary_identity(agg)
    assert pid == alice
    assert sim == 0.9
    assert name == "Alice"

    mark_finalized(store, agg, ttl_seconds=60)
    closed = store.load("dev1", visit_id)
    assert (closed.tracks, closed.identities) == ({}, {})  # no names or faces are kept
    again = record_frame_faces(
        store,
        visit_id=visit_id,
        device_id="dev1",
        camera_name="front",
        location=None,
        request_id="req3",
        s3_key="raw/c.jpg",
        timestamp_ms=3000,
        faces=[{"matched": True, "identity_id": bob, "display_name": "Bob", "similarity": 0.99}],
        ttl_seconds=60,
    )
    assert again.finalized is True
    assert again.frame_count == 2


@pytest.mark.unit
def test_unknown_faces_link_by_embedding() -> None:
    store = InMemoryVisitStore()
    emb_a = [1.0] + [0.0] * 7
    emb_b = [0.0, 1.0] + [0.0] * 6
    record_frame_faces(
        store,
        visit_id="v-emb",
        device_id="dev1",
        camera_name="front",
        location=None,
        request_id="r1",
        s3_key="a.jpg",
        timestamp_ms=1,
        faces=[{"matched": False, "bbox": [0, 0, 5, 5], "embedding": emb_a}],
        ttl_seconds=60,
        emb_threshold=0.5,
    )
    agg = record_frame_faces(
        store,
        visit_id="v-emb",
        device_id="dev1",
        camera_name="front",
        location=None,
        request_id="r2",
        s3_key="b.jpg",
        timestamp_ms=2,
        faces=[
            {"matched": False, "bbox": [100, 100, 110, 110], "embedding": emb_a},
            {"matched": False, "bbox": [0, 0, 5, 5], "embedding": emb_b},
        ],
        ttl_seconds=60,
        emb_threshold=0.5,
    )
    assert len(agg.tracks) == 2
    assert sum(int(t["hits"]) for t in agg.tracks.values()) == 3


@pytest.mark.unit
def test_each_person_s_times_in_a_visit_are_kept_with_their_frames() -> None:
    """For a video: when each person is on screen, from the first frame, with the frame to show."""
    store = InMemoryVisitStore()
    alice = str(uuid.uuid4())
    start = 1_710_000_000_000
    face_a = [1.0] + [0.0] * 7
    face_b = [0.0, 1.0] + [0.0] * 6
    seen_by_frame = {
        0: ["alice"], 1: ["alice", "stranger"], 2: ["alice"], 3: [], 4: [], 5: [], 6: ["alice"],
    }
    agg = None
    for frame, people in seen_by_frame.items():
        faces = []
        for who in people:
            if who == "alice":
                faces.append({"matched": True, "identity_id": alice, "display_name": "Alice", "similarity": 0.6 + frame / 100,
                              "bbox": [10.4, 10, 50, 50], "embedding": face_a})
            else:
                faces.append({"matched": False, "bbox": [200, 10, 240, 50], "embedding": face_b})
        agg = record_frame_faces(
            store, visit_id="clip", device_id="dev1", camera_name="front", location=None,
            request_id=f"r{frame}", s3_key=f"{frame}.jpg", timestamp_ms=start + frame * 500, faces=faces, ttl_seconds=60,
        )
    assert agg is not None and agg.first_ts_ms == start

    # As the event keeps it, and read back for the page.
    saved = VisitAggregate.from_dict(agg.to_dict())
    found = appearances(tracks_for_event(saved), sightings_for_event(saved), saved.first_ts_ms)
    by_name = {entry["display_name"]: entry for entry in found}
    seen_alice, stranger = by_name["Alice"], by_name[None]
    assert seen_alice["confirmed"] and seen_alice["identity_id"] == alice
    assert [s["frame"] for s in seen_alice["sightings"]] == [0, 1, 2, 6]
    assert [s["offset_ms"] for s in seen_alice["sightings"]] == [0, 500, 1000, 3000]
    assert seen_alice["sightings"][0] == {
        "offset_ms": 0, "timestamp_ms": start, "frame": 0, "similarity": 0.6, "bbox": [10, 10, 50, 50], "clear": True,
    }
    # Three frames without her start a new stretch; she is on screen twice.
    assert [(g["start_ms"], g["end_ms"], g["frames"]) for g in seen_alice["segments"]] == [(0, 1000, 3), (3000, 3000, 1)]
    assert not stranger["confirmed"] and stranger["sightings"][0]["similarity"] is None
    assert (stranger["first_ms"], stranger["last_ms"], stranger["segments"][0]["first_frame"]) == (500, 500, 1)


@pytest.mark.unit
def test_visits_saved_before_times_were_kept_still_read() -> None:
    old = {"visit_id": "v", "device_id": "d", "camera_name": "c", "frame_count": 1,
           "tracks": {"t1": {"track_id": "t1", "hits": 1, "matches": {}, "last_bbox": []}}}
    agg = VisitAggregate.from_dict(old)
    assert agg.first_ts_ms is None and sightings_for_event(agg) == {"t1": []}
    assert appearances([{"track_id": "t1"}], {}, None) == []
    # An event without the first frame's time counts from the earliest sighting.
    seen = appearances([{"track_id": "t1"}], {"t1": [[2000, 1, None, [], 1], [1500, 0, None, [], 1]]}, None)
    assert [s["offset_ms"] for s in seen[0]["sightings"]] == [0, 500]

    # A visit still open when this was added: its times count from the next frame.
    store = InMemoryVisitStore()
    store.save(agg, ttl_seconds=60)
    later = record_frame_faces(store, visit_id="v", device_id="d", camera_name="c", location=None, request_id="r2",
                               s3_key="raw/2.jpg", timestamp_ms=9000, faces=[], ttl_seconds=60)
    assert (later.first_ts_ms, later.frame_count) == (9000, 2)


@pytest.mark.unit
def test_a_clip_that_starts_at_time_0_counts_from_0() -> None:
    seen = appearances([{"track_id": "t1"}], {"t1": [[5000, 10, None, [], 1], [5500, 11, None, [], 1]]}, 0)
    assert (seen[0]["first_ms"], seen[0]["sightings"][0]["offset_ms"]) == (5000, 5000)


@pytest.mark.unit
def test_search_by_photo_gets_one_person_s_times_with_a_frame_for_each() -> None:
    tracks = [{"track_id": "t1", "identity_id": "a", "display_name": "Alice", "confirmed": True},
              {"track_id": "t2", "identity_id": "b", "display_name": "Bob", "confirmed": False}]
    sightings = {
        "t1": [[1000, 0, 0.5, [1, 1, 9, 9], 1], [1500, 1, 0.8, [2, 2, 9, 9], 1], [2000, 2, None, [3, 3, 9, 9], 0],
               [5000, 8, None, [4, 4, 9, 9], 0], [5500, 9, None, [5, 5, 9, 9], 1]],
        "t2": [[1500, 1, 0.3, [50, 50, 60, 60], 1]],
    }
    meta = {"tracks": tracks, "sightings": sightings, "first_ts_ms": 1000, "frame_count": 12}
    alice = times_of_track(meta, "t1")
    assert alice is not None
    assert (alice["identity_id"], alice["display_name"], alice["frames"], alice["visit_frames"]) == ("a", "Alice", 5, 12)
    assert (alice["first_ms"], alice["last_ms"]) == (0, 4500)
    first, second = alice["segments"]
    assert (first["start_ms"], first["end_ms"], first["best"]["frame"]) == (0, 1000, 1)  # the best match
    assert (second["start_ms"], second["end_ms"], second["best"]["frame"]) == (4000, 4500, 9)  # the clear face
    # Somebody not sure enough to be named is not named here either.
    bob = times_of_track(meta, "t2")
    assert bob is not None and (bob["identity_id"], bob["display_name"]) == (None, None)
    assert times_of_track(meta, "t9") is None and times_of_track(meta, None) is None
    assert times_of_track({}, "t1") is None  # a visit saved before times were kept


@pytest.mark.unit
def test_a_visit_in_activity_says_when_each_person_was_seen_first_seen_first() -> None:
    from types import SimpleNamespace

    from fr_ingest.history import seen_in_visit

    meta = {
        "visit_id": "v", "frame_count": 3, "first_ts_ms": 100,
        "tracks": [{"track_id": "t1", "identity_id": "a", "display_name": "Alice", "confirmed": True},
                   {"track_id": "t2", "identity_id": None, "display_name": None, "confirmed": False},
                   {"track_id": "t3", "identity_id": None, "display_name": None, "confirmed": False}],
        "sightings": {"t1": [[600, 1, 0.7, [1, 1, 5, 5], 1]], "t2": [[100, 0, None, [9, 9, 20, 20], 1]]},
    }
    seen = seen_in_visit(SimpleNamespace(metadata_json=meta))
    assert [(t["track_id"], t["first_ms"], t["identity_id"]) for t in seen] == [("t2", 0, None), ("t1", 500, "a")]
    assert seen[1]["segments"][0]["best"]["frame"] == 1  # t3 was never seen, so it is left out
    assert seen_in_visit(SimpleNamespace(metadata_json={"vote_count": 3})) == []  # a single photo
    assert seen_in_visit(SimpleNamespace(metadata_json={"visit_id": "old", "tracks": [{"track_id": "t1"}]})) == []
