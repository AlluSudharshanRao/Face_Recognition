"""HTTP identity registration (create / enroll / list / deactivate)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from fr_core.embeddings import FaceNotFoundError, get_embedder
from fr_core.embeddings.store import (
    create_identity,
    deactivate_identity,
    find_active_identity_by_name,
    get_identity,
    list_identities,
    upsert_embedding,
)
from fr_core.settings import AppSettings
from fr_ingest.admin_auth import require_admin
from fr_ingest.deps import get_app_settings
from fr_ingest.jpeg import JpegValidationError, read_and_validate_jpeg
from fr_worker.db import session_scope

logger = logging.getLogger("fr_ingest.identities")

router = APIRouter(prefix="/identities", tags=["identities"], dependencies=[Depends(require_admin)])


class CreateIdentityBody(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)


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
    display_name: str = Form(..., min_length=1, max_length=200),
    frame: UploadFile = File(...),
    settings: AppSettings = Depends(get_app_settings),
) -> dict[str, Any]:
    """One-shot: create identity + enroll reference photo."""
    name = display_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="display_name is required")

    try:
        validated = read_and_validate_jpeg(frame.file, max_bytes=settings.ingest_max_upload_bytes)
    except JpegValidationError as e:
        raise HTTPException(status_code=415, detail=str(e)) from e

    embedder = get_embedder(settings)
    try:
        # Embed outside the DB transaction so InsightFace does not hold a connection.
        vector = embedder.embed(validated.data)
        with session_scope() as session:
            identity = find_active_identity_by_name(session, display_name=name)
            created = identity is None
            if identity is None:
                identity = create_identity(session, display_name=name)
            result = upsert_embedding(
                session,
                identity_id=identity.id,
                image_bytes=validated.data,
                embedder=embedder,
                model_name=embedder.model_name,
                vector=vector,
            )
    except FaceNotFoundError as e:
        raise HTTPException(status_code=422, detail=f"no face detected: {e}") from e

    logger.info(
        "identity registered",
        extra={
            "request_id": "-",
            "identity_id": result["identity_id"],
            "display_name": name,
            "identity_created": created,
        },
    )
    return {"ok": True, "status": "active", "created": created, **result}


@router.get("/{identity_id}", response_model=IdentityOut)
def get_person(identity_id: uuid.UUID) -> IdentityOut:
    with session_scope() as session:
        identity = get_identity(session, identity_id)
        if identity is None:
            raise HTTPException(status_code=404, detail="identity not found")
        return _to_out(identity)


@router.delete("/{identity_id}", response_model=IdentityOut)
def deactivate_person(identity_id: uuid.UUID) -> IdentityOut:
    with session_scope() as session:
        identity = deactivate_identity(session, identity_id)
        if identity is None:
            raise HTTPException(status_code=404, detail="identity not found")
        return _to_out(identity)


@router.post("/{identity_id}/enroll")
def enroll_photo(
    identity_id: uuid.UUID,
    frame: UploadFile = File(...),
    settings: AppSettings = Depends(get_app_settings),
) -> dict[str, Any]:
    try:
        validated = read_and_validate_jpeg(frame.file, max_bytes=settings.ingest_max_upload_bytes)
    except JpegValidationError as e:
        raise HTTPException(status_code=415, detail=str(e)) from e

    embedder = get_embedder(settings)
    try:
        vector = embedder.embed(validated.data)
        with session_scope() as session:
            if get_identity(session, identity_id) is None:
                raise HTTPException(status_code=404, detail="identity not found")
            result = upsert_embedding(
                session,
                identity_id=identity_id,
                image_bytes=validated.data,
                embedder=embedder,
                model_name=embedder.model_name,
                vector=vector,
            )
    except HTTPException:
        raise
    except FaceNotFoundError as e:
        raise HTTPException(status_code=422, detail=f"no face detected: {e}") from e
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except KeyError:
        raise HTTPException(status_code=404, detail="identity not found") from None

    logger.info(
        "identity enrolled",
        extra={"request_id": "-", "identity_id": str(identity_id), "model_name": result["model_name"]},
    )
    return {"ok": True, **result}
