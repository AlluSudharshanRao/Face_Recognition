"""Aggregate multi-face matches across frames that share a visit_id."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import redis

from fr_core.detection.kinds import phrase, shown, sort_key
from fr_core.embeddings.similarity import best_cosine
from fr_core.settings import AppSettings


# An open visit is closed by the worker, never by Redis expiry. This only limits how long
# its state survives if no worker ever comes back.
OPEN_VISIT_TTL_SECONDS = 7 * 24 * 3600

_OPEN_VISITS_KEY = "fr:visits:open"


def visit_event_request_id(key: str) -> str:
    """Event.request_id for a visit (the prefix avoids clashing with frame ids)."""
    return f"visit:{key.strip()}"


def _visit_key(device_id: str, visit_id: str) -> str:
    # JSON keeps ("a:b", "c") and ("a", "b:c") apart.
    return f"fr:visit:{json.dumps([device_id, visit_id.strip()])}"


def _iou(a: list[float], b: list[float]) -> float:
    if len(a) < 4 or len(b) < 4:
        return 0.0
    ax1, ay1, ax2, ay2 = (float(a[0]), float(a[1]), float(a[2]), float(a[3]))
    bx1, by1, bx2, by2 = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    denom = area_a + area_b - inter
    return inter / denom if denom > 0 else 0.0


# A track needs this share of its clear looks to match somebody before it carries their name,
# so that a couple of lucky matches cannot name a person who mostly did not match.
MIN_NAMED_SHARE = 0.3

# Faces of different people score below this. Between it and the tracking threshold a face is
# linked only if it is also in the same place.
_MAYBE_SAME_PERSON = 0.25
_SAME_PLACE_MAX_GAP_MS = 5_000
_EMBEDDINGS_PER_TRACK = 3

# Sightings a few frames apart belong to one stretch of time on screen; a longer gap starts another.
_SAME_STRETCH_MAX_FRAMES = 2


@dataclass
class VisitAggregate:
    visit_id: str
    device_id: str
    camera_name: str
    location: str | None = None
    frame_count: int = 0
    request_ids: list[str] = field(default_factory=list)
    s3_keys: list[str] = field(default_factory=list)
    last_ts_ms: int = 0
    first_ts_ms: int | None = None  # None: not known (a visit begun before it was kept)
    identities: dict[str, dict[str, Any]] = field(default_factory=dict)
    tracks: dict[str, dict[str, Any]] = field(default_factory=dict)
    next_track_seq: int = 1
    unknown_face_sightings: int = 0
    max_unknowns_in_one_frame: int = 0
    unclear_face_sightings: int = 0
    face_frames: int = 0  # frames with at least one readable face
    things: dict[str, dict[str, Any]] = field(default_factory=dict)  # by kind: see ``_record_things``
    min_matches: int = 1
    finalized: bool = False
    partition: int | None = None

    @property
    def event_request_id(self) -> str:
        """Unique per visit: a device that reuses a visit_id later still gets a new event."""
        return visit_event_request_id(self.request_ids[0] if self.request_ids else self.visit_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "visit_id": self.visit_id,
            "device_id": self.device_id,
            "camera_name": self.camera_name,
            "location": self.location,
            "frame_count": self.frame_count,
            "request_ids": list(self.request_ids),
            "s3_keys": list(self.s3_keys),
            "last_ts_ms": self.last_ts_ms,
            "first_ts_ms": self.first_ts_ms,
            "identities": dict(self.identities),
            "tracks": dict(self.tracks),
            "next_track_seq": self.next_track_seq,
            "unknown_face_sightings": self.unknown_face_sightings,
            "max_unknowns_in_one_frame": self.max_unknowns_in_one_frame,
            "unclear_face_sightings": self.unclear_face_sightings,
            "face_frames": self.face_frames,
            "things": dict(self.things),
            "min_matches": self.min_matches,
            "finalized": self.finalized,
            "partition": self.partition,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VisitAggregate:
        return cls(
            visit_id=str(data["visit_id"]),
            device_id=str(data["device_id"]),
            camera_name=str(data["camera_name"]),
            location=data.get("location"),
            frame_count=int(data.get("frame_count") or 0),
            request_ids=list(data.get("request_ids") or []),
            s3_keys=list(data.get("s3_keys") or []),
            last_ts_ms=int(data.get("last_ts_ms") or 0),
            first_ts_ms=None if data.get("first_ts_ms") is None else int(data["first_ts_ms"]),
            identities=dict(data.get("identities") or {}),
            tracks={tid: _current_track(data, track) for tid, track in (data.get("tracks") or {}).items()},
            next_track_seq=int(data.get("next_track_seq") or 1),
            unknown_face_sightings=int(data.get("unknown_face_sightings") or 0),
            max_unknowns_in_one_frame=int(data.get("max_unknowns_in_one_frame") or 0),
            unclear_face_sightings=int(data.get("unclear_face_sightings") or 0),
            face_frames=int(data.get("face_frames", data.get("frame_count")) or 0),
            things=dict(data.get("things") or {}),
            min_matches=int(data.get("min_matches") or 1),
            finalized=bool(data.get("finalized")),
            partition=data.get("partition"),
        )


def _current_track(visit: dict[str, Any], track: dict[str, Any]) -> dict[str, Any]:
    """Complete a track of a visit that was open when the worker was upgraded."""
    if "matches" in track:
        return track
    track = {**track, "clear_hits": track.get("hits", 0), "last_ts_ms": visit.get("last_ts_ms") or 0, "matches": {}}
    if embedding := track.pop("embedding", None):
        track["embeddings"] = [embedding]
    if identity_id := track.get("identity_id"):
        entry = (visit.get("identities") or {}).get(identity_id) or {}
        track["matches"][identity_id] = min(int(entry.get("hits") or 1), int(track.get("hits") or 1))
    return track


class VisitStore(Protocol):
    def load(self, device_id: str, visit_id: str) -> VisitAggregate | None:
        ...

    def save(self, aggregate: VisitAggregate, *, ttl_seconds: int) -> None:
        ...

    def list_idle(self, saved_before: float) -> list[VisitAggregate]:
        """Open visits last saved at or before this Unix time, oldest first."""
        ...


class RedisVisitStore:
    def __init__(self, client) -> None:
        self._client = client

    def load(self, device_id: str, visit_id: str) -> VisitAggregate | None:
        return self._load_key(_visit_key(device_id, visit_id))

    def _load_key(self, key: str) -> VisitAggregate | None:
        raw = self._client.get(key)
        if not raw:
            return None
        return VisitAggregate.from_dict(json.loads(raw))

    def save(self, aggregate: VisitAggregate, *, ttl_seconds: int) -> None:
        key = _visit_key(aggregate.device_id, aggregate.visit_id)
        pipe = self._client.pipeline()
        pipe.set(key, json.dumps(aggregate.to_dict()), ex=ttl_seconds)
        if aggregate.finalized:
            pipe.zrem(_OPEN_VISITS_KEY, key)
        else:
            pipe.zadd(_OPEN_VISITS_KEY, {key: time.time()})
        pipe.execute()

    def list_idle(self, saved_before: float) -> list[VisitAggregate]:
        idle: list[VisitAggregate] = []
        for key in self._client.zrangebyscore(_OPEN_VISITS_KEY, "-inf", saved_before):
            aggregate = self._load_key(key)
            if aggregate is None or aggregate.finalized:
                self._client.zrem(_OPEN_VISITS_KEY, key)
            else:
                idle.append(aggregate)
        return idle

    def find_person(self, identity_id: str) -> list[VisitAggregate]:
        """Visits in Redis, open or just closed, in which this person was recognised."""
        return [
            VisitAggregate.from_dict(json.loads(raw))
            for key in self._client.scan_iter("fr:visit:*", count=500)
            if identity_id in (raw := self._client.get(key) or "")
        ]

    def forget_person(self, identity_id: str) -> None:
        """Remove somebody from these visits. The caller keeps workers from saving meanwhile."""
        for visit in self.find_person(identity_id):
            _remove_person(visit, identity_id)
            key = _visit_key(visit.device_id, visit.visit_id)
            # Not save(): that would restart the time after which the visit counts as over.
            self._client.set(key, json.dumps(visit.to_dict()), keepttl=True, xx=True)


class InMemoryVisitStore:
    """Test double without Redis."""

    def __init__(self) -> None:
        self._data: dict[str, VisitAggregate] = {}
        self._saved_at: dict[str, float] = {}
        self._lock = threading.Lock()

    def load(self, device_id: str, visit_id: str) -> VisitAggregate | None:
        with self._lock:
            agg = self._data.get(_visit_key(device_id, visit_id))
            return VisitAggregate.from_dict(agg.to_dict()) if agg else None

    def save(self, aggregate: VisitAggregate, *, ttl_seconds: int) -> None:
        _ = ttl_seconds
        with self._lock:
            key = _visit_key(aggregate.device_id, aggregate.visit_id)
            self._data[key] = VisitAggregate.from_dict(aggregate.to_dict())
            self._saved_at[key] = time.time()

    def list_idle(self, saved_before: float) -> list[VisitAggregate]:
        with self._lock:
            keys = sorted(self._data, key=self._saved_at.__getitem__)
            return [
                VisitAggregate.from_dict(self._data[key].to_dict())
                for key in keys
                if self._saved_at[key] <= saved_before and not self._data[key].finalized
            ]


def build_visit_store(settings: AppSettings, store: VisitStore | None = None) -> VisitStore:
    if store is not None:
        return store
    client = redis.from_url(settings.redis_url, decode_responses=True)
    return RedisVisitStore(client)


def _new_track_id(agg: VisitAggregate) -> str:
    tid = f"t{agg.next_track_seq}"
    agg.next_track_seq += 1
    return tid


def _link_score(
    track: dict[str, Any], face: dict[str, Any], *, timestamp_ms: int, iou_threshold: float, emb_threshold: float,
) -> float | None:
    """How strongly a face belongs to a track, or None if it does not."""
    identity_id, owner = face.get("identity_id"), track.get("identity_id")
    if identity_id and owner and identity_id != owner:
        return None

    embedding, known = face.get("embedding"), track.get("embeddings")
    similarity = best_cosine(embedding, known) if embedding and known else None
    same_name = bool(identity_id) and identity_id == owner
    if similarity is None and same_name:
        return 3.0
    if similarity is not None and similarity >= emb_threshold:
        # The same name alone is no proof: one of the two matches can be a mistake.
        return 1.0 + similarity + same_name

    # Otherwise rely on position, unless a clear look says it is somebody else.
    if similarity is not None and face.get("clear", True) and similarity < _MAYBE_SAME_PERSON:
        return None
    if abs(timestamp_ms - int(track.get("last_ts_ms") or 0)) > _SAME_PLACE_MAX_GAP_MS:
        return None
    overlap = _iou(list(face.get("bbox") or []), list(track.get("last_bbox") or []))
    return overlap if overlap > 0 and overlap >= iou_threshold else None


def _assign_tracks(agg: VisitAggregate, faces: list[dict[str, Any]], **limits: Any) -> list[str | None]:
    """Pick a track per face, best link first: two faces in one frame are two people.

    Unreadable faces join a track they overlap, or stay without one (None).
    """
    links = []
    for i, face in enumerate(faces):
        for tid, track in agg.tracks.items():
            score = _link_score(track, face, **limits)
            if score is not None:
                links.append((score, i, tid))
    chosen: dict[int, str | None] = {}
    for _, i, tid in sorted(links, key=lambda link: link[0], reverse=True):
        if i not in chosen and tid not in chosen.values():
            chosen[i] = tid
    for i, face in enumerate(faces):
        if i not in chosen:
            chosen[i] = _new_track_id(agg) if _is_readable(face) else None
    return [chosen[i] for i in range(len(faces))]


def _is_readable(face: dict[str, Any]) -> bool:
    return bool(face.get("identity_id")) or bool(face.get("clear", True))


def _update_track(
    agg: VisitAggregate, track_id: str, face: dict[str, Any], *, timestamp_ms: int, frame: int,
) -> None:
    track = agg.tracks.setdefault(
        track_id,
        {
            "track_id": track_id,
            "identity_id": None,
            "display_name": None,
            "max_similarity": 0.0,
            "hits": 0,
            "clear_hits": 0,
            "matches": {},  # identity_id -> frames
            "last_bbox": [],
        },
    )
    track["hits"] += 1
    track["last_ts_ms"] = timestamp_ms
    if face.get("bbox"):
        track["last_bbox"] = list(face["bbox"])
    # When and where: [time, frame of the visit, match or None, box, clear]. Short, as a visit has many.
    similarity = round(float(face["similarity"]), 4) if face.get("identity_id") and face.get("similarity") is not None else None
    box = [round(float(v)) for v in face.get("bbox") or []][:4]
    track.setdefault("seen", []).append([timestamp_ms, frame, similarity, box, int(_is_readable(face))])
    if not _is_readable(face):
        return

    track["clear_hits"] = int(track.get("clear_hits") or 0) + 1
    if face.get("embedding"):
        # Keep the first look and the most recent ones, to follow a turning head.
        known = [*track.get("embeddings", []), [round(float(x), 4) for x in face["embedding"]]]
        track["embeddings"] = known if len(known) <= _EMBEDDINGS_PER_TRACK else [known[0], *known[2:]]
    if face.get("identity_id"):
        identity_id = str(face["identity_id"])
        # Linking keeps different names on different tracks, so there is only ever one here.
        track["matches"][identity_id] = track["matches"].get(identity_id, 0) + 1
        track["identity_id"] = identity_id
        track["display_name"] = face.get("display_name") or track["display_name"]
        track["max_similarity"] = max(track["max_similarity"], float(face.get("similarity") or 0.0))


def record_frame_faces(
    store: VisitStore,
    *,
    visit_id: str,
    device_id: str,
    camera_name: str,
    location: str | None,
    request_id: str,
    s3_key: str,
    timestamp_ms: int,
    faces: list[dict[str, Any]],
    ttl_seconds: int,
    things: list[dict[str, Any]] | None = None,
    iou_threshold: float = 0.25,
    emb_threshold: float = 0.40,
    idle_seconds: int = 60,
    max_frames: int | None = None,
    min_matches: int = 1,
    partition: int | None = None,
) -> VisitAggregate:
    """Merge one frame's face match rows, and the things in it, into the visit aggregate (with tracking)."""
    visit_id = visit_id.strip()
    agg = store.load(device_id, visit_id)
    if agg is not None and agg.finalized and request_id not in agg.request_ids:
        # A visit closed for being full goes on in a new one, whatever the device's clock says.
        # After any other ending, a much later frame means the device reused its visit_id.
        was_full = max_frames is not None and agg.frame_count >= max_frames
        if was_full or timestamp_ms > agg.last_ts_ms + idle_seconds * 1000:
            agg = None
    if agg is None:
        agg = VisitAggregate(
            visit_id=visit_id,
            device_id=device_id,
            camera_name=camera_name,
            location=location,
        )
    if agg.finalized or request_id in agg.request_ids:
        return agg  # late frame, or a retry of a frame that is already counted

    agg.frame_count += 1
    agg.request_ids.append(request_id)
    frame = len(agg.request_ids) - 1
    agg.first_ts_ms = timestamp_ms if agg.first_ts_ms is None else min(agg.first_ts_ms, timestamp_ms)
    if s3_key:
        agg.s3_keys.append(s3_key)

    agg.partition = partition
    agg.min_matches = min_matches
    agg.camera_name = camera_name
    if location is not None:
        agg.location = location
    agg.last_ts_ms = max(agg.last_ts_ms, timestamp_ms)

    unknown_in_frame = 0
    track_ids = _assign_tracks(
        agg, faces, timestamp_ms=timestamp_ms, iou_threshold=iou_threshold, emb_threshold=emb_threshold,
    )
    for face, track_id in zip(faces, track_ids, strict=True):
        if track_id is not None:
            _update_track(agg, track_id, face, timestamp_ms=timestamp_ms, frame=frame)
        if not _is_readable(face):
            agg.unclear_face_sightings += 1
        elif face.get("identity_id"):
            iid = str(face["identity_id"])
            entry = agg.identities.setdefault(
                iid, {"identity_id": iid, "display_name": "", "max_similarity": 0.0, "hits": 0},
            )
            entry["hits"] += 1
            entry["max_similarity"] = max(entry["max_similarity"], float(face.get("similarity") or 0.0))
            entry["track_id"] = track_id
            entry["display_name"] = str(face.get("display_name") or entry["display_name"])
        else:
            unknown_in_frame += 1

    agg.face_frames += any(_is_readable(face) for face in faces)
    agg.unknown_face_sightings += unknown_in_frame
    agg.max_unknowns_in_one_frame = max(agg.max_unknowns_in_one_frame, unknown_in_frame)
    _record_things(agg, things or [], timestamp_ms=timestamp_ms, frame=frame)
    store.save(agg, ttl_seconds=max(ttl_seconds, OPEN_VISIT_TTL_SECONDS))
    return agg


