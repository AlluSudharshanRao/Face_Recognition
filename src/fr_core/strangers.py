"""Deleting visits of unknown people after ``unknown_retention_days``.

Somebody who was never named gave no consent to be kept: their visits, photos and face data go after
the set number of days. A visit counts as unknown when nobody in it was recognised. In visits with a
recognised person too, only the unknown people's faces go; the visit stays.

Run by every worker about once an hour. Several workers at once are fine: a lock lets one at a time.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from fr_core.db.models import AuditLog, Event, EventFace, RecognitionStatus
from fr_core.embeddings.erasure import delete_photos

logger = logging.getLogger("fr_core.strangers")

BATCH = 500
# A number of our own for pg_try_advisory_xact_lock; nothing else uses it.
_LOCK = 7_310_021


def delete_old(session: Session, *, days: int, s3: Any, bucket: str, now: datetime | None = None) -> dict[str, int]:
    """Delete one batch of old unknown visits; call again while ``events`` comes back as ``BATCH``."""
    if days <= 0:
        return {"events": 0, "photos": 0, "faces": 0}
    if not session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _LOCK}):
        return {"events": 0, "photos": 0, "faces": 0}  # another worker is at it
    before = (now or datetime.now(UTC)) - timedelta(days=days)
    events = session.scalars(
        select(Event)
        .where(Event.recognition_status == RecognitionStatus.UNKNOWN, Event.observed_at < before)
        .order_by(Event.observed_at)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    ).all()
    keys = {event.raw_s3_key for event in events if event.raw_s3_key}
    frames = [rid for event in events for rid in (event.metadata_json or {}).get("request_ids") or []]
    for start in range(0, len(frames), 1000):
        keys.update(session.scalars(
            select(AuditLog.detail_json["s3_key"].astext).where(AuditLog.request_id.in_(frames[start : start + 1000]))
        ))
    keys.discard(None)
    # The photos first: if deleting them fails, the visits are still there to find them next time.
    delete_photos(s3, bucket, {key for key in keys if key})
    # In the database, not one by one: its rules delete notifications, feedback and faces with them.
    session.execute(delete(Event).where(Event.id.in_([event.id for event in events])))
    faces = session.execute(
        delete(EventFace).where(EventFace.identity_id.is_(None), EventFace.created_at < before)
    ).rowcount or 0
    session.flush()
    if events or faces:
        logger.info("old unknown visitors deleted", extra={"events": len(events), "photos": len(keys), "faces": faces})
    return {"events": len(events), "photos": len(keys), "faces": faces}
