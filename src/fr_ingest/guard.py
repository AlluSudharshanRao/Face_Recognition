"""Checks made before a request is read: too many, from other websites, or too large."""

from __future__ import annotations

import ipaddress
import logging
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fr_core.settings import AppSettings
from fr_ingest.deps import settings_for_request
from fr_ingest.limits import client_address, too_many

logger = logging.getLogger("fr_ingest.guard")

_READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_HARMLESS_PATHS = frozenset({"/healthz", "/metrics"})
# Form fields and multipart boundaries around the uploaded file.
_FORM_OVERHEAD_BYTES = 1024 * 1024


class RequestGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        settings = settings_for_request(request)
        if settings is not None and request.url.path not in _HARMLESS_PATHS:
            wait = request.app.state.allowances.take(
                ("address", client_address(request)), settings.rate_limit_requests,
            )
            if wait:
                error = too_many(wait)
                response = JSONResponse({"detail": error.detail}, error.status_code, error.headers)
                await response(scope, receive, send)
                return

        refusal = cross_site_refusal(request, settings)
        if refusal:
            logger.warning("request refused: %s", refusal, extra={"path": request.url.path})
            await JSONResponse({"detail": refusal}, status_code=403)(scope, receive, send)
            return

        if settings is None:
            await self.app(scope, receive, send)
            return
        limit = max_body_bytes(request.url.path, settings)
        declared = request.headers.get("content-length", "")
        if declared.isascii() and declared.isdigit() and int(declared) > limit:
            await JSONResponse({"detail": _too_large(limit)}, status_code=413)(scope, receive, send)
            return
        await self.app(scope, _limited(receive, limit), send)


# A ZIP of many people's photos, for the dashboard's import.
IMPORT_PATH = "/dashboard/api/people/import"
IMPORT_MAX_BYTES = 200 * 1024 * 1024
# Where videos are sent: by cameras, and by the dashboard's Check a video. Both may be VIDEO_MAX_UPLOAD_BYTES.
VIDEO_PATHS = frozenset({"/ingest/video", "/dashboard/api/video"})


def max_body_bytes(path: str, settings: AppSettings) -> int:
    if path.rstrip("/") == IMPORT_PATH:
        return _FORM_OVERHEAD_BYTES + IMPORT_MAX_BYTES
    is_video = path.rstrip("/") in VIDEO_PATHS
    return _FORM_OVERHEAD_BYTES + (
        settings.video_max_upload_bytes if is_video else settings.ingest_max_upload_bytes
    )


def _too_large(limit: int) -> str:
    return f"request body exceeds {limit} bytes"


def _limited(receive: Receive, limit: int) -> Receive:
    """Count what really arrives: Content-Length can be missing."""
    received = 0

    async def limited_receive() -> Message:
        nonlocal received
        message = await receive()
        received += len(message.get("body", b""))
        if received > limit:
            raise HTTPException(status_code=413, detail=_too_large(limit))
        return message

    return limited_receive


def cross_site_refusal(request: Request, settings: AppSettings | None) -> str | None:
    """Why a request made by some other website must not go through, or None if it may.

    A page the user happens to visit can send requests to this machine. Browsers say where a
    request comes from; cameras and command-line tools do not, and are not affected.
    """
    changes_something = request.method not in _READ_ONLY_METHODS
    if changes_something and not _is_same_origin(request, settings):
        return "requests from other websites are not accepted"

    # "Same origin" is not enough where no sign-in is needed: the owner of any domain can point it
    # at this machine, and their page then counts as ours. They cannot do that with trusted names.
    path = request.url.path
    if path in _HARMLESS_PATHS or not _is_from_browser(request, changes_something=changes_something):
        return None
    if _needs_sign_in(path, settings) or is_trusted_host(request.headers.get("host", ""), settings):
        return None
    return "this host name is not trusted without sign-in; add it to TRUSTED_HOSTS"


def _is_same_origin(request: Request, settings: AppSettings | None) -> bool:
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        return fetch_site in {"same-origin", "none"}
    origin = request.headers.get("origin")
    if origin is None:
        return True
    try:
        address = urlsplit(origin)
        host = address.hostname or ""
    except ValueError:
        return False
    if address.netloc.lower() == request.headers.get("host", "").lower():
        return True
    # A proxy can change the Host header.
    return settings is not None and host in settings.trusted_host_names()


def _is_from_browser(request: Request, *, changes_something: bool) -> bool:
    headers = request.headers
    if "origin" in headers or "sec-fetch-site" in headers:
        return True
    # On plain HTTP, reading gives no better sign than this one. Pages cannot remove it.
    return not changes_something and "accept-language" in headers


def _needs_sign_in(path: str, settings: AppSettings | None) -> bool:
    if path.startswith("/tools/") or settings is None:
        return False
    if path.startswith(("/identities", "/dashboard/api/")) and (settings.admin_api_token or "").strip():
        return True
    return settings.auth_mode != "disabled"


def is_this_computer(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_trusted_host(host_header: str, settings: AppSettings | None) -> bool:
    """True for names nobody outside can point at this machine, and for TRUSTED_HOSTS."""
    try:
        host = urlsplit(f"//{host_header}").hostname or ""
    except ValueError:
        return False
    if not host:
        return False
    if "." not in host and ":" not in host:
        return True  # localhost, or a machine name on the local network
    if host.endswith((".localhost", ".local")):
        return True
    if settings is not None and host in settings.trusted_host_names():
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True
