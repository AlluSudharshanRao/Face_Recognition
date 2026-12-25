"""Things and animals at each event, one row a kind: for Activity's filter, kept by the database itself.

The worker writes them into the event's ``things``; a trigger copies each kind here, as ``event_people``
does for people (migration 0009). Events saved before have none.

Two new values: ``no_face`` for an event with no face in it (only things or animals, or nothing the models
know), so that it is not taken for an unknown visitor (nor deleted with them), and the event type ``object_detection`` for such an event
from a camera that sends single photos. PostgreSQL cannot take values out of a type again, so going
back leaves them; no event uses them then, as the downgrade turns those events into unknown visits.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20261225_0015"
down_revision = "20261224_0014"
branch_labels = None
depends_on = None

# The kinds of the event NEW. Entries that are not a kind with a number are left out.
_THINGS_OF_NEW = """
    SELECT DISTINCT ON (x->>'kind') NEW.id, left(x->>'kind', 32), left(coalesce(x->>'category', ''), 16),
           least(greatest(coalesce((x->>'most_at_once')::int, 1), 1), 32767), NEW.observed_at
    FROM jsonb_array_elements(CASE WHEN jsonb_typeof(NEW.metadata_json->'things') = 'array'
                                   THEN NEW.metadata_json->'things' ELSE '[]'::jsonb END) AS x
    WHERE jsonb_typeof(x) = 'object' AND x->>'kind' ~ '^[a-z]{1,32}$'
      AND coalesce(x->>'most_at_once', '1') ~ '^[0-9]{1,5}$'
    ORDER BY x->>'kind'
"""


def upgrade() -> None:
    op.execute("ALTER TYPE recognition_status ADD VALUE IF NOT EXISTS 'no_face'")
    op.execute("ALTER TYPE event_type ADD VALUE IF NOT EXISTS 'object_detection'")
    op.create_table(
        "event_things",
        sa.Column("event_id", sa.UUID(), sa.ForeignKey("events.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String(32), primary_key=True),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("most_at_once", sa.SmallInteger(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_event_things_kind_observed_at", "event_things", ["kind", "observed_at"])
    op.execute(f"""
        CREATE FUNCTION event_things_sync() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                DELETE FROM event_things WHERE event_id = NEW.id;
            END IF;
            INSERT INTO event_things (event_id, kind, category, most_at_once, observed_at) {_THINGS_OF_NEW}
            ON CONFLICT DO NOTHING;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER event_things_sync AFTER INSERT OR UPDATE OF metadata_json, observed_at
        ON events FOR EACH ROW EXECUTE FUNCTION event_things_sync()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS event_things_sync ON events")
    op.execute("DROP FUNCTION IF EXISTS event_things_sync()")
    op.drop_table("event_things")
    op.execute("UPDATE events SET recognition_status = 'unknown' WHERE recognition_status = 'no_face'")
    op.execute("UPDATE events SET event_type = 'face_recognition' WHERE event_type = 'object_detection'")
