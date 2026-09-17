"""Widen identity_embeddings to 512-d for InsightFace / shared stub width."""

from __future__ import annotations

from alembic import op


revision = "20260916_0003"
down_revision = "20260527_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing 128-d rows cannot widen in place; clear and re-enroll after upgrade.
    op.execute("DELETE FROM identity_embeddings")
    op.execute("ALTER TABLE identity_embeddings DROP COLUMN embedding")
    op.execute("ALTER TABLE identity_embeddings ADD COLUMN embedding vector(512) NOT NULL")


def downgrade() -> None:
    op.execute("DELETE FROM identity_embeddings")
    op.execute("ALTER TABLE identity_embeddings DROP COLUMN embedding")
    op.execute("ALTER TABLE identity_embeddings ADD COLUMN embedding vector(128) NOT NULL")
