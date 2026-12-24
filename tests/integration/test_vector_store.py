from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from fr_core.embeddings import enroll_identity, get_embedder, search_best_match
from fr_core.settings import AppSettings
from fr_worker.db import session_scope


@pytest.mark.integration
def test_search_best_match_enroll_and_query() -> None:
    settings = AppSettings()
    embedder = get_embedder(settings)
    ref = b"\xff\xd8" + b"\xaa" * 32 + b"\xff\xd9"
    other = b"\xff\xd8" + b"\xbb" * 32 + b"\xff\xd9"

    with session_scope() as session:
        identity_id = enroll_identity(
            session,
            display_name="pytest-alice",
            image_bytes=ref,
            embedder=embedder,
            model_name=settings.embedding_model_name,
        )

    with session_scope() as session:
        hit = search_best_match(
            session,
            embedder.embed(ref),
            model_name=settings.embedding_model_name,
            min_similarity=settings.match_min_similarity,
        )
        assert hit is not None
        assert hit.identity_id == identity_id

        miss = search_best_match(
            session,
            embedder.embed(other),
            model_name=settings.embedding_model_name,
            min_similarity=settings.match_min_similarity,
        )
        assert miss is None

    engine = create_engine(settings.database_url, future=True)
    with engine.connect() as conn:
        conn.execute(
            text("DELETE FROM identity_embeddings WHERE identity_id = :id"),
            {"id": str(identity_id)},
        )
        conn.execute(text("DELETE FROM identities WHERE id = :id"), {"id": str(identity_id)})
        conn.commit()


@pytest.mark.integration
def test_face_search_uses_the_vector_index_and_finds_the_same_people() -> None:
    """With thousands of faces, matching reads the HNSW index and still names everybody as an exact search would."""
    import uuid

    import numpy as np
    import sqlalchemy

    from fr_core.embeddings import search_matches

    settings = AppSettings()
    model, prefix = f"pytest-index-{uuid.uuid4().hex[:8]}", "pytest-index-"
    rnd = np.random.default_rng(7)
    people = rnd.normal(size=(3000, 512))
    people /= np.linalg.norm(people, axis=1, keepdims=True)

    def near(face: np.ndarray) -> list[float]:
        """Another photo of the same person: as alike as two photos of one person are (about 0.7)."""
        other = face + rnd.normal(scale=0.045, size=512)
        return (other / np.linalg.norm(other)).tolist()

    engine = create_engine(settings.database_url, future=True)
    ids = [uuid.uuid4() for _ in people]
    try:
        with engine.begin() as conn:
            raw = conn.connection.driver_connection
            with raw.cursor() as cursor:
                with cursor.copy("COPY identities (id, display_name, status) FROM STDIN") as copy:
                    for number, person in enumerate(ids):
                        copy.write_row((person, f"{prefix}{number}", "active"))
                with cursor.copy("COPY identity_embeddings (id, identity_id, model_name, embedding) FROM STDIN") as copy:
                    for person, face in zip(ids, people, strict=True):
                        copy.write_row((uuid.uuid4(), person, model, "[" + ",".join(f"{x:.6f}" for x in face) + "]"))
            conn.execute(text("ANALYZE identities"))
            conn.execute(text("ANALYZE identity_embeddings"))

        asked = [int(i) for i in rnd.choice(len(ids), size=50, replace=False)]
        queries = [near(people[i]) for i in asked]
        with session_scope() as session:
            statements: list[tuple] = []

            def keep(_conn, _cursor, statement, parameters, _context, _many) -> None:
                if "identity_embeddings" in statement:
                    statements.append((statement, parameters))

            sqlalchemy.event.listen(session.connection(), "before_cursor_execute", keep)
            found = [search_matches(session, q, model_name=model, min_similarity=0.4) for q in queries]
            sqlalchemy.event.remove(session.connection(), "before_cursor_execute", keep)
            # With 3,000 faces, sorting them all costs less than a search 400 wide (SEARCH_WIDTH), and the
            # database rightly does that. Here: that the query fits the index. That it is used with 20,000
            # people is checked by the load test (dashboard-alone).
            session.execute(text("SET LOCAL enable_seqscan = off"))
            session.execute(text("SET LOCAL enable_sort = off"))
            plan = "\n".join(session.connection().exec_driver_sql("EXPLAIN " + statements[0][0], statements[0][1]).scalars())
            assert "ix_identity_embeddings_embedding_hnsw" in plan, plan
            session.execute(text("SET LOCAL enable_seqscan = on"))
            session.execute(text("SET LOCAL enable_sort = on"))

            session.execute(text("SET LOCAL enable_indexscan = off"))  # exact: compares with every face
            exact = [search_matches(session, q, model_name=model, min_similarity=0.4) for q in queries]

        assert [[m.identity_id for m in f][:1] for f in found] == [[ids[i]] for i in asked]
        assert [[m.identity_id for m in f] for f in found] == [[m.identity_id for m in e] for e in exact]
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM identities WHERE display_name LIKE :p"), {"p": prefix + "%"})
            conn.execute(text("DELETE FROM identity_embeddings WHERE model_name = :m"), {"m": model})


