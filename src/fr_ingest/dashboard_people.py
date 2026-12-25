"""Consent records, search by photo, and adding many people at once from a ZIP file."""

from __future__ import annotations

import io
import logging
import re
import uuid
import zipfile
from collections import Counter, OrderedDict
from pathlib import PurePosixPath
from typing import Any

import cv2
import numpy as np
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from fr_core import event_faces, live_settings
from fr_core.db.models import Event, EventFace, Identity, IdentityStatus, PersonConsent
from fr_core.embeddings import get_embedder
from fr_core.embeddings.embedder import FaceNotFoundError
from fr_core.embeddings.quality import PhotoNotUsableError, reference_face
from fr_core.embeddings.registration import RegistrationConflict, add_photo, register_face
from fr_core.embeddings.store import search_matches
from fr_core.settings import AppSettings
from fr_core.visit.aggregate import times_of_track
from fr_ingest import face_photos, history
from fr_ingest.accounts import note
from fr_ingest.deps import get_app_settings, get_s3_client
from fr_ingest.identities import delete_person
from fr_ingest.jpeg import JpegValidationError, read_and_validate_jpeg
from fr_worker.db import session_scope

logger = logging.getLogger("fr_ingest.dashboard_people")

CONSENT_METHODS = ("written", "digital", "verbal", "other")
DEFAULT_PURPOSE = "Recognising them at our premises"
# Search by photo also lists what is a little less alike than a match, marked as "possible".
SEARCH_MARGIN = 0.1
SEARCH_FLOOR = 0.2
SEARCH_EVENTS = 100
# Reference photos compared with one video: enough for a few people with several photos each.
COMPARE_MAX_PHOTOS = 20
COMPARE_MAX_LABEL = 100

# ZIP import: the photos in it, and what they may add up to once unpacked.
IMPORT_MAX_ENTRIES = 2000
IMPORT_MAX_PHOTOS = 500
IMPORT_MAX_UNPACKED = 1024 * 1024 * 1024
_PHOTO_TYPES = {".jpg", ".jpeg", ".png"}
_NUMBERED = re.compile(r"[\s_-]*(\(\d+\)|\d+)$")


class ConsentBody(BaseModel):
    action: str = Field(pattern="^(given|withdrawn)$")
    method: str | None = Field(default=None, pattern="^(written|digital|verbal|other)$")
    purpose: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=1000)


def _consents(session: Any, identity_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(PersonConsent).where(PersonConsent.identity_id == identity_id).order_by(PersonConsent.recorded_at.desc())
    )
    return [history.consent_row(row) for row in rows]


def _add_consent(session: Any, identity_id: uuid.UUID, *, action: str, method: str | None, purpose: str | None,
                 notes: str | None, actor: str) -> None:
    session.add(PersonConsent(
        identity_id=identity_id, action=action, method=method, purpose=(purpose or "").strip() or DEFAULT_PURPOSE,
        notes=(notes or "").strip() or None, recorded_by=actor,
    ))
    session.flush()


# ---- Search by photo ----


class PhotoProblem(ValueError):
    """What is wrong with an uploaded photo, in words meant for the person who sent it."""


# Shown when a photo fails for a reason not meant for the sender; the details go to the log.
UNREADABLE = "the photo could not be read"


def _photo_bytes(name: str, data: bytes, max_bytes: int) -> bytes:
    """A JPEG of the photo: JPEGs are checked, PNGs turned into one. PhotoProblem says what is wrong."""
    if PurePosixPath(name.lower()).suffix == ".png":
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise PhotoProblem("the file is not a readable PNG")
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise PhotoProblem(UNREADABLE)
        data = encoded.tobytes()
    try:
        return read_and_validate_jpeg(io.BytesIO(data), max_bytes=max_bytes).data
    except JpegValidationError as exc:
        raise PhotoProblem(str(exc)) from exc


