"""Who the faces in one picture are: the same rules for the worker and the live view."""

from __future__ import annotations

from typing import Any

from fr_core.embeddings.embedder import FaceEmbedding
from fr_core.embeddings.match import MatchResult
from fr_core.embeddings.quality import is_clear
from fr_core.embeddings.store import search_matches


def face_row(face: FaceEmbedding, match: MatchResult | None) -> dict[str, Any]:
    row: dict[str, Any] = {
        "bbox": list(face.bbox),
        "quality": float(face.quality),
        "clear": is_clear(face),
        "matched": match is not None,
    }
    if face.sharpness is not None:
        row["sharpness"] = round(face.sharpness, 1)
    if match is not None:
        row["identity_id"] = str(match.identity_id)
        row["display_name"] = match.display_name
        row["similarity"] = match.similarity
    return row


def match_faces(
    session: Any, faces: list[FaceEmbedding], *, model_name: str, min_similarity: float,
) -> list[dict[str, Any]]:
    """One row per face, best matches first: nobody can be in a frame twice.

    A face whose closest person is already taken gets the next one it matches, which keeps
    relatives who look alike apart.
    """
    found = [
        (match, i)
        for i, face in enumerate(faces)
        for match in search_matches(session, face.embedding, model_name=model_name, min_similarity=min_similarity)
    ]
    names: dict[int, MatchResult] = {}
    for match, i in sorted(found, key=lambda pair: pair[0].similarity, reverse=True):
        if i not in names and all(match.identity_id != taken.identity_id for taken in names.values()):
            names[i] = match
    return [face_row(face, names.get(i)) for i, face in enumerate(faces)]
