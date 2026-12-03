"""Widen identity_embeddings to 512-d for InsightFace / shared stub width."""

from __future__ import annotations

from alembic import op


revision = "20260916_0003"
down_revision = "20260527_0002"
branch_labels = None
depends_on = None


def _switch_dimensions(source: int, target: int) -> None:
    # Vectors from different models or dimensions cannot be converted reliably.
    # Keep each gallery so crossing the revision in either direction is reversible.
    op.execute("""
        CREATE TABLE IF NOT EXISTS identity_embedding_archive (
            id uuid NOT NULL,
            identity_id uuid NOT NULL REFERENCES identities(id) ON DELETE CASCADE,
            model_name varchar(100) NOT NULL,
            embedding vector NOT NULL,
            dimension integer NOT NULL CHECK (dimension = vector_dims(embedding)),
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            PRIMARY KEY (identity_id, model_name, dimension)
        )
    """)
    op.execute("LOCK TABLE identity_embeddings IN ACCESS EXCLUSIVE MODE")
    op.execute(f"""
        INSERT INTO identity_embedding_archive
            (id, identity_id, model_name, embedding, dimension, created_at, updated_at)
        SELECT id, identity_id, model_name, embedding, {source}, created_at, updated_at
        FROM identity_embeddings
    """)
    op.execute("DELETE FROM identity_embeddings")
    op.execute(f"ALTER TABLE identity_embeddings ALTER COLUMN embedding TYPE vector({target})")
    op.execute(f"""
        WITH restored AS (
            DELETE FROM identity_embedding_archive WHERE dimension = {target}
            RETURNING id, identity_id, model_name, embedding, created_at, updated_at
        )
        INSERT INTO identity_embeddings (id, identity_id, model_name, embedding, created_at, updated_at)
        SELECT id, identity_id, model_name, embedding, created_at, updated_at FROM restored
    """)


def upgrade() -> None:
    _switch_dimensions(128, 512)


def downgrade() -> None:
    _switch_dimensions(512, 128)
