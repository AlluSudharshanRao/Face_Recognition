"""The faces seen at each event, kept for search by photo.

A face is kept with the event it belongs to and is deleted with it. A registered person's faces are
deleted when they are removed; unknown visitors' faces when their visits are deleted.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pgvector.sqlalchemy import BIT, Vector
from sqlalchemy import cast, delete, func, select, union_all, update
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from fr_core.db.models import EventFace, EventFaceBits
from fr_core.visit.aggregate import VisitAggregate, _named_by, confirmed_identities
from fr_core.voting.types import SeenFace, VoteDecision, VoteResult


def save_for_visit(session: Session, event_id: uuid.UUID, visit: VisitAggregate, *, model_name: str) -> int:
    """Keep the looks of every person in a visit, with their name when the visit gave them one."""
    confirmed = {entry["identity_id"] for entry in confirmed_identities(visit)}
    count = 0
    for track_id, track in visit.tracks.items():
        named, _hits = _named_by(track)
        identity = uuid.UUID(named) if named and named in confirmed else None
        for embedding in track.get("embeddings") or []:
            session.add(EventFace(event_id=event_id, identity_id=identity, model_name=model_name,
                                  embedding=[float(x) for x in embedding], track_id=str(track_id)))
            count += 1
    session.flush()
    return count


def save_for_vote(
    session: Session, event_id: uuid.UUID, decision: VoteDecision, faces: list[SeenFace], *, model_name: str,
) -> int:
    """Keep the faces of the frame that a vote reported: the person's, or the unknown ones."""
    if decision.result == VoteResult.COMMIT_MATCH:
        chosen = [face for face in faces if face.identity_id == decision.identity_id]
    else:
        chosen = [face for face in faces if face.identity_id is None and face.clear]
    for face in chosen:
        session.add(EventFace(event_id=event_id, identity_id=face.identity_id, model_name=model_name,
                              embedding=[float(x) for x in face.embedding]))
    session.flush()
    return len(chosen)


def closest_unknown(
    session: Session, event_id: uuid.UUID, query: list[float], *, model_name: str,
) -> tuple[str | None, float] | None:
    """Of an event's faces of nobody known, the closest to this one: its track (None for a single photo's face)
    and how alike, 0 to 1. None if the event kept no such face."""
    exact = EventFace.embedding.cosine_distance(query)
    row = session.execute(
        select(EventFace.track_id, exact.label("distance"))
        .where(EventFace.event_id == event_id, EventFace.model_name == model_name, EventFace.identity_id.is_(None))
        .order_by(exact).limit(1)
    ).first()
    return None if row is None else (row.track_id, round(1.0 - float(row.distance), 4))


def name_faces(session: Session, event_id: uuid.UUID, track_id: str | None, identity_id: uuid.UUID) -> int:
    """Give a person the faces of nobody known at an event: those of one track, or all of a single photo's."""
    chosen = update(EventFace).where(EventFace.event_id == event_id, EventFace.identity_id.is_(None))
    if track_id is not None:
        chosen = chosen.where(EventFace.track_id == track_id)
    return int(getattr(session.execute(chosen.values(identity_id=identity_id)), "rowcount", 0) or 0)


def forget_person(session: Session, identity_id: uuid.UUID) -> int:
    """Delete a person's faces seen by cameras: they are face data like their registered photos."""
    return session.execute(delete(EventFace).where(EventFace.identity_id == identity_id)).rowcount or 0


DIMENSIONS = 512  # as the column, and the fingerprints of migration 20261223_0010


@dataclass(frozen=True)
class Found:
    event_id: uuid.UUID
    similarity: float
    track_id: str | None = None  # the person of the visit with the closest face, when known


# Faces whose fingerprints are closest are compared exactly. With a million faces, the closest 1,000 held
# every visit an exact search finds (0.13 s), 3,000 too (0.36 s): twice the need for real faces.
CANDIDATES = 2000


def search(
    session: Session, query: list[float], *, model_name: str, min_similarity: float, limit: int,
    people: Sequence[uuid.UUID] = (), within: Any = None, unknown_only: bool = False,
) -> list[Found]:
    """Events with a face like this one, closest first.

    Every face's fingerprint (one bit for each number, ``event_face_bits``) is compared with the photo's,
    which is quick because they are small; the ``CANDIDATES`` closest are then compared exactly. A vector
    index (HNSW) was tried first: with a million faces it missed 8% of a registered person's visits and
    41% of an unknown visitor's (loadtest/REPORT.md).

    All faces recognised as one of ``people`` are compared exactly as well: give the people the photo
    looks like. Then their visits are found whatever the fingerprints say.

    ``within``, a query of event ids, keeps the search to those events (such as Activity's filters): the
    closest faces are looked for among theirs only, so that none is crowded out by faces elsewhere.
    ``unknown_only`` looks at the faces of nobody known only: unknown visitors not named yet.
    """
    rough = EventFaceBits.bits.hamming_distance(
        cast(func.binary_quantize(cast(query, Vector(DIMENSIONS))), BIT(DIMENSIONS))
    )
    near: Any = select(EventFaceBits.face_id).where(EventFaceBits.model_name == model_name)
    if within is not None or unknown_only:
        near = near.join(EventFace, EventFace.id == EventFaceBits.face_id)
    if within is not None:
        near = near.where(EventFace.event_id.in_(within))
    if unknown_only:
        near = near.where(EventFace.identity_id.is_(None))
    closest = near.order_by(rough).limit(CANDIDATES).subquery()
    exact = EventFace.embedding.cosine_distance(query).label("distance")
    candidates: Any = select(EventFace.event_id, EventFace.track_id, exact).join(closest, closest.c.face_id == EventFace.id)
    if people:
        theirs = select(EventFace.event_id, EventFace.track_id, exact).where(
            EventFace.model_name == model_name, EventFace.identity_id.in_(list(people)),
        )
        if within is not None:
            theirs = theirs.where(EventFace.event_id.in_(within))
        candidates = union_all(candidates, theirs)
    nearest = candidates.subquery()
    distance = func.min(nearest.c.distance).label("distance")
    # The track of the closest face of each event.
    track = func.array_agg(aggregate_order_by(nearest.c.track_id, nearest.c.distance))[1].label("track_id")
    rows = session.execute(
        select(nearest.c.event_id, distance, track)
        .where(nearest.c.distance <= 1.0 - min_similarity)
        .group_by(nearest.c.event_id)
        .order_by(distance)
        .limit(limit)
    )
    return [Found(row.event_id, round(1.0 - float(row.distance), 4), row.track_id) for row in rows]


