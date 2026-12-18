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
from fr_ingest.deps import settings_for_request

logger = logging.getLogger("fr_ingest.http")


# Any other method would add a label value of the caller's choosing.
_KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


def _observe(request: Request, *, status_code: int, duration_s: float) -> None:
    settings = settings_for_request(request)
    if settings is None:
        return
    # The route's pattern, not the path: ids in paths would each add their own metrics.
    route = request.scope.get("route")
    observe_http_request(
        method=request.method if request.method in _KNOWN_METHODS else "OTHER",
        path=getattr(route, "path", None) or "unmatched",
        status_code=status_code,
        duration_seconds=duration_s,
        settings=settings,
    )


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
            duration_s = time.perf_counter() - start
            duration_ms = int(duration_s * 1000)
            _observe(request, status_code=500, duration_s=duration_s)
            logger.exception(
                "request failed",
                extra={"request_id": request_id, "path": request.url.path, "duration_ms": duration_ms},
            )
            raise

        duration_s = time.perf_counter() - start
        duration_ms = int(duration_s * 1000)
        response.headers["X-Request-ID"] = request_id
        _observe(request, status_code=response.status_code, duration_s=duration_s)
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
