"""Naming an unknown visitor at a visit already recorded, from the dashboard.

Registering a face makes the cameras know the person from then on. The visits recorded before still say
"unknown": these functions put the person's name on them, as if the cameras had known them then, so that
the visit leaves Unknown visitors and is in the person's history. Only faces of nobody known are named.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from fr_core import event_faces
from fr_core.db.models import (
    Event,
    Feedback,
    FeedbackType,
    Identity,
    IdentityStatus,
    RecognitionStatus,
)
from fr_core.visit.aggregate import summary_text

ACTOR = "dashboard"
# The face named and a track's last box have to overlap this much, when the visit kept no faces to compare.
SAME_FACE_OVERLAP = 0.3
MAX_OTHERS = 30  # other unknown visits offered at once


@dataclass(frozen=True)
class Named:
    """What naming did at one visit: ``named`` false says why not in ``reason``."""

    event_id: uuid.UUID
    named: bool
    track_id: str | None = None
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"event_id": str(self.event_id), "named": self.named, "track_id": self.track_id, "reason": self.reason}


def _overlap(a: list[float], b: list[float]) -> float:
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    both = width * height
    either = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both
    return both / either if either > 0 else 0.0


def _unknown_tracks(meta: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for t in meta.get("tracks") or [] if isinstance(t, dict) and not t.get("confirmed")]


def _is_visit(meta: dict[str, Any]) -> bool:
    return bool(meta.get("visit_id")) and isinstance(meta.get("tracks"), list)


def which_face(
    session: Session, event: Event, *, embedding: list[float], box: list[float], model_name: str, min_similarity: float,
) -> tuple[str | None, float | None] | None:
    """The unknown visitor at an event that a face from its photo is: (track, how alike). None if none is.

    By the faces the visit kept, the closest if alike enough; else, by where the face was in the photo;
    else the only unknown visitor there was.
    """
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    closest = event_faces.closest_unknown(session, event.id, embedding, model_name=model_name)
    if closest is not None and closest[1] >= min_similarity:
        return closest
    if not _is_visit(meta):
        nobody_known = event.recognition_status == RecognitionStatus.UNKNOWN
        return (None, None) if nobody_known and closest is None else None
    unknown = _unknown_tracks(meta)
    placed = [t for t in unknown if isinstance(t.get("last_bbox"), list) and len(t["last_bbox"]) == 4
              and _overlap([float(x) for x in t["last_bbox"]], box) >= SAME_FACE_OVERLAP]
    if len(placed) == 1:
        return str(placed[0]["track_id"]), None
    if len(unknown) == 1 and closest is None:
        return str(unknown[0]["track_id"]), None
    return None


def name_at_event(
    session: Session, event_id: uuid.UUID, track_id: str | None, identity_id: uuid.UUID, *,
    similarity: float | None = None,
) -> Named:
    """Put a person's name on an unknown visitor at an event: one track of a visit, or a single photo's face.

    The event is changed as the worker would have written it had it known them: their name, the unknown
    count and the summary; the database's list of people at events follows. The faces it kept become theirs.
    """
    event = session.get(Event, event_id, with_for_update=True)
    if event is None:
        return Named(event_id, False, track_id, "visit not found")
    person = session.get(Identity, identity_id)
    if person is None or person.status != IdentityStatus.ACTIVE:
        return Named(event_id, False, track_id, "person not found")
    meta: dict[str, Any] = dict(event.metadata_json) if isinstance(event.metadata_json, dict) else {}
    entry: dict[str, Any] = {"identity_id": str(identity_id), "display_name": person.display_name,
                             "max_similarity": similarity, "named": True}
    if _is_visit(meta):
        tracks = [dict(t) if isinstance(t, dict) else t for t in meta["tracks"]]
        track = next((t for t in tracks if isinstance(t, dict) and str(t.get("track_id")) == str(track_id)), None)
        if track is None or track.get("confirmed"):
            return Named(event_id, False, track_id, "this face is not an unknown visitor of the visit")
        track.update(identity_id=str(identity_id), display_name=person.display_name, confirmed=True,
                     max_similarity=similarity, named=True)
        hits = int(track.get("hits") or 0)
        meta["tracks"] = tracks
        identities = [dict(e) for e in meta.get("identities") or [] if isinstance(e, dict)]
        same = next((e for e in identities if e.get("identity_id") == str(identity_id)), None)
        if same is not None:
            same["hits"] = int(same.get("hits") or 0) + hits
        else:
            identities.append({"hits": hits, "track_id": str(track_id), **entry})
        meta["identities"] = identities
        meta["unknown_track_count"] = len(_unknown_tracks(meta))
        meta["unknown_face_sightings"] = max(0, int(meta.get("unknown_face_sightings") or 0) - hits)
    else:
        if event.recognition_status != RecognitionStatus.UNKNOWN:
            return Named(event_id, False, None, "nobody unknown at this visit")
        meta["identities"] = [entry]
        track_id = None
    meta["summary"] = summary_text(event.camera_name, meta)
    event.metadata_json = meta  # a new dict, so that it is saved
    if event.recognition_status == RecognitionStatus.UNKNOWN:
        event.recognition_status = RecognitionStatus.MATCHED
        event.matched_identity_id = identity_id
        event.confidence = Decimal(str(round(similarity, 4))) if similarity is not None else None
    event_faces.name_faces(session, event_id, track_id, identity_id)
    session.add(Feedback(event_id=event_id, identity_id=identity_id, feedback_type=FeedbackType.LABEL_UNKNOWN,
                         actor=ACTOR))
    session.flush()
    return Named(event_id, True, track_id)


def others_like(session: Session, embedding: list[float], *, model_name: str, lowest: float) -> list[event_faces.Found]:
    """Other visits with an unknown visitor whose face is like this one, the most alike first."""
    return event_faces.search(session, embedding, model_name=model_name, min_similarity=lowest, limit=MAX_OTHERS,
                              unknown_only=True)
