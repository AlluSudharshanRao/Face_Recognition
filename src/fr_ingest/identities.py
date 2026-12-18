"""HTTP identity registration (create / enroll / list / delete)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import redis
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from fr_core.db.locks import lock_history_for_erasing
from fr_core.embeddings import FaceNotFoundError, get_embedder
from fr_core.embeddings.erasure import anonymise, delete_photos, photos_of
from fr_core.embeddings.quality import PhotoNotUsableError, embed_reference_photo
from fr_core.embeddings.registration import RegistrationConflict, add_photo, register_face
from fr_core.embeddings.store import (
    create_identity,
    deactivate_identity,
    get_identity,
    list_identities,
)
from fr_core.schemas import NO_NUL_PATTERN
from fr_core.settings import AppSettings
from fr_core.visit.aggregate import RedisVisitStore
from fr_core.voting.store import RedisVotingStore
from fr_ingest.admin_auth import require_admin
from fr_ingest.deps import get_app_settings, get_s3_client
from fr_ingest.jpeg import JpegValidationError, read_and_validate_jpeg
from fr_worker.db import session_scope

logger = logging.getLogger("fr_ingest.identities")

router = APIRouter(prefix="/identities", tags=["identities"], dependencies=[Depends(require_admin)])


class CreateIdentityBody(BaseModel):
    display_name: str = Field(min_length=1, max_length=200, pattern=NO_NUL_PATTERN)


class IdentityOut(BaseModel):
    identity_id: str
    display_name: str
    status: str


def _to_out(identity: Any) -> IdentityOut:
    return IdentityOut(
        identity_id=str(identity.id),
        display_name=identity.display_name,
        status=identity.status.value if hasattr(identity.status, "value") else str(identity.status),
    )


@router.post("", status_code=201, response_model=IdentityOut)
def create_person(body: CreateIdentityBody) -> IdentityOut:
    name = body.display_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="display_name is required")
    with session_scope() as session:
        identity = create_identity(session, display_name=name)
        return _to_out(identity)


@router.get("", response_model=list[IdentityOut])
def list_people(include_inactive: bool = False) -> list[IdentityOut]:
    with session_scope() as session:
        rows = list_identities(session, include_inactive=include_inactive)
        return [_to_out(row) for row in rows]


@router.post("/register", status_code=201)
def register_person(
    display_name: str = Form(..., min_length=1, max_length=200, pattern=NO_NUL_PATTERN),
    frame: UploadFile = File(...),
    separate_person: bool = Form(
        default=False, description="Register somebody new even if the name or the face is already known.",
    ),
    settings: AppSettings = Depends(get_app_settings),
) -> dict[str, Any]:
    """One-shot: create a person from a photo, or add a photo if name and face are already theirs."""
    name = display_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="display_name is required")

    vector, model_name = _embed_upload(frame, settings)
    with _conflicts_as_http(), session_scope() as session:
        result = register_face(
            session,
            display_name=name,
            vector=vector,
            model_name=model_name,
            min_similarity=settings.match_min_similarity,
            max_photos=settings.identity_max_photos,
            separate_person=separate_person,
        )

    logger.info(
        "identity registered",
        extra={
            "request_id": "-",
            "identity_id": result["identity_id"],
            "identity_created": result["created"],
        },
    )
    return {"ok": True, "status": "active", **result}


@router.get("/{identity_id}", response_model=IdentityOut)
def get_person(identity_id: uuid.UUID) -> IdentityOut:
    with session_scope() as session:
        identity = get_identity(session, identity_id)
        if identity is None:
            raise HTTPException(status_code=404, detail="identity not found")
        return _to_out(identity)


@router.delete("/{identity_id}", response_model=IdentityOut)
def delete_person(
    identity_id: uuid.UUID,
    erase: bool = Query(
        default=False, description="Also delete their photos and remove their name from the history.",
    ),
    settings: AppSettings = Depends(get_app_settings),
    s3: Any = Depends(get_s3_client),
) -> IdentityOut:
    """Stop recognising a person and delete their face data. This cannot be undone."""
    # Committed first, so that no new photos of them are recognised while the old ones go.
    with session_scope() as session:
        identity = deactivate_identity(session, identity_id)
        if identity is None:
            raise HTTPException(status_code=404, detail="identity not found")
        removed = _to_out(identity)
    if not erase:
        return removed

    try:
        with session_scope() as session, _redis(settings) as client:
            lock_history_for_erasing(session)
            open_visits = RedisVisitStore(client)
            photos = photos_of(session, identity_id, visits=open_visits.find_person(str(identity_id)))
            delete_photos(s3, settings.s3_bucket_raw, photos)
            # After the photos: if deleting them fails, the next try still has to find them.
            open_visits.forget_person(str(identity_id))
            RedisVotingStore(client).forget_person(str(identity_id))
            identity = get_identity(session, identity_id)
            anonymise(session, identity)
            return _to_out(identity)
    except (BotoCoreError, ClientError, RedisError, RuntimeError) as exc:
        logger.exception("erasing a person failed", extra={"identity_id": str(identity_id)})
        raise HTTPException(
            status_code=502, detail="the person is no longer recognised, but not everything was erased; try again",
        ) from exc


def _redis(settings: AppSettings) -> redis.Redis:
    return redis.Redis.from_url(
        settings.redis_url, decode_responses=True, socket_connect_timeout=3, socket_timeout=10,
    )


@router.post("/{identity_id}/enroll")
def enroll_photo(
    identity_id: uuid.UUID,
    frame: UploadFile = File(...),
    replace: bool = Form(default=False, description="Remove this person's other photos."),
    allow_mismatch: bool = Form(default=False, description="Accept a photo that does not look like this person."),
    settings: AppSettings = Depends(get_app_settings),
) -> dict[str, Any]:
    """Add a reference photo, for example with glasses or from another angle."""
    vector, model_name = _embed_upload(frame, settings)
    try:
        with _conflicts_as_http(), session_scope() as session:
            result = add_photo(
                session,
                identity_id=identity_id,
                vector=vector,
                model_name=model_name,
                min_similarity=settings.match_min_similarity,
                max_photos=settings.identity_max_photos,
                replace=replace,
                allow_mismatch=allow_mismatch,
            )
    except KeyError:
        raise HTTPException(status_code=404, detail="identity not found") from None

    logger.info(
        "identity enrolled",
        extra={"request_id": "-", "identity_id": str(identity_id), "model_name": result["model_name"]},
    )
    return {"ok": True, **result}


def _embed_upload(frame: UploadFile, settings: AppSettings) -> tuple[list[float], str]:
    """Validate and embed a reference photo, outside any DB transaction because it is slow."""
    try:
        validated = read_and_validate_jpeg(frame.file, max_bytes=settings.ingest_max_upload_bytes)
    except JpegValidationError as e:
        raise HTTPException(status_code=415, detail=str(e)) from e
    embedder = get_embedder(settings)
    try:
        return embed_reference_photo(embedder, validated.data), embedder.model_name
    except FaceNotFoundError as e:
        raise HTTPException(status_code=422, detail=f"no face detected: {e}") from e
    except PhotoNotUsableError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@contextmanager
def _conflicts_as_http() -> Iterator[None]:
    try:
        yield
    except RegistrationConflict as e:
        raise HTTPException(status_code=409, detail=e.detail) from e
