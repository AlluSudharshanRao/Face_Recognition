"""Persist recognition events after temporal voting commits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fr_core.db.models import Event, EventType, Identity, RecognitionStatus
from fr_core.schemas import FrameIncomingMessage
from fr_core.visit.aggregate import (
    VisitAggregate,
    confirmed_identities,
    possible_identities,
    primary_identity,
    sightings_for_event,
    summary_text,
    thing_sightings,
    things_for_event,
    tracks_for_event,
    unknown_track_count,
    visit_summary,
)
from fr_core.voting.types import VoteDecision, VoteResult


def _update_names(session: Session, entries: list[dict[str, Any]]) -> None:
    """Use people's current names: a quiet visit is read before erasing somebody is locked out."""
    ids = {uuid.UUID(entry["identity_id"]) for entry in entries if entry.get("identity_id")}
    if not ids:
        return
    rows = session.execute(select(Identity.id, Identity.display_name).where(Identity.id.in_(ids)))
    names = {str(identity_id): name for identity_id, name in rows}
    for entry in entries:
        if entry.get("identity_id") in names:
            entry["display_name"] = names[entry["identity_id"]]


def persist_committed_event(
    session: Session,
    incoming: FrameIncomingMessage,
    *,
    decision: VoteDecision,
) -> tuple[uuid.UUID, bool]:
    """Insert an events row for a voting commit (idempotent on request_id).

    Returns ``(event_id, created)`` where ``created`` is False when the row already existed.
    """
    source = decision.source or incoming
    commit_request_id = decision.event_request_id or source.request_id
    existing = session.execute(select(Event).where(Event.request_id == commit_request_id)).scalar_one_or_none()
    if existing is not None:
        return existing.id, False

    observed_at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=source.timestamp_ms)

    if decision.result == VoteResult.COMMIT_MATCH:
        status = RecognitionStatus.MATCHED
        identity_id = decision.identity_id
        confidence = Decimal(str(round(decision.similarity if decision.similarity is not None else 0.0, 4)))
    else:
        status = RecognitionStatus.UNKNOWN
        identity_id = None
        confidence = None

    event = Event(
        request_id=commit_request_id,
        device_id=source.device_id,
        camera_name=source.camera_name,
        observed_at=observed_at,
        event_type=EventType.FACE_RECOGNITION,
        recognition_status=status,
        matched_identity_id=identity_id,
        confidence=confidence,
        raw_s3_key=source.s3_key,
        location=source.location,
        quality_hints=source.quality_hints,
        metadata_json={
            "vote_count": decision.vote_count,
            "people_count": decision.people_count,
            "unclear": decision.unclear,
            "possible_identities": list(decision.possible_identities),
        },
    )
    try:
        # SAVEPOINT so a unique-race does not roll back prior audit rows in this session.
        with session.begin_nested():
            session.add(event)
            session.flush()
    except IntegrityError:
        existing = session.execute(
            select(Event).where(Event.request_id == commit_request_id)
        ).scalar_one()
        return existing.id, False
    return event.id, True


def persist_visit_event(
    session: Session,
    incoming: FrameIncomingMessage,
    *,
    aggregate: VisitAggregate,
) -> tuple[uuid.UUID, bool]:
    """Insert one event for a finalized visit (idempotent per visit)."""
    commit_request_id = aggregate.event_request_id
    existing = session.execute(select(Event).where(Event.request_id == commit_request_id)).scalar_one_or_none()
    if existing is not None:
        return existing.id, False

    observed_at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=aggregate.last_ts_ms or incoming.timestamp_ms)
    _update_names(session, [*aggregate.identities.values(), *aggregate.tracks.values()])
    identity_raw, similarity, _display = primary_identity(aggregate)
    identity_id = uuid.UUID(identity_raw) if identity_raw else None
    if identity_id is not None:
        status = RecognitionStatus.MATCHED
        confidence = Decimal(str(round(float(similarity or 0.0), 4)))
    elif not aggregate.tracks and not aggregate.unclear_face_sightings:
        # Nobody's face, clear or not: things, animals, or nothing the models know. Still kept and sent,
        # but not an unknown visitor to review, or to delete with them.
        status = RecognitionStatus.NO_FACE
        confidence = None
    else:
        status = RecognitionStatus.UNKNOWN
        confidence = None

    metadata: dict[str, Any] = {
        "visit_id": aggregate.visit_id,
        "summary": visit_summary(aggregate),
        "frame_count": aggregate.frame_count,
        "request_ids": list(aggregate.request_ids),
        "identities": confirmed_identities(aggregate),
        "possible_identities": possible_identities(aggregate),
        "tracks": tracks_for_event(aggregate),
        "first_ts_ms": aggregate.first_ts_ms,
        "sightings": sightings_for_event(aggregate),
        "unknown_track_count": unknown_track_count(aggregate),
        "unknown_face_sightings": aggregate.unknown_face_sightings,
        "max_unknowns_in_one_frame": aggregate.max_unknowns_in_one_frame,
        "unclear_face_sightings": aggregate.unclear_face_sightings,
    }
    if aggregate.things:
        metadata["things"] = things_for_event(aggregate)
        metadata["thing_sightings"] = thing_sightings(aggregate)

    event = Event(
        request_id=commit_request_id,
        device_id=aggregate.device_id or incoming.device_id,
        camera_name=aggregate.camera_name or incoming.camera_name,
        observed_at=observed_at,
        event_type=EventType.FACE_RECOGNITION,
        recognition_status=status,
        matched_identity_id=identity_id,
        confidence=confidence,
        raw_s3_key=aggregate.s3_keys[-1] if aggregate.s3_keys else incoming.s3_key,
        location=aggregate.location if aggregate.location is not None else incoming.location,
        quality_hints={"visit_id": aggregate.visit_id},
        metadata_json=metadata,
    )
    try:
        with session.begin_nested():
            session.add(event)
            session.flush()
    except IntegrityError:
        existing = session.execute(
            select(Event).where(Event.request_id == commit_request_id)
        ).scalar_one()
        return existing.id, False
    return event.id, True


def thing_event_request_id(request_id: str) -> str:
    """Event.request_id for the things of one photo without a visit; apart from its people's events."""
    return f"things:{request_id}"


def persist_thing_event(
    session: Session,
    incoming: FrameIncomingMessage,
    *,
    things: list[dict[str, Any]],
) -> tuple[uuid.UUID, bool]:
    """One event for the things a camera without visits has now seen often enough (idempotent per photo).

    ``things`` are the kinds due, as a visit's event has them; the photo is the one they were reported in.
    """
    commit_request_id = thing_event_request_id(incoming.request_id)
    existing = session.execute(select(Event).where(Event.request_id == commit_request_id)).scalar_one_or_none()
    if existing is not None:
        return existing.id, False
    event = Event(
        request_id=commit_request_id,
        device_id=incoming.device_id,
        camera_name=incoming.camera_name,
        observed_at=datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=incoming.timestamp_ms),
        event_type=EventType.OBJECT_DETECTION,
        recognition_status=RecognitionStatus.NO_FACE,
        raw_s3_key=incoming.s3_key,
        location=incoming.location,
        quality_hints=incoming.quality_hints,
        metadata_json={"summary": summary_text(incoming.camera_name, {"things": things}), "things": things},
    )
    try:
        with session.begin_nested():
            session.add(event)
            session.flush()
    except IntegrityError:
        existing = session.execute(select(Event).where(Event.request_id == commit_request_id)).scalar_one()
        return existing.id, False
    return event.id, True
