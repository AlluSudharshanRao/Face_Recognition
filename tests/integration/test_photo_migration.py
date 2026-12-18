"""The several-photos migration keeps every photo in both directions."""

from __future__ import annotations

import os
import sys
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from fr_core.settings import get_settings
from tests.conftest import run_cmd


@pytest.mark.integration
def test_photos_survive_downgrade_and_upgrade(repo_root: str) -> None:
    url = make_url(get_settings().database_url)
    name = f"pytest_migration_{uuid.uuid4().hex[:8]}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE DATABASE {name}"))
    scratch = url.set(database=name)
    engine = create_engine(scratch)
    env = {**os.environ, "DATABASE_URL": scratch.render_as_string(hide_password=False)}

    def alembic(*args: str) -> None:
        result = run_cmd([sys.executable, "-m", "alembic", *args], cwd=repo_root, env=env)
        assert result.returncode == 0, result.stderr

    def photo(conn, person: str, position: int, day: int) -> None:
        vector = [1.0 if i == position else 0.0 for i in range(512)]
        conn.execute(
            text(
                "INSERT INTO identity_embeddings (id, identity_id, model_name, embedding, created_at) "
                "VALUES (:id, :person, 'm', CAST(:v AS vector), make_timestamptz(2026, 1, :day, 0, 0, 0))"
            ),
            {"id": uuid.uuid4(), "person": person, "v": str(vector), "day": day},
        )

    def photos() -> list:
        with engine.connect() as conn:
            return conn.execute(
                text("SELECT identity_id, embedding::text, created_at FROM identity_embeddings ORDER BY 1, 3")
            ).all()

    try:
        alembic("upgrade", "20260916_0003")
        people = [str(uuid.uuid4()) for _ in range(2)]
        with engine.begin() as conn:
            for person in people:
                conn.execute(text("INSERT INTO identities (id, display_name, status) VALUES (:id, 'x', 'active')"), {"id": person})
                photo(conn, person, 0, 1)
        original = photos()
        alembic("upgrade", "head")
        assert photos() == original
        with engine.begin() as conn:
            photo(conn, people[0], 1, 2)
            photo(conn, people[0], 2, 3)
        everything = photos()
        assert len(everything) == 4

        alembic("downgrade", "20260916_0003")
        kept = photos()
        assert len(kept) == 2 and set(kept) <= set(everything)
        assert max(r.created_at for r in everything) in {r.created_at for r in kept}
        alembic("upgrade", "head")
        assert photos() == everything

        # People removed by an older version lose their face data, nobody else does.
        with engine.begin() as conn:
            removed = str(uuid.uuid4())
            conn.execute(text("INSERT INTO identities (id, display_name, status) VALUES (:id, 'y', 'inactive')"), {"id": removed})
            photo(conn, removed, 3, 1)
        alembic("downgrade", "20261218_0004")
        assert len(photos()) == len(everything) + 1
        alembic("upgrade", "head")
        assert photos() == everything
        # The models describe the same table as the migrations (audit_log.id differs, harmlessly).
        check = run_cmd([sys.executable, "-m", "alembic", "check"], cwd=repo_root, env=env)
        assert "upgrade operations" in check.stdout and "identity_embeddings" not in check.stdout
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        admin.dispose()