def _visit_times(session: Any, hits: list[event_faces.Found]) -> dict[uuid.UUID, dict[str, Any]]:
    """For each visit found, when the person whose face matched was on screen in it."""
    if not hits:
        return {}
    meta = Event.metadata_json
    parts = select(Event.id, meta["tracks"], meta["sightings"], meta["first_ts_ms"], meta["frame_count"])
    found = {}
    by_event = {hit.event_id: hit.track_id for hit in hits}
    for event_id, tracks, sightings, first_ts_ms, frame_count in session.execute(parts.where(Event.id.in_(list(by_event)))):
        metadata = {"tracks": tracks, "sightings": sightings, "first_ts_ms": first_ts_ms, "frame_count": frame_count}
        if (times := times_of_track(metadata, by_event[event_id])) is not None:
            found[event_id] = times
    return found


def search_by_photo(photo: bytes, settings: AppSettings, filters: history.Filters | None = None) -> dict[str, Any]:
    """The people a photo's face looks like, and the visits with a face like it: only those ``filters`` show."""
    embedder = get_embedder(settings)
    try:
        faces = embedder.embed_all(photo, max_faces=settings.embed_max_faces_per_frame)
    except FaceNotFoundError:
        faces = []
    if not faces:
        raise HTTPException(status_code=422, detail="no face was found in this photo")
    face = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]) if f.bbox else 0)
    match = settings.match_min_similarity
    lowest = max(SEARCH_FLOOR, match - SEARCH_MARGIN)
    with session_scope() as session:
        people = search_matches(session, face.embedding, model_name=embedder.model_name, min_similarity=lowest)[:5]
        found = event_faces.search(session, face.embedding, model_name=embedder.model_name, min_similarity=lowest,
                                   limit=SEARCH_EVENTS, people=[p.identity_id for p in people if p.similarity >= match],
                                   within=history.event_ids(filters) if filters is not None else None)
        rows = history.events_by_id(session, [hit.event_id for hit in found])
        timed = _visit_times(session, [hit for hit in found if hit.track_id])
    events = []
    for hit in found:
        if hit.event_id in rows:
            events.append({**rows[hit.event_id], "similarity": hit.similarity, "likely": hit.similarity >= match,
                           "seen": timed.get(hit.event_id)})
    return {
        "faces_in_photo": len(faces),
        "face_box": list(face.bbox) if face.bbox else None,
        "match_min_similarity": match,
        "lowest_shown": round(lowest, 4),
        "people": [
            {"identity_id": str(p.identity_id), "display_name": p.display_name, "similarity": round(p.similarity, 4),
             "likely": p.similarity >= match}
            for p in people
        ],
        "events": events,
    }


# ---- Reference photos compared with one visit ----


def _largest_face(embedder: Any, photo: bytes, max_faces: int) -> tuple[Any, int]:
    try:
        faces = embedder.embed_all(photo, max_faces=max_faces)
    except FaceNotFoundError:
        faces = []
    if not faces:
        return None, 0
    return max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]) if f.bbox else 0), len(faces)


def _flag_other_people(used: list[tuple[dict[str, Any], Any, dict[str, Any]]], match: float) -> None:
    """Note a photo that looks like none of the other photos given for its person: perhaps somebody else.

    ``used`` is (person, face, the photo's entry) for each photo with a face. Such a photo is still used
    (with two photos, which one is wrong cannot be told), but the page says so.
    """
    for person, face, entry in used:
        others = [np.asarray(f.embedding, dtype=np.float32) for who, f, _ in used if who is person and f is not face]
        if not others:
            continue
        mine = np.asarray(face.embedding, dtype=np.float32)
        alike = max(float(np.dot(mine, o) / ((np.linalg.norm(mine) * np.linalg.norm(o)) or 1.0)) for o in others)
        if alike < match:
            words = "looks like none of the other photos of this person: check it is the same person"
            entry["problem"] = f"{entry['problem']}; {words}" if entry["problem"] else words


