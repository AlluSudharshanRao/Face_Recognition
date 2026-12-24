"""Search by photo with fingerprints of the faces, and a short summary of each event for the overview.

Fingerprints: one bit for each of the 512 numbers of a face (``binary_quantize``), 64 bytes instead of
2 KB. Search by photo compares the photo's fingerprint with all of them, then the closest 2,000 faces
exactly. In the load test, with a million faces, the closest 1,000 already held every visit an exact
search finds (0.13 s; 3,000 took 0.36 s). The vector index (HNSW) it replaces found 92% of a registered person's visits and 59% of an unknown
visitor's, took 11 to 23 minutes to build and 1.3 GB of memory; it is dropped.

Summary: the overview counted visits from the JSON of every event, which reads the whole event and
pushed the worker's data out of the database's memory when several people asked for a week. The summary
holds what it needs (time, unknown faces, people named) in about 60 bytes, worked out as before.

The database keeps both up to date itself (triggers), whoever writes the rows.
"""

from __future__ import annotations

from alembic import op

revision = "20261223_0010"
down_revision = "20261223_0009"
branch_labels = None
depends_on = None

# The fingerprint of NEW's face.
_BITS_OF_NEW = "NEW.id, NEW.model_name, binary_quantize(NEW.embedding)::bit(512)"

# The summary of the event NEW, with the rules the overview has always used: the people named are those
# in its ``identities`` if it has that list, otherwise the person it matched; unknown faces are its
# ``unknown_track_count`` for a visit, otherwise 1 for an unknown face. A count that is not a number is 0.
_SUMMARY_OF_NEW = """
    SELECT NEW.id, NEW.observed_at,
           CASE WHEN coalesce(m->>'visit_id', '') <> ''
                THEN CASE WHEN m->>'unknown_track_count' ~ '^[0-9]{1,9}$' THEN (m->>'unknown_track_count')::int ELSE 0 END
                WHEN NEW.recognition_status = 'unknown' THEN 1 ELSE 0 END,
           CASE WHEN jsonb_typeof(m->'identities') = 'array' THEN ARRAY(
                    SELECT x->>'identity_id' FROM jsonb_array_elements(m->'identities') AS x
                    WHERE jsonb_typeof(x) = 'object' AND coalesce(x->>'identity_id', '') <> '')
                WHEN NEW.matched_identity_id IS NOT NULL THEN ARRAY[NEW.matched_identity_id::text]
                ELSE '{}'::text[] END
    FROM (SELECT CASE WHEN jsonb_typeof(NEW.metadata_json) = 'object' THEN NEW.metadata_json ELSE '{}'::jsonb END AS m) AS d
"""


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_event_faces_embedding_hnsw")

    op.execute("""
        CREATE TABLE event_face_bits (
            face_id uuid PRIMARY KEY REFERENCES event_faces (id) ON DELETE CASCADE,
            model_name varchar(100) NOT NULL,
            bits bit(512) NOT NULL
        )
    """)
    op.execute(f"""
        CREATE FUNCTION event_face_bits_sync() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO event_face_bits (face_id, model_name, bits) VALUES ({_BITS_OF_NEW})
            ON CONFLICT (face_id) DO UPDATE SET model_name = EXCLUDED.model_name, bits = EXCLUDED.bits;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER event_face_bits_sync AFTER INSERT OR UPDATE OF embedding, model_name
        ON event_faces FOR EACH ROW EXECUTE FUNCTION event_face_bits_sync()
    """)
    op.execute("""
        INSERT INTO event_face_bits (face_id, model_name, bits)
        SELECT id, model_name, binary_quantize(embedding)::bit(512) FROM event_faces
        ON CONFLICT DO NOTHING
    """)

    op.execute("""
        CREATE TABLE event_summary (
            event_id uuid PRIMARY KEY REFERENCES events (id) ON DELETE CASCADE,
            observed_at timestamptz NOT NULL,
            strangers integer NOT NULL,
            named text[] NOT NULL
        )
    """)
    op.execute("CREATE INDEX ix_event_summary_observed_at ON event_summary (observed_at)")
    op.execute(f"""
        CREATE FUNCTION event_summary_sync() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO event_summary (event_id, observed_at, strangers, named) {_SUMMARY_OF_NEW}
            ON CONFLICT (event_id) DO UPDATE
                SET observed_at = EXCLUDED.observed_at, strangers = EXCLUDED.strangers, named = EXCLUDED.named;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER event_summary_sync
        AFTER INSERT OR UPDATE OF metadata_json, matched_identity_id, observed_at, recognition_status
        ON events FOR EACH ROW EXECUTE FUNCTION event_summary_sync()
    """)
    # The events there are already.
    op.execute(f"""
        INSERT INTO event_summary (event_id, observed_at, strangers, named)
        SELECT s.* FROM events e CROSS JOIN LATERAL ({_SUMMARY_OF_NEW.replace("NEW.", "e.")}) AS s
        ON CONFLICT DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS event_summary_sync ON events")
    op.execute("DROP FUNCTION IF EXISTS event_summary_sync()")
    op.execute("DROP TABLE IF EXISTS event_summary")
    op.execute("DROP TRIGGER IF EXISTS event_face_bits_sync ON event_faces")
    op.execute("DROP FUNCTION IF EXISTS event_face_bits_sync()")
    op.execute("DROP TABLE IF EXISTS event_face_bits")
    # The vector index on the visit faces is not built again: migration 0008 no longer makes it.
