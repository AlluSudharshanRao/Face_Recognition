"""Stage 5: identity_embeddings table for pgvector search."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql


revision = "20260527_0002"
down_revision = "20260514_0001"
branch_labels = None
depends_on = None

EMBEDDING_DIM = 128


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "identity_embeddings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("identity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["identities.id"],
            name=op.f("fk_identity_embeddings_identity_id_identities"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identity_embeddings")),
        sa.UniqueConstraint(
            "identity_id",
            "model_name",
            name=op.f("uq_identity_embeddings_identity_model"),
        ),
    )
    op.create_index(
        "ix_identity_embeddings_model_name",
        "identity_embeddings",
        ["model_name"],
        unique=False,
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS identity_embedding_archive")
    op.drop_index("ix_identity_embeddings_model_name", table_name="identity_embeddings")
    op.drop_table("identity_embeddings")
