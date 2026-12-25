"""Stage 2 ORM models and enums shared by future services."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import BIT, Vector
from sqlalchemy import (
    BigInteger, Boolean, DateTime, Enum, ForeignKey, Index, Integer, Numeric, SmallInteger, String, Text, func, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from fr_core.db.metadata import metadata

# Default embedding dimension (InsightFace buffalo_* = 512; deterministic stub uses same width).
DEFAULT_EMBEDDING_DIM = 512


def _pg_enum(enum_cls: type[enum.Enum], name: str) -> Enum:
    """Map Python enums to Postgres enum labels (values, not member names)."""
    return Enum(
        enum_cls,
        name=name,
        values_callable=lambda members: [m.value for m in members],
    )


class Base(DeclarativeBase):
    """Declarative base using project-wide metadata conventions."""

    metadata = metadata


class IdentityStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class EventType(str, enum.Enum):
    FACE_RECOGNITION = "face_recognition"
    MOTION = "motion"
    DOORBELL = "doorbell"
    OBJECT_DETECTION = "object_detection"  # things or animals in photos without a visit (migration 0015)


class RecognitionStatus(str, enum.Enum):
    PENDING = "pending"
    MATCHED = "matched"
    UNKNOWN = "unknown"
    REJECTED = "rejected"
    NO_FACE = "no_face"  # no face at all: things, animals or nothing known; nobody to recognise (migration 0015)


class NotificationChannel(str, enum.Enum):
    PUSH = "push"
    SMS = "sms"
    WEBHOOK = "webhook"
    LOG = "log"


class NotificationStatus(str, enum.Enum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    SUPPRESSED = "suppressed"


class AuditStatus(str, enum.Enum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class FeedbackType(str, enum.Enum):
    CONFIRM_MATCH = "confirm_match"
    REJECT_MATCH = "reject_match"
    LABEL_UNKNOWN = "label_unknown"
    IGNORE = "ignore"


class Identity(Base):
    """Known person enrolled for matching."""

    __tablename__ = "identities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    display_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[IdentityStatus] = mapped_column(
        _pg_enum(IdentityStatus, "identity_status"),
        default=IdentityStatus.ACTIVE,
    )
    primary_s3_key: Mapped[str | None] = mapped_column(String(512))
    notes: Mapped[str | None] = mapped_column(Text())
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    events: Mapped[list["Event"]] = relationship(back_populates="matched_identity")
    feedback_entries: Mapped[list["Feedback"]] = relationship(back_populates="identity")
    embeddings: Mapped[list["IdentityEmbedding"]] = relationship(
        back_populates="identity",
        cascade="all, delete-orphan",
    )


class IdentityEmbedding(Base):
    """One reference photo of a person, as an embedding for similarity search (pgvector)."""

    __tablename__ = "identity_embeddings"
    __table_args__ = (
        Index("ix_identity_embeddings_identity_id_model_name", "identity_id", "model_name"),
        Index("ix_identity_embeddings_model_name", "model_name"),
        Index("ix_identity_embeddings_embedding_hnsw", "embedding", postgresql_using="hnsw",
              postgresql_with={"m": 16, "ef_construction": 64}, postgresql_ops={"embedding": "vector_cosine_ops"}),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    identity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"),
        nullable=False,
    )
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(DEFAULT_EMBEDDING_DIM), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    identity: Mapped[Identity] = relationship(back_populates="embeddings")


class Event(Base):
    """Recognition event derived from one or more uploaded frames."""

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_observed_at", "observed_at"),
        Index("ix_events_created_at", "created_at"),
        Index("ix_events_camera_name_observed_at", "camera_name", "observed_at"),
        Index("ix_events_matched_identity_id", "matched_identity_id"),
        # Old unknown visitors, to delete them (migration 0011).
        Index("ix_events_unknown_observed_at", "observed_at", postgresql_where=text("recognition_status = 'unknown'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_id: Mapped[str] = mapped_column(String(100), unique=True)
    device_id: Mapped[str] = mapped_column(String(100))
    camera_name: Mapped[str] = mapped_column(String(100))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_type: Mapped[EventType] = mapped_column(_pg_enum(EventType, "event_type"))
    recognition_status: Mapped[RecognitionStatus] = mapped_column(
        _pg_enum(RecognitionStatus, "recognition_status"),
        default=RecognitionStatus.PENDING,
    )
    matched_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"),
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    raw_s3_key: Mapped[str] = mapped_column(String(512))
    crop_s3_key: Mapped[str | None] = mapped_column(String(512))
    event_s3_key: Mapped[str | None] = mapped_column(String(512))
    location: Mapped[str | None] = mapped_column(String(200))
    quality_hints: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    matched_identity: Mapped[Identity | None] = relationship(back_populates="events")
    notifications: Mapped[list["Notification"]] = relationship(back_populates="event")
    audit_entries: Mapped[list["AuditLog"]] = relationship(back_populates="event")
    feedback_entries: Mapped[list["Feedback"]] = relationship(back_populates="event")


class Notification(Base):
    """Delivery record for event notifications."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_event_id_status", "event_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"),
    )
    channel: Mapped[NotificationChannel] = mapped_column(
        _pg_enum(NotificationChannel, "notification_channel"),
    )
    destination: Mapped[str] = mapped_column(String(200))
    status: Mapped[NotificationStatus] = mapped_column(
        _pg_enum(NotificationStatus, "notification_status"),
        default=NotificationStatus.PENDING,
    )
    provider_message_id: Mapped[str | None] = mapped_column(String(200))
    payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_message: Mapped[str | None] = mapped_column(Text())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    event: Mapped[Event] = relationship(back_populates="notifications")


