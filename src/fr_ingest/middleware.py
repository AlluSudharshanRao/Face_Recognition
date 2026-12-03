"""HTTP middleware for request correlation."""

from __future__ import annotations

import logging
import time
import uuid
from typing import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from fr_core.observability.metrics import observe_http_request
from fr_core.settings import AppSettings, get_settings
from fr_ingest.deps import get_app_settings

logger = logging.getLogger("fr_ingest.http")


def _settings_for_request(request: Request) -> AppSettings | None:
    """Prefer FastAPI dependency overrides (unit tests); otherwise load env settings."""
    override = request.app.dependency_overrides.get(get_app_settings)
    if override is not None:
        return override()
    try:
        return get_settings()
    except Exception:
        logger.debug("settings unavailable for metrics; skipping", exc_info=True)
        return None


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign/propagate X-Request-ID and emit structured access logs."""

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request.state.frame_request_id = uuid.uuid4().hex
        request_id = request.headers.get("X-Request-ID") or request.state.frame_request_id
        request.state.request_id = request_id
        start = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception:
            duration_ms = int((time.perf_counter() - start) * 1000)
            logger.exception(
                "request failed",
                extra={"request_id": request_id, "path": request.url.path, "duration_ms": duration_ms},
            )
            raise

        duration_s = time.perf_counter() - start
        duration_ms = int(duration_s * 1000)
        response.headers["X-Request-ID"] = request_id
        settings = _settings_for_request(request)
        if settings is not None:
            observe_http_request(
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_seconds=duration_s,
                settings=settings,
            )
        logger.info(
            "request completed",
            extra={
                "request_id": request_id,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response
