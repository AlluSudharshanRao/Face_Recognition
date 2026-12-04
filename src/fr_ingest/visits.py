"""Visit event read helpers for ingest HTTP API."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from fr_core.db.models import Event
from fr_core.visit.aggregate import visit_event_request_id
from fr_worker.db import session_scope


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
        "tracks": meta.get("tracks") or [],
        "frame_count": meta.get("frame_count"),
        "unknown_track_count": meta.get("unknown_track_count"),
        "unknown_face_sightings": meta.get("unknown_face_sightings"),
        "max_unknowns_in_one_frame": meta.get("max_unknowns_in_one_frame"),
    }


def fetch_visit_outcome(visit_id: str) -> dict[str, Any]:
    """Load the visit event by ``visit:{visit_id}`` request_id, if present."""
    vid = visit_id.strip()
    req = visit_event_request_id(vid)
    with session_scope() as session:
        event = session.execute(select(Event).where(Event.request_id == req)).scalar_one_or_none()
        return format_visit_outcome(vid, event)
