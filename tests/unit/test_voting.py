"""Who gets reported, how often, and who must stay quiet."""

from __future__ import annotations

import json
import math
import uuid

import pytest

from fr_core.schemas import FrameIncomingMessage
from fr_core.voting import engine
from fr_core.voting.engine import TemporalVoter
from fr_core.voting.store import InMemoryVotingStore
from fr_core.voting.types import SeenFace, VoteResult

ALICE, BOB = uuid.uuid4(), uuid.uuid4()
# Directions far apart stand for different people.
FACES = {name: [1.0 if i == n else 0.0 for i in range(8)] for n, name in enumerate("abcdefgh")}


def named(identity: uuid.UUID, similarity: float = 0.9, look: str = "a") -> SeenFace:
    return SeenFace(FACES[look], identity_id=identity, similarity=similarity)


def stranger(look: str) -> SeenFace:
    return SeenFace(FACES[look])


def blurry(look: str) -> SeenFace:
    return SeenFace(FACES[look], clear=False)


class Camera:
    def __init__(self, **overrides: int) -> None:
        options = {"window_size": 5, "window_seconds": 30, "min_matches": 3, "cooldown_seconds": 60, **overrides}
        self.voter = TemporalVoter(InMemoryVotingStore(), **options)
        self.count = 0
        self.log: list[str | None] = []  # who each event was about

    def message(self, request_id: str, ts: int) -> FrameIncomingMessage:
        return FrameIncomingMessage(
            request_id=request_id, device_id="d", camera_name="c", timestamp_ms=ts, s3_key=f"{request_id}.jpg",
        )

    def state(self) -> dict:
        (raw,) = self.voter._store._states.values()
        return json.loads(raw)

    def see(self, *faces: SeenFace, ts: int | None = None, request_id: str | None = None, save: bool = True):
        self.count += 1
        message = self.message(request_id or f"r{self.count}", 1000 * self.count if ts is None else ts)
        decisions = self.voter.record(message, list(faces))
        if save:
            self.voter.finalize("d", "c", message.request_id)
            self.log += [str(d.identity_id) if d.identity_id else "unknown" for d in decisions if d.commits]
        return decisions


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch):
    now = [1_000_000.0]
    monkeypatch.setattr(engine.time, "time", lambda: now[0])
    return now


@pytest.mark.unit
def test_known_person_is_reported_on_the_third_frame() -> None:
    camera = Camera()
    assert [camera.see(named(ALICE))[0].result for _ in range(2)] == [VoteResult.PENDING] * 2
    (decision,) = camera.see(named(ALICE, 0.95))
    assert (decision.result, decision.identity_id, decision.vote_count) == (VoteResult.COMMIT_MATCH, ALICE, 3)
    assert decision.similarity == 0.95


@pytest.mark.unit
def test_same_person_is_not_reported_again_during_cooldown(clock) -> None:
    camera = Camera()
    results = [camera.see(named(ALICE))[0].result for _ in range(7)]
    assert results[2] == VoteResult.COMMIT_MATCH
    assert results[3:] == [VoteResult.COOLDOWN] * 4
    clock[0] += 61
    assert camera.see(named(ALICE))[0].result == VoteResult.COMMIT_MATCH


@pytest.mark.unit
def test_everyone_in_the_picture_gets_their_own_event() -> None:
    camera = Camera()
    for _ in range(2):
        camera.see(stranger("c"), named(ALICE), named(BOB, look="b"))
    decisions = camera.see(stranger("c"), named(ALICE), named(BOB, look="b"))
    assert {d.identity_id for d in decisions if d.commits} == {ALICE, BOB, None}
    ids = [d.event_request_id for d in decisions]
    assert len(set(ids)) == 3
    assert all(len(i) <= 100 for i in ids)


@pytest.mark.unit
def test_event_id_is_the_frame_id_when_there_is_one_face() -> None:
    camera = Camera()
    for _ in range(3):
        (decision,) = camera.see(named(ALICE))
    assert decision.event_request_id == "r3"


@pytest.mark.unit
def test_event_ids_of_long_frame_ids_still_fit_and_differ() -> None:
    camera = Camera(min_matches=1)
    decisions = camera.see(named(ALICE), named(BOB, look="b"), stranger("c"), request_id="x" * 100)
    ids = {d.event_request_id for d in decisions}
    assert len(ids) == 3 and all(len(i) <= 100 for i in ids)