def compare_with_visit(
    event_id: uuid.UUID, photos: list[tuple[str, str, bytes]], settings: AppSettings,
) -> dict[str, Any]:
    """Which people of a visit look like the reference photos: (label, file name, JPEG) each.

    The photos of one label are one person: a track matches them as well as their best photo does.
    Nothing is kept: neither the photos nor their faces.
    """
    embedder = get_embedder(settings)
    match = settings.match_min_similarity
    lowest = max(SEARCH_FLOOR, match - SEARCH_MARGIN)
    people: dict[str, dict[str, Any]] = {}
    faces = []  # (person, embedding): found before the database is opened, so as not to hold a connection meanwhile
    used: list[tuple[dict[str, Any], Any, dict[str, Any]]] = []
    for label, name, photo in photos:
        person = people.setdefault(label, {"label": label, "photos": [], "best": {}})
        face, count = _largest_face(embedder, photo, settings.embed_max_faces_per_frame)
        if face is None:
            person["photos"].append({"file": name, "used": False, "problem": "no face was found in this photo"})
            continue
        note = f"{count} faces in it; the largest was used" if count > 1 else None
        entry = {"file": name, "used": True, "problem": note}
        person["photos"].append(entry)
        faces.append((person, face))
        used.append((person, face, entry))
    _flag_other_people(used, match)
    with session_scope() as session:
        event = session.get(Event, event_id)
        meta = event.metadata_json if event is not None and isinstance(event.metadata_json, dict) else {}
        if not meta.get("visit_id"):
            raise HTTPException(status_code=404, detail="visit not found")
        kept = session.scalar(
            select(func.count()).select_from(EventFace)
            .where(EventFace.event_id == event_id, EventFace.model_name == embedder.model_name, EventFace.track_id.is_not(None))
        )
        if not kept and meta.get("tracks"):
            # "Not found" would be wrong: there is nothing to compare with.
            raise HTTPException(status_code=409, detail="this visit has no faces kept to compare photos with: it was "
                                "recorded before this was possible, or with another face model")
        for person, face in faces:
            alike = (1.0 - EventFace.embedding.cosine_distance(face.embedding)).label("alike")
            rows = session.execute(
                select(EventFace.track_id, func.max(alike))
                .where(EventFace.event_id == event_id, EventFace.model_name == embedder.model_name,
                       EventFace.track_id.is_not(None))
                .group_by(EventFace.track_id)
            )
            for track_id, similarity in rows:
                person["best"][track_id] = max(person["best"].get(track_id, -1.0), float(similarity))
    answer = []
    for person in people.values():
        found = sorted(person.pop("best").items(), key=lambda pair: pair[1], reverse=True)
        person["matches"] = [
            {"track_id": track_id, "similarity": round(similarity, 4), "likely": similarity >= match}
            for track_id, similarity in found if similarity >= lowest
        ]
        answer.append(person)
    return {"people": answer, "match_min_similarity": match, "lowest_shown": round(lowest, 4)}


# ---- ZIP import ----


def _person_name(path: PurePosixPath, by_folder: bool) -> str:
    raw = path.parent.name if by_folder else _NUMBERED.sub("", path.stem)
    name = re.sub(r"\s+", " ", raw.replace("_", " ")).strip()
    return name[:200]