def _record_things(agg: VisitAggregate, things: list[dict[str, Any]], *, timestamp_ms: int, frame: int) -> None:
    """Each kind of thing in the visit: how many were in one frame at most, its surest sighting, and in
    ``seen`` every frame it was in, as [time, frame, how many, surest, its box]."""
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for thing in things:
        by_kind.setdefault(str(thing["kind"]), []).append(thing)
    for kind, found in by_kind.items():
        best = max(found, key=lambda t: float(t["confidence"]))
        confidence = round(float(best["confidence"]), 3)
        entry = agg.things.setdefault(kind, {
            "kind": kind, "category": best["category"], "most_at_once": 0, "frames": 0,
            "best_confidence": 0.0, "best_frame": frame, "best_bbox": [], "seen": [],
        })
        entry["frames"] += 1
        entry["most_at_once"] = max(entry["most_at_once"], len(found))
        if confidence > entry["best_confidence"]:
            entry.update(best_confidence=confidence, best_frame=frame, best_bbox=list(best["bbox"]))
        entry["seen"].append([timestamp_ms, frame, len(found), confidence, list(best["bbox"])])


def mark_finalized(store: VisitStore, aggregate: VisitAggregate, *, ttl_seconds: int) -> VisitAggregate:
    aggregate.finalized = True
    # Only needed until the event is saved, and no names or faces should be kept without need.
    aggregate.tracks, aggregate.identities, aggregate.things = {}, {}, {}
    store.save(aggregate, ttl_seconds=ttl_seconds)
    return aggregate


