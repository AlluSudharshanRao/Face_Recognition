"""The extension ``pg_prewarm``, with which a starting worker reads into the database's memory what the
cameras' photos need (``fr_core.db.warm_up``).

It comes with PostgreSQL. Where the database does not allow it (some hosted ones), nothing changes: the
worker starts without warming up, as before.
"""

from __future__ import annotations

import logging

from alembic import op
from sqlalchemy.exc import DBAPIError

revision = "20261223_0012"
down_revision = "20261223_0011"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        try:
            op.execute("CREATE EXTENSION IF NOT EXISTS pg_prewarm")
        except DBAPIError as exc:
            logger.warning("pg_prewarm could not be installed (%s); workers start without warming up",
                           str(exc.orig).strip().splitlines()[0])


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP EXTENSION IF EXISTS pg_prewarm")
