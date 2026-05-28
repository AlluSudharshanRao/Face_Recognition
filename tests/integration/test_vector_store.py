from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, text

from fr_core.embeddings import enroll_identity, get_embedder, search_best_match
from fr_core.settings import AppSettings
from fr_worker.db import session_scope


@pytest.mark.integration
def test_search_best_match_enroll_and_query() -> None:
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL not set")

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