def _named_by(track: dict[str, Any]) -> tuple[str | None, int]:
    """Who this track is, if enough of it matched, and in how many frames."""
    identity_id = track.get("identity_id")
    hits, looks = int(track["matches"].get(identity_id, 0)), int(track.get("clear_hits") or 0)
    if identity_id and (2 * hits > looks or (hits >= 2 and hits >= MIN_NAMED_SHARE * looks)):
        return identity_id, hits
    return None, 0


def _remove_person(visit: VisitAggregate, identity_id: str) -> None:
    visit.identities.pop(identity_id, None)
    for track_id, track in list(visit.tracks.items()):
        if _named_by(track)[0] == identity_id:
            del visit.tracks[track_id]
            continue
        # Somebody else, who was mistaken for this person in a few frames.
        track["matches"].pop(identity_id, None)
        if track.get("identity_id") == identity_id:
            track.update(identity_id=None, display_name=None, max_similarity=0.0)


def confirmed_identities(aggregate: VisitAggregate) -> list[dict[str, Any]]:
    """People recognised often enough to put their name on the visit, most seen first."""
    # A visit with a single readable frame can only ever offer one match.
    needed = min(aggregate.min_matches, max(1, aggregate.face_frames))
    evidence: dict[str | None, int] = {}
    for track in aggregate.tracks.values():
        identity_id, hits = _named_by(track)
        evidence[identity_id] = evidence.get(identity_id, 0) + hits
    confirmed = [e for e in aggregate.identities.values() if evidence.get(e["identity_id"], 0) >= needed]
    return sorted(confirmed, key=lambda e: (e["hits"], e["max_similarity"]), reverse=True)


