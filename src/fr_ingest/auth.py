"""JWT bearer authentication for ingestion (RS256)."""

from __future__ import annotations

from typing import Any

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from fr_core.settings import AppSettings

_bearer = HTTPBearer(auto_error=False)


def _decode_token(token: str, settings: AppSettings) -> dict[str, Any]:
    if not settings.jwt_public_key_pem:
        raise HTTPException(status_code=500, detail="JWT public key not configured")

    options: dict[str, Any] = {"require": ["exp"]}
    decode_kwargs: dict[str, Any] = {
        "algorithms": ["RS256"],
        "options": options,
    }
    if settings.jwt_audience:
        decode_kwargs["audience"] = settings.jwt_audience
    else:
        options["verify_aud"] = False
    if settings.jwt_issuer:
        decode_kwargs["issuer"] = settings.jwt_issuer

    try:
        return jwt.decode(token, settings.jwt_public_key_pem, **decode_kwargs)
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(status_code=401, detail="token expired") from e
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=401, detail="invalid token") from e


def require_auth(
    settings: AppSettings,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict[str, Any] | None:
    """Validate Authorization bearer JWT when AUTH_MODE=required; no-op when disabled."""
    if settings.auth_mode == "disabled":
        return None
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="missing bearer token")
    return _decode_token(credentials.credentials, settings)
