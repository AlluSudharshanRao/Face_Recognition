"""Delete the face data of people who were removed before removing did that itself.

This cannot be undone. Nothing uses the data: inactive people are never matched or reactivated.
"""

from __future__ import annotations

from alembic import op


revision = "20261218_0005"
down_revision = "20261218_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DELETE FROM identity_embeddings WHERE identity_id IN (SELECT id FROM identities WHERE status = 'inactive')"
    )


def downgrade() -> None:
    pass