def possible_identities(aggregate: VisitAggregate) -> list[dict[str, Any]]:
    """People who matched, but not often enough to be sure."""
    confirmed = {e["identity_id"] for e in confirmed_identities(aggregate)}
    return [e for e in aggregate.identities.values() if e["identity_id"] not in confirmed]


def primary_identity(aggregate: VisitAggregate) -> tuple[str | None, float | None, str | None]:
    """Return (identity_id, max_similarity, display_name) for the confirmed person seen most."""
    confirmed = confirmed_identities(aggregate)
    if not confirmed:
        return None, None, None
    best = confirmed[0]
    return best["identity_id"], best["max_similarity"], best["display_name"] or None


def tracks_for_event(aggregate: VisitAggregate) -> list[dict[str, Any]]:
    """Public track rows for event/notify metadata (no embeddings)."""
    confirmed = {e["identity_id"] for e in confirmed_identities(aggregate)}
    return [
        {
            "track_id": track.get("track_id"),
            "identity_id": track.get("identity_id"),
            "display_name": track.get("display_name"),
            "confirmed": _named_by(track)[0] in confirmed,
            "max_similarity": track.get("max_similarity"),
            "hits": track.get("hits"),
            "last_bbox": track.get("last_bbox") or [],
        }
        for track in sorted(aggregate.tracks.values(), key=lambda t: int(str(t["track_id"])[1:]))
    ]


