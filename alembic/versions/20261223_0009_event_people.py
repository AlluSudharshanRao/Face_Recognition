"""Who was at each event, one row a person: for Activity's person and group filters and the People page.

Before, these unpacked the JSON of every event, which gets slower as events add up. The database keeps
the table up to date itself (a trigger), whoever writes the event: the worker, or erasing a person.
A person counts at an event as before: the person it matched, and everybody in its ``identities``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20261223_0009"
down_revision = "20261223_0008"
branch_labels = None
depends_on = None

# The people of the event NEW, as the dashboard has always counted them. Ids that are not people are left out.
_PEOPLE_OF_NEW = """
    SELECT DISTINCT NEW.id, p.pid, NEW.observed_at
    FROM (
        SELECT NEW.matched_identity_id AS pid WHERE NEW.matched_identity_id IS NOT NULL
        UNION
        SELECT (x->>'identity_id')::uuid
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(NEW.metadata_json->'identities') = 'array'
                                       THEN NEW.metadata_json->'identities' ELSE '[]'::jsonb END) AS x
        WHERE jsonb_typeof(x) = 'object'
          AND x->>'identity_id' ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
    ) AS p
    WHERE EXISTS (SELECT 1 FROM identities i WHERE i.id = p.pid)
"""


def upgrade() -> None:
    op.create_table(
        "event_people",
        sa.Column("event_id", UUID(as_uuid=True), sa.ForeignKey("events.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("identity_id", UUID(as_uuid=True), sa.ForeignKey("identities.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_event_people_identity_id_observed_at", "event_people", ["identity_id", "observed_at"])
    op.execute(f"""
        CREATE FUNCTION event_people_sync() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                DELETE FROM event_people WHERE event_id = NEW.id;
            END IF;
            INSERT INTO event_people (event_id, identity_id, observed_at) {_PEOPLE_OF_NEW}
            ON CONFLICT DO NOTHING;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER event_people_sync AFTER INSERT OR UPDATE OF metadata_json, matched_identity_id, observed_at
        ON events FOR EACH ROW EXECUTE FUNCTION event_people_sync()
    """)
    # The events there are already.
    op.execute(f"""
        INSERT INTO event_people (event_id, identity_id, observed_at)
        SELECT e.id, people.pid, e.observed_at FROM events e CROSS JOIN LATERAL (
            {_PEOPLE_OF_NEW.replace("NEW.", "e.").replace("SELECT DISTINCT e.id, p.pid, e.observed_at", "SELECT DISTINCT p.pid")}
        ) AS people
        ON CONFLICT DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS event_people_sync ON events")
    op.execute("DROP FUNCTION IF EXISTS event_people_sync()")
    op.drop_table("event_people")
