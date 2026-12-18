from __future__ import annotations

import uuid

import pytest

from fr_core.visit.aggregate import (
    InMemoryVisitStore,
    mark_finalized,
    primary_identity,
    record_frame_faces,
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
