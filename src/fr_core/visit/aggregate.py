"""Aggregate multi-face matches across frames that share a visit_id."""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import redis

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


def _cosine(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(float(x) * float(y) for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(float(x) * float(x) for x in a))
    nb = math.sqrt(sum(float(y) * float(y) for y in b))
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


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
    identities: dict[str, dict[str, Any]] = field(default_factory=dict)
    tracks: dict[str, dict[str, Any]] = field(default_factory=dict)
    next_track_seq: int = 1
    unknown_face_sightings: int = 0
    max_unknowns_in_one_frame: int = 0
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
            "identities": dict(self.identities),
            "tracks": dict(self.tracks),
            "next_track_seq": self.next_track_seq,
            "unknown_face_sightings": self.unknown_face_sightings,
            "max_unknowns_in_one_frame": self.max_unknowns_in_one_frame,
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
            identities=dict(data.get("identities") or {}),
            tracks=dict(data.get("tracks") or {}),
            next_track_seq=int(data.get("next_track_seq") or 1),
            unknown_face_sightings=int(data.get("unknown_face_sightings") or 0),
            max_unknowns_in_one_frame=int(data.get("max_unknowns_in_one_frame") or 0),
            finalized=bool(data.get("finalized")),
            partition=data.get("partition"),
        )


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


def _assign_track(
    agg: VisitAggregate,
    face: dict[str, Any],
    *,
    iou_threshold: float,
    emb_threshold: float,
) -> str:
    """Return track_id for this face (create or match existing)."""
    identity_id = str(face["identity_id"]) if face.get("matched") and face.get("identity_id") else None
    bbox = list(face.get("bbox") or [])
    embedding = face.get("embedding")
    embedding_list = [float(x) for x in embedding] if isinstance(embedding, list) else None

    # Prefer an existing track already bound to this known identity.
    if identity_id:
        for tid, track in agg.tracks.items():
            if track.get("identity_id") == identity_id:
                return tid

    best_tid: str | None = None
    best_score = 0.0
    for tid, track in agg.tracks.items():
        track_iid = track.get("identity_id")
        # Do not merge a known identity onto a track owned by a different identity.
        if identity_id and track_iid and track_iid != identity_id:
            continue
        # Unknown faces should not attach to a known-identity track via weak IoU alone.
        if identity_id is None and track_iid and embedding_list is None:
            continue
        score = _iou(bbox, list(track.get("last_bbox") or []))
        emb_score = _cosine(embedding_list, track.get("embedding"))
        score = max(score, emb_score)
        if score > best_score:
            best_score = score
            best_tid = tid

    threshold = emb_threshold if embedding_list else iou_threshold
    if best_tid is not None and best_score >= threshold:
        return best_tid
    return _new_track_id(agg)


