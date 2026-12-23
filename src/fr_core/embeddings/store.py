"""Postgres + pgvector enroll and search."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from fr_core.db.locks import lock_history_for_erasing, lock_registration
from fr_core.db.models import EventFace, Identity, IdentityEmbedding, IdentityStatus
from fr_core.embeddings.embedder import Embedder
from fr_core.embeddings.match import MatchResult

_SAME_PHOTO_DISTANCE = 1e-6
# Matching looks at this many of the closest registered photos: at most 10 a person, so 10 or more people.
NEAREST_PHOTOS = 100
# How widely the vector index searches, at least. With 20,000 registered people it named the right one
# 98 times in 100 at 100, 99 at 200, and 100 from 400 on, in 7 ms (load test, loadtest/REPORT.md).
SEARCH_WIDTH = 400


def nearest_first(session: Session, count: int) -> None:
    """Let the vector index find ``count`` closest faces, also when a filter removes some on the way.

    Without this, an index search returns at most ``hnsw.ef_search`` (40) rows before filters, and a
    filter can leave fewer than asked for. It applies until the end of the transaction.
    """
    session.execute(text(f"SET LOCAL hnsw.ef_search = {max(SEARCH_WIDTH, min(1000, int(count)))}"))
    session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))


def clean_name(name: str) -> str:
    """Names that only differ in spacing are the same name."""
    return " ".join(name.split())


def create_identity(session: Session, *, display_name: str) -> Identity:
    identity = Identity(display_name=clean_name(display_name), status=IdentityStatus.ACTIVE)
    session.add(identity)
    session.flush()
    return identity


def get_identity(session: Session, identity_id: uuid.UUID) -> Identity | None:
    return session.get(Identity, identity_id)


def find_active_identities_by_name(session: Session, *, display_name: str) -> list[Identity]:
    """Active people with this name, ignoring case and extra spaces, newest first."""
    stored_name = func.btrim(func.regexp_replace(Identity.display_name, r"\s+", " ", "g"))
    stmt = (
        select(Identity)
        .where(
            func.lower(stored_name) == func.lower(clean_name(display_name)),
            Identity.status == IdentityStatus.ACTIVE,
        )
        .order_by(Identity.created_at.desc())
    )
    return list(session.scalars(stmt).all())


def list_identities(session: Session, *, include_inactive: bool = False) -> list[Identity]:
    stmt = select(Identity).order_by(Identity.created_at.desc())
    if not include_inactive:
        stmt = stmt.where(Identity.status == IdentityStatus.ACTIVE)
    return list(session.scalars(stmt).all())


def deactivate_identity(session: Session, identity_id: uuid.UUID) -> Identity | None:
    """Stop recognising somebody and delete their face data; nothing uses it any more."""
    # Wait for photos being added to them, and for frames they were just recognised in.
    lock_registration(session)
    lock_history_for_erasing(session)
    identity = session.get(Identity, identity_id)
    if identity is None:
        return None
    identity.status = IdentityStatus.INACTIVE
    session.execute(delete(IdentityEmbedding).where(IdentityEmbedding.identity_id == identity_id))
    # Their faces seen by cameras too: kept for search by photo, they are face data of theirs.
    session.execute(delete(EventFace).where(EventFace.identity_id == identity_id))
    session.flush()
    return identity


def count_photos(session: Session, identity_id: uuid.UUID, *, model_name: str) -> int:
    return session.scalar(
        select(func.count()).select_from(IdentityEmbedding).where(
            IdentityEmbedding.identity_id == identity_id, IdentityEmbedding.model_name == model_name,
        )
    ) or 0


def add_embedding(
    session: Session, *, identity_id: uuid.UUID, vector: list[float], model_name: str, replace: bool = False,
) -> dict[str, Any]:
    """Store one more reference photo. Sending the same photo again changes nothing."""
    identity = session.get(Identity, identity_id)
    if identity is None:
        raise KeyError(f"identity not found: {identity_id}")
    photos = (IdentityEmbedding.identity_id == identity_id, IdentityEmbedding.model_name == model_name)
    if replace:
        session.execute(delete(IdentityEmbedding).where(*photos))
    distance = IdentityEmbedding.embedding.cosine_distance(vector)
    closest = session.scalar(select(func.min(distance)).where(*photos))
    if closest is None or closest > _SAME_PHOTO_DISTANCE:
        session.add(IdentityEmbedding(identity_id=identity_id, model_name=model_name, embedding=vector))
        session.flush()
    return {
        "identity_id": str(identity_id),
        "display_name": identity.display_name,
        "model_name": model_name,
        "embedding_dim": len(vector),
        "photo_count": count_photos(session, identity_id, model_name=model_name),
    }


def enroll_identity(
    session: Session,
    *,
    display_name: str,
    image_bytes: bytes,
    embedder: Embedder,
    model_name: str | None = None,
) -> uuid.UUID:
    """Create a person from a photo without any checks (tests and drills)."""
    identity = create_identity(session, display_name=display_name)
    add_embedding(
        session,
        identity_id=identity.id,
        vector=embedder.embed(image_bytes),
        model_name=model_name or embedder.model_name,
    )
    return identity.id


def search_matches(
    session: Session, query: list[float], *, model_name: str, min_similarity: float,
) -> list[MatchResult]:
    """Return the active people with a photo that is similar enough, closest first.

    The closest ``NEAREST_PHOTOS`` photos come from the vector index (HNSW), so that the time does not grow
    with the number of people; only then are they grouped by person.
    """
    nearest_first(session, NEAREST_PHOTOS)
    gap = IdentityEmbedding.embedding.cosine_distance(query)
    nearest = (
        select(IdentityEmbedding.identity_id, gap.label("distance"))
        .where(IdentityEmbedding.model_name == model_name)
        .order_by(gap)
        .limit(NEAREST_PHOTOS)
        .subquery()
    )
    distance = func.min(nearest.c.distance).label("distance")
    stmt = (
        select(Identity.id, Identity.display_name, distance)
        .join(nearest, Identity.id == nearest.c.identity_id)
        .where(Identity.status == IdentityStatus.ACTIVE, nearest.c.distance <= 1.0 - min_similarity)
        .group_by(Identity.id, Identity.display_name)
        .order_by(distance)
    )
    return [
        MatchResult(identity_id=row.id, display_name=row.display_name, similarity=1.0 - float(row.distance))
        for row in session.execute(stmt)
    ]


def search_best_match(
    session: Session, query: list[float], *, model_name: str, min_similarity: float,
) -> MatchResult | None:
    """Return the active person with the closest photo, if it is similar enough."""
    return next(iter(search_matches(session, query, model_name=model_name, min_similarity=min_similarity)), None)
