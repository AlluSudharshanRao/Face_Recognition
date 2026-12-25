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
| `20260916_0003` | `embedding_dim_512.py` | Face data 512 numbers wide (InsightFace) |
| `20261218_0004` | `several_photos_per_person.py` | Several reference photos per person |
| `20261218_0005` | `delete_face_data_of_removed_people.py` | Deletes face data of people removed earlier |
| `20261222_0006` | `dashboard_settings.py` | `app_settings` |
| `20261222_0007` | `accounts_access_log_consent_faces.py` | `users`, `user_sessions`, `access_log`, `person_consents`, `event_faces` |
| `20261223_0008` | `vector_indexes.py` | A vector index (HNSW) on `identity_embeddings`; indexes for alerts, cameras and deleting old audit rows. Built without blocking (`CONCURRENTLY`) |
| `20261223_0009` | `event_people.py` | `event_people`, kept up to date by a trigger on `events`, and filled from the events there are |
| `20261223_0010` | `face_fingerprints_and_visit_counts.py` | `event_face_bits` (a 512-bit fingerprint of each face seen, for search by photo) and `event_summary` (what the overview counts of each event), both kept up to date by triggers and filled from the rows there are; drops the vector index on `event_faces` of an earlier 0008 |
| `20261223_0011` | `old_unknown_indexes.py` | Two small indexes of unknown visits and faces only, so that deleting them after `UNKNOWN_RETENTION_DAYS` finds the oldest without reading every visit and face. 3 s with a million visits |
| `20261223_0012` | `warm_up.py` | The extension `pg_prewarm`, with which a starting worker reads what photos need into the database's memory. Skipped with a warning where the database does not allow it |
| `20261224_0013` | `event_face_tracks.py` | `event_faces.track_id`: which person of a visit each kept face belongs to, so search by photo can say when they were on screen |
| `20261224_0014` | `person_groups.py` | `person_groups` and `identity_groups`: groups named on the dashboard, with their alert rules; a person can be in several |
| `20261225_0015` | `event_things.py` | `event_things` (one row a kind at each event, kept by a trigger on `events`), and the values `no_face` and `object_detection` |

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
| `identity_embeddings` | 5+ | pgvector (512-dim default) |
| `events` | 6+ | Committed recognition outcomes |
| `notifications` | 7+ | Delivery audit trail |
| `audit_log` | 4+ | Per-request pipeline trace; deleted after `AUDIT_RETENTION_DAYS` |
| `event_faces` | Dashboard | The faces seen at each event, for search by photo |
| `event_face_bits` | Dashboard | A fingerprint of each of those faces: the photo is compared with all of them, then the closest exactly |
| `event_summary` | Dashboard | Time, unknown faces and people named of each event, for the overview |
| `event_people` | Dashboard | Who was at each event, one row a person; written by the database itself, never by the app |
| `app_settings` | Dashboard | Settings changed on the dashboard, including the rules for animals and things (`thing_alerts`) |
| `person_groups`, `identity_groups` | Dashboard | Groups of people with their alert rules, and who is in which |
| `event_things` | Dashboard | Each kind of thing or animal at each event, for Activity's filter; written by the database itself |
| `users`, `user_sessions` | Dashboard | Accounts, and who is signed in (only a hash of each session) |
| `access_log` | Dashboard | Who viewed or changed what |
| `person_consents` | Dashboard | Consent given or withdrawn, per person; never changed |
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
