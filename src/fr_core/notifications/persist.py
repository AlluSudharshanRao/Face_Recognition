"""Persist notifications rows (one per committed event)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fr_core import live_settings
from fr_core.db.models import Event, Notification, NotificationStatus
from fr_core.notifications.dispatcher import NotificationDispatcher
from fr_core.settings import AppSettings


def notification_exists_for_event(session: Session, *, event_id: uuid.UUID) -> bool:
    q = select(Notification.id).where(Notification.event_id == event_id).limit(1)
    return session.execute(q).first() is not None


def _build_payload(event: Event) -> dict[str, Any]:
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    payload: dict[str, Any] = {
        "event_id": str(event.id),
        "request_id": event.request_id,
        "device_id": event.device_id,
        "camera_name": event.camera_name,
        "recognition_status": event.recognition_status.value,
        "matched_identity_id": str(event.matched_identity_id) if event.matched_identity_id else None,
        "confidence": float(event.confidence) if event.confidence is not None else None,
        "observed_at": event.observed_at.isoformat(),
        "raw_s3_key": event.raw_s3_key,
        "location": event.location,
    }
    for key in ("people_count", "unclear", "possible_identities"):
        if key in meta:
            payload[key] = meta[key]
    if meta.get("visit_id"):
        payload["visit_id"] = meta.get("visit_id")
        payload["summary"] = meta.get("summary")
        payload["identities"] = meta.get("identities") or []
        payload["tracks"] = meta.get("tracks") or []
        payload["frame_count"] = meta.get("frame_count")
        payload["unknown_track_count"] = meta.get("unknown_track_count")
        payload["unknown_face_sightings"] = meta.get("unknown_face_sightings")
        payload["max_unknowns_in_one_frame"] = meta.get("max_unknowns_in_one_frame")
        payload["unclear_face_sightings"] = meta.get("unclear_face_sightings")
    return payload


def persist_and_dispatch_notification(
    session: Session,
    *,
    event_id: uuid.UUID,
    settings: AppSettings,
    dispatcher: NotificationDispatcher,
) -> uuid.UUID | None:
    """Create one notification per event, and send it unless the alert rules say not to.

    Idempotent on event_id. One that is not sent is kept as ``suppressed``.
    """
    if notification_exists_for_event(session, event_id=event_id):
        return None

    event = session.get(Event, event_id)
    if event is None:
        raise ValueError(f"event not found: {event_id}")

    payload = _build_payload(event)
    # The groups of the people in it, and the rules set on the dashboard, decide whether it is sent.
    people = live_settings.people_in(event)
    rules, urgency = live_settings.rules_now(session)
    found = live_settings.categories(
        people, live_settings.groups_of(session, people), live_settings.has_strangers(event), urgency,
    )
    payload["categories"] = found
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    things = [t for t in meta.get("things") or [] if isinstance(t, dict)]
    if things:
        thing_rules = live_settings.thing_rules(live_settings.stored(session))
        payload["things"] = [t for t in things if not live_settings.ignored(t, thing_rules)]
        payload["alerted_by_things"] = [t.get("kind") for t in live_settings.alerting_things(things, thing_rules, "send")]
        send = live_settings.decide(found, rules, things, thing_rules)["send"]
    else:
        send = live_settings.decide(found, rules)["send"]
    if not send:
        row = Notification(
            event_id=event_id,
            channel=settings.notification_channel,
            destination=settings.notification_destination,
            status=NotificationStatus.SUPPRESSED,
            payload_json=payload,
        )
        session.add(row)
        session.flush()
        return row.id

    result = dispatcher.dispatch(destination=settings.notification_destination, payload=payload)

    row = Notification(
        event_id=event_id,
        channel=result.channel,
        destination=settings.notification_destination,
        status=NotificationStatus.SENT,
        provider_message_id=result.provider_message_id,
        payload_json=payload,
        sent_at=datetime.now(tz=UTC),
    )
    session.add(row)
    session.flush()
    return row.id
