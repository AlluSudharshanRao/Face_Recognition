"""Stage 2 ORM models and enums shared by future services."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Enum, ForeignKey, Index, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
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


class RecognitionStatus(str, enum.Enum):
    PENDING = "pending"
    MATCHED = "matched"
    UNKNOWN = "unknown"
    REJECTED = "rejected"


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
        Index("ix_events_matched_identity_id", "matched_identity_id"),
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