@pytest.mark.unit
def test_second_stranger_is_reported_while_the_first_is_on_cooldown() -> None:
    camera = Camera()
    for _ in range(3):
        camera.see(stranger("a"))
    assert camera.log == ["unknown"]
    for _ in range(2):
        assert not any(d.commits for d in camera.see(stranger("b")))
    assert camera.see(stranger("b"))[0].result == VoteResult.COMMIT_UNKNOWN


@pytest.mark.unit
def test_stranger_joining_a_reported_stranger_is_reported_once() -> None:
    camera = Camera()
    for _ in range(3):
        camera.see(stranger("a"))
    for _ in range(8):
        camera.see(stranger("a"), stranger("b"))
    assert camera.log == ["unknown", "unknown"]


@pytest.mark.unit
def test_two_strangers_together_are_one_event_for_two_people() -> None:
    camera = Camera()
    for _ in range(3):
        decisions = camera.see(stranger("a"), stranger("b"))
    assert [(d.result, d.people_count) for d in decisions] == [(VoteResult.COMMIT_UNKNOWN, 2)]
    for _ in range(6):
        camera.see(stranger("b"), stranger("a"))
    assert camera.log == ["unknown"]


@pytest.mark.unit
def test_several_people_passing_briefly_are_not_missed() -> None:
    camera = Camera()
    for look in "abc":
        decisions = camera.see(stranger(look))
    assert (decisions[0].result, decisions[0].people_count) == (VoteResult.COMMIT_UNKNOWN, 3)
    for look in "abc":
        camera.see(stranger(look))
    assert camera.log == ["unknown"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("KKK", ["Alice"]),
        ("KKU", ["Alice"]),  # recognised in most frames
        ("KUK", ["Alice"]),
        ("KUU", ["unknown"]),
        ("UUK", ["unknown"]),
        ("KUUKUUKUU", ["unknown"]),  # and nobody is reported twice
        ("KUUUUKUUUU", ["unknown"]),
        ("KKKUUUUUU", ["Alice"]),
        ("KUUKKK", ["unknown", "Alice"]),  # the name is confirmed later
        ("UUUKKK", ["unknown", "Alice"]),
    ],
)
def test_person_who_is_not_matched_in_every_frame_is_still_reported(pattern: str, expected: list[str]) -> None:
    camera = Camera()
    for letter in pattern:
        camera.see(named(ALICE) if letter == "K" else stranger("a"))
    assert [w if w == "unknown" else "Alice" for w in camera.log] == expected


@pytest.mark.unit
def test_doubtful_name_is_passed_on_and_events_stay_separate() -> None:
    camera = Camera()
    alice = SeenFace(FACES["a"], identity_id=ALICE, similarity=0.41, display_name="Alice")
    ids = [d.event_request_id for f in (stranger("a"), stranger("a"), named(ALICE)) for d in camera.see(f) if d.commits]
    assert ids == ["r3:unknown"]  # r3 stays free for an event about Alice
    for _ in range(2):
        decisions = camera.see(alice)
    assert [d.event_request_id for d in decisions if d.commits] == ["r3"]

    camera = Camera()
    for f in (alice, stranger("a"), stranger("a")):
        decisions = camera.see(f)
    (decision,) = decisions
    assert decision.possible_identities == (
        {"identity_id": str(ALICE), "display_name": "Alice", "similarity": 0.41},
    )


@pytest.mark.unit
def test_stranger_who_turns_their_head_is_reported_once() -> None:
    camera = Camera(cooldown_seconds=3600)
    for i in range(40):
        angle = math.radians(4 * i)
        camera.see(SeenFace([math.cos(angle), math.sin(angle)]))
    assert camera.log == ["unknown"]
    assert len(camera.state()["reported"][0]["embeddings"]) == 8


@pytest.mark.unit
def test_reported_person_walking_away_blurry_is_not_a_new_visitor() -> None:
    for first in (named(ALICE), stranger("a")):
        camera = Camera()
        for _ in range(3):
            camera.see(first)
        for look in "bcdefg":
            camera.see(blurry(look))
        assert len(camera.log) == 1


@pytest.mark.unit
def test_blurry_visitors_besides_or_long_after_a_reported_person_count() -> None:
    camera = Camera()
    for _ in range(3):
        camera.see(named(ALICE))
    for _ in range(3):
        camera.see(blurry("b"), blurry("c"))  # only one of them can be Alice
    assert camera.log == [str(ALICE), "unknown"]

    camera = Camera()
    for _ in range(3):
        camera.see(named(ALICE))
    for i in range(3):
        camera.see(blurry("b"), ts=25_000 + i * 1000)
    assert camera.log == [str(ALICE), "unknown"]


