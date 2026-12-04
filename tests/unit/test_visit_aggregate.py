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
            {"matched": True, "identity_id": alice, "display_name": "Alice", "similarity": 0.7},
            {"matched": False},
        ],
        ttl_seconds=60,
    )
    assert agg.frame_count == 1
    assert agg.max_unknowns_in_one_frame == 1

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
            {"matched": True, "identity_id": alice, "display_name": "Alice", "similarity": 0.9},
            {"matched": True, "identity_id": bob, "display_name": "Bob", "similarity": 0.8},
        ],
        ttl_seconds=60,
    )
    assert agg.frame_count == 2
    assert agg.identities[alice]["hits"] == 2
    assert agg.identities[alice]["max_similarity"] == 0.9
    assert "Bob" in visit_summary(agg)

    pid, sim, name = primary_identity(agg)
    assert pid == alice
    assert sim == 0.9
    assert name == "Alice"

    mark_finalized(store, agg, ttl_seconds=60)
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
