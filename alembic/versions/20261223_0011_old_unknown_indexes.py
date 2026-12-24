"""Indexes that find old unknown visitors without reading every visit and face.

Deleting unknown visitors after ``UNKNOWN_RETENTION_DAYS`` looks for the oldest unknown visits, and for
unknown faces in visits that stay. Without these indexes each batch went through all old visits and all
unknown faces, so the database read the face table (4 GB with a million visits) again and again: the
cameras were up to 12 s late meanwhile, and the data they need was pushed out of the database's memory.

Both indexes hold only unknown ones, a small part of the table. Built without locking the tables.
"""

from __future__ import annotations

from alembic import op

revision = "20261223_0011"
down_revision = "20261223_0010"
branch_labels = None
depends_on = None


_INDEXES = {
    "ix_events_unknown_observed_at": "events (observed_at) WHERE recognition_status = 'unknown'",
    "ix_event_faces_unknown_created_at": "event_faces (created_at) WHERE identity_id IS NULL",
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, how in _INDEXES.items():
            # A build that was stopped leaves an index that is not used; it is built again.
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {how}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in _INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
