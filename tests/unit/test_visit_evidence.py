"""A name on a visit needs evidence, and nobody in it may be hidden."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from fr_core.visit.aggregate import (
    InMemoryVisitStore,
    VisitAggregate,
    confirmed_identities,
    mark_finalized,
    possible_identities,
    primary_identity,
    record_frame_faces,
    tracks_for_event,
    unknown_track_count,
    visit_summary,
)

ALICE, BOB = str(uuid.uuid4()), str(uuid.uuid4())
LOOKS = {name: [1.0 if i == n else 0.0 for i in range(8)] for n, name in enumerate("abcdefgh")}
HERE, THERE = [0, 0, 50, 50], [200, 0, 250, 50]


def face(look: str | None, identity: str | None = None, *, at: list[int] = HERE, sim: float = 0.9, clear: bool = True):
    row: dict[str, Any] = {"bbox": at, "matched": identity is not None, "clear": clear}
    if look:
        row["embedding"] = LOOKS[look]
    if identity:
        row |= {"identity_id": identity, "display_name": "Alice" if identity == ALICE else "Bob", "similarity": sim}
    return row


def visit(*frames: list[dict[str, Any]], gap_ms: int = 500, **options: Any) -> VisitAggregate:
    store = InMemoryVisitStore()
    for i, faces in enumerate(frames):
        agg = record_frame_faces(
            store, visit_id="v", device_id="d", camera_name="front", location=None, request_id=f"r{i}",
            s3_key=f"{i}.jpg", timestamp_ms=i * gap_ms, faces=faces, ttl_seconds=60,
            **{"min_matches": 2, **options},
        )
    return agg


@pytest.mark.unit
def test_one_match_does_not_name_a_visit() -> None:
    agg = visit(*[[face("b")]] * 9, [face("a", ALICE)])
    assert primary_identity(agg) == (None, None, None)
    assert [e["display_name"] for e in possible_identities(agg)] == ["Alice"]
    assert visit_summary(agg) == "2 unknowns (possibly Alice) at front"


@pytest.mark.unit
def test_two_lucky_matches_do_not_name_a_stranger() -> None:
    agg = visit(*[[face("b")]] * 8, *[[face("b", ALICE, sim=0.41)]] * 2)
    assert confirmed_identities(agg) == []
    assert unknown_track_count(agg) == 1
    assert visit_summary(agg) == "1 unknown (possibly Alice) at front"


@pytest.mark.unit
def test_person_recognised_in_a_third_of_the_frames_is_named() -> None:
    agg = visit(*[[face("a", ALICE)], [face("a")], [face("a")]] * 2)
    assert primary_identity(agg) == (ALICE, 0.9, "Alice")
    assert visit_summary(agg) == "Alice at front"


@pytest.mark.unit
def test_single_frame_visit_can_still_be_named() -> None:
    assert visit_summary(visit([face("a", ALICE)])) == "Alice at front"
    assert visit_summary(visit([], [face("a", ALICE)], [])) == "Alice at front"


@pytest.mark.unit
def test_stranger_with_a_known_person_is_listed() -> None:
    agg = visit(*[[face("a", ALICE), face("b", at=THERE)]] * 3)
    assert visit_summary(agg) == "Alice and 1 unknown at front"
    assert [(t["display_name"], t["confirmed"], t["hits"]) for t in tracks_for_event(agg)] == [
        ("Alice", True, 3), (None, False, 3),
    ]


@pytest.mark.unit
def test_person_seen_most_comes_first() -> None:
    agg = visit(*[[face("a", ALICE, sim=0.6), face("b", BOB, at=THERE)]] * 2, [face("a", ALICE, sim=0.6)])
    assert primary_identity(agg)[0] == ALICE
    assert visit_summary(agg) == "Alice and Bob at front"


@pytest.mark.unit
def test_stranger_stepping_into_the_same_spot_is_somebody_else() -> None:
    assert unknown_track_count(visit([face("a")], [face("b")])) == 2
    agg = visit(*[[face("a", ALICE)]] * 2, *[[face("b")]] * 2)
    assert visit_summary(agg) == "Alice and 1 unknown at front"


@pytest.mark.unit
def test_same_person_moving_is_one_track() -> None:
    assert unknown_track_count(visit([face("a")], [face("a", at=THERE)])) == 1


@pytest.mark.unit
def test_turning_head_is_followed_by_place_only_if_it_could_be_the_same_person() -> None:
    half_turned = {**face("a"), "embedding": [0.3, 0.954, 0, 0, 0, 0, 0, 0]}  # 0.30 similar
    assert unknown_track_count(visit([face("a")], [half_turned])) == 1
    assert unknown_track_count(visit([face("a")], [{**half_turned, "bbox": THERE}])) == 2
    assert unknown_track_count(visit([face("a")], [half_turned], gap_ms=10_000)) == 2


@pytest.mark.unit
@pytest.mark.parametrize("frames", [3, 10, 30])
def test_one_false_match_does_not_hide_a_stranger_or_the_real_person(frames: int) -> None:
    for wrong in (0, frames // 2, frames - 1):
        stranger = [[face("b", ALICE if i == wrong else None)] for i in range(frames)]
        assert visit_summary(visit(*stranger, *[[face("a", ALICE)]] * 10)) == "Alice and 1 unknown at front"
        assert visit_summary(visit(*[[face("a", ALICE)]] * 10, *stranger)) == "Alice and 1 unknown at front"


@pytest.mark.unit
def test_person_matched_by_two_very_different_photos_is_one_person() -> None:
    agg = visit(*[[face("a", ALICE)], [face("c", ALICE, at=THERE)]] * 3)
    assert visit_summary(agg) == "Alice at front"


@pytest.mark.unit
def test_people_who_resemble_each_other_stay_apart() -> None:
    sibling = {**face("b", BOB), "embedding": [0.6, 0.8, 0, 0, 0, 0, 0, 0]}  # 0.60 like "a"
    assert visit_summary(visit(*[[face("a", ALICE)]] * 4, *[[sibling]] * 3)) == "Alice and Bob at front"


@pytest.mark.unit
def test_two_lookalikes_in_one_frame_are_two_people() -> None:
    assert unknown_track_count(visit(*[[face("a"), face("a", at=THERE)]] * 2)) == 2


@pytest.mark.unit
def test_unclear_faces_do_not_become_extra_people() -> None:
    agg = visit([face("a", ALICE)], [face("g", clear=False)], [face("a", ALICE)], [face("h", at=THERE, clear=False)])
    assert visit_summary(agg) == "Alice at front"
    assert agg.unclear_face_sightings == 2
    assert [t["hits"] for t in agg.tracks.values()] == [3]


@pytest.mark.unit
def test_visit_with_only_unclear_faces_says_so() -> None:
    agg = visit([face("a", clear=False)], [face("b", clear=False)])
    assert visit_summary(agg) == "Visit at front (somebody, face not clear enough)"
    assert visit_summary(visit([])) == "Visit at front (no faces)"


@pytest.mark.unit
def test_faces_without_embeddings_are_followed_by_place() -> None:
    assert unknown_track_count(visit([face(None)], [face(None)], [face(None, at=THERE)])) == 2


@pytest.mark.unit
def test_more_than_three_names_are_shortened() -> None:
    people = [
        {"matched": True, "identity_id": str(i), "display_name": f"P{i}", "similarity": 0.9 - i / 10, "bbox": [i * 60, 0, i * 60 + 50, 50]}
        for i in range(5)
    ]
    assert visit_summary(visit(people)) == "P0, P1, P2 +2 more at front"


@pytest.mark.unit
def test_full_visit_continues_in_a_new_one() -> None:
    store = InMemoryVisitStore()

    def record(i: int, ts: int):
        return record_frame_faces(
            store, visit_id="v", device_id="d", camera_name="front", location=None, request_id=f"r{i}", s3_key="k",
            timestamp_ms=ts, faces=[face("a")], ttl_seconds=60, max_frames=2, idle_seconds=60,
        )

    record(1, 1000)
    full = mark_finalized(store, record(2, 2000), ttl_seconds=60)
    assert record(2, 2000).finalized  # a retry of the last frame
    following = record(3, 2000)  # some devices repeat timestamps
    assert (following.finalized, following.request_ids) == (False, ["r3"])
    assert following.event_request_id != full.event_request_id


@pytest.mark.unit
def test_state_survives_storage_and_drops_embeddings_when_closed() -> None:
    agg = visit(*[[face("a", ALICE), face("g", at=THERE, clear=False)]] * 5)
    again = VisitAggregate.from_dict(agg.to_dict())
    assert again == agg
    assert len(agg.tracks["t1"]["embeddings"]) == 3
    store = InMemoryVisitStore()
    mark_finalized(store, agg, ttl_seconds=1)
    assert "embeddings" not in str(store.load("d", "v").to_dict())


@pytest.mark.unit
def test_visit_left_open_by_the_previous_version_can_be_finished() -> None:
    store = InMemoryVisitStore()
    old = VisitAggregate.from_dict({
        "visit_id": "v", "device_id": "d", "camera_name": "front", "frame_count": 1, "request_ids": ["r0"],
        "last_ts_ms": 0, "next_track_seq": 3,
        "identities": {ALICE: {"identity_id": ALICE, "display_name": "Alice", "max_similarity": 0.8, "hits": 1, "track_id": "t1"}},
        "tracks": {"t2": {"track_id": "t2", "identity_id": None, "display_name": None, "max_similarity": 0.0, "hits": 1, "last_bbox": THERE, "embedding": LOOKS["b"]}, "t1": {"track_id": "t1", "identity_id": ALICE, "display_name": "Alice", "max_similarity": 0.8, "hits": 1, "last_bbox": HERE, "embedding": LOOKS["a"]}},
    })
    store.save(old, ttl_seconds=60)
    agg = record_frame_faces(
        store, visit_id="v", device_id="d", camera_name="front", location=None, request_id="r1", s3_key="k",
        timestamp_ms=500, faces=[face("a", ALICE), face("b", at=THERE)], ttl_seconds=60, min_matches=2,
    )
    assert visit_summary(agg) == "Alice and 1 unknown at front"
