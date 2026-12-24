"""Signing in and out, accounts, and the access record, on the dashboard."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from fr_core.db.models import AccessLog, User
from fr_core.settings import AppSettings
from fr_ingest import accounts
from fr_ingest.accounts import Actor, allow
from fr_ingest.deps import get_app_settings
from fr_ingest.history import aware
from fr_ingest.limits import client_address
from fr_worker.db import session_scope

logger = logging.getLogger("fr_ingest.dashboard_accounts")


class SignInBody(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class NewPasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class NewUserBody(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    display_name: str = Field(min_length=1, max_length=200)
    role: str = Field(pattern="^(viewer|operator|admin)$")
    password: str = Field(min_length=1, max_length=200)


class ChangeUserBody(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    role: str | None = Field(default=None, pattern="^(viewer|operator|admin)$")
    active: bool | None = None


class ResetPasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=200)


def _me(actor: Actor) -> dict[str, Any]:
    return {
        "username": actor.name,
        "display_name": actor.display_name or ("Access key" if actor.via == accounts.ACCESS_KEY else actor.name),
        "role": actor.role,
        "via": actor.via,
        "must_change_password": actor.must_change_password,
    }


def _refused(exc: accounts.AccountError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


def add_routes(app: FastAPI, *, enabled: Any) -> None:
    on = [Depends(enabled)]

    @app.post("/dashboard/api/sign-in", dependencies=on)
    def sign_in(body: SignInBody, request: Request, settings: AppSettings = Depends(get_app_settings)) -> JSONResponse:
        """Check a user name and password; the answer sets the session cookie."""
        accounts.sign_in_allowed(request, settings)
        address = client_address(request)
        with session_scope() as session:
            found = accounts.sign_in(session, body.username, body.password, address=address)
            if found is not None:
                user, token = found
                me = _me(Actor(user.username, user.role, "account", user.id, user.display_name, user.must_change_password))
        if found is None:
            accounts.wrong_password(request, settings)
            accounts.record(body.username.strip().lower()[:100] or "?", None, "sign in", outcome="refused: wrong name or password",
                            address=address)
            raise HTTPException(status_code=401, detail="wrong user name or password")
        accounts.record(me["username"], me["role"], "sign in", address=address)
        response = JSONResponse(me)
        accounts.set_cookie(response, request, token)
        return response

    @app.post("/dashboard/api/sign-out", dependencies=on)
    def sign_out(request: Request) -> JSONResponse:
        token = request.cookies.get(accounts.COOKIE)
        if token:
            with session_scope() as session:
                user = accounts.session_user(session, token)
                accounts.sign_out(session, token)
            if user is not None:
                accounts.record(user.username, user.role, "sign out", address=client_address(request))
        response = JSONResponse({"signed_out": True})
        accounts.clear_cookie(response)
        return response

    @app.get("/dashboard/api/me", dependencies=on)
    def me(actor: Actor = Depends(allow("viewer", before_new_password=True))) -> dict[str, Any]:
        """Who is signed in, and their role."""
        return _me(actor)

    @app.post("/dashboard/api/me/password", dependencies=on)
    def change_my_password(
        body: NewPasswordBody, request: Request, actor: Actor = Depends(allow("viewer", before_new_password=True)),
        settings: AppSettings = Depends(get_app_settings),
    ) -> JSONResponse:
        """Choose a new password. Every other browser signed in to the account is signed out."""
        if actor.user_id is None:
            raise HTTPException(status_code=422, detail="the access key has no password; it is changed on the server")
        accounts.sign_in_allowed(request, settings)
        with session_scope() as session:
            user = session.get(User, actor.user_id)
            assert user is not None
            if not accounts.verify_password(body.current_password, user.password_hash):
                accounts.wrong_password(request, settings)
                raise HTTPException(status_code=422, detail="the current password is wrong")
            if body.new_password == body.current_password:
                raise HTTPException(status_code=422, detail="choose a password different from the current one")
            try:
                accounts.set_password(session, user, body.new_password, must_change=False)
            except accounts.AccountError as exc:
                raise _refused(exc) from exc
            _, token = accounts.sign_in(session, user.username, body.new_password, address=client_address(request)) or (None, "")
            me = _me(Actor(user.username, user.role, "account", user.id, user.display_name, False))
        response = JSONResponse(me)
        accounts.set_cookie(response, request, token)
        return response

    # ---- Accounts ----

    admin = [*on, Depends(allow("admin"))]

    @app.get("/dashboard/api/users", dependencies=admin)
    def users() -> list[dict[str, Any]]:
        with session_scope() as session:
            return [accounts.user_row(user) for user in session.scalars(select(User).order_by(User.username))]

    @app.post("/dashboard/api/users", dependencies=admin, status_code=201)
    def add_user(body: NewUserBody, request: Request) -> dict[str, Any]:
        """A new account. Its password is a first one: it must be changed at the first sign-in."""
        try:
            with session_scope() as session:
                user = accounts.create_user(
                    session, username=body.username, display_name=body.display_name, role=body.role,
                    password=body.password, created_by=request.state.actor.name,
                )
                accounts.note(request, username=user.username, role=user.role)
                return accounts.user_row(user)
        except accounts.AccountError as exc:
            raise _refused(exc) from exc

    @app.patch("/dashboard/api/users/{user_id}", dependencies=admin)
    def change_user(user_id: uuid.UUID, body: ChangeUserBody, request: Request) -> dict[str, Any]:
        """Change the name or role, or switch the account off (or on again). Its browsers are signed out."""
        try:
            with session_scope() as session:
                user = session.get(User, user_id)
                if user is None:
                    raise HTTPException(status_code=404, detail="account not found")
                accounts.update_user(session, user, role=body.role, active=body.active, display_name=body.display_name)
                accounts.note(request, username=user.username, **body.model_dump(exclude_none=True))
                return accounts.user_row(user)
        except accounts.AccountError as exc:
            raise _refused(exc) from exc

    @app.post("/dashboard/api/users/{user_id}/password", dependencies=admin)
    def reset_password(user_id: uuid.UUID, body: ResetPasswordBody, request: Request) -> dict[str, Any]:
        """A new first password, for somebody who forgot theirs. They choose their own at the next sign-in."""
        try:
            with session_scope() as session:
                user = session.get(User, user_id)
                if user is None:
                    raise HTTPException(status_code=404, detail="account not found")
                accounts.set_password(session, user, body.password, must_change=True)
                accounts.note(request, username=user.username)
                return accounts.user_row(user)
        except accounts.AccountError as exc:
            raise _refused(exc) from exc

    # ---- Access record ----

    @app.get("/dashboard/api/access-log", dependencies=admin)
    def access_log(
        actor: str | None = Query(default=None, max_length=200),
        since: datetime | None = None,
        until: datetime | None = None,
        changes_only: bool = Query(default=False, description="Leave out what was only looked at."),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=100_000),
    ) -> list[dict[str, Any]]:
        """Who viewed or changed what, newest first."""
        query = select(AccessLog)
        if actor:
            query = query.where(AccessLog.actor == actor.strip().lower() if actor != accounts.ACCESS_KEY else AccessLog.actor == actor)
        if since:
            query = query.where(AccessLog.at >= aware(since))
        if until:
            query = query.where(AccessLog.at < aware(until))
        if changes_only:
            query = query.where(~AccessLog.action.startswith("GET "))
        with session_scope() as session:
            rows = session.scalars(query.order_by(AccessLog.at.desc(), AccessLog.id.desc()).offset(offset).limit(limit))
            return [
                {
                    "at": row.at.isoformat(), "actor": row.actor, "role": row.role, "action": row.action,
                    "target": row.target, "outcome": row.outcome, "address": row.address, "detail": row.detail_json,
                }
                for row in rows
            ]
