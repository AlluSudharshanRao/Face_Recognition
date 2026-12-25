"""Visit event read helpers for ingest HTTP API."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fr_core.db.models import Event
from fr_core.detection.kinds import shown
from fr_core.visit.aggregate import VisitStore, appearances, thing_times
from fr_worker.db import session_scope


class AmbiguousVisitError(Exception):
    """Several devices used this visit_id, so the caller must say which one."""


def format_visit_outcome(visit_id: str, event: Event | None) -> dict[str, Any]:
    """Normalize a visit Event (or None) into the public JSON shape."""
    vid = visit_id.strip()
    if event is None:
        return {"visit_id": vid, "status": "pending"}

    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    return {
        "visit_id": vid,
        "status": "finalized",
        "event_id": str(event.id),
        "request_id": event.request_id,
        "recognition_status": event.recognition_status.value,
        "matched_identity_id": str(event.matched_identity_id) if event.matched_identity_id else None,
        "confidence": float(event.confidence) if event.confidence is not None else None,
        "summary": meta.get("summary"),
        "identities": meta.get("identities") or [],
        "possible_identities": meta.get("possible_identities") or [],
        "tracks": meta.get("tracks") or [],
        "appearances": appearances(meta.get("tracks") or [], meta.get("sightings") or {}, meta.get("first_ts_ms")),
        "frame_count": meta.get("frame_count"),
        "unknown_track_count": meta.get("unknown_track_count"),
        "unknown_face_sightings": meta.get("unknown_face_sightings"),
        "max_unknowns_in_one_frame": meta.get("max_unknowns_in_one_frame"),
        "unclear_face_sightings": meta.get("unclear_face_sightings"),
        "things": [shown(t) for t in meta.get("things") or [] if isinstance(t, dict)],
        "thing_times": thing_times(meta),
    }


def find_visit_event(
    session: Session, visit_id: str, *, device_id: str | None, request_id: str | None,
) -> Event | None:
    """Newest event for this visit_id; ``request_id`` picks the visit containing that frame."""
    stmt = select(Event).where(Event.metadata_json["visit_id"].astext == visit_id)
    if device_id is not None:
        stmt = stmt.where(Event.device_id == device_id)
    if request_id is not None:
        stmt = stmt.where(Event.metadata_json["request_ids"].contains([request_id]))
    elif device_id is None:
        devices = session.scalars(stmt.with_only_columns(Event.device_id).distinct().limit(2)).all()
        if len(devices) > 1:
            raise AmbiguousVisitError(visit_id)
    return session.scalars(stmt.order_by(Event.created_at.desc()).limit(1)).first()


def fetch_visit_outcome(
    visit_id: str,
    *,
    visit_store: VisitStore,
    device_id: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Load the visit's event, or report pending while the visit is still open."""
    vid = visit_id.strip()
    with session_scope() as session:
        event = find_visit_event(session, vid, device_id=device_id, request_id=request_id)
        outcome = format_visit_outcome(vid, event)
        owner = device_id or (event.device_id if event is not None else None)
    if request_id is None and owner is not None:
        # The event found may be from an earlier visit if the device is reusing this id now.
        current = visit_store.load(owner, vid)
        if current is not None and not current.finalized:
            return {"visit_id": vid, "status": "pending"}
    return outcome
