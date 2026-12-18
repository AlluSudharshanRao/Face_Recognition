"""Remove every trace of a person: photos, face data, and their name in the history."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

from sqlalchemy import String, cast, or_, select
from sqlalchemy.orm import Session

from fr_core.db.models import AuditLog, Event, Identity, Notification
from fr_core.visit.aggregate import VisitAggregate, confirmed_identities, summary_text

ERASED_NAME = "erased person"
_BATCH = 1000


def photos_of(session: Session, identity_id: uuid.UUID, *, visits: list[VisitAggregate]) -> set[str]:
    """Object keys of frames that show this person, including all frames of their visits.

    ``visits`` are those without an event yet. A visit that only "possibly" was theirs belongs to
    somebody else, so just the frames that matched count there.
    """
    s3_key = AuditLog.detail_json["s3_key"].astext
    keys = set(
        session.scalars(
            select(s3_key).where(AuditLog.stage == "stage5.match", _mentions(AuditLog.detail_json, identity_id))
        )
    )
    events = session.scalars(
        select(Event).where(
            or_(_mentions(Event.metadata_json["identities"], identity_id), Event.matched_identity_id == identity_id)
        )
    ).all()
    keys.update(event.raw_s3_key for event in events)
    frames = [rid for event in events for rid in (event.metadata_json or {}).get("request_ids") or []]
    for visit in visits:
        if any(person["identity_id"] == str(identity_id) for person in confirmed_identities(visit)):
            keys.update(visit.s3_keys)
    for some in _batches(frames):
        keys.update(session.scalars(select(s3_key).where(AuditLog.request_id.in_(some))))
    return {key for key in keys if key}


def delete_photos(s3: Any, bucket: str, keys: set[str]) -> None:
    """Delete objects; ones that are already gone count as deleted."""
    for some in _batches(sorted(keys)):
        answer = s3.delete_objects(
            Bucket=bucket, Delete={"Objects": [{"Key": key} for key in some], "Quiet": True},
        )
        if answer.get("Errors"):
            raise RuntimeError(f"{len(answer['Errors'])} photos could not be deleted")


def anonymise(session: Session, identity: Identity) -> None:
    """Replace the person's name everywhere. The bare row stays, so that history still adds up.

    Whole documents are rewritten, so the caller must hold ``lock_history_for_erasing``.
    """
    identity.display_name = ERASED_NAME
    identity.notes = identity.metadata_json = identity.primary_s3_key = None
    for model, column in (
        (Event, "metadata_json"), (Notification, "payload_json"), (AuditLog, "detail_json"),
    ):
        for row in session.scalars(select(model).where(_mentions(getattr(model, column), identity.id))):
            cleaned = _without_name(getattr(row, column), str(identity.id))
            if cleaned.get("summary"):
                camera = row.camera_name if model is Event else cleaned.get("camera_name")
                cleaned["summary"] = summary_text(camera, cleaned)
            setattr(row, column, cleaned)


def _batches(items: list[str]) -> Iterator[list[str]]:
    return (items[i : i + _BATCH] for i in range(0, len(items), _BATCH))


def _mentions(column: Any, identity_id: uuid.UUID) -> Any:
    return cast(column, String).contains(str(identity_id))


def _without_name(value: Any, identity_id: str) -> Any:
    if isinstance(value, list):
        return [_without_name(item, identity_id) for item in value]
    if not isinstance(value, dict):
        return value
    cleaned = {key: _without_name(item, identity_id) for key, item in value.items()}
    if cleaned.get("identity_id") == identity_id and "display_name" in cleaned:
        cleaned["display_name"] = ERASED_NAME
    return cleaned