@pytest.mark.unit
def test_frames_out_of_order_count() -> None:
    camera = Camera()
    for ts in (1000, 3000, 2000):
        camera.see(named(ALICE), ts=ts)
    assert camera.log == [str(ALICE)]


@pytest.mark.unit
def test_votes_outlive_an_outage() -> None:
    class Store(InMemoryVotingStore):
        ttl = 0

        def update(self, *args, ttl_seconds: int):
            self.ttl = ttl_seconds
            return super().update(*args, ttl_seconds=ttl_seconds)

    store = Store()
    camera = Camera()
    camera.voter = TemporalVoter(store, window_size=5, window_seconds=30, min_matches=3, cooldown_seconds=60)
    camera.see(named(ALICE))
    assert store.ttl >= 24 * 3600


@pytest.mark.unit
def test_lookalike_standing_next_to_a_known_person_is_reported() -> None:
    camera = Camera()
    for _ in range(3):
        camera.see(named(ALICE), stranger("a"))
    assert sorted(camera.log) == sorted([str(ALICE), "unknown"])


@pytest.mark.unit
def test_blurry_background_faces_do_not_raise_alerts() -> None:
    camera = Camera()
    for look in "bcdefgh":
        camera.see(named(ALICE), blurry(look))
    assert camera.log == [str(ALICE)]


@pytest.mark.unit
def test_visitor_who_is_only_ever_blurry_is_reported_once_per_cooldown(clock) -> None:
    camera = Camera()
    decisions = [camera.see(blurry(look))[0] for look in "abcdefgh"]
    assert camera.log == ["unknown"]
    assert decisions[2].unclear is True and decisions[2].people_count == 1
    clock[0] += 61
    camera.see(blurry("a"))
    assert camera.log == ["unknown", "unknown"]


@pytest.mark.unit
def test_clear_stranger_is_reported_after_a_blurry_alert() -> None:
    camera = Camera()
    for look in "abc":
        camera.see(blurry(look))
    for _ in range(3):
        decisions = camera.see(stranger("d"))
    assert decisions[0].result == VoteResult.COMMIT_UNKNOWN and not decisions[0].unclear


@pytest.mark.unit
def test_retry_before_saving_reaches_the_same_decision() -> None:
    camera = Camera(min_matches=2)
    camera.see(named(ALICE, 0.95), stranger("b"))
    tries = [camera.see(named(ALICE, 0.9), stranger("b"), request_id="again", ts=2000, save=False) for _ in range(3)]
    assert tries[0] == tries[1] == tries[2]
    assert [d.commits for d in tries[0]] == [True, True]
    assert tries[0][0].source.request_id == "r1"  # the best picture of Alice
    assert tries[0][0].vote_count == 2

    camera.voter.finalize("d", "c", "other frame")  # must not start anybody's cooldown
    assert all(d.commits for d in camera.see(named(ALICE), stranger("b"), request_id="again", ts=2000, save=False))
    for _ in range(2):
        camera.voter.finalize("d", "c", "again")
    assert not any(d.commits for d in camera.see(named(ALICE), stranger("b"), ts=3000))


@pytest.mark.unit
def test_old_votes_do_not_count_and_are_not_reused(clock) -> None:
    camera = Camera(cooldown_seconds=5)
    camera.see(named(ALICE), ts=0)
    camera.see(named(ALICE), ts=1000)
    assert camera.see(named(ALICE), ts=60_000)[0].vote_count == 1  # the first two are too old

    camera = Camera(cooldown_seconds=5)
    for _ in range(3):
        camera.see(named(ALICE), stranger("b"))
    clock[0] += 6  # cooldown over, but the votes are still inside the window
    assert not any(d.commits for d in camera.see(named(ALICE), stranger("b")))


@pytest.mark.unit
def test_cameras_do_not_share_state() -> None:
    voter = TemporalVoter(
        InMemoryVotingStore(), window_size=5, window_seconds=30, min_matches=2, cooldown_seconds=60,
    )
    for device, camera in (("a:b", "c"), ("a", "b:c")):
        message = FrameIncomingMessage(
            request_id="r", device_id=device, camera_name=camera, timestamp_ms=1, s3_key="k",
        )
        assert voter.record(message, [named(ALICE)])[0].vote_count == 1


@pytest.mark.unit
def test_frame_without_faces_decides_nothing() -> None:
    assert Camera().see() == []


@pytest.mark.unit
def test_poor_frame_does_not_interrupt_the_count_of_a_second_stranger() -> None:
    for poor in range(3):
        camera = Camera()
        for _ in range(3):
            camera.see(stranger("a"))
        for i in range(3):
            camera.see(blurry("b") if i == poor else stranger("b"))
        assert camera.log == ["unknown", "unknown"], poor


