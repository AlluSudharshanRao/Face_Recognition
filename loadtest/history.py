"""A large made-up history for the dashboard tests: a month of a busy site, made from real events.

The events the app saved during a short real load are copied, with other times, cameras and people,
so that every column and its JSON look exactly as the app writes them. Each copy gets one face for
search by photo: registered people and returning strangers each have a face of their own, and every
sighting of them is a little different, as two camera photos of one person are (similarity about 0.7).
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import numpy as np
import psycopg
from pgvector.psycopg import register_vector

DIMENSIONS = 512
NOISE = 0.045  # gives a similarity of about 0.7 between two sightings of one person
BATCH = 20_000


def _unit(rows: np.ndarray) -> np.ndarray:
    return (rows / np.linalg.norm(rows, axis=1, keepdims=True)).astype(np.float32)


class Faces:
    """Faces of made-up people, made again from a number, so that none have to be kept in memory."""

    def __init__(self, seed: int) -> None:
        self.seed = seed

    def of(self, numbers: np.ndarray) -> np.ndarray:
        return _unit(np.stack([np.random.default_rng((self.seed, int(n))).normal(size=DIMENSIONS) for n in numbers]))

    def seen(self, numbers: np.ndarray, rnd: np.random.Generator) -> np.ndarray:
        """One sighting of each: their face, a little different."""
        return _unit(self.of(numbers) + rnd.normal(scale=NOISE, size=(len(numbers), DIMENSIONS)))


PEOPLE, STRANGERS = Faces(1), Faces(2)


def seed(database: str, *, events: int, people: int, strangers: int, days: int, cameras: int, model: str) -> dict[str, Any]:
    """Adds ``people`` registered people and ``events`` events over ``days`` days; returns how long each part took."""
    took: dict[str, Any] = {}
    rnd = np.random.default_rng(11)
    with psycopg.connect(database, autocommit=True) as conn:
        register_vector(conn)
        real = conn.execute("SELECT count(*) FROM events").fetchone()[0]
        if not real:
            raise RuntimeError("no real events to copy: run some load first")

        started = time.time()
        ids = [uuid.uuid4() for _ in range(people)]
        groups = {0: "blocked", 1: "vip", 2: "staff"}
        with conn.cursor() as cursor:
            with cursor.copy("COPY identities (id, display_name, status, metadata_json) FROM STDIN") as copy:
                for number, person in enumerate(ids):
                    group = groups.get(number % 50)  # 2% each
                    copy.write_row((person, f"Made-up {number}", "active", None if group is None else f'{{"group": "{group}"}}'))
            with cursor.copy(
                "COPY identity_embeddings (id, identity_id, model_name, embedding) FROM STDIN WITH (FORMAT BINARY)"
            ) as copy:
                copy.set_types(["uuid", "uuid", "varchar", "vector"])
                for start in range(0, people, BATCH):
                    faces = PEOPLE.of(np.arange(start, min(people, start + BATCH)))
                    for offset, face in enumerate(faces):
                        copy.write_row((uuid.uuid4(), ids[start + offset], model, face))
        took["people_s"] = round(time.time() - started, 1)

        # The events: each real one is copied many times, with a time in the last ``days`` days.
        started = time.time()
        conn.execute("DROP TABLE IF EXISTS seed_events, seed_made, seed_people")
        conn.execute("CREATE UNLOGGED TABLE seed_events AS SELECT row_number() OVER (ORDER BY id) - 1 AS n, * FROM events")
        # The number in the name, which their registered face is made from: not the order of the names as text.
        conn.execute("CREATE UNLOGGED TABLE seed_people AS SELECT (regexp_match(display_name, '[0-9]+$'))[1]::int AS n, id "
                     "FROM identities WHERE display_name LIKE 'Made-up %%'")
        conn.execute("CREATE INDEX ON seed_people (n)")
        conn.execute(
            """CREATE UNLOGGED TABLE seed_made AS
               SELECT gen_random_uuid() AS id, g, g %% %(real)s AS n,
                      now() - random() * make_interval(days => %(days)s) AS at,
                      'Camera ' || (1 + g %% %(cameras)s) AS camera,
                      (random() * (%(people)s - 1))::int AS person
               FROM generate_series(1, %(events)s) g""",
            {"real": real, "days": days, "cameras": cameras, "people": people, "events": events},
        )
        conn.execute(
            """INSERT INTO events (id, request_id, device_id, camera_name, observed_at, event_type, recognition_status,
                   matched_identity_id, confidence, raw_s3_key, crop_s3_key, event_s3_key, location, quality_hints,
                   metadata_json, created_at, updated_at)
               SELECT m.id, 'history:' || m.g, 'history-' || m.camera, m.camera, m.at, s.event_type, s.recognition_status,
                      CASE WHEN s.matched_identity_id IS NULL THEN NULL ELSE p.id END,
                      s.confidence, s.raw_s3_key, s.crop_s3_key, s.event_s3_key, s.location, s.quality_hints,
                      CASE WHEN s.matched_identity_id IS NULL THEN s.metadata_json
                           ELSE replace(s.metadata_json::text, s.matched_identity_id::text, p.id::text)::jsonb END,
                      m.at + interval '1 second', m.at + interval '1 second'
               FROM seed_made m JOIN seed_events s USING (n) JOIN seed_people p ON p.n = m.person"""
        )
        took["events_s"] = round(time.time() - started, 1)
        started = time.time()
        conn.execute(
            """INSERT INTO notifications (id, event_id, channel, destination, status, provider_message_id, payload_json,
                   error_message, sent_at, created_at, updated_at)
               SELECT gen_random_uuid(), m.id, x.channel, x.destination, x.status, x.provider_message_id, x.payload_json,
                      x.error_message, m.at, m.at, m.at
               FROM seed_made m JOIN seed_events s USING (n) JOIN notifications x ON x.event_id = s.id"""
        )
        took["notifications_s"] = round(time.time() - started, 1)

        # One face per event. The database makes each one's fingerprint as it is added (migration 0010).
        started = time.time()
        rows = conn.execute(
            "SELECT m.id, m.person, s.matched_identity_id IS NOT NULL, p.id, m.at FROM seed_made m "
            "JOIN seed_events s USING (n) JOIN seed_people p ON p.n = m.person ORDER BY m.g"
        ).fetchall()
        with conn.cursor() as cursor, cursor.copy(
            "COPY event_faces (id, event_id, identity_id, model_name, embedding, created_at) FROM STDIN WITH (FORMAT BINARY)"
        ) as copy:
            copy.set_types(["uuid", "uuid", "uuid", "varchar", "vector", "timestamptz"])
            for start in range(0, len(rows), BATCH):
                part = rows[start:start + BATCH]
                known = np.array([r[2] for r in part])
                numbers = np.array([r[1] for r in part])
                faces = np.empty((len(part), DIMENSIONS), dtype=np.float32)
                if known.any():
                    faces[known] = PEOPLE.seen(numbers[known], rnd)
                if (~known).any():
                    faces[~known] = STRANGERS.seen(rnd.integers(0, strangers, int((~known).sum())), rnd)
                for (event_id, _person, is_known, person_id, at), face in zip(part, faces, strict=True):
                    copy.write_row((uuid.uuid4(), event_id, person_id if is_known else None, model, face, at))
        took["faces_s"] = round(time.time() - started, 1)

        conn.execute("DROP TABLE seed_events, seed_made, seed_people")
        conn.execute("VACUUM ANALYZE")
        took["sizes"] = dict(conn.execute(
            "SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) FROM pg_class "
            "WHERE relname IN ('events', 'notifications', 'event_faces', 'event_face_bits', 'event_summary', "
            "'event_people', 'identity_embeddings', 'audit_log', 'ix_identity_embeddings_embedding_hnsw')"
        ).fetchall())
        took["counts"] = dict(zip(
            ("events", "notifications", "faces", "people"),
            conn.execute("SELECT (SELECT count(*) FROM events), (SELECT count(*) FROM notifications), "
                         "(SELECT count(*) FROM event_faces), (SELECT count(*) FROM identities WHERE status='active')").fetchone(),
            strict=True,
        ))
    return took


def a_face(kind: str, number: int, rnd: np.random.Generator) -> list[float]:
    """A new sighting of made-up person or stranger ``number``, to search with."""
    return (PEOPLE if kind == "person" else STRANGERS).seen(np.array([number]), rnd)[0].tolist()
