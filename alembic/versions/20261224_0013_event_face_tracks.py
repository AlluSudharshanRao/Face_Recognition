"""Which person of a visit each kept face belongs to (its track), so that search by photo can say when they
were on screen.

A nullable column without a default: PostgreSQL adds it without rewriting the table. Faces kept before
have none, and single photos never have one.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20261224_0013"
down_revision = "20261223_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("event_faces", sa.Column("track_id", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("event_faces", "track_id")
