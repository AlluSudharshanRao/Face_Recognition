"""Persist recognition events after temporal voting commits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fr_core.db.models import Event, EventType, RecognitionStatus
from fr_core.schemas import FrameIncomingMessage
from fr_core.voting.engine import VoteDecision, VoteResult


def event_exists(session: Session, *, request_id: str) -> bool:
    q = select(Event.id).where(Event.request_id == request_id).limit(1)
    return session.execute(q).first() is not None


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
    commit_request_id = source.request_id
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
        metadata_json={"vote_count": decision.vote_count},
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
