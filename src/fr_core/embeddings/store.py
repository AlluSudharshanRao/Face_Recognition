"""Postgres + pgvector enroll and search."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from fr_core.db.models import Identity, IdentityEmbedding, IdentityStatus
from fr_core.embeddings.embedder import Embedder
from fr_core.embeddings.match import MatchResult


def enroll_identity(
    session: Session,
    *,
    display_name: str,
    image_bytes: bytes,
    embedder: Embedder,
    model_name: str | None = None,
) -> uuid.UUID:
    """Create an active identity and store its embedding (one row per model)."""
    model = model_name or embedder.model_name
    vector = embedder.embed(image_bytes)

    identity = Identity(display_name=display_name, status=IdentityStatus.ACTIVE)
    session.add(identity)
    session.flush()

    row = session.scalar(
        select(IdentityEmbedding).where(
            IdentityEmbedding.identity_id == identity.id,
            IdentityEmbedding.model_name == model,
        )
    )
    if row is None:
        session.add(
            IdentityEmbedding(
                identity_id=identity.id,
                model_name=model,
                embedding=vector,
            )
        )
    else:
        row.embedding = vector
    session.flush()
    return identity.id


def search_best_match(
    session: Session,
    query: list[float],
    *,
    model_name: str,
    min_similarity: float,
) -> MatchResult | None:
    """Return the closest active identity if cosine similarity meets the threshold."""
    distance = IdentityEmbedding.embedding.cosine_distance(query)
    stmt = (
        select(
            IdentityEmbedding.identity_id,
            Identity.display_name,
            distance.label("distance"),
        )
        .join(Identity, Identity.id == IdentityEmbedding.identity_id)
        .where(IdentityEmbedding.model_name == model_name)
        .where(Identity.status == IdentityStatus.ACTIVE)
        .order_by(distance)
        .limit(1)
    )
    row = session.execute(stmt).first()
    if row is None:
        return None

    similarity = 1.0 - float(row.distance)
    if similarity < min_similarity:
        return None

    return MatchResult(
        identity_id=row.identity_id,
        display_name=row.display_name,
        similarity=similarity,
    )