@pytest.mark.integration
def test_search_by_photo_compares_a_likely_persons_own_faces_exactly() -> None:
    """Faces found both by the index and as theirs count once, with the exact similarity, closest first.

    That the index misses faces in a million is shown by the load test (dashboard-alone), not here.
    """
    import uuid
    from datetime import UTC, datetime

    import numpy as np

    from fr_core import event_faces

    settings = AppSettings()
    model, prefix = f"pytest-theirs-{uuid.uuid4().hex[:8]}", f"pytest-theirs-{uuid.uuid4().hex[:6]}"
    rnd = np.random.default_rng(11)

    def unit(v: np.ndarray) -> np.ndarray:
        return v / np.linalg.norm(v)

    query = unit(rnd.normal(size=512))
    person = uuid.uuid4()
    theirs = [unit(query + rnd.normal(scale=0.05, size=512)) for _ in range(30)]  # about 0.8 alike
    closer = [unit(query + rnd.normal(scale=0.02, size=512)) for _ in range(40)]  # strangers, about 0.95
    engine = create_engine(settings.database_url, future=True)
    events: list[uuid.UUID] = []
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO identities (id, display_name, status) VALUES (:i, :n, 'active')"),
                         {"i": person, "n": prefix})
            for number, face in enumerate(theirs + closer):
                event = uuid.uuid4()
                events.append(event)
                conn.execute(text(
                    "INSERT INTO events (id, request_id, device_id, camera_name, observed_at, event_type, recognition_status,"
                    " raw_s3_key) VALUES (:e, :r, 'pytest', 'pytest', :at, 'face_recognition', 'unknown', 'pytest.jpg')"
                ), {"e": event, "r": f"{prefix}-{number}", "at": datetime.now(UTC)})
                conn.execute(text(
                    "INSERT INTO event_faces (id, event_id, identity_id, model_name, embedding)"
                    " VALUES (:f, :e, :p, :m, CAST(:v AS vector))"
                ), {"f": uuid.uuid4(), "e": event, "p": person if number < len(theirs) else None, "m": model,
                    "v": "[" + ",".join(f"{x:.6f}" for x in face) + "]"})
        with session_scope() as session:
            both = event_faces.search(session, query.tolist(), model_name=model, min_similarity=0.5, limit=100,
                                      people=[person])
        assert len(both) == len({hit.event_id for hit in both}) == len(events)
        exact = {event: round(float(face @ query), 4) for event, face in zip(events, theirs + closer, strict=True)}
        assert all(abs(hit.similarity - exact[hit.event_id]) < 1e-3 for hit in both)
        assert [hit.similarity for hit in both] == sorted((hit.similarity for hit in both), reverse=True)
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM events WHERE request_id LIKE :p"), {"p": prefix + "%"})
            conn.execute(text("DELETE FROM identities WHERE display_name = :p"), {"p": prefix})
