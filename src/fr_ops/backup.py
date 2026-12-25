"""Encrypted copies of the database, each one proven by restoring it, and bringing one back.

A backup holds the registered people, their face data and the history. Camera photos are not in it:
they are large, and are deleted after FRAME_RETENTION_DAYS anyway.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from sqlalchemy import create_engine, make_url
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from fr_core.db.models import Identity, IdentityStatus
from fr_core.embeddings.erasure import ERASED_NAME, erase_person
from fr_core.embeddings.ledger import read_removals
from fr_core.embeddings.store import deactivate_identity
from fr_ops.vault import UnreadableBackup, decrypt, encrypt

logger = logging.getLogger("fr_ops.backup")

_SUFFIX = ".backup"
_NAME = "face-recognition-%Y%m%dT%H%M%SZ" + _SUFFIX
_LOCK = 0x46524250
_RETRY_SECONDS = 15 * 60
_BINARY = getattr(os, "O_BINARY", 0)  # only exists, and only matters, on Windows


class BackupError(Exception):
    """Something the operator has to know; the text says what to do."""


@dataclass(frozen=True)
class Store:
    """The database, the folder for backups, and the password that protects them."""

    url: URL
    folder: Path
    password: str
    keep_days: int = 30

    def database(self, name: str) -> URL:
        return self.url.set(database=name)

    @property
    def live(self) -> str:
        return str(self.url.database)

    def backups(self) -> list[Path]:
        """Newest first. A file only gets its final name after it was restored successfully."""
        return sorted(self.folder.glob(f"*{_SUFFIX}"), key=written_at, reverse=True)


def store_from_environment(environment: dict[str, str]) -> Store:
    password = environment.get("BACKUP_PASSWORD", "")
    if len(password) < 16:
        raise BackupError("BACKUP_PASSWORD is missing or shorter than 16 characters")
    folder = Path(environment.get("BACKUP_FOLDER", "/backups"))
    if not folder.is_dir():
        raise BackupError(f"the folder for backups does not exist: {folder}")
    keep_days = int(environment.get("BACKUP_KEEP_DAYS", "30"))
    if keep_days < 1:
        raise BackupError("BACKUP_KEEP_DAYS must be at least 1")
    return Store(make_url(environment["DATABASE_URL"]), folder, password, keep_days)


def written_at(path: Path) -> datetime:
    try:
        return datetime.strptime(path.name, _NAME).replace(tzinfo=UTC)
    except ValueError:  # renamed by somebody
        return datetime.fromtimestamp(path.stat().st_mtime, UTC)


def _connect(url: URL) -> psycopg.Connection:
    return psycopg.connect(
        host=url.host, port=url.port or 5432, user=url.username, password=url.password, dbname=url.database,
        connect_timeout=10, autocommit=True,
    )


def _tool_environment(url: URL) -> dict[str, str]:
    """Not as arguments, because every program on the computer can read those."""
    return {
        **os.environ, "PGHOST": str(url.host), "PGPORT": str(url.port or 5432), "PGUSER": str(url.username),
        "PGPASSWORD": str(url.password), "PGDATABASE": str(url.database), "PGCONNECT_TIMEOUT": "10",
    }


@contextmanager
def _only_one(store: Store) -> Iterator[psycopg.Connection]:
    """One backup or restore at a time. Connects to a database that always exists."""
    with _connect(store.database("postgres")) as server:
        if not server.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK,)).fetchone()[0]:
            raise BackupError("another backup or restore is running; try again when it is done")
        yield server


@contextmanager
def _scratch_database(server: psycopg.Connection, name: str) -> Iterator[None]:
    """An empty database that is gone afterwards, unless it was renamed in the meantime."""
    drop = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
    server.execute(drop)  # left behind by a run that was cut off
    server.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    try:
        yield
    finally:
        server.execute(drop)


def _row_counts(connection: psycopg.Connection) -> dict[str, int]:
    tables = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1").fetchall()
    return {
        table: connection.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0]
        for (table,) in tables
    }


# Rows that every new database has: the migrations' version, and the built-in groups (migration 0014).
_BUILT_IN_GROUPS = ["blocked", "vip", "staff"]


def _is_empty(connection: psycopg.Connection) -> bool:
    """Whether nothing was ever saved here, as in a new installation or one whose disk was lost."""
    counts = _row_counts(connection)
    counts.pop("alembic_version", None)
    if counts.get("person_groups"):
        row = connection.execute("SELECT count(*) FROM person_groups WHERE key <> ALL(%s)", (_BUILT_IN_GROUPS,)).fetchone()
        counts["person_groups"] = row[0] if row else 0
    return not any(counts.values())


def _dump(store: Store, target: Path) -> dict[str, int]:
    """Write the encrypted copy; returns the number of rows in every table at that very moment."""
    with _connect(store.url) as live, live.transaction():
        live.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snapshot = live.execute("SELECT pg_export_snapshot()").fetchone()[0]
        counts = _row_counts(live)
        if "alembic_version" not in counts:
            raise BackupError("the database has no tables yet")
        with (
            open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _BINARY, 0o600), "wb") as file,
            subprocess.Popen(
                ["pg_dump", "--format=custom", f"--snapshot={snapshot}"], stdout=subprocess.PIPE,
                env=_tool_environment(store.url),
            ) as tool,
        ):
            encrypt(tool.stdout, file, store.password)
            file.flush()
            os.fsync(file.fileno())
        if tool.returncode:
            raise BackupError(f"pg_dump failed with code {tool.returncode}; the reason is above")
    return counts


def _load(store: Store, source: Path, database: str) -> None:
    """Fill an empty database from a backup. The decrypted data never touches the disk."""
    with source.open("rb") as file:
        pieces = decrypt(file, store.password)
        first = next(pieces)  # a wrong password shows here, before anything is started
        tool = subprocess.Popen(
            ["pg_restore", "--exit-on-error", "--no-owner", f"--dbname={database}"], stdin=subprocess.PIPE,
            env=_tool_environment(store.database(database)),
        )
        try:
            tool.stdin.write(first)
            for piece in pieces:
                tool.stdin.write(piece)
            tool.stdin.close()
        except BrokenPipeError:
            pass  # pg_restore gave up, and has said why
        except BaseException:
            tool.kill()
            tool.wait()
            raise
        if tool.wait():
            raise BackupError(f"pg_restore failed with code {tool.returncode}; the reason is above")


def make_backup(store: Store) -> Path:
    """Write a backup, restore it into a scratch database to prove it, then delete old ones."""
    with _only_one(store) as server:
        with _connect(store.url) as live:
            is_empty = _is_empty(live)
        if is_empty and store.backups():
            # Otherwise "latest" would be a backup of nothing, right after the database was lost.
            raise BackupError("the database is empty although there are backups; restore one of them first")
        target = _write_proven(store, server)
        _delete_old(store, newest=target)
    return target


def _write_proven(store: Store, server: psycopg.Connection) -> Path:
    target = store.folder / datetime.now(UTC).strftime(_NAME)
    unproven = target.with_suffix(".unfinished")
    for leftover in store.folder.glob("*.unfinished"):
        leftover.unlink()
    try:
        counts = _dump(store, unproven)
        check = f"{store.live}_backup_check"
        with _scratch_database(server, check):
            _load(store, unproven, check)
            with _connect(store.database(check)) as copy:
                restored = _row_counts(copy)
        if restored != counts:
            raise BackupError(f"the backup does not hold what the database holds: {restored} instead of {counts}")
        unproven.rename(target)
    finally:
        unproven.unlink(missing_ok=True)
    logger.info("backup written and proven: %s (%d rows)", target.name, sum(counts.values()))
    return target


def _delete_old(store: Store, *, newest: Path) -> None:
    for path in store.backups():
        if path != newest and (datetime.now(UTC) - written_at(path)).days >= store.keep_days:
            path.unlink()
            logger.info("old backup deleted: %s", path.name)


# --- bringing a backup back -------------------------------------------------------------------


def restore(
    store: Store, chosen: str, *, ledger: Path, s3: Any, bucket: str, redis_client: Any, discard_current: bool = False,
) -> Path:
    """Replace the live database by a backup. Until the last step the live one is not touched."""
    source = _find(store, chosen)
    if not ledger.is_file():
        raise BackupError(
            f"{ledger} is missing. It lists the people who were removed, and without it they would come back. "
            "Copy it from where you keep your backups. If nobody was ever removed, create an empty file."
        )
    removals = read_removals(ledger)
    fresh = f"{store.live}_restoring"
    with _only_one(store) as server:
        _refuse_if_in_use(store, server)
        with _scratch_database(server, fresh):
            _load(store, source, fresh)
            _upgrade(store.database(fresh))
            again = _repeat_removals(store.database(fresh), removals, s3=s3, bucket=bucket, redis_client=redis_client)
            logger.info("%d people were removed after this backup; removed them again", again)
            if not discard_current:
                _keep_current(store, server)
            _refuse_if_in_use(store, server)
            _swap(store, server, fresh)
    logger.info("restored %s", source.name)
    return source


def _find(store: Store, chosen: str) -> Path:
    if chosen == "latest":
        if not store.backups():
            raise BackupError(f"there is no backup in {store.folder}")
        return store.backups()[0]
    path = store.folder / Path(chosen).name
    if not path.is_file():
        raise BackupError(f"there is no backup called {path.name}")
    return path


def _exists(server: psycopg.Connection, database: str) -> bool:
    return server.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,)).fetchone() is not None


def _refuse_if_in_use(store: Store, server: psycopg.Connection) -> None:
    users = server.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = %s AND backend_type = 'client backend'", (store.live,),
    ).fetchone()[0]
    if users:
        raise BackupError("the database is in use; stop the API and the worker first")


def _upgrade(url: URL) -> None:
    """A backup can be older than the program."""
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], capture_output=True, text=True,
        env={**os.environ, "DATABASE_URL": url.render_as_string(hide_password=False)},
    )
    if done.returncode:
        raise BackupError(f"the backup does not fit this version of the program: {done.stderr[-800:]}")


def _repeat_removals(
    url: URL, removals: dict[uuid.UUID, bool], *, s3: Any, bucket: str, redis_client: Any,
) -> int:
    engine = create_engine(url)
    repeated = 0
    try:
        for identity_id, erase in removals.items():
            with Session(engine) as session, session.begin():
                before = session.get(Identity, identity_id)
                if before is None:
                    continue  # registered after the backup was written
                is_done = before.status == IdentityStatus.INACTIVE and (not erase or before.display_name == ERASED_NAME)
                if is_done:
                    continue
                deactivate_identity(session, identity_id)
                if erase:
                    erase_person(session, identity_id, s3=s3, bucket=bucket, redis_client=redis_client)
                repeated += 1
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql("ANALYZE")
    finally:
        engine.dispose()
    return repeated


def _keep_current(store: Store, server: psycopg.Connection) -> None:
    """Choosing the wrong backup must not lose anything either."""
    if not _exists(server, store.live):
        return
    with _connect(store.url) as live:
        if _is_empty(live):
            return  # a new installation
    try:
        kept = _write_proven(store, server)
    except Exception as exc:
        raise BackupError(
            "the current database could not be backed up first, so nothing was changed. "
            "Add --discard-current if it is beyond saving."
        ) from exc
    logger.info("what was there before is kept in %s", kept.name)


def _swap(store: Store, server: psycopg.Connection, fresh: str) -> None:
    old = f"{store.live}_replaced"
    rename = sql.SQL("ALTER DATABASE {} RENAME TO {}")
    server.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(old)))
    with server.transaction():  # both or neither
        if _exists(server, store.live):
            server.execute(rename.format(sql.Identifier(store.live), sql.Identifier(old)))
        server.execute(rename.format(sql.Identifier(fresh), sql.Identifier(store.live)))
    server.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(old)))


# --- the service that does it every day -------------------------------------------------------


def serve(store: Store, *, every_hours: float, metrics_port: int, stop: threading.Event) -> None:
    from prometheus_client import Gauge, start_http_server

    done = Gauge("fr_backup_last_success_timestamp_seconds", "When the newest proven backup was written")
    size = Gauge("fr_backup_size_bytes", "Size of the newest backup")
    free = Gauge("fr_disk_free_ratio", "Free part of the disk", ["disk"])
    free.labels("backups").set_function(lambda: _free_ratio(store.folder))
    free.labels("system").set_function(lambda: _free_ratio(Path("/")))
    start_http_server(metrics_port)

    next_try = 0.0
    while True:
        newest = next(iter(store.backups()), None)
        if newest:
            done.set(written_at(newest).timestamp())
            size.set(newest.stat().st_size)
        due = written_at(newest).timestamp() + every_hours * 3600 if newest else 0.0
        if time.time() >= max(due, next_try):
            try:
                make_backup(store)
                next_try = 0.0
                continue
            except (BackupError, UnreadableBackup, OSError, psycopg.Error) as exc:
                next_try = time.time() + _RETRY_SECONDS
                logger.error("backup failed, next try in %d minutes: %s", _RETRY_SECONDS // 60, exc)
        # Short waits, because a long one would not notice that the computer was asleep.
        if stop.wait(min(60.0, max(1.0, max(due, next_try) - time.time()))):
            return


def _free_ratio(path: Path) -> float:
    usage = shutil.disk_usage(path)
    return usage.free / usage.total
