"""Persist recognition events after temporal voting commits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from fr_core.db.models import Event, EventType, RecognitionStatus
from fr_core.embeddings.match import MatchResult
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
    match: MatchResult | None,
) -> tuple[uuid.UUID, bool]:
    """Insert an events row for a voting commit (idempotent on request_id).

    Returns ``(event_id, created)`` where ``created`` is False when the row already existed.
    """
    commit_request_id = decision.request_id or incoming.request_id
    existing = session.execute(select(Event).where(Event.request_id == commit_request_id)).scalar_one_or_none()
    if existing is not None:
        return existing.id, False

    observed_at = datetime.fromtimestamp(incoming.timestamp_ms / 1000.0, tz=UTC)

    if decision.result == VoteResult.COMMIT_MATCH:
        status = RecognitionStatus.MATCHED
        identity_id = decision.identity_id
        confidence = Decimal(str(round(decision.similarity or (match.similarity if match else 0.0), 4)))
    else:
        status = RecognitionStatus.UNKNOWN
        identity_id = None
        confidence = None

    event = Event(
        request_id=commit_request_id,
        device_id=incoming.device_id,
        camera_name=incoming.camera_name,
        observed_at=observed_at,
        event_type=EventType.FACE_RECOGNITION,
        recognition_status=status,
        matched_identity_id=identity_id,
        confidence=confidence,
        raw_s3_key=incoming.s3_key,
        location=incoming.location,
        quality_hints=incoming.quality_hints,
        metadata_json={"vote_count": decision.vote_count},
    )
    session.add(event)
    session.flush()
    return event.id, True
