"""Remove every trace of a person: photos, face data, and their name in the history."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import String, cast, delete, or_, select, text
from sqlalchemy.orm import Session

from fr_core.db.locks import lock_history_for_erasing
from fr_core.db.models import AuditLog, Event, Identity, IdentityGroup, Notification, PersonConsent
from fr_core.visit.aggregate import RedisVisitStore, VisitAggregate, confirmed_identities, summary_text
from fr_core.voting.store import RedisVotingStore

ERASED_NAME = "erased person"
_BATCH = 1000


def erase_person(session: Session, identity_id: uuid.UUID, *, s3: Any, bucket: str, redis_client: Any) -> Identity:
    """Delete their photos and take their name out of the history. They must be deactivated already.

    The history is searched before taking the lock, while cameras go on being recognised: with a month of
    it that takes minutes. Under the lock only what was saved since is searched, with the indexes on
    ``created_at``.
    """
    since = _oldest_open_transaction(session)
    found = _History.find(session, identity_id)
    lock_history_for_erasing(session)
    found.add(_History.find(session, identity_id, since=since))
    open_visits = RedisVisitStore(redis_client)
    photos = found.photos(session, identity_id, visits=open_visits.find_person(str(identity_id)))
    delete_photos(s3, bucket, photos)
    # After the photos: if deleting them fails, the next try still has to find them.
    open_visits.forget_person(str(identity_id))
    RedisVotingStore(redis_client).forget_person(str(identity_id))
    identity = session.get_one(Identity, identity_id)
    anonymise(session, identity, found)
    return identity


def _oldest_open_transaction(session: Session) -> Any:
    """From when rows can appear that a search starting now does not see.

    Saved rows get ``now()``, the start of their transaction. Ones that are not committed yet are not
    seen, and their transactions are open now. All parts of the app sign in as the same user, so all of
    them are listed. A minute earlier as well, in case the list misses one.
    """
    return session.scalar(text(
        "SELECT least(clock_timestamp(), min(xact_start)) - interval '1 minute' FROM pg_stat_activity"
        " WHERE datname = current_database() AND pid <> pg_backend_pid()"
    ))


@dataclass
class _History:
    """The rows that mention a person, by id."""

    events: set[uuid.UUID] = field(default_factory=set)
    named: dict[uuid.UUID, tuple[str | None, list[str]]] = field(default_factory=dict)  # their visits: photo, frames
    notifications: set[uuid.UUID] = field(default_factory=set)
    audit: set[int] = field(default_factory=set)
    matched_photos: set[str] = field(default_factory=set)

    @classmethod
    def find(cls, session: Session, identity_id: uuid.UUID, *, since: Any = None) -> _History:
        """Everything, or with ``since`` only rows saved since then."""
        found = cls()
        named = or_(_mentions(Event.metadata_json["identities"], identity_id), Event.matched_identity_id == identity_id)
        events = select(Event.id, Event.raw_s3_key, named.label("named"), Event.metadata_json["request_ids"]).where(
            or_(_mentions(Event.metadata_json, identity_id), Event.matched_identity_id == identity_id)
        )
        audit = select(AuditLog.id, AuditLog.stage, AuditLog.detail_json["s3_key"].astext).where(
            _mentions(AuditLog.detail_json, identity_id)
        )
        if since is not None:
            events, audit = events.where(Event.created_at >= since), audit.where(AuditLog.created_at >= since)
        for event_id, photo, is_named, frames in session.execute(events):
            found.events.add(event_id)
            if is_named:
                found.named[event_id] = (photo, [f for f in frames or [] if isinstance(f, str)])
        for row_id, stage, photo in session.execute(audit):
            found.audit.add(row_id)
            if stage == "stage5.match" and photo:
                found.matched_photos.add(photo)
        if since is None:
            # Newer ones are found by their events: a notification is made from its event (see ``anonymise``).
            found.notifications.update(session.scalars(
                select(Notification.id).where(_mentions(Notification.payload_json, identity_id))
            ))
        return found

    def add(self, other: _History) -> None:
        self.events |= other.events
        self.named |= other.named
        self.notifications |= other.notifications
        self.audit |= other.audit
        self.matched_photos |= other.matched_photos

    def photos(self, session: Session, identity_id: uuid.UUID, *, visits: list[VisitAggregate]) -> set[str]:
        """Object keys of frames that show this person, including all frames of their visits.

        ``visits`` are those without an event yet. A visit that only "possibly" was theirs belongs to
        somebody else, so just the frames that matched count there.
        """
        keys = set(self.matched_photos)
        keys.update(photo for photo, _ in self.named.values() if photo)
        frames = [rid for _, rids in self.named.values() for rid in rids]
        for visit in visits:
            if any(person["identity_id"] == str(identity_id) for person in confirmed_identities(visit)):
                keys.update(visit.s3_keys)
        s3_key = AuditLog.detail_json["s3_key"].astext
        for some in _batches(frames):
            keys.update(session.scalars(select(s3_key).where(AuditLog.request_id.in_(some))))
        return {key for key in keys if key}


def photos_of(session: Session, identity_id: uuid.UUID, *, visits: list[VisitAggregate]) -> set[str]:
    """Object keys of frames that show this person (a whole search, for checks and tools)."""
    return _History.find(session, identity_id).photos(session, identity_id, visits=visits)


def delete_photos(s3: Any, bucket: str, keys: set[str]) -> None:
    """Delete objects; ones that are already gone count as deleted."""
    for some in _batches(sorted(keys)):
        answer = s3.delete_objects(
            Bucket=bucket, Delete={"Objects": [{"Key": key} for key in some], "Quiet": True},
        )
        if answer.get("Errors"):
            raise RuntimeError(f"{len(answer['Errors'])} photos could not be deleted")


def anonymise(session: Session, identity: Identity, found: _History | None = None) -> None:
    """Replace the person's name everywhere. The bare row stays, so that history still adds up.

    Whole documents are rewritten, so the caller must hold ``lock_history_for_erasing``. ``found`` are the
    rows to look at; without it, the whole history is searched.
    """
    identity.display_name = ERASED_NAME
    identity.notes = identity.metadata_json = identity.primary_s3_key = None
    # Which groups they were in says something about them too: past visits must not show it.
    session.execute(delete(IdentityGroup).where(IdentityGroup.identity_id == identity.id))
    # The consent record stays, as proof of what was agreed and withdrawn, but without notes about them.
    for consent in session.scalars(select(PersonConsent).where(PersonConsent.identity_id == identity.id)):
        consent.notes = None
    if found is None:
        found = _History.find(session, identity.id)
    # Their notifications as well, found by their events.
    for some in _batches(sorted(found.events, key=str)):
        found.notifications.update(session.scalars(select(Notification.id).where(
            Notification.event_id.in_(some), _mentions(Notification.payload_json, identity.id),
        )))
    for model, column, ids in (
        (Event, "metadata_json", found.events), (Notification, "payload_json", found.notifications),
        (AuditLog, "detail_json", found.audit),
    ):
        for some in _batches(sorted(ids, key=str)):
            # Read again under the lock: another erasure may have rewritten them meanwhile.
            for row in session.scalars(select(model).where(model.id.in_(some))):
                cleaned = _without_name(getattr(row, column), str(identity.id))
                if cleaned.get("summary"):
                    camera = row.camera_name if model is Event else cleaned.get("camera_name")
                    cleaned["summary"] = summary_text(camera, cleaned)
                setattr(row, column, cleaned)


def _batches(items: list[Any]) -> Iterator[list[Any]]:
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