def sightings_for_event(aggregate: VisitAggregate) -> dict[str, list[list[Any]]]:
    """When and where each track was seen, for the event: see ``_update_track``."""
    return {str(tid): list(track.get("seen") or []) for tid, track in aggregate.tracks.items()}


def appearances(
    tracks: list[dict[str, Any]], sightings: dict[str, list[list[Any]]], first_ts_ms: int | None,
) -> list[dict[str, Any]]:
    """Each person's times in a visit, from its event: every sighting, and the stretches they make.

    ``offset_ms`` counts from the first frame of the visit: for a video, the time into the clip.
    """
    seen_at = [int(entry[0]) for rows in sightings.values() for entry in rows if entry]
    start = first_ts_ms if first_ts_ms is not None else min(seen_at, default=0)  # 0 is a time like any other
    found = []
    for track in tracks:
        rows = sorted((r for r in sightings.get(str(track.get("track_id"))) or [] if len(r) >= 2), key=lambda r: r[1])
        if not rows:
            continue
        seen = [
            {
                "offset_ms": max(0, int(row[0]) - start),
                "timestamp_ms": int(row[0]),
                "frame": int(row[1]),
                "similarity": row[2] if len(row) > 2 else None,
                "bbox": list(row[3]) if len(row) > 3 and row[3] else [],
                "clear": bool(row[4]) if len(row) > 4 else True,
            }
            for row in rows
        ]
        stretches = _stretches(seen)
        found.append({
            "track_id": track.get("track_id"),
            "identity_id": track.get("identity_id"),
            "display_name": track.get("display_name"),
            "confirmed": bool(track.get("confirmed")),
            "first_ms": seen[0]["offset_ms"],
            "last_ms": seen[-1]["offset_ms"],
            "segments": stretches,
            "sightings": seen,
        })
    return found


