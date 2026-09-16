# Stage 2 — Database schema and migrations

## Purpose

Provide a **versioned PostgreSQL schema** shared by ingestion, worker, and future services. Alembic applies changes; SQLAlchemy ORM models in `fr_core` keep application code aligned with the database.

## Gate

| Check | Command |
| ----- | ------- |
| Migrate from empty DB | `alembic upgrade head` succeeds |
| At head | `alembic current` shows `(head)` |
| Core tables | `\dt` includes `identities`, `events`, `notifications`, `audit_log`, `feedback` |

Stage 5 adds `identity_embeddings` (revision `20260527_0002`).

## Entity relationship (logical)

```mermaid
erDiagram
  identities ||--o{ identity_embeddings : has
  identities ||--o{ events : matched_in
  events ||--o{ notifications : triggers
  events ||--o{ audit_log : optional_link
  events ||--o{ feedback : receives
  identities ||--o{ feedback : about

  identities {
    uuid id PK
    string display_name
    enum status
  }
  identity_embeddings {
    uuid id PK
    uuid identity_id FK
    vector embedding
    string model_name
  }
  events {
    uuid id PK
    string request_id UK
    enum recognition_status
    uuid matched_identity_id FK
  }
  notifications {
    uuid id PK
    uuid event_id FK
    enum channel
    enum status
  }
  audit_log {
    int id PK
    string request_id
    string stage
    enum status
  }
```

## Migrations

| Revision | File | Adds |
| -------- | ---- | ---- |
| `20260514_0001` | `stage2_initial_schema.py` | Core tables + Postgres enums |
| `20260527_0002` | `stage5_identity_embeddings.py` | `identity_embeddings` + `vector` extension |

```powershell
.\.venv\Scripts\python -m alembic upgrade head
.\.venv\Scripts\python -m alembic history
```

## ORM conventions

- Enums map to Postgres enums via `_pg_enum()` — stores **values** (`active`, `succeeded`), not Python member names.
- `src/fr_core/db/metadata.py` — consistent index and constraint naming for Alembic autogenerate.

### Table summary

| Table | Used from stage | Purpose |
| ----- | --------------- | ------- |
| `identities` | 5+ | Enrolled people |
| `identity_embeddings` | 5+ | pgvector (128-dim default) |
| `events` | 6+ | Committed recognition outcomes |
| `notifications` | 7+ | Delivery audit trail |
| `audit_log` | 4+ | Per-request pipeline trace |
| `feedback` | — | Human labels (schema only; see [feedback/retraining plan](../future/feedback-and-retraining.md)) |

## Example: inspect after migrate

```sql
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';

SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public' ORDER BY 1;
```

## Sequence: migration apply

```mermaid
sequenceDiagram
  participant Dev as Developer
  participant Alembic as alembic CLI
  participant PG as PostgreSQL

  Dev->>Alembic: upgrade head
  Alembic->>PG: CREATE TYPE / CREATE TABLE
  Alembic-->>Dev: revision at head
```

## Failure modes

| Situation | Mitigation |
| --------- | ---------- |
| `DATABASE_URL` wrong | Match Compose credentials `app/app` |
| Enum already exists | `checkfirst=True` in migrations; don't hand-edit DB |
| Drift between ORM and DB | Add new Alembic revision; never edit applied revision in place |

How-to: [Add database migration](../how-to/add-database-migration.md)

## Tests

- `tests/integration/test_stage2_migrations.py`

## Next

[Stage 3 — Ingestion](stage-3-ingestion.md)