def read_zip(data: Any, *, max_photo_bytes: int) -> tuple[OrderedDict[str, list[tuple[str, bytes]]], list[dict[str, str]]]:
    """The photos in a ZIP, by person, and the files left out with why.

    One folder per person (``Alice/1.jpg``), or photos named after the person (``Alice.jpg``,
    ``Alice 2.jpg``) when they are all in one place.
    """
    try:
        archive = zipfile.ZipFile(data)
    except (zipfile.BadZipFile, OSError) as exc:
        raise HTTPException(status_code=422, detail="this is not a ZIP file that can be read") from exc
    entries = [info for info in archive.infolist() if not info.is_dir()]
    if len(entries) > IMPORT_MAX_ENTRIES:
        raise HTTPException(status_code=422, detail=f"the ZIP has more than {IMPORT_MAX_ENTRIES} files")
    skipped: list[dict[str, str]] = []
    photos: list[zipfile.ZipInfo] = []
    for info in entries:
        path = PurePosixPath(info.filename)
        if any(part.startswith(".") or part == "__MACOSX" for part in path.parts) or ".." in path.parts:
            continue  # files a Mac or Windows adds, and nothing outside the ZIP
        if path.suffix.lower() not in _PHOTO_TYPES:
            skipped.append({"file": info.filename, "reason": "not a JPEG or PNG photo"})
        elif info.flag_bits & 0x1:
            skipped.append({"file": info.filename, "reason": "protected with a password"})
        elif info.file_size > max_photo_bytes:
            skipped.append({"file": info.filename, "reason": f"larger than {max_photo_bytes // (1024 * 1024)} MB"})
        else:
            photos.append(info)
    if len(photos) > IMPORT_MAX_PHOTOS:
        raise HTTPException(status_code=422, detail=f"the ZIP has more than {IMPORT_MAX_PHOTOS} photos; split it")
    if sum(info.file_size for info in photos) > IMPORT_MAX_UNPACKED:
        raise HTTPException(status_code=422, detail="the photos in the ZIP are too large together; split it")

    by_folder = len({PurePosixPath(info.filename).parent for info in photos}) > 1
    people: OrderedDict[str, list[tuple[str, bytes]]] = OrderedDict()
    for info in sorted(photos, key=lambda i: i.filename.lower()):
        path = PurePosixPath(info.filename)
        name = _person_name(path, by_folder and str(path.parent) != ".")
        if not name:
            skipped.append({"file": info.filename, "reason": "no name in the folder or file name"})
            continue
        try:
            with archive.open(info) as member:
                content = member.read(max_photo_bytes + 1)  # what the ZIP says about sizes can be untrue
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError):
            skipped.append({"file": info.filename, "reason": "damaged in the ZIP"})
            continue
        if len(content) > max_photo_bytes:
            skipped.append({"file": info.filename, "reason": f"larger than {max_photo_bytes // (1024 * 1024)} MB"})
            continue
        key = name.casefold()
        people.setdefault(key, []).append((info.filename, content))
        people.move_to_end(key)
    # In the order of names, each written as most of their files write it.
    ordered: OrderedDict[str, list[tuple[str, bytes]]] = OrderedDict()
    for _, files in sorted(people.items()):
        spellings = Counter(_person_name(PurePosixPath(f), by_folder and str(PurePosixPath(f).parent) != ".") for f, _ in files)
        ordered[spellings.most_common(1)[0][0]] = files
    return ordered, skipped


def import_people(
    people: OrderedDict[str, list[tuple[str, bytes]]], *, settings: AppSettings, s3: Any, actor: str, method: str,
    group: str | None, source: str,
) -> list[dict[str, Any]]:
    embedder = get_embedder(settings)
    common = {"model_name": embedder.model_name, "min_similarity": settings.match_min_similarity,
              "max_photos": settings.identity_max_photos}
    report = []
    for name, files in people.items():
        entry: dict[str, Any] = {"display_name": name, "identity_id": None, "created": False, "photos_added": 0,
                                 "problems": []}
        for filename, content in files:
            try:
                photo = _photo_bytes(filename, content, settings.ingest_max_upload_bytes)
                face = reference_face(embedder, photo)
            except FaceNotFoundError:
                entry["problems"].append({"file": filename, "problem": "no face found"})
                continue
            except (PhotoProblem, PhotoNotUsableError) as exc:  # our own words, meant for the sender
                entry["problems"].append({"file": filename, "problem": str(exc)})
                continue
            except ValueError:  # from a library: its words stay in the log
                logger.warning("a photo of a ZIP could not be used", exc_info=True,
                               extra={"request_id": "-", "photo_file": filename[:200]})
                entry["problems"].append({"file": filename, "problem": UNREADABLE})
                continue
            try:
                with session_scope() as session:
                    if entry["identity_id"] is None:
                        result = register_face(session, display_name=name, vector=face.embedding, **common)
                        entry["created"] = result["created"]
                    else:
                        result = add_photo(session, identity_id=uuid.UUID(entry["identity_id"]), vector=face.embedding,
                                           **common)
            except RegistrationConflict as exc:
                entry["problems"].append({"file": filename, "problem": exc.detail["message"]})
                continue
            if entry["identity_id"] is None:
                entry["identity_id"] = result["identity_id"]
            entry["photos_added"] += 1
            face_photos.keep(s3, settings, result["identity_id"], photo, face.bbox)
        if entry["identity_id"] is not None:
            with session_scope() as session:
                latest = _consents(session, uuid.UUID(entry["identity_id"]))[:1]
                if not latest or latest[0]["action"] != "given":  # importing again records nothing twice
                    _add_consent(session, uuid.UUID(entry["identity_id"]), action="given", method=method, purpose=None,
                                 notes=f"Added from the ZIP file {source}", actor=actor)
                if group:  # their other groups stay
                    live_settings.add_to_group(session, uuid.UUID(entry["identity_id"]), group)
        report.append(entry)
    return report