class AuditLog(Base):
    """Pipeline trace entries for requests and events."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_request_id_stage", "request_id", "stage"),
        Index("ix_audit_log_created_at", "created_at"),
        Index("ix_audit_log_event_id_created_at", "event_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    request_id: Mapped[str | None] = mapped_column(String(100))
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL"),
    )
    stage: Mapped[str] = mapped_column(String(100))
    status: Mapped[AuditStatus] = mapped_column(_pg_enum(AuditStatus, "audit_status"))
    message: Mapped[str | None] = mapped_column(Text())
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    event: Mapped[Event | None] = relationship(back_populates="audit_entries")


class Feedback(Base):
    """Human corrections used to improve later thresholds and labels."""

    __tablename__ = "feedback"
    __table_args__ = (
        Index("ix_feedback_event_id_created_at", "event_id", "created_at"),
        Index("ix_feedback_identity_id_created_at", "identity_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"),
    )
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"),
    )
    feedback_type: Mapped[FeedbackType] = mapped_column(
        _pg_enum(FeedbackType, "feedback_type"),
    )
    actor: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text())
    payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    event: Mapped[Event | None] = relationship(back_populates="feedback_entries")
    identity: Mapped[Identity | None] = relationship(back_populates="feedback_entries")


class PersonGroup(Base):
    """A group of people, named on the dashboard, with the alert rules for its people (migration 0014).

    ``position`` orders the groups, the most urgent first: a person in several groups follows the
    first of them. Blocked stays first. A ``hidden`` group's people raise no alert and are left out of
    Activity, the overview and the live view; their visits are still recorded.
    """

    __tablename__ = "person_groups"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    position: Mapped[int] = mapped_column(Integer)
    popup: Mapped[bool] = mapped_column(Boolean, default=False)
    sound: Mapped[bool] = mapped_column(Boolean, default=False)
    send: Mapped[bool] = mapped_column(Boolean, default=False)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class IdentityGroup(Base):
    """A person in a group. A person can be in several."""

    __tablename__ = "identity_groups"
    __table_args__ = (Index("ix_identity_groups_group_key", "group_key"),)

    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), primary_key=True)
    group_key: Mapped[str] = mapped_column(
        ForeignKey("person_groups.key", ondelete="CASCADE"), primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppSetting(Base):
    """A setting changed on the dashboard; absent keys keep the value from the environment."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class User(Base):
    """Somebody who signs in to the dashboard, with a role: admin, operator or viewer."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(200))
    last_sign_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class UserSession(Base):
    """A signed-in browser. Only a hash of its cookie is kept."""

    __tablename__ = "user_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    address: Mapped[str | None] = mapped_column(String(100))


class AccessLog(Base):
    """Who viewed or changed what on the dashboard, and when."""

    __tablename__ = "access_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[str] = mapped_column(String(200))
    role: Mapped[str | None] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(200))
    target: Mapped[str | None] = mapped_column(String(300))
    outcome: Mapped[str] = mapped_column(String(40))
    address: Mapped[str | None] = mapped_column(String(100))
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class PersonConsent(Base):
    """One entry of a person's consent record: given or withdrawn. Entries are never changed."""

    __tablename__ = "person_consents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(20))
    method: Mapped[str | None] = mapped_column(String(40))
    purpose: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text())
    recorded_by: Mapped[str] = mapped_column(String(200))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EventPerson(Base):
    """A person at an event: kept by the database itself from the event (migration 20261223_0009). Read only."""

    __tablename__ = "event_people"
    __table_args__ = (Index("ix_event_people_identity_id_observed_at", "identity_id", "observed_at"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EventThing(Base):
    """A kind of thing or animal at an event: kept by the database itself from the event's ``things``
    (migration 20261225_0015). Read only."""

    __tablename__ = "event_things"
    __table_args__ = (Index("ix_event_things_kind_observed_at", "kind", "observed_at"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    category: Mapped[str] = mapped_column(String(16))
    most_at_once: Mapped[int] = mapped_column(SmallInteger)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EventFace(Base):
    """The face measurements of somebody seen at an event, for search by photo."""

    __tablename__ = "event_faces"
    # Searched by the fingerprints in ``event_face_bits``: see migration 20261223_0010.
    __table_args__ = (
        # Old unknown faces, to delete them (migration 0011).
        Index("ix_event_faces_unknown_created_at", "created_at", postgresql_where=text("identity_id IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    identity_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("identities.id", ondelete="SET NULL"))
    model_name: Mapped[str] = mapped_column(String(100))
    embedding: Mapped[list[float]] = mapped_column(Vector(DEFAULT_EMBEDDING_DIM))
    # The person of a visit the face belongs to (``t1``, ...), for their times on screen; migration 0013.
    track_id: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EventFaceBits(Base):
    """The fingerprint of a face seen at an event: a bit for each number. Kept by the database (0010). Read only."""

    __tablename__ = "event_face_bits"

    face_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("event_faces.id", ondelete="CASCADE"), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(100))
    bits: Mapped[str] = mapped_column(BIT(DEFAULT_EMBEDDING_DIM))


class EventSummary(Base):
    """What the overview counts of an event. Kept by the database from the event (0010). Read only."""

    __tablename__ = "event_summary"
    __table_args__ = (Index("ix_event_summary_observed_at", "observed_at"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    strangers: Mapped[int]
    named: Mapped[list[str]] = mapped_column(ARRAY(Text()))
