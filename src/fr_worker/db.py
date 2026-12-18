from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from fr_core.db.models import AuditLog, AuditStatus
from fr_core.settings import DatabaseSettings


_engine = None
SessionLocal: sessionmaker | None = None


def build_engine():
    global _engine
    if _engine is None:
        url = DatabaseSettings().database_url
        _engine = create_engine(url, pool_pre_ping=True, future=True)
    return _engine


def _ensure_session_factory() -> sessionmaker:
    global SessionLocal
    if SessionLocal is None:
        SessionLocal = sessionmaker(bind=build_engine(), expire_on_commit=False, future=True)
    return SessionLocal


def reset_engine_for_tests() -> None:
    """Dispose DB engine so next use picks up new DATABASE_URL (tests / drills)."""
    global _engine, SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    SessionLocal = None


@contextmanager
def session_scope():
    factory = _ensure_session_factory()
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def already_succeeded(session: Session, *, request_id: str, stage: str) -> bool:
    return has_audit(session, request_id=request_id, stage=stage, status=AuditStatus.SUCCEEDED)


def has_audit(session: Session, *, request_id: str, stage: str, status: AuditStatus) -> bool:
    q = (
        select(AuditLog.id)
        .where(AuditLog.request_id == request_id, AuditLog.stage == stage, AuditLog.status == status)
        .limit(1)
    )
    return session.execute(q).first() is not None


def write_audit(
    session: Session,
    *,
    request_id: str,
    stage: str,
    status: AuditStatus,
    message: str | None = None,
    detail_json: dict | None = None,
) -> None:
    session.add(
        AuditLog(
            request_id=request_id,
            stage=stage,
            status=status,
            message=message,
            detail_json=detail_json,
        )
    )


def latest_audit_detail(session: Session, *, request_id: str, stage: str, status: AuditStatus) -> dict | None:
    """Detail of the newest such row (possibly empty), or None when there is no row."""
    query = (
        select(AuditLog.detail_json)
        .where(AuditLog.request_id == request_id, AuditLog.stage == stage, AuditLog.status == status)
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    row = session.execute(query).first()
    return None if row is None else (row[0] or {})


def successful_audit_detail(session: Session, *, request_id: str, stage: str) -> dict:
    return latest_audit_detail(session, request_id=request_id, stage=stage, status=AuditStatus.SUCCEEDED) or {}
