"""Aggregate multi-face matches across frames that share a visit_id."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from typing import Any, Protocol

import redis

from fr_core.settings import AppSettings


def visit_event_request_id(visit_id: str) -> str:
    """Stable unique Event.request_id for a visit (avoids clashing with frame ids)."""
    return f"visit:{visit_id.strip()}"


def _visit_key(visit_id: str) -> str:
    return f"fr:visit:{visit_id.strip()}"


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
    unknown_face_sightings: int = 0
    max_unknowns_in_one_frame: int = 0
    finalized: bool = False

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
            "unknown_face_sightings": self.unknown_face_sightings,
            "max_unknowns_in_one_frame": self.max_unknowns_in_one_frame,
            "finalized": self.finalized,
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
            unknown_face_sightings=int(data.get("unknown_face_sightings") or 0),
            max_unknowns_in_one_frame=int(data.get("max_unknowns_in_one_frame") or 0),
            finalized=bool(data.get("finalized")),
        )


class VisitStore(Protocol):
    def load(self, visit_id: str) -> VisitAggregate | None:
        ...

    def save(self, aggregate: VisitAggregate, *, ttl_seconds: int) -> None:
        ...


class RedisVisitStore:
    def __init__(self, client) -> None:
        self._client = client

    def load(self, visit_id: str) -> VisitAggregate | None:
        raw = self._client.get(_visit_key(visit_id))
        if not raw:
            return None
        return VisitAggregate.from_dict(json.loads(raw))

    def save(self, aggregate: VisitAggregate, *, ttl_seconds: int) -> None:
        self._client.set(
            _visit_key(aggregate.visit_id),
            json.dumps(aggregate.to_dict()),
            ex=ttl_seconds,
        )


class InMemoryVisitStore:
    """Test double without Redis."""

    def __init__(self) -> None:
        self._data: dict[str, VisitAggregate] = {}
        self._lock = threading.Lock()

    def load(self, visit_id: str) -> VisitAggregate | None:
        with self._lock:
            agg = self._data.get(visit_id.strip())
            return VisitAggregate.from_dict(agg.to_dict()) if agg else None

    def save(self, aggregate: VisitAggregate, *, ttl_seconds: int) -> None:
        _ = ttl_seconds
        with self._lock:
            self._data[aggregate.visit_id.strip()] = VisitAggregate.from_dict(aggregate.to_dict())


def build_visit_store(settings: AppSettings, store: VisitStore | None = None) -> VisitStore:
    if store is not None:
        return store
    client = redis.from_url(settings.redis_url, decode_responses=True)
    return RedisVisitStore(client)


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
) -> VisitAggregate:
    """Merge one frame's face match rows into the visit aggregate."""
    visit_id = visit_id.strip()
    agg = store.load(visit_id)
    if agg is None:
        agg = VisitAggregate(
            visit_id=visit_id,
            device_id=device_id,
            camera_name=camera_name,
            location=location,
        )
    if agg.finalized:
        return agg

    if request_id not in agg.request_ids:
        agg.frame_count += 1
        agg.request_ids.append(request_id)
        if s3_key:
            agg.s3_keys.append(s3_key)

    agg.device_id = device_id
    agg.camera_name = camera_name
    if location is not None:
        agg.location = location
    agg.last_ts_ms = max(agg.last_ts_ms, timestamp_ms)

    unknown_in_frame = 0
    for face in faces:
        if face.get("matched") and face.get("identity_id"):
            iid = str(face["identity_id"])
            sim = float(face.get("similarity") or 0.0)
            entry = agg.identities.get(iid) or {
                "identity_id": iid,
                "display_name": str(face.get("display_name") or ""),
                "max_similarity": sim,
                "hits": 0,
            }
            entry["hits"] = int(entry.get("hits") or 0) + 1
            entry["max_similarity"] = max(float(entry.get("max_similarity") or 0.0), sim)
            if face.get("display_name"):
                entry["display_name"] = str(face["display_name"])
            agg.identities[iid] = entry
        else:
            unknown_in_frame += 1

    agg.unknown_face_sightings += unknown_in_frame
    agg.max_unknowns_in_one_frame = max(agg.max_unknowns_in_one_frame, unknown_in_frame)
    store.save(agg, ttl_seconds=ttl_seconds)
    return agg


def mark_finalized(store: VisitStore, aggregate: VisitAggregate, *, ttl_seconds: int) -> VisitAggregate:
    aggregate.finalized = True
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


def visit_summary(aggregate: VisitAggregate) -> str:
    names = [
        str(e.get("display_name") or e.get("identity_id") or "known")
        for e in sorted(
            aggregate.identities.values(),
            key=lambda x: float(x.get("max_similarity") or 0.0),
            reverse=True,
        )
    ]
    unknown = aggregate.max_unknowns_in_one_frame
    parts: list[str] = []
    if names:
        parts.append(" and ".join(names) if len(names) <= 3 else f"{', '.join(names[:3])} +{len(names) - 3} more")
    if unknown:
        parts.append(f"{unknown} unknown" if unknown == 1 else f"{unknown} unknowns")
    if not parts:
        return f"Visit at {aggregate.camera_name} (no faces)"
    return f"{' and '.join(parts)} at {aggregate.camera_name}"
