"""Postgres + pgvector enroll and search."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fr_core.db.models import Identity, IdentityEmbedding, IdentityStatus
from fr_core.embeddings.embedder import Embedder
from fr_core.embeddings.match import MatchResult


def create_identity(session: Session, *, display_name: str) -> Identity:
    identity = Identity(display_name=display_name.strip(), status=IdentityStatus.ACTIVE)
    session.add(identity)
    session.flush()
    return identity


def get_identity(session: Session, identity_id: uuid.UUID) -> Identity | None:
    return session.get(Identity, identity_id)


def find_active_identity_by_name(session: Session, *, display_name: str) -> Identity | None:
    """Return the most recently created active identity with this exact display_name."""
    name = display_name.strip()
    stmt = (
        select(Identity)
        .where(Identity.display_name == name, Identity.status == IdentityStatus.ACTIVE)
        .order_by(Identity.created_at.desc())
        .limit(1)
    )
    return session.scalars(stmt).first()


def list_identities(session: Session, *, include_inactive: bool = False) -> list[Identity]:
    stmt = select(Identity).order_by(Identity.created_at.desc())
    if not include_inactive:
        stmt = stmt.where(Identity.status == IdentityStatus.ACTIVE)
    return list(session.scalars(stmt).all())


def deactivate_identity(session: Session, identity_id: uuid.UUID) -> Identity | None:
    identity = session.get(Identity, identity_id)
    if identity is None:
        return None
    identity.status = IdentityStatus.INACTIVE
    session.flush()
    return identity


def upsert_embedding(
    session: Session,
    *,
    identity_id: uuid.UUID,
    image_bytes: bytes,
    embedder: Embedder,
    model_name: str | None = None,
    vector: list[float] | None = None,
) -> dict[str, Any]:
    """Upsert the identity's vector for this model.

    Pass ``vector`` when the caller already embedded outside the DB session
    (avoids holding a connection during InsightFace).
    """
    identity = session.get(Identity, identity_id)
    if identity is None:
        raise KeyError(f"identity not found: {identity_id}")
    if identity.status != IdentityStatus.ACTIVE:
        raise ValueError("identity is inactive")

    model = model_name or embedder.model_name
    embedding = vector if vector is not None else embedder.embed(image_bytes)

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
                embedding=embedding,
            )
        )
    else:
        row.embedding = embedding
    session.flush()
    return {
        "identity_id": str(identity.id),
        "display_name": identity.display_name,
        "model_name": model,
        "embedding_dim": len(embedding),
    }


def enroll_identity(
    session: Session,
    *,
    display_name: str,
    image_bytes: bytes,
    embedder: Embedder,
    model_name: str | None = None,
) -> uuid.UUID:
    """Create an active identity and store its embedding (one row per model)."""
    identity = create_identity(session, display_name=display_name)
    upsert_embedding(
        session,
        identity_id=identity.id,
        image_bytes=image_bytes,
        embedder=embedder,
        model_name=model_name,
    )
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
