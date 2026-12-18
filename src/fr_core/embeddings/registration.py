"""Register people without mixing them up: same name, same face, or both."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fr_core.db.models import Identity, IdentityStatus
from fr_core.embeddings.store import (
    add_embedding,
    clean_name,
    count_photos,
    create_identity,
    find_active_identities_by_name,
    search_best_match,
    search_matches,
)

# Any constant works: it makes registrations wait for each other, so two at the same moment
# cannot both decide that a name is free.
_REGISTRATION_LOCK = 0x46525245


class RegistrationConflict(ValueError):
    """The request could mix up two people; the caller has to say what they meant."""

    def __init__(self, code: str, message: str, identity: Identity | None = None) -> None:
        super().__init__(message)
        self.detail: dict[str, Any] = {"code": code, "message": message}
        if identity is not None:
            self.detail["identity_id"] = str(identity.id)
            self.detail["display_name"] = identity.display_name


def register_face(
    session: Session,
    *,
    display_name: str,
    vector: list[float],
    model_name: str,
    min_similarity: float,
    max_photos: int,
    separate_person: bool = False,
) -> dict[str, Any]:
    """Create a person, or add a photo when the name and the face both fit someone known.

    ``separate_person`` says this really is somebody new, despite the name or the likeness.
    """
    name = clean_name(display_name)
    _lock(session)
    namesakes = find_active_identities_by_name(session, display_name=name)
    alike = [m.identity_id for m in search_matches(session, vector, model_name=model_name, min_similarity=min_similarity)]
    # Of several people who look like this (twins), the one with this name is meant.
    closest = next((p.id for p in namesakes if p.id in alike), alike[0] if alike else None)
    known = session.get(Identity, closest) if closest else None

    identity: Identity | None = None
    if not separate_person:
        without_photos = [p for p in namesakes if count_photos(session, p.id, model_name=model_name) == 0]
        if known is not None and known.id in {p.id for p in namesakes}:
            identity = known
        elif known is not None:
            raise RegistrationConflict(
                "face_already_registered", f"this face is already registered as {known.display_name}", known,
            )
        elif len(namesakes) == 1 and without_photos:
            identity = namesakes[0]  # created by name only, or with another embedding model
        elif namesakes:
            raise RegistrationConflict(
                "name_in_use", f"another person is already registered as {namesakes[0].display_name}, with a different face", namesakes[0],
            )

    created = identity is None
    if identity is None:
        identity = create_identity(session, display_name=name)
    result = _add_photo(session, identity, vector=vector, model_name=model_name, max_photos=max_photos)
    return {"created": created, **result}


def add_photo(
    session: Session,
    *,
    identity_id: uuid.UUID,
    vector: list[float],
    model_name: str,
    min_similarity: float,
    max_photos: int,
    replace: bool = False,
    allow_mismatch: bool = False,
) -> dict[str, Any]:
    """Add a reference photo to one person, or with ``replace`` make it their only one."""
    _lock(session)
    identity = session.get(Identity, identity_id)
    if identity is None:
        raise KeyError(f"identity not found: {identity_id}")
    if identity.status != IdentityStatus.ACTIVE:
        raise RegistrationConflict("identity_inactive", "identity is inactive", identity)

    if not allow_mismatch:
        match = search_best_match(session, vector, model_name=model_name, min_similarity=min_similarity)
        if match and match.identity_id != identity_id:
            raise RegistrationConflict(
                "face_already_registered",
                f"this face looks like {match.display_name}, not {identity.display_name}",
                session.get(Identity, match.identity_id),
            )
        if not match and not replace and count_photos(session, identity_id, model_name=model_name):
            raise RegistrationConflict(
                "face_mismatch", f"this face does not look like the photos of {identity.display_name}", identity,
            )
    return _add_photo(
        session, identity, vector=vector, model_name=model_name, max_photos=max_photos, replace=replace,
    )


def _add_photo(
    session: Session, identity: Identity, *, vector: list[float], model_name: str, max_photos: int, replace: bool = False,
) -> dict[str, Any]:
    result = add_embedding(session, identity_id=identity.id, vector=vector, model_name=model_name, replace=replace)
    if result["photo_count"] > max_photos:
        raise RegistrationConflict(
            "too_many_photos",
            f"{identity.display_name} already has {max_photos} photos; enroll one with replace=true to start over",
            identity,
        )
    return result


def _lock(session: Session) -> None:
    session.execute(select(func.pg_advisory_xact_lock(_REGISTRATION_LOCK)))
