# How to add or apply database migrations (Stage 2)

> Stage reference: [stage-2-database.md](../stages/stage-2-database.md)

Stage 2 introduces Alembic for versioned PostgreSQL schema changes. The migration environment reads `DATABASE_URL` from `.env` / `.env.local`, so local development can use the same connection string as application services.

## Prerequisites

- Local stack running: [run-local-stack.md](run-local-stack.md)
- Updated Python environment with Stage 2 dependencies installed:

```powershell
.\.venv\Scripts\pip install -e .
```

## Apply existing migrations

From the repository root:

```powershell
.\.venv\Scripts\python -m alembic upgrade head
```

Check the active revision:

```powershell
.\.venv\Scripts\python -m alembic current
```

Verify the core tables exist:

```powershell
docker compose -f infra/docker-compose.yml exec postgres psql -U app -d app -c "\dt"
```

You should see:

- `identities`
- `events`
- `notifications`
- `audit_log`
- `feedback`
- `alembic_version`

## Create a new migration

1. Update the shared ORM models in `src/fr_core/db/models.py`.
2. Create a new revision:

   ```powershell
   .\.venv\Scripts\python -m alembic revision -m "describe change"
   ```

3. Edit the generated file under `alembic/versions/`.
4. Apply it locally:

   ```powershell
   .\.venv\Scripts\python -m alembic upgrade head
   ```

## Notes

- Keep migrations forward-only in intent even though Alembic supports downgrades; production recovery should prefer backups and explicit fixes over ad hoc rollbacks.
- Shared table and enum definitions live in `src/fr_core/db/models.py` so ingestion, workers, and future services do not drift on column names or status values.
