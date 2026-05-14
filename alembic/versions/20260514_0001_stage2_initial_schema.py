"""Stage 2 initial schema."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260514_0001"
down_revision = None
branch_labels = None
depends_on = None


identity_status = postgresql.ENUM("active", "inactive", name="identity_status", create_type=False)
event_type = postgresql.ENUM("face_recognition", "motion", "doorbell", name="event_type", create_type=False)
recognition_status = postgresql.ENUM(
    "pending",
    "matched",
    "unknown",
    "rejected",
    name="recognition_status",
    create_type=False,
)
notification_channel = postgresql.ENUM("push", "sms", "webhook", "log", name="notification_channel", create_type=False)
notification_status = postgresql.ENUM(
    "pending",
    "sent",
    "failed",
    "suppressed",
    name="notification_status",
    create_type=False,
)
audit_status = postgresql.ENUM("started", "succeeded", "failed", "skipped", name="audit_status", create_type=False)
feedback_type = postgresql.ENUM(
    "confirm_match",
    "reject_match",
    "label_unknown",
    "ignore",
    name="feedback_type",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    identity_status.create(bind, checkfirst=True)
    event_type.create(bind, checkfirst=True)
    recognition_status.create(bind, checkfirst=True)
    notification_channel.create(bind, checkfirst=True)
    notification_status.create(bind, checkfirst=True)
    audit_status.create(bind, checkfirst=True)
    feedback_type.create(bind, checkfirst=True)

    op.create_table(
        "identities",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("status", identity_status, nullable=False),
        sa.Column("primary_s3_key", sa.String(length=512), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identities")),
    )

    op.create_table(
        "events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=100), nullable=False),
        sa.Column("device_id", sa.String(length=100), nullable=False),
        sa.Column("camera_name", sa.String(length=100), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_type", event_type, nullable=False),
        sa.Column("recognition_status", recognition_status, nullable=False),
        sa.Column("matched_identity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("raw_s3_key", sa.String(length=512), nullable=False),
        sa.Column("crop_s3_key", sa.String(length=512), nullable=True),
        sa.Column("event_s3_key", sa.String(length=512), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("quality_hints", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["matched_identity_id"],
            ["identities.id"],
            name=op.f("fk_events_matched_identity_id_identities"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_events")),
        sa.UniqueConstraint("request_id", name=op.f("uq_events_request_id")),
    )
    op.create_index("ix_events_matched_identity_id", "events", ["matched_identity_id"], unique=False)
    op.create_index("ix_events_observed_at", "events", ["observed_at"], unique=False)

    op.create_table(
        "notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("channel", notification_channel, nullable=False),
        sa.Column("destination", sa.String(length=200), nullable=False),
        sa.Column("status", notification_status, nullable=False),
        sa.Column("provider_message_id", sa.String(length=200), nullable=True),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_notifications_event_id_events"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index("ix_notifications_event_id_status", "notifications", ["event_id", "status"], unique=False)

    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("request_id", sa.String(length=100), nullable=True),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("stage", sa.String(length=100), nullable=False),
        sa.Column("status", audit_status, nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("detail_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_audit_log_event_id_events"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
    )
    op.create_index("ix_audit_log_event_id_created_at", "audit_log", ["event_id", "created_at"], unique=False)
    op.create_index("ix_audit_log_request_id_stage", "audit_log", ["request_id", "stage"], unique=False)

    op.create_table(
        "feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("identity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("feedback_type", feedback_type, nullable=False),
        sa.Column("actor", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_feedback_event_id_events"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            name=op.f("fk_feedback_identity_id_identities"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback")),
    )
    op.create_index("ix_feedback_event_id_created_at", "feedback", ["event_id", "created_at"], unique=False)
    op.create_index("ix_feedback_identity_id_created_at", "feedback", ["identity_id", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_feedback_identity_id_created_at", table_name="feedback")
    op.drop_index("ix_feedback_event_id_created_at", table_name="feedback")
    op.drop_table("feedback")

    op.drop_index("ix_audit_log_request_id_stage", table_name="audit_log")
    op.drop_index("ix_audit_log_event_id_created_at", table_name="audit_log")
    op.drop_table("audit_log")

    op.drop_index("ix_notifications_event_id_status", table_name="notifications")
    op.drop_table("notifications")

    op.drop_index("ix_events_observed_at", table_name="events")
    op.drop_index("ix_events_matched_identity_id", table_name="events")
    op.drop_table("events")

    op.drop_table("identities")

    bind = op.get_bind()
    feedback_type.drop(bind, checkfirst=True)
    audit_status.drop(bind, checkfirst=True)
    notification_status.drop(bind, checkfirst=True)
    notification_channel.drop(bind, checkfirst=True)
    recognition_status.drop(bind, checkfirst=True)
    event_type.drop(bind, checkfirst=True)
    identity_status.drop(bind, checkfirst=True)