def _update_track(agg: VisitAggregate, track_id: str, face: dict[str, Any]) -> None:
    track = agg.tracks.get(track_id) or {
        "track_id": track_id,
        "identity_id": None,
        "display_name": None,
        "max_similarity": 0.0,
        "hits": 0,
        "last_bbox": [],
        "embedding": None,
    }
    track["hits"] = int(track.get("hits") or 0) + 1
    if face.get("bbox"):
        track["last_bbox"] = list(face["bbox"])
    emb = face.get("embedding")
    if isinstance(emb, list) and emb:
        track["embedding"] = [float(x) for x in emb]
    if face.get("matched") and face.get("identity_id"):
        track["identity_id"] = str(face["identity_id"])
        if face.get("display_name"):
            track["display_name"] = str(face["display_name"])
        sim = float(face.get("similarity") or 0.0)
        track["max_similarity"] = max(float(track.get("max_similarity") or 0.0), sim)
    agg.tracks[track_id] = track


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
    iou_threshold: float = 0.25,
    emb_threshold: float = 0.55,
    idle_seconds: int = 60,
    partition: int | None = None,
) -> VisitAggregate:
    """Merge one frame's face match rows into the visit aggregate (with tracking)."""
    visit_id = visit_id.strip()
    agg = store.load(device_id, visit_id)
    if agg is not None and agg.finalized and timestamp_ms > agg.last_ts_ms + idle_seconds * 1000:
        agg = None  # too late to belong to the closed visit: the device reused its visit_id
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
    if s3_key:
        agg.s3_keys.append(s3_key)

    agg.partition = partition
    agg.camera_name = camera_name
    if location is not None:
        agg.location = location
    agg.last_ts_ms = max(agg.last_ts_ms, timestamp_ms)

    unknown_in_frame = 0
    for face in faces:
        track_id = _assign_track(
            agg, face, iou_threshold=iou_threshold, emb_threshold=emb_threshold,
        )
        _update_track(agg, track_id, face)

        if face.get("matched") and face.get("identity_id"):
            iid = str(face["identity_id"])
            sim = float(face.get("similarity") or 0.0)
            entry = agg.identities.get(iid) or {
                "identity_id": iid,
                "display_name": str(face.get("display_name") or ""),
                "max_similarity": sim,
                "hits": 0,
                "track_id": track_id,
            }
            entry["hits"] = int(entry.get("hits") or 0) + 1
            entry["max_similarity"] = max(float(entry.get("max_similarity") or 0.0), sim)
            entry["track_id"] = track_id
            if face.get("display_name"):
                entry["display_name"] = str(face["display_name"])
            agg.identities[iid] = entry
        else:
            unknown_in_frame += 1

    agg.unknown_face_sightings += unknown_in_frame
    agg.max_unknowns_in_one_frame = max(agg.max_unknowns_in_one_frame, unknown_in_frame)
    store.save(agg, ttl_seconds=max(ttl_seconds, OPEN_VISIT_TTL_SECONDS))
    return agg


def mark_finalized(store: VisitStore, aggregate: VisitAggregate, *, ttl_seconds: int) -> VisitAggregate:
    aggregate.finalized = True
    # Drop embeddings from Redis once the visit is closed (event metadata never stores them).
    for track in aggregate.tracks.values():
        track.pop("embedding", None)
    store.save(aggregate, ttl_seconds=ttl_seconds)
    return aggregate


def primary_identity(aggregate: VisitAggregate) -> tuple[str | None, float | None, str | None]:
    """Return (identity_id, max_similarity, display_name) for the strongest known face."""
    if not aggregate.identities:
        return None, None, None
    best = max(aggregate.identities.values(), key=lambda e: float(e.get("max_similarity") or 0.0))
    return (
        str(best.get("identity_id")) if best.get("identity_id") else None,
        float(best.get("max_similarity") or 0.0),
        str(best.get("display_name") or "") or None,
    )


def tracks_for_event(aggregate: VisitAggregate) -> list[dict[str, Any]]:
    """Public track rows for event/notify metadata (no embeddings)."""
    rows: list[dict[str, Any]] = []
    for track in sorted(aggregate.tracks.values(), key=lambda t: str(t.get("track_id") or "")):
        rows.append(
            {
                "track_id": track.get("track_id"),
                "identity_id": track.get("identity_id"),
                "display_name": track.get("display_name"),
                "max_similarity": track.get("max_similarity"),
                "hits": track.get("hits"),
                "last_bbox": track.get("last_bbox") or [],
            }
        )
    return rows


def unknown_track_count(aggregate: VisitAggregate) -> int:
    return sum(1 for t in aggregate.tracks.values() if not t.get("identity_id"))


def visit_summary(aggregate: VisitAggregate) -> str:
    names = [
        str(e.get("display_name") or e.get("identity_id") or "known")
        for e in sorted(
            aggregate.identities.values(),
            key=lambda x: float(x.get("max_similarity") or 0.0),
            reverse=True,
        )
    ]
    unknown = unknown_track_count(aggregate)
    if unknown == 0:
        unknown = aggregate.max_unknowns_in_one_frame
    parts: list[str] = []
    if names:
        parts.append(" and ".join(names) if len(names) <= 3 else f"{', '.join(names[:3])} +{len(names) - 3} more")
    if unknown:
        parts.append(f"{unknown} unknown" if unknown == 1 else f"{unknown} unknowns")
    if not parts:
        return f"Visit at {aggregate.camera_name} (no faces)"
    return f"{' and '.join(parts)} at {aggregate.camera_name}"
