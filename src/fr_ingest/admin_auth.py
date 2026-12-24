"""Admin token gate for identity registration APIs."""

from __future__ import annotations

import hmac

from fastapi import Depends, Header, HTTPException
from starlette.requests import Request

from fr_core.settings import AppSettings
from fr_ingest.deps import get_app_settings
from fr_ingest.limits import client_address, too_many


def _header_bytes(value: str) -> bytes:
    """The bytes the client sent: headers are decoded as Latin-1, whatever they contain."""
    return value.encode("latin-1", errors="replace").strip()


def require_admin(
    request: Request,
    settings: AppSettings = Depends(get_app_settings),
    authorization: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """Require ADMIN_API_TOKEN via Bearer or X-Admin-Token.

    If ADMIN_API_TOKEN is unset and AUTH_MODE=disabled, allow (local-only convenience).
    """
    check_admin_token(request, settings, authorization, x_admin_token)


def check_admin_token(
    request: Request, settings: AppSettings, authorization: str | None, x_admin_token: str | None,
) -> None:
    """The checks of ``require_admin``, for callers that read the headers themselves."""
    expected = (settings.admin_api_token or "").strip()
    if not expected:
        if settings.auth_mode == "disabled":
            return
        raise HTTPException(
            status_code=503,
            detail="ADMIN_API_TOKEN is not configured",
        )

    provided = b""
    if x_admin_token and x_admin_token.strip():
        provided = _header_bytes(x_admin_token)
    elif authorization and authorization.lower().startswith("bearer "):
        provided = _header_bytes(authorization[7:])

    if not provided:
        raise HTTPException(status_code=401, detail="invalid or missing admin token")

    allowances, sender = request.app.state.allowances, ("admin token", client_address(request))
    # Asked first, even for the right token: otherwise guessing could simply go on.
    if wait := allowances.take(sender, settings.rate_limit_admin_failures, amount=0):
        raise too_many(wait)
    # As bytes, because compare_digest raises on text that is not plain ASCII.
    if not hmac.compare_digest(provided, expected.encode("utf-8")):
        allowances.charge(sender, settings.rate_limit_admin_failures, amount=1)
        raise HTTPException(status_code=401, detail="invalid or missing admin token")
