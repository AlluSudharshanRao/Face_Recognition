"""A web page for trying out recognition and managing people, for people signed in with an account.

What each role may do is in ``fr_ingest.accounts``.

Photos and videos tried here go the same way as a camera's, so the times shown are real ones. They
are recorded as coming from the camera ``dashboard``. The live view is different: it recognises each
picture straight away, in the API, and keeps nothing, unless "Record to Activity" is on. Then the page
also sends a picture a second as the camera ``dashboard-live`` does, the same way as any camera.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi import Path as PathPart
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from fr_core import camera_lag, live_settings
from fr_core.db.models import AuditLog, Event, FeedbackType, Identity, IdentityStatus
from fr_core.detection import get_detector, things_in
from fr_core.detection.kinds import BY_KEY, CATEGORY_NAMES, name, shown
from fr_core.detection.kinds import CATEGORIES as THING_CATEGORIES
from fr_core.embeddings import get_embedder
from fr_core.embeddings.embedder import FaceEmbedding, FaceNotFoundError
from fr_core.embeddings.matching import match_faces
from fr_core.embeddings.quality import PhotoNotUsableError, check_reference_face
from fr_core.embeddings.registration import add_photo, register_face
from fr_core.retention import apply_frame_retention
from fr_core.schemas import NO_NUL_PATTERN
from fr_core.settings import AppSettings, get_settings
from fr_core.visit.aggregate import VisitStore
from fr_ingest import (
    accounts,
    dashboard_accounts,
    dashboard_people,
    face_photos,
    history,
    naming,
)
from fr_ingest.accounts import allow
from fr_ingest.deps import (
    get_app_settings,
    get_idempotency_store,
    get_kafka_producer,
    get_s3_client,
    get_visit_store,
)
from fr_ingest.idempotency import IdempotencyStore
from fr_ingest.identities import conflicts_as_http
from fr_ingest.jpeg import JpegValidationError, read_and_validate_jpeg
from fr_ingest.results import (
    STAGE_FETCH,
    fetch_match_outcome,
    wait_for_match_outcome_async,
)
from fr_ingest.visits import fetch_visit_outcome
from fr_worker.db import session_scope

logger = logging.getLogger("fr_ingest.dashboard")

DEVICE = history.DASHBOARD_DEVICE
# The face somebody clicked has to overlap the one found again by this much.
_SAME_FACE_OVERLAP = 0.3
# Live pictures share the computer with the worker; more at once would slow the cameras down.
_LIVE_AT_ONCE = threading.BoundedSemaphore(2)
# A browser that has sent no live picture for this long has closed the live view.
_VIEWER_GONE_SECONDS = 5.0
# Every open home page asks for the overview every 15 s; they share one answer for this long.
OVERVIEW_SECONDS = 10.0
_overviews: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_overviews_lock = threading.Lock()
CAMERA = "Dashboard"
# The live view, when it records: a camera of its own, so that its visits and cool-downs are its own.
LIVE_DEVICE = history.LIVE_DEVICE
LIVE_CAMERA = "Live view"
PHOTO_WAIT_SECONDS = 30.0
_FILES = Path(__file__).resolve().parent / "static" / "dashboard"
_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
# The page only loads its own files, shows photos and videos the user picked, and talks to this API.
_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
        "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _enabled(settings: AppSettings = Depends(get_app_settings)) -> AppSettings:
    if not settings.dashboard_enabled:
        raise HTTPException(status_code=404, detail="the dashboard is switched off (DASHBOARD_ENABLED=false)")
    return settings


def _elapsed_ms(since: float) -> int:
    return round((time.perf_counter() - since) * 1000)


def _read_photo(frame: UploadFile, settings: AppSettings) -> bytes:
    try:
        return read_and_validate_jpeg(frame.file, max_bytes=settings.ingest_max_upload_bytes).data
    except JpegValidationError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc


def _faces_in(photo: bytes, settings: AppSettings) -> tuple[list[FaceEmbedding], str]:
    embedder = get_embedder(settings)
    try:
        return embedder.embed_all(photo, max_faces=settings.embed_max_faces_per_frame), embedder.model_name
    except FaceNotFoundError:
        return [], embedder.model_name


def _overlap(a: list[float], b: list[float]) -> float:
    """Intersection over union of two boxes (x1, y1, x2, y2)."""
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    both = width * height
    either = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both
    return both / either if either > 0 else 0.0


def _box(text: str) -> list[float]:
    try:
        box = [float(part) for part in text.split(",")]
    except ValueError:
        box = []
    if len(box) != 4 or not (box[0] < box[2] and box[1] < box[3]):
        raise HTTPException(status_code=422, detail="box must be x1,y1,x2,y2 with x1 < x2 and y1 < y2")
    return box


_CSV_ROWS = 10_000
_SMALL_SIDE = 480
# A face cut out of a frame: the face and this much of its size around it, at most _FACE_SIDE pixels.
_FACE_MARGIN = 0.4
_FACE_SIDE = 240


def _filters(
    identity_id: uuid.UUID | None = Query(default=None, description="Only events where this person was seen."),
    camera: str | None = Query(default=None, max_length=100),
    who: str = Query(default="all", pattern="^(all|known|strangers)$"),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    new_only: bool = Query(default=False, description="Leave out events marked as dealt with."),
    group: str | None = Query(default=None, pattern=live_settings.GROUP_KEY_PATTERN, description="Visits of this group."),
    hidden: bool = Query(default=False, description="Also visits of nobody but people of hidden groups."),
    source: str | None = Query(default=None, pattern=f"^(?:{'|'.join(history.SOURCES)})$",
                               description="camera, photo (Check a photo), video (Check a video) or live (the live view)."),
    thing: str | None = Query(default=None, max_length=40, pattern=r"^[a-z_]+$",
                              description='Visits with things: "any", a category such as "animal", or a kind such as "dog".'),
) -> history.Filters:
    if thing is not None and not history.thing_choice(thing):
        raise HTTPException(status_code=422, detail=f"{thing!r} is not a kind or a category of things")
    return history.Filters(identity_id=identity_id, camera=camera, who=who, since=since, until=until,
                           include_ignored=not new_only, group=group, include_hidden=hidden, source=source, thing=thing)


def _event(event_id: uuid.UUID) -> tuple[Event, dict[str, Any]]:
    with session_scope() as session:
        found = history.get_event(session, event_id)
        if found is None:
            raise HTTPException(status_code=404, detail="event not found")
        session.expunge(found[0])
        return found


def _stored_photo(event: Event, settings: AppSettings, s3: Any) -> bytes:
    if not event.raw_s3_key:
        raise HTTPException(status_code=404, detail="this event has no photo")
    return _read_photo_key(event.raw_s3_key, settings, s3)


def _frame_photo(event: Event, frame: int, settings: AppSettings, s3: Any) -> bytes:
    """One frame of a visit, by its number in the visit (0 is the first)."""
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    request_ids = meta.get("request_ids") or []
    if not meta.get("visit_id") or not 0 <= frame < len(request_ids):
        raise HTTPException(status_code=404, detail="this visit has no such frame")
    # Where each frame is stored is in the record of the worker fetching it.
    with session_scope() as session:
        key = session.scalar(
            select(AuditLog.detail_json["s3_key"].astext)
            .where(AuditLog.request_id == str(request_ids[frame]), AuditLog.stage == STAGE_FETCH)
            .order_by(AuditLog.id)
            .limit(1)
        )
    if not key:
        raise HTTPException(
            status_code=404, detail=f"the photo was deleted: photos are kept {settings.frame_retention_days} days",
        )
    return _read_photo_key(key, settings, s3)


def _sighting_box(event: Event, frame: int, track_id: str) -> list[float]:
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    for row in (meta.get("sightings") or {}).get(track_id) or []:
        if len(row) > 3 and row[1] == frame and len(row[3] or []) == 4:
            return [float(v) for v in row[3]]
    raise HTTPException(status_code=404, detail="this person was not seen in that frame")


def _thing_box(event: Event, frame: int, kind: str) -> list[float]:
    meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
    sightings = meta.get("thing_sightings")
    for row in (sightings.get(kind) if isinstance(sightings, dict) else None) or []:
        if isinstance(row, list) and len(row) > 4 and row[1] == frame and len(row[4] or []) == 4:
            return [float(v) for v in row[4]]
    raise HTTPException(status_code=404, detail="this was not seen in that frame")


def _face_of(photo: bytes, box: list[float]) -> bytes:
    """The face in ``box`` with some of its surroundings, small enough for a list."""
    import cv2
    import numpy as np

    picture = cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR)
    if picture is None:
        return photo
    height, width = picture.shape[:2]
    x1, y1, x2, y2 = box
    margin = _FACE_MARGIN * max(x2 - x1, y2 - y1)
    left, top = max(0, int(x1 - margin)), max(0, int(y1 - margin))
    right, bottom = min(width, int(x2 + margin)), min(height, int(y2 + margin))
    if right <= left or bottom <= top:
        return _smaller(photo)
    face = picture[top:bottom, left:right]
    scale = _FACE_SIDE / max(face.shape[:2])
    if scale < 1:
        face = cv2.resize(face, (round(face.shape[1] * scale), round(face.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", face, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return encoded.tobytes() if ok else photo


def _read_photo_key(key: str, settings: AppSettings, s3: Any) -> bytes:
    try:
        return s3.get_object(Bucket=settings.s3_bucket_raw, Key=key)["Body"].read()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            raise HTTPException(
                status_code=404, detail=f"the photo was deleted: photos are kept {settings.frame_retention_days} days",
            ) from exc
        raise HTTPException(status_code=503, detail="Object storage unavailable") from exc
    except BotoCoreError as exc:
        raise HTTPException(status_code=503, detail="Object storage unavailable") from exc


def _smaller(photo: bytes) -> bytes:
    """A small copy for lists, so that a page of history does not load every full photo."""
    import cv2
    import numpy as np

    picture = cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR)
    if picture is None:
        return photo
    height, width = picture.shape[:2]
    scale = _SMALL_SIDE / max(height, width)
    if scale < 1:
        picture = cv2.resize(picture, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return encoded.tobytes() if ok else photo


class LiveShare:
    """The live view's pictures a second, shared between the browsers that have it open; none while the
    cameras are behind.

    Each answer says when that browser may send its next picture. A browser that sends sooner, or sends
    while the cameras are behind, is told to wait (503 with Retry-After), as is one that finds all of the
    second's pictures taken.
    """

    def __init__(self, cameras: camera_lag.Watch | None = None) -> None:
        self._lock = threading.Lock()
        self._viewers: dict[str, float] = {}
        self._tokens = 0.0
        self._filled_at = float("-inf")
        self.cameras = cameras

    def take(self, viewer: str, settings: AppSettings, *, now: float | None = None) -> float:
        """Make room for one picture of ``viewer``; returns how many browsers share the live view."""
        now = time.monotonic() if now is None else now
        if self.cameras is None:
            self.cameras = camera_lag.Watch(settings)
        late = self.cameras.late_seconds()
        if late > settings.live_view_camera_delay_seconds:
            raise HTTPException(
                status_code=503, headers={"Retry-After": "2"},
                detail=f"the cameras' photos are {late:.1f} s behind; the live view waits until they are on time",
            )
        rate = settings.live_view_pictures_per_second
        with self._lock:
            self._viewers = {who: at for who, at in self._viewers.items() if now - at < _VIEWER_GONE_SECONDS}
            self._viewers[viewer] = now
            # Up to one second's pictures may be taken at once, after a pause.
            self._tokens = min(max(1.0, rate), self._tokens + (now - self._filled_at) * rate)
            self._filled_at = now
            if self._tokens < 1:
                wait = (1 - self._tokens) / rate
                raise HTTPException(status_code=503, detail="busy with other live pictures",
                                    headers={"Retry-After": str(max(1, round(wait + 0.49)))})
            self._tokens -= 1
            return len(self._viewers)

    def next_in_ms(self, viewers: int, settings: AppSettings, *, spent_s: float) -> int:
        """How long the browser waits, after this answer, before its next picture: its share of the second."""
        return max(0, round((viewers / settings.live_view_pictures_per_second - spent_s) * 1000))


_live_share = LiveShare()


def _things_in(photo: bytes, settings: AppSettings, faces: list[FaceEmbedding]) -> list[dict[str, Any]]:
    """Things and animals besides the faces, as the worker finds them; none if it cannot look."""
    try:
        detector = get_detector(settings)
    except FileNotFoundError:
        logger.warning("the things model is missing; showing faces only")
        return []
    rules = live_settings.cached_thing_rules(session_scope)  # an ignored kind is not shown either
    return [shown(thing.as_dict()) for thing in things_in(detector, photo, [face.bbox for face in faces])
            if not live_settings.ignored(thing, rules)]


def _recognise(photo: bytes, settings: AppSettings, *, hide_hidden: bool = True) -> dict[str, Any]:
    if not _LIVE_AT_ONCE.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="busy recognising other pictures; try again in a moment",
                            headers={"Retry-After": "1"})
    try:
        started = time.perf_counter()
        faces, model_name = _faces_in(photo, settings)
        found = time.perf_counter()
        things = _things_in(photo, settings, faces)
        looked = time.perf_counter()
        with session_scope() as session:
            rows = match_faces(session, faces, model_name=model_name, min_similarity=settings.match_min_similarity)
            named = hide_hidden and any(row.get("identity_id") for row in rows)
            hidden = live_settings.hidden_people(session) if named else set()
        rows = [row for row in rows if row.get("identity_id") not in hidden]  # people of hidden groups: not shown
    finally:
        _LIVE_AT_ONCE.release()
    return {
        "faces": rows,
        "things": things,
        "min_similarity": settings.match_min_similarity,
        "timing_ms": {"faces": round((found - started) * 1000), "things": round((looked - found) * 1000),
                      "names": _elapsed_ms(looked), "total": _elapsed_ms(started)},
    }


def _who(display_name: str | None, identity_id: uuid.UUID | None) -> None:
    if (display_name is None or not display_name.strip()) == (identity_id is None):
        raise HTTPException(status_code=422, detail="give either a name or the person to add the face to")


def _clicked_face(photo: bytes, wanted: list[float], settings: AppSettings) -> tuple[FaceEmbedding, str]:
    """The face in the photo where somebody clicked, if clear enough to register."""
    faces, model_name = _faces_in(photo, settings)
    overlaps = [(_overlap(wanted, face.bbox), face) for face in faces]
    best, face = max(overlaps, key=lambda pair: pair[0], default=(0.0, None))
    if face is None or best < _SAME_FACE_OVERLAP:
        raise HTTPException(status_code=422, detail="that face was not found in the picture; try again")
    try:
        check_reference_face(face)
    except PhotoNotUsableError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return face, model_name


def _register_face(
    photo: bytes, wanted: list[float], display_name: str | None, identity_id: uuid.UUID | None,
    separate_person: bool, settings: AppSettings, s3: Any, *, clicked: tuple[FaceEmbedding, str] | None = None,
) -> dict[str, Any]:
    face, model_name = clicked or _clicked_face(photo, wanted, settings)
    common = {"vector": face.embedding, "model_name": model_name, "min_similarity": settings.match_min_similarity,
              "max_photos": settings.identity_max_photos}
    try:
        with conflicts_as_http(), session_scope() as session:
            if identity_id is not None:
                result = {"created": False, **add_photo(session, identity_id=identity_id, **common)}
            else:
                result = register_face(session, display_name=display_name, separate_person=separate_person, **common)
    except KeyError:
        raise HTTPException(status_code=404, detail="identity not found") from None
    face_photos.keep(s3, settings, result["identity_id"], photo, face.bbox)
    logger.info(
        "identity registered from a picture",
        extra={"request_id": "-", "identity_id": result["identity_id"], "identity_created": result["created"]},
    )
    return {"ok": True, **result}


class VisitToName(BaseModel):
    event_id: uuid.UUID
    track_id: str | None = Field(default=None, max_length=16)


class NameVisitsBody(BaseModel):
    visits: list[VisitToName] = Field(min_length=1, max_length=naming.MAX_OTHERS)


def _forget_overviews() -> None:
    with _overviews_lock:
        _overviews.clear()  # saved: the counts change, so the next overview is counted again


class GroupBody(BaseModel):
    group: str | None = Field(default=None, pattern=live_settings.GROUP_KEY_PATTERN)


class GroupsBody(BaseModel):
    groups: list[str] = Field(max_length=live_settings.MAX_GROUPS)


def _groups_answer(session: Any) -> list[dict[str, Any]]:
    counted = live_settings.members(session)
    return [{**group.as_dict(), "members": counted.get(group.key, 0)} for group in live_settings.groups(session)]


def _check_group_keys(keys: list[str]) -> None:
    pattern = re.compile(live_settings.GROUP_KEY_PATTERN)
    if any(not isinstance(key, str) or not pattern.match(key) for key in keys):
        raise HTTPException(status_code=422, detail="a group is given by its key")


def _thing_catalogue() -> list[dict[str, Any]]:
    """Every category of things, in order, with its kinds by name: what the rules can be set for."""
    return [
        {"key": category, "name": CATEGORY_NAMES[category],
         "kinds": sorted(({"key": kind.key, "name": name(kind.key)} for kind in BY_KEY.values() if kind.category == category),
                         key=lambda k: k["name"].lower())}
        for category in THING_CATEGORIES
    ]


def _settings_answer(settings: AppSettings) -> dict[str, Any]:
    """The settings in force, what each may be, and the ones only the environment sets."""
    with session_scope() as session:
        known = live_settings.groups(session)
        values = live_settings.current(get_settings(), live_settings.stored(session), known)
        groups = _groups_answer(session)
    return {
        **values,
        "groups": groups,
        "limits": {
            "match_min_similarity": list(live_settings.MATCH_LIMITS),
            "frame_retention_days": list(live_settings.RETENTION_LIMITS),
            "unknown_retention_days": list(live_settings.RETENTION_LIMITS),
        },
        "environment": {
            "match_min_similarity": get_settings().match_min_similarity,
            "frame_retention_days": get_settings().frame_retention_days,
            "unknown_retention_days": get_settings().unknown_retention_days,
            "alerts": live_settings.DEFAULT_ALERTS,
            "thing_alerts": live_settings.DEFAULT_THING_ALERTS,
        },
        "thing_catalogue": _thing_catalogue(),
        "fixed": {
            "notification_channel": settings.notification_channel.value,
            "notification_destination": settings.notification_destination,
            "recognition_model": settings.embedding_model_name,
            "max_photos_per_person": settings.identity_max_photos,
        },
    }


def _correct(event_id: uuid.UUID, kind: FeedbackType, identity_id: uuid.UUID | None, *, on: bool) -> dict[str, Any]:
    with session_scope() as session:
        found = history.get_event(session, event_id)
        if found is None:
            raise HTTPException(status_code=404, detail="event not found")
        if identity_id is not None and str(identity_id) not in {p["identity_id"] for p in found[1]["people"]}:
            raise HTTPException(status_code=422, detail="this person was not named at this event")
        history.set_correction(session, event_id, kind=kind, identity_id=identity_id, on=on)
        changed = history.get_event(session, event_id)
        assert changed is not None
    _forget_overviews()
    return changed[1]


def add_dashboard(
    app: FastAPI,
    *,
    ingest_frame: Callable[..., Awaitable[JSONResponse]],
    ingest_video: Callable[..., Awaitable[JSONResponse]],
) -> None:
    """``ingest_frame`` and ``ingest_video`` are the camera endpoints, called as they are."""

    @app.get("/", include_in_schema=False)
    def home(_: AppSettings = Depends(_enabled)) -> RedirectResponse:
        """People who open the bare address land on the page."""
        return RedirectResponse("/dashboard", status_code=307)

    @app.get("/dashboard", include_in_schema=False)
    def page(_: AppSettings = Depends(_enabled)) -> FileResponse:
        return asset("index.html")

    @app.get("/dashboard/{name}", include_in_schema=False)
    def asset(name: str, _: AppSettings = Depends(_enabled)) -> FileResponse:
        # The path comes from the folder's own listing, never from the name asked for.
        path = {p.name: p for p in _FILES.iterdir() if p.is_file() and p.suffix in _TYPES}.get(name)
        if path is None:
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(path, media_type=_TYPES[path.suffix], headers=_SECURITY_HEADERS)

    viewer = [Depends(_enabled), Depends(allow("viewer"))]
    operator = [Depends(_enabled), Depends(allow("operator"))]
    admin = [Depends(_enabled), Depends(allow("admin"))]
    dashboard_accounts.add_routes(app, enabled=_enabled)
    dashboard_people.add_routes(app, viewer=viewer, operator=operator, admin=admin, filters=_filters)

    @app.post("/dashboard/api/photo", dependencies=operator)
    async def try_photo(
        request: Request,
        frame: UploadFile = File(...),
        save: bool = Form(default=True, description="Keep it in Activity as a visit; if false, only recognise it."),
        settings: AppSettings = Depends(get_app_settings),
        store: IdempotencyStore = Depends(get_idempotency_store),
        s3: Any = Depends(get_s3_client),
        producer: Any = Depends(get_kafka_producer),
    ) -> dict[str, Any]:
        """Send a photo as the camera "dashboard" does, and wait for the result.

        Not saved: recognised here, as the live view does; nothing is stored and nobody is notified.
        """
        started = time.perf_counter()
        if not save:
            photo = _read_photo(frame, settings)
            uploaded = _elapsed_ms(started)
            answer = await asyncio.to_thread(_recognise, photo, settings, hide_hidden=False)
            faces = answer["faces"]
            named = [face for face in faces if face.get("matched")]
            return {
                "request_id": None, "saved": False, "faces": faces, "things": answer["things"], "face_count": len(faces),
                "match_status": "matched" if named else ("unknown" if faces else "no_face"), "matched": bool(named),
                "min_similarity": answer["min_similarity"],
                "timing_ms": {"upload": uploaded, "recognition": answer["timing_ms"]["total"], "total": _elapsed_ms(started)},
            }
        accepted = await ingest_frame(
            # A visit of one photo, so that it is kept in Activity and found by Search by photo, as a camera's.
            request, device_id=DEVICE, camera_name=CAMERA, timestamp_ms=int(time.time() * 1000), location=None,
            visit_id=f"{history.PHOTO_VISIT_PREFIX}{uuid.uuid4().hex}", visit_end=True, wait_seconds=0, frame=frame,
            idempotency_key=None, settings=settings,
            claims=None, store=store, s3=s3, producer=producer,
        )
        body = json.loads(accepted.body)
        upload_ms = _elapsed_ms(started)
        waiting = time.perf_counter()
        outcome = await wait_for_match_outcome_async(body["request_id"], wait_seconds=PHOTO_WAIT_SECONDS)
        return {
            **body,
            **outcome,
            "saved": True,
            "timing_ms": {"upload": upload_ms, "recognition": _elapsed_ms(waiting), "total": _elapsed_ms(started)},
        }

    @app.get("/dashboard/api/photo/{request_id}", dependencies=operator)
    def photo_result(request_id: str) -> dict[str, Any]:
        """For a photo that took longer than the page waited."""
        outcome = fetch_match_outcome(request_id, device_id=DEVICE)
        return {"request_id": request_id, **(outcome or {"match_status": "pending", "matched": False})}

    @app.post("/dashboard/api/video", dependencies=operator)
    async def try_video(
        request: Request,
        video: UploadFile = File(...),
        settings: AppSettings = Depends(get_app_settings),
        s3: Any = Depends(get_s3_client),
        producer: Any = Depends(get_kafka_producer),
        visit_store: VisitStore = Depends(get_visit_store),
    ) -> JSONResponse:
        """Send a clip as the camera "dashboard" does. The page asks for the result."""
        started = time.perf_counter()
        accepted = await ingest_video(
            request, device_id=DEVICE, camera_name=CAMERA, timestamp_ms=int(time.time() * 1000), location=None,
            visit_id=None, wait_seconds=0, video=video, settings=settings, claims=None, s3=s3, producer=producer,
            visit_store=visit_store,
        )
        body = json.loads(accepted.body)
        body.pop("s3_keys", None)
        return JSONResponse({**body, "timing_ms": {"upload": _elapsed_ms(started)}}, status_code=202)

    @app.get("/dashboard/api/video/{visit_id}", dependencies=operator)
    def video_result(
        visit_id: str,
        request_id: str = Query(..., description="The first frame of the clip."),
        visit_store: VisitStore = Depends(get_visit_store),
    ) -> dict[str, Any]:
        try:
            outcome = fetch_visit_outcome(visit_id, visit_store=visit_store, device_id=DEVICE, request_id=request_id)
            if outcome.get("status") != "finalized":
                current = visit_store.load(DEVICE, visit_id)
                outcome["frames_done"] = current.frame_count if current is not None else 0
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Visit store unavailable") from exc
        return outcome

    @app.post("/dashboard/api/live", dependencies=viewer)
    def live(
        request: Request,
        frame: UploadFile = File(...),
        viewer: str | None = Form(default=None, max_length=64, description="The same for each picture of one live view."),
        settings: AppSettings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        """Who is in this picture, right now. Nothing is stored and nobody is notified.

        ``next_in_ms`` is when to send the next picture: the browsers on the live view share
        LIVE_VIEW_PICTURES_PER_SECOND, and none is recognised while the cameras are behind.
        """
        started = time.monotonic()
        photo = _read_photo(frame, settings)
        actor = getattr(request.state, "actor", None)
        who = f"{getattr(actor, 'name', None) or (request.client.host if request.client else '-')}:{viewer or ''}"
        viewers = _live_share.take(who, settings)
        answer = _recognise(photo, settings)
        return {**answer, "next_in_ms": _live_share.next_in_ms(viewers, settings, spent_s=time.monotonic() - started)}

    @app.post("/dashboard/api/live/record", dependencies=operator, status_code=202)
    async def record_live(
        request: Request,
        frame: UploadFile = File(...),
        settings: AppSettings = Depends(get_app_settings),
        store: IdempotencyStore = Depends(get_idempotency_store),
        s3: Any = Depends(get_s3_client),
        producer: Any = Depends(get_kafka_producer),
    ) -> JSONResponse:
        """Record a live picture as a camera would: stored, recognised by the worker, in the history."""
        accepted = await ingest_frame(
            request, device_id=LIVE_DEVICE, camera_name=LIVE_CAMERA, timestamp_ms=int(time.time() * 1000),
            location=None, visit_id=None, visit_end=False, wait_seconds=0, frame=frame, idempotency_key=None,
            settings=settings, claims=None, store=store, s3=s3, producer=producer,
        )
        body = json.loads(accepted.body)
        return JSONResponse({"request_id": body["request_id"], "camera_name": LIVE_CAMERA}, status_code=202)

    @app.post("/dashboard/api/live/register", dependencies=operator)
    def register_from_picture(
        frame: UploadFile = File(...),
        box: str = Form(..., description="The face to use, as x1,y1,x2,y2 in this picture."),
        display_name: str | None = Form(default=None, min_length=1, max_length=200, pattern=NO_NUL_PATTERN),
        identity_id: uuid.UUID | None = Form(default=None, description="Add the face to this person instead."),
        separate_person: bool = Form(default=False),
        settings: AppSettings = Depends(get_app_settings),
        s3: Any = Depends(get_s3_client),
    ) -> dict[str, Any]:
        """Register one face of a picture with several, as somebody new or as another photo of somebody."""
        _who(display_name, identity_id)
        wanted = _box(box)
        photo = _read_photo(frame, settings)
        return _register_face(photo, wanted, display_name, identity_id, separate_person, settings, s3)

    # ---- History ----

    @app.get("/dashboard/api/overview", dependencies=viewer)
    def overview(
        since: datetime = Query(description="Start of the period, usually midnight where the browser is."),
        hours: int = Query(default=24, ge=1, le=24 * 31),
        settings: AppSettings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        """Counts per hour, totals and the latest events: at most 10 s old."""
        key, now = (since.isoformat(), hours), time.monotonic()
        with _overviews_lock:
            kept = _overviews.get(key)
        if kept is not None and kept[0] > now:
            return kept[1]
        with session_scope() as session:
            answer = history.overview(session, since, hours)
        answer["photo_days"] = settings.frame_retention_days
        with _overviews_lock:
            for old in [k for k, (until, _) in _overviews.items() if until <= now]:
                del _overviews[old]
            if len(_overviews) < 100:
                _overviews[key] = (now + OVERVIEW_SECONDS, answer)
        return answer

    @app.get("/dashboard/api/events", dependencies=viewer)
    def events(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0, le=100_000),
        filters: history.Filters = Depends(_filters),
    ) -> list[dict[str, Any]]:
        """What the cameras saw, newest first."""
        with session_scope() as session:
            return history.list_events(session, filters, limit=limit, offset=offset)

    @app.get("/dashboard/api/events.csv", dependencies=operator)
    def events_csv(filters: history.Filters = Depends(_filters)) -> Response:
        """The same, as a spreadsheet: at most the newest 10 000."""
        with session_scope() as session:
            rows = history.list_events(session, filters, limit=_CSV_ROWS)
        return Response(
            "\ufeff" + history.as_csv(rows),  # the mark makes Excel read the names as UTF-8
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="history.csv"', **_SECURITY_HEADERS},
        )

    @app.get("/dashboard/api/things", dependencies=viewer)
    def things_seen() -> dict[str, Any]:
        """The kinds of things seen so far, with how many visits each, and the categories: for the filter."""
        with session_scope() as session:
            return {"kinds": history.things_seen(session), "categories": history.thing_categories()}

    @app.get("/dashboard/api/cameras", dependencies=viewer)
    def camera_names() -> list[str]:
        with session_scope() as session:
            return history.cameras(session)

    @app.get("/dashboard/api/people", dependencies=viewer)
    def people(
        response: Response,
        search: str | None = Query(default=None, max_length=100, pattern=NO_NUL_PATTERN,
                                    description="Only people whose name holds this."),
        limit: int | None = Query(default=None, ge=1, le=500, description="One page of this many; all if left out."),
        offset: int = Query(default=0, ge=0, description="People to skip, for the next page."),
        group: str | None = Query(default=None, pattern=f"^(?:{live_settings.GROUP_KEY_PATTERN[1:-1]}|{history.NO_GROUP})$",
                                  description=f"Only people in this group; {history.NO_GROUP}: in no group."),
        sort: str = Query(default="name", pattern=f"^(?:{'|'.join(history.PEOPLE_SORTS)})$",
                          description="name, recent (seen most recently first), visits (most first) or added (newest first)."),
        settings: AppSettings = Depends(get_app_settings),
    ) -> list[dict[str, Any]]:
        """Registered people with photos, visits, and when they were seen first and last, by name.

        ``X-Total-Count`` says how many people there are (who match ``search`` and ``group``), for pages.
        """
        with session_scope() as session:
            rows, total = history.people(session, model_name=get_embedder(settings).model_name, search=search,
                                         limit=limit, offset=offset, group=group, sort=sort)
        response.headers["X-Total-Count"] = str(total)
        return rows

    # ":uuid", so that /dashboard/api/people/consent-missing and the like are not taken for a person.
    @app.get("/dashboard/api/people/{identity_id:uuid}", dependencies=viewer)
    def person(identity_id: uuid.UUID, settings: AppSettings = Depends(get_app_settings)) -> dict[str, Any]:
        """One registered person, as in the list (groups, consent, photos, visits, first and last seen), with the
        ``cameras`` that saw them most."""
        with session_scope() as session:
            rows, _ = history.people(session, model_name=get_embedder(settings).model_name, identity_id=identity_id,
                                     limit=1)
            cameras = history.cameras_of(session, identity_id) if rows else []
        if not rows:
            raise HTTPException(status_code=404, detail="person not found")
        return {**rows[0], "cameras": cameras}

    def _put_in_groups(identity_id: uuid.UUID, keys: list[str]) -> dict[str, Any]:
        return _change_groups_of(identity_id, lambda session: live_settings.set_groups(session, identity_id, keys))

    def _change_groups_of(identity_id: uuid.UUID, change: Callable[[Any], Any]) -> dict[str, Any]:
        with session_scope() as session:
            identity = session.get(Identity, identity_id)
            if identity is None or identity.status != IdentityStatus.ACTIVE:
                raise HTTPException(status_code=404, detail="identity not found")
            try:
                change(session)
                groups = live_settings.groups_of(session, [identity_id])[str(identity_id)]
            except live_settings.InvalidSetting as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            answer = {"identity_id": str(identity.id), "display_name": identity.display_name, "groups": groups,
                      "group": groups[0] if groups else None}
        with _overviews_lock:
            _overviews.clear()  # hidden or not: the counts may change
        return answer

    @app.put("/dashboard/api/people/{identity_id}/groups", dependencies=operator)
    def set_groups(identity_id: uuid.UUID, body: GroupsBody) -> dict[str, Any]:
        """Put somebody in exactly these groups (none: in no group). The alert rules use them."""
        _check_group_keys(body.groups)
        return _put_in_groups(identity_id, body.groups)

    # One group at a time, so that a change made meanwhile by somebody else on another screen is kept.
    @app.put("/dashboard/api/people/{identity_id}/groups/{key}", dependencies=operator)
    def add_to_group(identity_id: uuid.UUID, key: str = PathPart(pattern=live_settings.GROUP_KEY_PATTERN)) -> dict[str, Any]:
        """Put somebody in this group too; their other groups stay."""
        return _change_groups_of(identity_id, lambda session: live_settings.add_to_group(session, identity_id, key))

    @app.delete("/dashboard/api/people/{identity_id}/groups/{key}", dependencies=operator)
    def remove_from_group(identity_id: uuid.UUID, key: str = PathPart(pattern=live_settings.GROUP_KEY_PATTERN)) -> dict[str, Any]:
        """Take somebody out of this group; their other groups stay."""
        return _change_groups_of(identity_id, lambda session: live_settings.remove_from_group(session, identity_id, key))

    @app.put("/dashboard/api/people/{identity_id}/group", dependencies=operator)
    def set_group(identity_id: uuid.UUID, body: GroupBody) -> dict[str, Any]:
        """Put somebody in this one group only, or in none."""
        return _put_in_groups(identity_id, [body.group] if body.group else [])

    # ---- Groups ----

    @app.get("/dashboard/api/groups", dependencies=viewer)
    def list_groups() -> list[dict[str, Any]]:
        """Every group, the most urgent first, with its rules and how many people are in it."""
        with session_scope() as session:
            return _groups_answer(session)

    def _changed_groups(change: Callable[[Any], Any]) -> list[dict[str, Any]]:
        try:
            with session_scope() as session:
                change(session)
                answer = _groups_answer(session)
        except live_settings.InvalidSetting as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="group not found") from exc
        except IntegrityError as exc:  # the same name given at the same moment: the database refused the second
            raise HTTPException(status_code=422, detail="there is a group with that name already") from exc
        live_settings.forget()
        with _overviews_lock:
            _overviews.clear()  # hidden or not: the counts may change
        return answer

    @app.post("/dashboard/api/groups", dependencies=admin, status_code=201)
    def create_group(request: Request, body: dict[str, Any]) -> list[dict[str, Any]]:
        """A new group, after the others: ``name``, and ``popup``, ``sound``, ``send`` and ``hidden`` (all off if left out)."""
        answer = _changed_groups(lambda session: live_settings.create_group(session, body, actor=request.state.actor.name))
        accounts.note(request, group=str(body.get("name"))[:60])
        return answer

    @app.patch("/dashboard/api/groups/{key}", dependencies=admin)
    def change_group(request: Request, key: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        """Rename it, change its rules, hide or show it, or move it (``position`` 1 is just after Blocked)."""
        _check_group_keys([key])
        answer = _changed_groups(lambda session: live_settings.update_group(session, key, body, actor=request.state.actor.name))
        accounts.note(request, changed=sorted(body)[:10])
        return answer

    @app.delete("/dashboard/api/groups/{key}", dependencies=admin)
    def remove_group(key: str) -> list[dict[str, Any]]:
        """Its people stay in their other groups, or are in none. Blocked cannot be deleted."""
        _check_group_keys([key])
        return _changed_groups(lambda session: live_settings.delete_group(session, key))

    @app.get("/dashboard/api/people/{identity_id}/photo", dependencies=viewer)
    def person_photo(
        identity_id: uuid.UUID, settings: AppSettings = Depends(get_app_settings), s3: Any = Depends(get_s3_client),
    ) -> Response:
        """The face photo kept from their registration, to compare with a camera's."""
        with session_scope() as session:
            identity = session.get(Identity, identity_id)
            key = identity.primary_s3_key if identity is not None and identity.status == IdentityStatus.ACTIVE else None
        if not key:
            raise HTTPException(status_code=404, detail="no photo of this person is kept; add a photo to keep one")
        try:
            photo = s3.get_object(Bucket=settings.s3_bucket_raw, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                raise HTTPException(status_code=404, detail="the photo of this person was deleted") from exc
            raise HTTPException(status_code=503, detail="photo storage unavailable") from exc
        except BotoCoreError as exc:
            raise HTTPException(status_code=503, detail="photo storage unavailable") from exc
        return Response(photo, media_type="image/jpeg", headers=_SECURITY_HEADERS)

    # ---- Alerts and settings ----

    @app.get("/dashboard/api/alerts", dependencies=viewer)
    def alerts(
        since: datetime = Query(description="Only events saved after this time."),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        """Events the alert rules want a pop-up for, newest first. ``now`` is the server's time, for the next ask."""
        with session_scope() as session:
            now = session.scalar(select(func.now()))
            found = history.alerts(session, since, limit=limit)
        return {"alerts": found, "now": now.isoformat()}

    @app.get("/dashboard/api/settings", dependencies=viewer)
    def get_dashboard_settings(settings: AppSettings = Depends(get_app_settings)) -> dict[str, Any]:
        return _settings_answer(settings)

    @app.put("/dashboard/api/settings", dependencies=admin)
    def put_dashboard_settings(
        request: Request, body: dict[str, Any], settings: AppSettings = Depends(get_app_settings),
        s3: Any = Depends(get_s3_client),
    ) -> dict[str, Any]:
        """Change some settings; the others stay. They apply everywhere within a few seconds."""
        try:
            live_settings.validate(body)  # first without the database: nothing is read for a wrong value
            with session_scope() as session:
                keys = [group.key for group in live_settings.groups(session)]
            changes = live_settings.validate(body, keys)
        except live_settings.InvalidSetting as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        days = changes.get("frame_retention_days")
        if days is not None and days != settings.frame_retention_days:
            # The store deletes old photos itself; told first, so that nothing is saved it did not take.
            try:
                apply_frame_retention(s3, settings.model_copy(update={"frame_retention_days": days}))
            except (BotoCoreError, ClientError) as exc:
                raise HTTPException(status_code=503, detail="photo storage cannot be reached; nothing was changed") from exc
        with session_scope() as session:
            live_settings.save(session, changes, actor=request.state.actor.name)
        accounts.note(request, changed=changes)
        logger.info("dashboard settings changed", extra={"request_id": "-", "changed": sorted(changes)})
        return _settings_answer(get_app_settings())

    @app.delete("/dashboard/api/settings", dependencies=admin)
    def reset_dashboard_settings(s3: Any = Depends(get_s3_client)) -> dict[str, Any]:
        """Use the server's own values again, from its environment, and the default alert rules."""
        server = get_settings()
        try:
            apply_frame_retention(s3, server)
        except (BotoCoreError, ClientError) as exc:
            raise HTTPException(status_code=503, detail="photo storage cannot be reached; nothing was changed") from exc
        with session_scope() as session:
            live_settings.clear(session)
        logger.info("dashboard settings reset", extra={"request_id": "-"})
        return _settings_answer(get_app_settings())

    @app.get("/dashboard/api/events/{event_id}", dependencies=viewer)
    def event(event_id: uuid.UUID) -> dict[str, Any]:
        return _event(event_id)[1]

    @app.get("/dashboard/api/events/{event_id}/photo", dependencies=viewer)
    def event_photo(
        event_id: uuid.UUID,
        size: str = Query(default="full", pattern="^(full|small)$"),
        settings: AppSettings = Depends(get_app_settings),
        s3: Any = Depends(get_s3_client),
    ) -> Response:
        """The camera photo of an event, while it is kept (``FRAME_RETENTION_DAYS``)."""
        photo = _stored_photo(_event(event_id)[0], settings, s3)
        if size == "small":
            photo = _smaller(photo)
        return Response(photo, media_type="image/jpeg", headers=_SECURITY_HEADERS)

    @app.get("/dashboard/api/events/{event_id}/frames/{frame}/photo", dependencies=viewer)
    def event_frame_photo(
        event_id: uuid.UUID,
        frame: int,
        size: str = Query(default="full", pattern="^(full|small)$"),
        track: str | None = Query(default=None, pattern=r"^t[0-9]{1,6}$", description="Cut out this person's face."),
        thing: str | None = Query(default=None, pattern=r"^[a-z_]{1,40}$", description="Cut out this kind of thing."),
        settings: AppSettings = Depends(get_app_settings),
        s3: Any = Depends(get_s3_client),
    ) -> Response:
        """One frame of a visit, such as the moment somebody was seen in a video; with ``track``, their face only,
        and with ``thing`` that kind of thing only (a dog)."""
        found = _event(event_id)[0]
        box = _sighting_box(found, frame, track) if track else _thing_box(found, frame, thing) if thing else None
        photo = _frame_photo(found, frame, settings, s3)
        if box is not None:
            photo = _face_of(photo, box)
        elif size == "small":
            photo = _smaller(photo)
        return Response(photo, media_type="image/jpeg", headers=_SECURITY_HEADERS)

    @app.get("/dashboard/api/events/{event_id}/faces", dependencies=viewer)
    def event_faces(
        event_id: uuid.UUID, settings: AppSettings = Depends(get_app_settings), s3: Any = Depends(get_s3_client),
    ) -> dict[str, Any]:
        """The faces in the event's photo, recognised again now: who is registered may have changed since."""
        return _recognise(_stored_photo(_event(event_id)[0], settings, s3), settings)

    @app.post("/dashboard/api/events/{event_id}/register", dependencies=operator)
    def register_from_event(
        event_id: uuid.UUID,
        box: str = Form(...),
        display_name: str | None = Form(default=None, min_length=1, max_length=200, pattern=NO_NUL_PATTERN),
        identity_id: uuid.UUID | None = Form(default=None),
        separate_person: bool = Form(default=False),
        settings: AppSettings = Depends(get_app_settings),
        s3: Any = Depends(get_s3_client),
    ) -> dict[str, Any]:
        """Register a face from the event's photo, like a face clicked on the live camera.

        If it is an unknown visitor of the event, the event is named too (``visit``), and the other visits
        with an unknown visitor whose face is like it are listed (``others``), to name them as well.
        """
        _who(display_name, identity_id)
        wanted = _box(box)
        event = _event(event_id)[0]
        photo = _stored_photo(event, settings, s3)
        clicked = _clicked_face(photo, wanted, settings)
        result = _register_face(photo, wanted, display_name, identity_id, separate_person, settings, s3, clicked=clicked)
        face, model_name = clicked
        person = uuid.UUID(str(result["identity_id"]))
        match = settings.match_min_similarity
        with session_scope() as session:
            event = session.get(Event, event_id)
            assert event is not None
            found = naming.which_face(session, event, embedding=face.embedding, box=face.bbox, model_name=model_name,
                                      min_similarity=match)
            visit = (naming.name_at_event(session, event_id, found[0], person, similarity=found[1]) if found is not None
                     else naming.Named(event_id, False, None, "this face was not an unknown visitor of the visit"))
            alike = naming.others_like(session, face.embedding, model_name=model_name, lowest=max(0.2, match - 0.1))
            rows = history.events_by_id(session, [hit.event_id for hit in alike])
        _forget_overviews()
        others = [{**rows[hit.event_id], "track_id": hit.track_id, "similarity": hit.similarity,
                   "likely": hit.similarity >= match} for hit in alike if hit.event_id in rows]
        return {**result, "visit": visit.as_dict(), "others": others, "match_min_similarity": match}

    @app.post("/dashboard/api/people/{identity_id:uuid}/visits", dependencies=operator)
    def name_visits(identity_id: uuid.UUID, body: NameVisitsBody) -> dict[str, Any]:
        """Put this person's name on unknown visitors at visits recorded before: each visit and its track,
        as listed in ``others`` after registering a face. Faces that are no longer unknown are left as they are."""
        with session_scope() as session:
            if session.get(Identity, identity_id) is None:
                raise HTTPException(status_code=404, detail="person not found")
            done = [naming.name_at_event(session, item.event_id, item.track_id, identity_id) for item in body.visits]
        _forget_overviews()
        return {"named": sum(1 for d in done if d.named), "visits": [d.as_dict() for d in done]}

    @app.put("/dashboard/api/events/{event_id}/wrong/{identity_id}", dependencies=operator)
    def mark_wrong(event_id: uuid.UUID, identity_id: uuid.UUID) -> dict[str, Any]:
        """"Not this person": they no longer count as seen at this event."""
        return _correct(event_id, FeedbackType.REJECT_MATCH, identity_id, on=True)

    @app.delete("/dashboard/api/events/{event_id}/wrong/{identity_id}", dependencies=operator)
    def unmark_wrong(event_id: uuid.UUID, identity_id: uuid.UUID) -> dict[str, Any]:
        return _correct(event_id, FeedbackType.REJECT_MATCH, identity_id, on=False)

    @app.put("/dashboard/api/events/{event_id}/done", dependencies=operator)
    def mark_done(event_id: uuid.UUID) -> dict[str, Any]:
        """Take a stranger's event out of the strangers to look at."""
        return _correct(event_id, FeedbackType.IGNORE, None, on=True)

    @app.delete("/dashboard/api/events/{event_id}/done", dependencies=operator)
    def unmark_done(event_id: uuid.UUID) -> dict[str, Any]:
        return _correct(event_id, FeedbackType.IGNORE, None, on=False)