def _stretches(seen: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sightings a few frames apart at most, as one time on screen each."""
    stretches: list[dict[str, Any]] = []
    for one in seen:
        last = stretches[-1] if stretches else None
        if last is not None and one["frame"] - last["last_frame"] <= _SAME_STRETCH_MAX_FRAMES:
            last.update(end_ms=one["offset_ms"], last_frame=one["frame"], frames=last["frames"] + 1)
        else:
            stretches.append({"start_ms": one["offset_ms"], "end_ms": one["offset_ms"],
                              "first_frame": one["frame"], "last_frame": one["frame"], "frames": 1})
    return stretches


def thing_times(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    """When each kind of thing of a visit was on screen, as ``times_of_track`` for a person; animals first.

    Times count from the visit's first frame, so for a video they are times into the clip. Each time on
    screen has ``best``: its surest sighting, with how many there were in that frame.
    """
    things = [t for t in metadata.get("things") or [] if isinstance(t, dict) and t.get("kind")]
    sightings = metadata.get("thing_sightings") or {}
    if not isinstance(sightings, dict):
        return []
    rows_at = [int(r[0]) for rows in sightings.values() if isinstance(rows, list) for r in rows if r]
    start = metadata.get("first_ts_ms")
    if start is None:
        start = min(rows_at, default=0)
    found = []
    for thing in sorted(things, key=lambda t: sort_key(str(t["kind"]))):
        rows = sorted((r for r in sightings.get(str(thing["kind"])) or [] if isinstance(r, list) and len(r) >= 2),
                      key=lambda r: r[1])
        if not rows:
            continue
        seen: list[dict[str, Any]] = [
            {
                "offset_ms": max(0, int(row[0]) - int(start)),
                "timestamp_ms": int(row[0]),
                "frame": int(row[1]),
                "count": int(row[2]) if len(row) > 2 else 1,
                "confidence": row[3] if len(row) > 3 else None,
                "bbox": list(row[4]) if len(row) > 4 and row[4] else [],
            }
            for row in rows
        ]
        segments = []
        for segment in _stretches(seen):
            within = [s for s in seen if segment["first_frame"] <= s["frame"] <= segment["last_frame"]]
            best = max(within, key=lambda s: float(s["confidence"] or 0))
            segments.append({**segment, "best": best, "most_at_once": max(int(s["count"]) for s in within)})
        found.append({
            **shown({key: thing.get(key) for key in ("kind", "category", "most_at_once")}),
            "first_ms": seen[0]["offset_ms"],
            "last_ms": seen[-1]["offset_ms"],
            "frames": len(seen),
            "visit_frames": metadata.get("frame_count"),
            "segments": segments,
            "sightings": seen,  # one box a frame: the surest of that kind
        })
    return found


def best_sighting(appearance: dict[str, Any], segment: dict[str, Any]) -> dict[str, Any] | None:
    """The frame to show for one stretch on screen: the best match, else a clear face, else the middle one."""
    within = [s for s in appearance["sightings"] if segment["first_frame"] <= s["frame"] <= segment["last_frame"]]
    scored = [s for s in within if isinstance(s["similarity"], (int, float))]
    if scored:
        return max(scored, key=lambda s: s["similarity"])
    pool = [s for s in within if s["clear"]] or within
    return pool[len(pool) // 2] if pool else None


def times_of_track(metadata: dict[str, Any], track_id: str | None) -> dict[str, Any] | None:
    """When one person of a visit was on screen, with a frame for each time; None when not known."""
    if not track_id:
        return None
    found = appearances(metadata.get("tracks") or [], metadata.get("sightings") or {}, metadata.get("first_ts_ms"))
    for entry in found:
        if entry["track_id"] == track_id:
            return {
                "track_id": track_id,
                "identity_id": entry["identity_id"] if entry["confirmed"] else None,
                "display_name": entry["display_name"] if entry["confirmed"] else None,
                "first_ms": entry["first_ms"],
                "last_ms": entry["last_ms"],
                "frames": len(entry["sightings"]),
                "visit_frames": metadata.get("frame_count"),
                "segments": [{**segment, "best": best_sighting(entry, segment)} for segment in entry["segments"]],
            }
    return None


def things_for_event(aggregate: VisitAggregate) -> list[dict[str, Any]]:
    """The kinds of things in a visit, animals first, without each sighting (see ``thing_sightings``)."""
    return [
        {key: value for key, value in entry.items() if key != "seen"}
        | {"first_ts_ms": entry["seen"][0][0], "last_ts_ms": entry["seen"][-1][0]}
        for entry in sorted(aggregate.things.values(), key=lambda e: sort_key(e["kind"]))
        if entry.get("seen")
    ]


def thing_sightings(aggregate: VisitAggregate) -> dict[str, list[list[Any]]]:
    return {kind: list(entry.get("seen") or []) for kind, entry in aggregate.things.items()}


def unknown_track_count(aggregate: VisitAggregate) -> int:
    """Distinct people without a confirmed name."""
    return sum(1 for row in tracks_for_event(aggregate) if not row["confirmed"])


def visit_summary(aggregate: VisitAggregate) -> str:
    return summary_text(
        aggregate.camera_name,
        {
            "identities": confirmed_identities(aggregate),
            "possible_identities": possible_identities(aggregate),
            "unknown_track_count": unknown_track_count(aggregate),
            "unclear_face_sightings": aggregate.unclear_face_sightings,
            "things": things_for_event(aggregate),
        },
    )


def summary_text(camera_name: str | None, visit: dict[str, Any]) -> str:
    """One line about a visit, from the fields that its event stores."""
    def name(entry: dict[str, Any]) -> str:
        return str(entry.get("display_name") or entry["identity_id"])

    names = [name(e) for e in visit.get("identities") or []]
    unknown = visit.get("unknown_track_count") or 0
    parts: list[str] = []
    if names:
        parts.append(" and ".join(names) if len(names) <= 3 else f"{', '.join(names[:3])} +{len(names) - 3} more")
    if unknown:
        possible = ", ".join(name(e) for e in visit.get("possible_identities") or [])
        parts.append(f"{unknown} unknown{'' if unknown == 1 else 's'}" + (f" (possibly {possible})" if possible else ""))
    things = _things_text(visit.get("things") or [])
    if not parts:
        if things:
            unclear = " (and somebody, face not clear enough)" if visit.get("unclear_face_sightings") else ""
            return f"{things[0].upper()}{things[1:]} at {camera_name}{unclear}"
        what = "somebody, face not clear enough" if visit.get("unclear_face_sightings") else "no faces"
        return f"Visit at {camera_name} ({what})"
    return f"{' and '.join(parts)}{f' with {things}' if things else ''} at {camera_name}"


def _things_text(things: list[dict[str, Any]]) -> str:
    """"a dog", "a dog and 2 cars", "a dog, 2 cars, a bicycle +1 more"."""
    named = [phrase(str(t["kind"]), int(t.get("most_at_once") or 1)) for t in things if t.get("kind")]
    if len(named) > 3:
        return f"{', '.join(named[:3])} +{len(named) - 3} more"
    return " and ".join([", ".join(named[:-1]), named[-1]] if len(named) > 2 else named)
