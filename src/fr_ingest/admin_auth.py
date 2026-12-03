"""Admin token gate for identity registration APIs."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException

from fr_core.settings import AppSettings
from fr_ingest.deps import get_app_settings
from fastapi import Depends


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

    provided: str | None = None
    if x_admin_token and x_admin_token.strip():
        provided = x_admin_token.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()

    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="invalid or missing admin token")
