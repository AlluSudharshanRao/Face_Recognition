"""Allow several reference photos per person and model."""

from __future__ import annotations

from alembic import op


revision = "20261218_0004"
down_revision = "20260916_0003"
branch_labels = None
depends_on = None

_COLUMNS = "id, identity_id, model_name, embedding, created_at, updated_at"


def upgrade() -> None:
    op.drop_constraint("uq_identity_embeddings_identity_model", "identity_embeddings", type_="unique")
    op.create_index(
        "ix_identity_embeddings_identity_id_model_name", "identity_embeddings", ["identity_id", "model_name"],
    )
    # Bring back photos that a downgrade had to set aside.
    op.execute(f"""
        DO $$ BEGIN
            IF to_regclass('identity_extra_photos') IS NOT NULL THEN
                INSERT INTO identity_embeddings ({_COLUMNS}) SELECT {_COLUMNS} FROM identity_extra_photos;
                DROP TABLE identity_extra_photos;
            END IF;
        END $$
    """)


def downgrade() -> None:
    # The older schema holds one photo per person: keep the newest there and set the rest aside.
    op.execute("""
        CREATE TABLE identity_extra_photos AS
        SELECT * FROM (
            SELECT e.*, row_number() OVER (
                PARTITION BY identity_id, model_name ORDER BY created_at DESC, id
            ) AS newest
            FROM identity_embeddings e
        ) ranked
        WHERE newest > 1
    """)
    op.execute("ALTER TABLE identity_extra_photos ADD PRIMARY KEY (id)")
    op.execute(
        "ALTER TABLE identity_extra_photos ADD FOREIGN KEY (identity_id) REFERENCES identities(id) ON DELETE CASCADE"
    )
    op.execute("DELETE FROM identity_embeddings WHERE id IN (SELECT id FROM identity_extra_photos)")
    op.drop_index("ix_identity_embeddings_identity_id_model_name", table_name="identity_embeddings")
    op.create_unique_constraint(
        "uq_identity_embeddings_identity_model", "identity_embeddings", ["identity_id", "model_name"],
    )
