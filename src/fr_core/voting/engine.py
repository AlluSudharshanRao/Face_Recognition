"""Consensus and cooldown per person over a sliding window of recent frames.

Every face in a frame votes. Anybody seen in ``min_matches`` recent frames is reported:
by name if enough of those sightings matched, otherwise as unknown. Unrecognised people are
told apart by their faces, so one being on cooldown does not silence the next stranger.
A name is never trusted against the face: somebody who matches Alice once but looks nothing
like the Alice seen a moment ago is somebody else.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fr_core.embeddings.similarity import best_cosine
from fr_core.schemas import FrameIncomingMessage
from fr_core.voting.store import VotingStore
from fr_core.voting.types import SeenFace, VoteDecision, VoteResult

_MAX_REQUEST_ID_CHARS = 100

# Votes are compared by the time of their frames, so keeping them longer is harmless. They must
# outlive an outage: the frame that completes a report may only be saved after a long retry.
_STATE_TTL_SECONDS = 24 * 3600

# Somebody seen clearly and reported this recently, who is now only blurry, is the same person.
_WALKING_AWAY_MS = 10_000

# Looks remembered of a reported person: the first ones, and the latest to follow a turning head.
_FIRST_LOOKS, _LATEST_LOOKS = 3, 5

# State document: {"version": ..., "frames": [newest first], "reported": [...], "pending": {...}}
# Change the version with the format: state written by another version is dropped, because
# failing on it would set aside every frame of that camera until the state expires.
_STATE_VERSION = 1
Frame = dict[str, Any]
Face = dict[str, Any]
Person = dict[str, Any]


class TemporalVoter:
    def __init__(
        self,
        store: VotingStore,
        *,
        window_size: int,
        window_seconds: int,
        min_matches: int,
        cooldown_seconds: int,
        same_person_similarity: float = 0.4,
    ) -> None:
        self._store = store
        self._window_size = window_size
        self._window_seconds = window_seconds
        self._min_matches = min_matches
        self._cooldown_seconds = cooldown_seconds
        self._same_person = same_person_similarity
        self._ttl_seconds = max(window_seconds * 2, cooldown_seconds, _STATE_TTL_SECONDS)

    def record(self, source: FrameIncomingMessage, faces: list[SeenFace]) -> list[VoteDecision]:
        """Add one frame's faces and decide who to report now.

        Nothing is put on cooldown until ``finalize``, so a frame whose events could not be
        saved can be recorded again and reaches the same decisions.
        """
        return self._store.update(
            source.device_id, source.camera_name,
            lambda state: self._record(state, source, faces), ttl_seconds=self._ttl_seconds,
        )

    def finalize(self, device_id: str, camera_name: str, request_id: str) -> None:
        """Start the cooldown for everyone this frame reported. Safe to repeat."""
        self._store.update(
            device_id, camera_name,
            lambda state: self._finalize(state, request_id), ttl_seconds=self._ttl_seconds,
        )

    def _record(
        self, state: dict[str, Any], source: FrameIncomingMessage, faces: list[SeenFace],
    ) -> list[VoteDecision]:
        if state.get("version") != _STATE_VERSION:
            state.clear()
            state["version"] = _STATE_VERSION
        now = time.time()
        reported = [r for r in state.get("reported", []) if r["until"] > now]
        frames: list[Frame] = state.get("frames", [])
        current = next((f for f in frames if f["request_id"] == source.request_id), None)
        is_new = current is None
        if current is None:
            current = {
                "request_id": source.request_id,
                "ts_ms": source.timestamp_ms,
                "source": source.model_dump(mode="json"),
                "face_count": len(faces),
                "faces": [_face_state(face) for face in faces],
            }
            frames = [current, *frames][: self._window_size]

        # Either side, because frames can arrive slightly out of order.
        recent = [f for f in frames if abs(source.timestamp_ms - f["ts_ms"]) <= self._window_seconds * 1000]
        groups, seen_again = self._group(recent, reported, current if is_new else None)
        decisions, pending = self._decide(current, groups, reported, seen_again)

        state["frames"] = frames
        state["reported"] = reported
        state["pending"] = {"request_id": source.request_id, "people": [_report(g) for g in pending]}
        return decisions

    def _finalize(self, state: dict[str, Any], request_id: str) -> None:
        pending = state.get("pending") or {}
        if pending.get("request_id") != request_id:
            return
        until = time.time() + self._cooldown_seconds
        for person in pending["people"]:
            # Votes that led to a report must not lead to another one after the cooldown.
            used = person.pop("used")
            for face in (f for frame in state["frames"] for f in frame["faces"]):
                face["used"] = face["used"] or face["id"] in used
            state["reported"].append({**person, "until": until})
        state["pending"] = None

    def _group(
        self, recent: list[Frame], reported: list[Person], new_frame: Frame | None,
    ) -> tuple[list[Person], dict[int, dict[str, str]]]:
        """Sort recent faces into people nobody was told about yet.

        Also returns where each reported person was seen: {index: {request_id: face id}}.
        """
        groups: list[Person] = []
        seen_again: dict[int, dict[str, str]] = {i: {} for i in range(len(reported))}
        # Nobody is in a frame twice, so whoever was found in it cannot be another face there.
        present: dict[str, list[Person]] = {frame["request_id"]: [] for frame in recent}

        def put(face: Face, person: Person | None, frame: Frame) -> None:
            if person is None:
                person = _new_group(face["identity_id"])
                groups.append(person)
            present[frame["request_id"]].append(person)
            if "faces" in person:
                _join(person, face, frame)
                return
            index = next(i for i, r in enumerate(reported) if r is person)
            seen_again[index][frame["request_id"]] = face["id"]
            if frame is new_frame:
                _remember(person, face, frame)

        def candidates(face: Face, frame: Frame) -> list[Person]:
            # Votes that led to a report still show who was there, but cannot lead to another.
            people = reported if face["used"] else [*groups, *reported]
            return [p for p in people if not any(p is other for other in present[frame["request_id"]])]

        for frame in recent:
            for face in (f for f in frame["faces"] if f["identity_id"]):
                same_name = [p for p in candidates(face, frame) if p["identity_id"] == face["identity_id"]]
                person = max(same_name, key=lambda p: _likeness(face, p), default=None)
                if person is not None and _likeness(face, person) >= self._same_person:
                    put(face, person, frame)
                elif not face["used"]:
                    put(face, None, frame)

        for frame in recent:
            # A recognised face can also be somebody who was reported as unknown before.
            clear = [f for f in frame["faces"] if f["clear"]]
            options = [
                [p for p in candidates(f, frame) if not f["identity_id"] or ("faces" not in p and not p["identity_id"])]
                for f in clear
            ]
            for face, person in _pair_up(clear, options, self._same_person):
                if person is not None or not (face["identity_id"] or face["used"]):
                    put(face, person, frame)

        for frame in recent:
            unclear = [f for f in frame["faces"] if not f["clear"]]
            options = [
                [p for p in candidates(f, frame) if "faces" not in p or any(seen["clear"] for _, seen in p["faces"])]
                for f in unclear
            ]
            left: list[Face] = []
            for face, person in _pair_up(unclear, options, self._same_person):
                if person is not None:
                    put(face, person, frame)
                elif not face["used"]:
                    left.append(face)
            for face in _worth_telling(left, frame, reported):
                put(face, None, frame)
        return groups, seen_again

    def _decide(
        self, current: Frame, groups: list[Person], reported: list[Person], seen_again: dict[int, dict[str, str]],
    ) -> tuple[list[VoteDecision], list[Person]]:
        decisions: list[VoteDecision] = []
        pending: list[Person] = []
        strangers: list[Person] = []  # seen often enough
        waiting: list[Person] = []  # unrecognised, and nobody was told about them
        for group in groups:
            # Somebody reported as unknown who matches now: only the name can be news.
            told = [i for i, r in enumerate(reported) if not r["identity_id"] and self._is_same(group, r, seen_again[i])]
            group["seen"] = len(set(group["frames"]).union(*(seen_again[i] for i in told)))
            if told:
                continue
            if any(not f["identity_id"] for _, f in group["faces"]):
                waiting.append(group)
            if group["seen"] >= self._min_matches and not self._is_named(group):
                strangers.append(group)

        here = [g for g in groups if current["request_id"] in g["frames"]]
        for identity_id in dict.fromkeys(g["identity_id"] for g in here if g["identity_id"]):
            # Usually one group; more if their looks differ a lot, for example with and without glasses.
            theirs = [g for g in groups if g["identity_id"] == identity_id and not any(g is s for s in strangers)]
            likely = [g for g in theirs if self._is_named(g) or 2 * _match_count(g) > g["seen"]]
            count = sum(map(_match_count, likely))
            person = uuid.UUID(identity_id)
            if count < self._min_matches and not any(self._is_named(g) for g in theirs):
                if theirs:
                    decisions.append(VoteDecision(VoteResult.PENDING, identity_id=person, vote_count=count))
                continue
            waiting = [g for g in waiting if not (self._is_named(g) and g["identity_id"] == identity_id)]
            if any(r["identity_id"] == identity_id for r in reported):
                decisions.append(VoteDecision(VoteResult.COOLDOWN, identity_id=person, vote_count=count))
                continue
            group = max(likely, key=_match_count)
            frame, best = max(
                ((frame, f) for g in likely for frame, f in g["faces"] if f["identity_id"]),
                key=lambda m: (m[1]["similarity"] or 0.0, m[0]["ts_ms"]),
            )
            decisions.append(
                VoteDecision(
                    VoteResult.COMMIT_MATCH,
                    identity_id=person,
                    similarity=best["similarity"],
                    vote_count=count,
                    source=FrameIncomingMessage.model_validate(frame["source"]),
                    event_request_id=_event_request_id(frame, identity_id),
                )
            )
            pending.append(group)
            waiting = [g for g in waiting if g is not group]

        strangers = [g for g in strangers if current["request_id"] in g["frames"]]
        count = max((g["seen"] for g in strangers), default=0)
        if not strangers:
            # Normally one stranger is seen often enough. If nobody is, several brief or blurry
            # appearances together still mean somebody unknown is at the door.
            frames = {frame["request_id"] for g in waiting for frame, f in g["faces"] if not f["identity_id"]}
            count = len(frames)
            if current["request_id"] not in frames:
                count = 0
            elif count >= self._min_matches:
                strangers = waiting
        if strangers:
            clear_people = sum(1 for g in strangers if any(f["clear"] for _, f in g["faces"]))
            decisions.append(
                VoteDecision(
                    VoteResult.COMMIT_UNKNOWN,
                    vote_count=count,
                    source=FrameIncomingMessage.model_validate(current["source"]),
                    event_request_id=_event_request_id(current, None),
                    people_count=max(1, clear_people),
                    unclear=clear_people == 0,
                    possible_identities=tuple(_possible_identity(g) for g in strangers if g["identity_id"]),
                )
            )
            # Only the name is in doubt: if it is confirmed later, that is worth an event.
            pending.extend({**g, "identity_id": None} for g in strangers)
        elif count:
            decisions.append(VoteDecision(VoteResult.PENDING, vote_count=count))
        if not decisions and current["faces"]:
            decisions.append(VoteDecision(VoteResult.COOLDOWN))
        return decisions, pending

    def _is_named(self, group: Person) -> bool:
        """Matching in most of the frames is enough.

        Somebody who matches less often may only look similar, so they are reported without
        vouching for the name.
        """
        matches = _match_count(group)
        return matches >= self._min_matches or (group["seen"] >= self._min_matches and 2 * matches > group["seen"])

    def _is_same(self, group: Person, reported: Person, seen_at: dict[str, str]) -> bool:
        if max((_likeness(f, reported) for _, f in group["faces"]), default=0.0) < self._same_person:
            return False
        # Two faces in one frame are two people, however alike they look.
        return all(seen_at.get(frame["request_id"], f["id"]) == f["id"] for frame, f in group["faces"])


def _worth_telling(unclear: list[Face], frame: Frame, reported: list[Person]) -> list[Face]:
    """Unclear faces cannot be told apart, so they only count when nobody is seen clearly.

    Then they are reported once per cooldown, if they are not the people seen just before.
    """
    if any(f["clear"] for f in frame["faces"]) or any(r["unclear"] for r in reported):
        return []
    leaving = [r for r in reported if abs(frame["ts_ms"] - r["last_ts_ms"]) <= _WALKING_AWAY_MS]
    return unclear[len(leaving):]


def _new_group(identity_id: str | None) -> Person:
    """Sightings of one person nobody was told about yet."""
    return {"identity_id": identity_id, "embeddings": [], "faces": [], "frames": set()}


def _match_count(group: Person) -> int:
    return sum(1 for _, f in group["faces"] if f["identity_id"])


def _likeness(face: Face, person: Person) -> float:
    if not face["embedding"] and face["identity_id"] and face["identity_id"] == person["identity_id"]:
        return 1.0  # nothing but the name to go by
    return best_cosine(face["embedding"], person["embeddings"])


def _join(group: Person, face: Face, frame: Frame) -> None:
    group["faces"].append((frame, face))
    group["frames"].add(frame["request_id"])
    group["embeddings"].append(face["embedding"])


def _remember(person: Person, face: Face, frame: Frame) -> None:
    """Keep following a reported person, whose looks change as they turn."""
    if face["clear"]:
        person["last_ts_ms"] = max(person["last_ts_ms"], frame["ts_ms"])
        looks = [*person["embeddings"], face["embedding"]]
        if len(looks) > _FIRST_LOOKS + _LATEST_LOOKS:
            del looks[_FIRST_LOOKS]
        person["embeddings"] = looks


def _possible_identity(group: Person) -> dict[str, Any]:
    best = max((f for _, f in group["faces"] if f["identity_id"]), key=lambda f: f["similarity"] or 0.0)
    return {key: best[key] for key in ("identity_id", "display_name", "similarity")}


def _face_state(face: SeenFace) -> Face:
    return {
        "id": uuid.uuid4().hex,
        "identity_id": str(face.identity_id) if face.identity_id else None,
        "display_name": face.display_name,
        "similarity": face.similarity,
        "embedding": [round(x, 4) for x in face.embedding],
        # A match is proof enough that the face could be read.
        "clear": face.clear or face.identity_id is not None,
        "used": False,  # already led to a report
    }


def _report(group: Person) -> dict[str, Any]:
    """One person to keep quiet about during the cooldown."""
    faces = [f for _, f in group["faces"]]
    return {
        "identity_id": group["identity_id"],
        "embeddings": [f["embedding"] for f in faces if f["clear"]][: _FIRST_LOOKS + _LATEST_LOOKS],
        "unclear": not any(f["clear"] for f in faces),
        "last_ts_ms": max(frame["ts_ms"] for frame, _ in group["faces"]),
        # An unknown person's matches still count towards confirming the name.
        "used": [f["id"] for f in faces if group["identity_id"] or not f["identity_id"]],
    }


def _pair_up(
    faces: list[Face], options: list[list[Person]], min_similarity: float,
) -> list[tuple[Face, Person | None]]:
    """Match the faces of one frame to people, best first; nobody is matched twice."""
    links = [
        (_likeness(face, person), i, person)
        for i, (face, people) in enumerate(zip(faces, options, strict=True))
        for person in people
    ]
    chosen: dict[int, Person] = {}
    for score, i, person in sorted(links, key=lambda link: link[0], reverse=True):
        if score >= min_similarity and i not in chosen and not any(person is p for p in chosen.values()):
            chosen[i] = person
    return [(face, chosen.get(i)) for i, face in enumerate(faces)]


def _event_request_id(frame: Frame, identity_id: str | None) -> str:
    """The frame's id if it shows only this person, else one that is unique per person."""
    request_id = str(frame["request_id"])
    if frame["face_count"] == 1 and all(f["identity_id"] == identity_id for f in frame["faces"]):
        return request_id
    combined = f"{request_id}:{identity_id or 'unknown'}"
    if len(combined) > _MAX_REQUEST_ID_CHARS:
        return uuid.uuid5(uuid.NAMESPACE_URL, combined).hex
    return combined
