"""Dashboard accounts: who may do what, signing in, and the record of who viewed or changed what.

People sign in with a user name and password and get a session cookie: HttpOnly, so scripts on the
page cannot read it, and SameSite=Strict, so other websites cannot send it. Programs, and whoever
sets the system up, use ``ADMIN_API_TOKEN`` instead; it counts as an administrator called "access key".

Roles, each allowed what the one before is:

- **viewer**: looks at the overview, activity, people, alerts and the live view;
- **operator**: also checks photos, adds people, reviews and corrects visits, searches by photo and exports;
- **admin**: also removes people, changes settings, manages accounts and reads the access record.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, Header, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.requests import Request

from fr_core.db.models import AccessLog, User, UserSession
from fr_core.settings import AppSettings
from fr_ingest.admin_auth import check_admin_token
from fr_ingest.deps import get_app_settings
from fr_ingest.limits import client_address, too_many
from fr_worker.db import session_scope

logger = logging.getLogger("fr_ingest.accounts")

ROLES = ("viewer", "operator", "admin")
_RANK = {role: rank for rank, role in enumerate(ROLES)}
COOKIE = "fr_session"
SESSION_HOURS = 12
# Signed out after this long without a request: the open page asks every few seconds.
IDLE_MINUTES = 30
PASSWORD_MIN = 10
USERNAME = re.compile(r"^[a-z0-9._-]{3,60}$")
ACCESS_KEY = "access key"

# scrypt: in the standard library, and slow to guess on purpose. About 50 ms per check.
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}
# Checked when the user name is unknown, so that the answer takes as long either way.
_NOBODY = "scrypt$16384$8$1$AAAAAAAAAAAAAAAAAAAAAA==$" + base64.b64encode(bytes(64)).decode()


class AccountError(ValueError):
    """Something about an account that the person can fix; the message says what."""


@dataclass(frozen=True)
class Actor:
    """Who is making a request."""

    name: str
    role: str
    via: str  # "account" or "access key"
    user_id: uuid.UUID | None = None
    display_name: str | None = None
    must_change_password: bool = False

    def may(self, role: str) -> bool:
        return _RANK[self.role] >= _RANK[role]


# ---- Passwords ----


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=64, **_SCRYPT)
    return "scrypt${n}${r}${p}${salt}${digest}".format(
        **_SCRYPT, salt=base64.b64encode(salt).decode(), digest=base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        found = hashlib.scrypt(
            password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=64,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(found, base64.b64decode(digest))


def check_password(password: str, username: str) -> None:
    if len(password) < PASSWORD_MIN:
        raise AccountError(f"the password needs at least {PASSWORD_MIN} characters")
    if len(password) > 200:
        raise AccountError("the password can have at most 200 characters")
    if password.lower() == username.lower() or password.lower() in {"password12", "1234567890", "qwertyuiop"}:
        raise AccountError("choose a password that is harder to guess")


# ---- Accounts ----


def clean_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME.match(name):
        raise AccountError("a user name has 3 to 60 letters, digits, dots, dashes or underscores")
    return name


def create_user(
    session: Session, *, username: str, display_name: str, role: str, password: str, created_by: str,
    must_change_password: bool = True,
) -> User:
    name = clean_username(username)
    if role not in ROLES:
        raise AccountError(f"the role is one of {', '.join(ROLES)}")
    if not display_name.strip() or len(display_name) > 200:
        raise AccountError("give a name of at most 200 characters")
    check_password(password, name)
    if session.scalar(select(User.id).where(User.username == name)) is not None:
        raise AccountError("this user name is taken")
    user = User(username=name, display_name=display_name.strip(), role=role, password_hash=hash_password(password),
                created_by=created_by, must_change_password=must_change_password)
    session.add(user)
    session.flush()
    return user


def active_admins(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active)) or 0


def update_user(session: Session, user: User, *, role: str | None = None, active: bool | None = None,
                display_name: str | None = None) -> None:
    """Change an account. The last active administrator cannot be taken away."""
    losing_admin = user.role == "admin" and user.active and (
        (role is not None and role != "admin") or active is False
    )
    if losing_admin and active_admins(session) <= 1:
        raise AccountError("this is the last administrator; make somebody else administrator first")
    if role is not None:
        if role not in ROLES:
            raise AccountError(f"the role is one of {', '.join(ROLES)}")
        user.role = role
    if display_name is not None:
        if not display_name.strip() or len(display_name) > 200:
            raise AccountError("give a name of at most 200 characters")
        user.display_name = display_name.strip()
    if active is not None:
        user.active = active
    if active is False or role is not None:
        # Whoever was signed in signs in again, and gets what the account allows now.
        session.execute(delete(UserSession).where(UserSession.user_id == user.id))
    session.flush()


def set_password(session: Session, user: User, password: str, *, must_change: bool) -> None:
    check_password(password, user.username)
    user.password_hash = hash_password(password)
    user.must_change_password = must_change
    session.execute(delete(UserSession).where(UserSession.user_id == user.id))
    session.flush()


def user_row(user: User) -> dict[str, Any]:
    return {
        "user_id": str(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "active": user.active,
        "must_change_password": user.must_change_password,
        "last_sign_in_at": user.last_sign_in_at.isoformat() if user.last_sign_in_at else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "created_by": user.created_by,
    }


# ---- Sessions ----


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def sign_in(session: Session, username: str, password: str, *, address: str) -> tuple[User, str] | None:
    """A new session for the right password; None otherwise. Takes as long for unknown names."""
    try:
        name = clean_username(username)
    except AccountError:
        name = ""
    user = session.scalar(select(User).where(User.username == name)) if name else None
    if not verify_password(password, user.password_hash if user is not None else _NOBODY):
        return None
    if user is None or not user.active:
        return None
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.add(UserSession(token_hash=_token_hash(token), user_id=user.id, expires_at=now + timedelta(hours=SESSION_HOURS),
                            last_seen_at=now, address=address))
    user.last_sign_in_at = now
    # Old sessions of everybody are cleared now and then.
    session.execute(delete(UserSession).where(UserSession.expires_at < now))
    session.flush()
    return user, token


def session_user(session: Session, token: str) -> User | None:
    now = datetime.now(UTC)
    row = session.get(UserSession, _token_hash(token))
    if row is None or row.expires_at <= now or row.last_seen_at < now - timedelta(minutes=IDLE_MINUTES):
        return None
    user = session.get(User, row.user_id)
    if user is None or not user.active:
        return None
    if row.last_seen_at < now - timedelta(minutes=1):
        row.last_seen_at = now
    return user


def sign_out(session: Session, token: str) -> None:
    session.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))


def set_cookie(response: Any, request: Request, token: str) -> None:
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"
    response.set_cookie(COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, samesite="strict",
                        secure=secure, path="/")


def clear_cookie(response: Any) -> None:
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")


# ---- Who is asking ----


def authenticate(request: Request, settings: AppSettings, authorization: str | None, x_admin_token: str | None) -> Actor:
    """The access key wins; otherwise the session cookie. 401 when neither works."""
    if (x_admin_token and x_admin_token.strip()) or (authorization and authorization.lower().startswith("bearer ")):
        check_admin_token(request, settings, authorization, x_admin_token)
        return Actor(ACCESS_KEY, "admin", ACCESS_KEY)
    if not (settings.admin_api_token or "").strip() and settings.auth_mode == "disabled":
        return Actor(ACCESS_KEY, "admin", ACCESS_KEY)  # local use without any sign-in
    token = request.cookies.get(COOKIE)
    if token:
        with session_scope() as session:
            user = session_user(session, token)
            if user is not None:
                return Actor(user.username, user.role, "account", user.id, user.display_name, user.must_change_password)
    raise HTTPException(status_code=401, detail="sign in first")


# Requests that only read are recorded when they show people's photos or many records at once.
_READS_RECORDED = (
    re.compile(r"^/dashboard/api/events/[^/]+/photo$"),
    re.compile(r"^/dashboard/api/events/[^/]+/frames/[0-9]+/photo$"),
    re.compile(r"^/dashboard/api/events\.csv$"),
    re.compile(r"^/dashboard/api/events$"),
    re.compile(r"^/dashboard/api/access-log$"),
    re.compile(r"^/dashboard/api/people/[^/]+/consent$"),
)


_FRAME_PHOTO = re.compile(r"^/dashboard/api/events/[^/]+/frames/[0-9]+/photo$")

# Sent several times a second while the live view is open: recording each would bury the rest.
_NOT_RECORDED = frozenset({"/dashboard/api/live", "/dashboard/api/live/record"})


def _recorded(request: Request) -> bool:
    if request.url.path in _NOT_RECORDED:
        return False
    if request.method not in {"GET", "HEAD"}:
        return True
    path = request.url.path
    if path.endswith("/photo") and request.query_params.get("size") == "small":
        return False  # the small photos of a list; opening one is recorded
    if _FRAME_PHOTO.match(path) and "track" in request.query_params:
        return False  # the faces of a visit's times, as small as the photos of a list
    return any(pattern.match(path) for pattern in _READS_RECORDED)


def record(actor: str, role: str | None, action: str, *, target: str | None = None, outcome: str = "ok",
           address: str | None = None, detail: dict[str, Any] | None = None) -> None:
    """Add to the access record. A failure is logged and does not stop the request."""
    try:
        with session_scope() as session:
            session.add(AccessLog(actor=actor[:200], role=role, action=action[:200], target=(target or None) and target[:300],
                                  outcome=outcome[:40], address=address, detail_json=detail))
    except Exception:  # noqa: BLE001 - the request itself succeeded
        logger.exception("the access record could not be written", extra={"actor": actor, "action": action})


def _describe(request: Request) -> tuple[str, str | None, dict[str, Any] | None]:
    route = request.scope.get("route")
    template = getattr(route, "path", request.url.path)
    params = request.path_params or {}
    target = ", ".join(f"{key}={value}" for key, value in params.items()) or None
    query = {key: value for key, value in request.query_params.items() if key != "size"}
    return f"{request.method} {template}", target, (query or None)


def allow(role: str, *, before_new_password: bool = False) -> Callable[..., Iterator[Actor]]:
    """A dependency: the request needs this role at least. Records what it did in the access record.

    Somebody who must choose a new password can do nothing else first, unless ``before_new_password``.
    """

    def dependency(
        request: Request,
        settings: AppSettings = Depends(get_app_settings),
        authorization: str | None = Header(default=None),
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> Iterator[Actor]:
        actor = authenticate(request, settings, authorization, x_admin_token)
        address = client_address(request)
        action, target, detail = _describe(request)
        if not actor.may(role):
            record(actor.name, actor.role, action, target=target, outcome="refused: role", address=address, detail=detail)
            raise HTTPException(status_code=403, detail=f"this needs the role {role}; yours is {actor.role}")
        if actor.must_change_password and not before_new_password:
            raise HTTPException(status_code=403, detail="choose a new password first")
        request.state.actor = actor
        request.state.record = {}
        try:
            yield actor
        except HTTPException as exc:
            if _recorded(request):
                record(actor.name, actor.role, action, target=target, outcome=f"failed {exc.status_code}",
                       address=address, detail=detail)
            raise
        if _recorded(request):
            # What the request itself added: who was created, what changed, how many were found.
            detail = {**(detail or {}), **request.state.record} or None
            record(actor.name, actor.role, action, target=target, address=address, detail=detail)

    return dependency


def note(request: Request, **detail: Any) -> None:
    """Add to what the access record says about this request."""
    if hasattr(request.state, "record"):
        request.state.record.update(detail)


def sign_in_allowed(request: Request, settings: AppSettings) -> None:
    """Too many wrong passwords from one address lock it out for a while, like wrong access keys."""
    wait = request.app.state.allowances.take(("sign in", client_address(request)), settings.rate_limit_admin_failures,
                                             amount=0)
    if wait:
        raise too_many(wait)


def wrong_password(request: Request, settings: AppSettings) -> None:
    request.app.state.allowances.charge(("sign in", client_address(request)), settings.rate_limit_admin_failures, amount=1)


def main(argv: list[str] | None = None) -> int:
    """``python -m fr_ingest.accounts add-admin NAME``: the first account, from the server's command line."""
    import argparse
    import getpass

    parser = argparse.ArgumentParser(prog="python -m fr_ingest.accounts")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add-admin", help="add an administrator account, or give a new password to one")
    add.add_argument("username")
    add.add_argument("--name", help="the name shown on the dashboard (default: the user name)")
    arguments = parser.parse_args(argv)

    password = getpass.getpass("First password (they choose their own at the first sign-in): ")
    if password != getpass.getpass("The same password again: "):
        print("The two passwords are different; nothing was changed.")
        return 1
    try:
        with session_scope() as session:
            name = clean_username(arguments.username)
            user = session.scalar(select(User).where(User.username == name))
            if user is None:
                create_user(session, username=name, display_name=arguments.name or name, role="admin",
                            password=password, created_by="command line")
                print(f"Administrator {name} added. They sign in on the dashboard and choose their own password.")
            else:
                if user.role != "admin" or not user.active:
                    user.role, user.active = "admin", True
                set_password(session, user, password, must_change=True)
                print(f"{name} is an administrator, with the new password. They choose their own at the next sign-in.")
    except AccountError as exc:
        print(f"Nothing was changed: {exc}.")
        return 1
    record("command line", "admin", "add administrator", target=f"username={arguments.username.strip().lower()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
