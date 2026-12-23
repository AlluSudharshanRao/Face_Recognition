"""Indexes for a large database: a vector index (HNSW) on the registered faces, and plain ones.

Without the vector index, naming somebody compares the face with every registered face, which gets
slower as people are added. Faces seen at visits are searched another way: see migration 0010.
The indexes are built without blocking cameras or the dashboard (``CONCURRENTLY``); on a large database
that takes a while and needs memory: see docs/how-to/run-in-production.md.
"""

from __future__ import annotations

from alembic import op

revision = "20261223_0008"
down_revision = "20261222_0007"
branch_labels = None
depends_on = None

# Registered faces at full precision: they name people.
INDEXES = {
    "ix_identity_embeddings_embedding_hnsw": "identity_embeddings USING hnsw (embedding vector_cosine_ops)",
}
# Not vectors: the plain indexes, for the queries the load test found slow on a large database.
PLAIN = {
    "ix_audit_log_created_at": "audit_log (created_at)",  # deleting old rows
    "ix_events_created_at": "events (created_at)",  # alerts: every open dashboard asks every 4 s
    "ix_events_camera_name_observed_at": "events (camera_name, observed_at)",  # one camera's visits; camera names
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, how in INDEXES.items():
            # A build that was stopped leaves an invalid index behind; build it again.
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {how} WITH (m = 16, ef_construction = 64)")
        for name, how in PLAIN.items():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {how}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in [*INDEXES, *PLAIN, "ix_event_faces_embedding_hnsw"]:  # the last: made by an earlier version of this
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