@pytest.mark.unit
def test_two_unclear_faces_next_to_a_clear_one_fit_at_most_one_person() -> None:
    camera = Camera()
    for _ in range(3):
        decisions = camera.see(stranger("a"), blurry("a"), blurry("a"))
    assert (camera.log, decisions[0].people_count) == (["unknown"], 1)


@pytest.mark.unit
def test_extreme_settings_and_empty_embeddings() -> None:
    camera = Camera(window_size=1, min_matches=1)
    for face in (SeenFace([]), named(ALICE), stranger("b"), SeenFace([], identity_id=BOB)):
        camera.see(face)
    assert camera.log == ["unknown", str(ALICE), "unknown", str(BOB)]


def _log(camera: Camera) -> list[str]:
    return [who if who == "unknown" else "Alice" for who in camera.log]


@pytest.mark.unit
@pytest.mark.parametrize("alice_frames", [2, 3])
@pytest.mark.parametrize("wrong", [0, 1, 2, 4])
def test_false_match_after_alice_does_not_hide_a_stranger(alice_frames: int, wrong: int) -> None:
    camera = Camera()
    for _ in range(alice_frames):
        camera.see(named(ALICE))
    for i in range(10):
        camera.see(named(ALICE, 0.41, look="b") if i == wrong else stranger("b"))
    assert _log(camera).count("unknown") == 1
    assert _log(camera).count("Alice") <= 1


@pytest.mark.unit
def test_alice_matched_by_very_different_photos_is_reported_once() -> None:
    camera = Camera()
    for look in "abababaabbab":
        camera.see(named(ALICE, look=look))
    assert _log(camera) == ["Alice"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("UUUKUK", ["unknown"]),  # two matches in five frames do not confirm a name
        ("UUUKKUU", ["unknown"]),
        ("UUUKUUUU", ["unknown"]),  # nor do they make somebody new
        ("UUUKUKK", ["unknown", "Alice"]),
    ],
)
def test_after_an_unknown_report_only_a_confirmed_name_is_news(pattern: str, expected: list[str]) -> None:
    for turn in range(0, 12, 3):  # the face changes a little from frame to frame
        camera = Camera()
        for i, letter in enumerate(pattern):
            angle = math.radians(turn * (i % 4))
            look = [math.cos(angle), math.sin(angle)]
            camera.see(SeenFace(look, identity_id=ALICE, similarity=0.45) if letter == "K" else SeenFace(look))
        assert _log(camera) == expected


@pytest.mark.unit
def test_blurry_people_behind_a_reported_person_need_frames_of_their_own() -> None:
    camera = Camera()
    for _ in range(3):
        camera.see(named(ALICE), blurry("b"), blurry("c"))
    results = [camera.see(blurry("b"), blurry("c"))[0].result for _ in range(3)]
    assert results == [VoteResult.PENDING, VoteResult.PENDING, VoteResult.COMMIT_UNKNOWN]


@pytest.mark.unit
@pytest.mark.parametrize("gap", [3, 9, 11])
def test_blurry_visitor_is_not_silenced_for_long_by_the_previous_one(gap: int) -> None:
    camera = Camera()
    for ts in (1000, 2000, 3000):
        camera.see(stranger("a"), ts=ts)
    reported_at = None
    for i in range(20):
        ts = 3000 + (gap + i) * 1000
        if any(d.commits for d in camera.see(blurry("b"), ts=ts)):
            reported_at = reported_at or ts
    assert reported_at is not None and reported_at <= 3000 + 14_000


@pytest.mark.unit
def test_replayed_frame_always_gets_an_answer() -> None:
    camera = Camera()
    for _ in range(2):
        camera.see(named(ALICE))
    camera.see(named(ALICE), request_id="lost", ts=3000, save=False)
    camera.see(named(ALICE), ts=4000)
    assert [d.result for d in camera.see(named(ALICE), request_id="lost", ts=3000)] == [VoteResult.COOLDOWN]


@pytest.mark.unit
def test_state_of_another_version_is_dropped_instead_of_failing() -> None:
    camera = Camera()
    camera.see(named(ALICE))
    ((key, raw),) = camera.voter._store._states.items()
    old = json.loads(raw)
    del old["version"], old["frames"][0]["faces"][0]["used"]
    camera.voter._store._states[key] = json.dumps(old)
    results = [camera.see(named(ALICE))[0].result for _ in range(3)]
    assert results == [VoteResult.PENDING, VoteResult.PENDING, VoteResult.COMMIT_MATCH]
