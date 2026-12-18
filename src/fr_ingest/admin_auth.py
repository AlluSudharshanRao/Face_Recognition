"""Admin token gate for identity registration APIs."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException

from fr_core.settings import AppSettings
from fr_ingest.deps import get_app_settings
from fastapi import Depends


def _header_bytes(value: str) -> bytes:
    """The bytes the client sent: headers are decoded as Latin-1, whatever they contain."""
    return value.encode("latin-1", errors="replace").strip()


def require_admin(
    settings: AppSettings = Depends(get_app_settings),
    authorization: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """Require ADMIN_API_TOKEN via Bearer or X-Admin-Token.

    If ADMIN_API_TOKEN is unset and AUTH_MODE=disabled, allow (local-only convenience).
    """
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

    # As bytes, because compare_digest raises on text that is not plain ASCII.
    if not provided or not hmac.compare_digest(provided, expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="invalid or missing admin token")