def add_routes(app: FastAPI, *, viewer: list[Any], operator: list[Any], admin: list[Any], filters: Any) -> None:
    """``filters`` reads Activity's filters from a request, as for the list of visits."""
    del viewer, admin  # everything here needs an operator at least

    @app.get("/dashboard/api/people/{identity_id}/consent", dependencies=operator)
    def consent_record(identity_id: uuid.UUID) -> dict[str, Any]:
        """Everything recorded about this person's consent, newest first."""
        with session_scope() as session:
            identity = session.get(Identity, identity_id)
            if identity is None:
                raise HTTPException(status_code=404, detail="identity not found")
            return {"identity_id": str(identity_id), "display_name": identity.display_name,
                    "active": identity.status == IdentityStatus.ACTIVE, "entries": _consents(session, identity_id)}

    @app.post("/dashboard/api/people/{identity_id}/consent", dependencies=operator, status_code=201)
    def record_consent(
        identity_id: uuid.UUID, body: ConsentBody, request: Request,
        settings: AppSettings = Depends(get_app_settings), s3: Any = Depends(get_s3_client),
    ) -> dict[str, Any]:
        """Record that a person gave consent, or withdrew it.

        Withdrawing removes the person at once: their face data, photos and name in the history.
        """
        actor = request.state.actor.name
        if body.action == "given" and not body.method:
            raise HTTPException(status_code=422, detail="say how they gave consent")
        with session_scope() as session:
            identity = session.get(Identity, identity_id)
            # A withdrawal can be sent again after a removal that failed half way.
            if identity is None or (identity.status != IdentityStatus.ACTIVE and body.action == "given"):
                raise HTTPException(status_code=404, detail="identity not found")
            _add_consent(session, identity_id, action=body.action, method=body.method, purpose=body.purpose,
                         notes=body.notes, actor=actor)
        note(request, action=body.action, method=body.method)
        removed = None
        if body.action == "withdrawn":
            removed = delete_person(request, identity_id, erase=True, settings=settings, s3=s3).model_dump()
            logger.info("consent withdrawn; person removed", extra={"identity_id": str(identity_id)})
        with session_scope() as session:
            return {"identity_id": str(identity_id), "removed": removed, "entries": _consents(session, identity_id)}

    @app.post("/dashboard/api/search", dependencies=operator)
    def search(
        request: Request, frame: UploadFile = File(...), settings: AppSettings = Depends(get_app_settings),
        filtered: bool = Query(default=False, description="Only the visits Activity's filters (the same parameters) show."),
        chosen: history.Filters = Depends(filters),
    ) -> dict[str, Any]:
        """Where a face was seen: the people it looks like, and the visits with a face like it."""
        try:
            photo = _photo_bytes(frame.filename or "photo.jpg", frame.file.read(settings.ingest_max_upload_bytes + 1),
                                 settings.ingest_max_upload_bytes)
        except PhotoProblem as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc
        answer = search_by_photo(photo, settings, chosen if filtered else None)
        note(request, people_found=len(answer["people"]), visits_found=len(answer["events"]))
        return answer

    @app.post("/dashboard/api/events/{event_id}/compare", dependencies=operator)
    def compare(
        request: Request,
        event_id: uuid.UUID,
        photos: list[UploadFile] = File(..., description="Reference photos, JPEG or PNG."),
        labels: list[str] = Form(..., description="Who each photo is of, in the same order; one label is one person."),
        settings: AppSettings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        """Which people seen at a visit, such as a video, look like these photos. The photos are not kept."""
        if len(photos) > COMPARE_MAX_PHOTOS:
            raise HTTPException(status_code=422, detail=f"at most {COMPARE_MAX_PHOTOS} photos at a time")
        if len(labels) != len(photos):
            raise HTTPException(status_code=422, detail="give one label for each photo")
        read = []
        for upload, label in zip(photos, labels, strict=True):
            label = label.strip()
            if not label or len(label) > COMPARE_MAX_LABEL or "\x00" in label:
                raise HTTPException(status_code=422, detail=f"each label is 1 to {COMPARE_MAX_LABEL} characters")
            name = upload.filename or "photo.jpg"
            try:
                photo = _photo_bytes(name, upload.file.read(settings.ingest_max_upload_bytes + 1),
                                     settings.ingest_max_upload_bytes)
            except PhotoProblem as exc:
                raise HTTPException(status_code=415, detail=f"{name}: {exc}") from exc
            read.append((label, name, photo))
        answer = compare_with_visit(event_id, read, settings)
        note(request, photos=len(read), people=len(answer["people"]),
             found=sum(1 for person in answer["people"] if person["matches"]))
        return answer

    @app.post("/dashboard/api/people/import", dependencies=operator)
    def import_zip(
        request: Request,
        archive: UploadFile = File(...),
        consent_method: str = Form(..., pattern="^(written|digital|verbal|other)$"),
        consent_confirmed: bool = Form(...),
        group: str | None = Form(default=None, pattern=live_settings.GROUP_KEY_PATTERN),
        settings: AppSettings = Depends(get_app_settings),
        s3: Any = Depends(get_s3_client),
    ) -> dict[str, Any]:
        """Add or complete many people at once, from a ZIP of their photos."""
        if not consent_confirmed:
            raise HTTPException(status_code=422, detail="confirm that everybody in the ZIP gave consent")
        if group:
            with session_scope() as session:
                if group not in {known.key for known in live_settings.groups(session)}:
                    raise HTTPException(status_code=422, detail=f"there is no group {group}")
        people, skipped = read_zip(archive.file, max_photo_bytes=settings.ingest_max_upload_bytes)
        if not people:
            raise HTTPException(status_code=422, detail="no photos were found in the ZIP")
        report = import_people(people, settings=settings, s3=s3, actor=request.state.actor.name,
                               method=consent_method, group=group, source=(archive.filename or "")[:200])
        totals = {
            "people": len(report),
            "created": sum(1 for entry in report if entry["created"]),
            "photos_added": sum(entry["photos_added"] for entry in report),
            "problems": sum(len(entry["problems"]) for entry in report) + len(skipped),
        }
        note(request, **totals)
        # Under one key: "created" is a field of every log record already.
        logger.info("people imported from a ZIP", extra={"request_id": "-", "import_totals": totals})
        return {"totals": totals, "people": report, "skipped": skipped}

    @app.get("/dashboard/api/people/consent-missing", dependencies=operator)
    def consent_missing() -> dict[str, Any]:
        """How many registered people have no consent recorded."""
        with session_scope() as session:
            recorded = select(PersonConsent.identity_id).where(PersonConsent.action == "given")
            count = session.scalar(
                select(func.count()).select_from(Identity)
                .where(Identity.status == IdentityStatus.ACTIVE, Identity.id.not_in(recorded))
            )
        return {"missing": count or 0}
