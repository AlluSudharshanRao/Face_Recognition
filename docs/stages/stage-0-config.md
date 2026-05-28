# Stage 0 — Configuration and contracts

## Purpose

Before any service runs, the repo defines **one shared contract** for configuration and the Kafka wire format. Every later stage imports `fr_core` instead of redefining env var names or message fields.

## Gate

| Check | Command |
| ----- | ------- |
| Settings load | `python -m fr_core.config_check` → exit 0 |
| Fail-fast | Remove `DATABASE_URL` from `.env` → exit 1 with validation error |
| No secrets in logs | Summary JSON must not contain passwords or keys |

## Architecture

```mermaid
flowchart LR
  env[".env / .env.local"]
  os["Process environment"]
  settings["AppSettings"]
  services["fr_ingest / fr_worker / alembic"]

  env --> settings
  os --> settings
  settings --> services
```

`DatabaseSettings` is a **subset** used only by Alembic (`DATABASE_URL` alone).

## Key artifacts

| Path | Role |
| ---- | ---- |
| `src/fr_core/settings.py` | `AppSettings`, validators, `redacted_summary()` |
| `src/fr_core/schemas.py` | `FrameIncomingMessage` |
| `src/fr_core/config_check.py` | CLI gate |
| `.env.example` | Documented variable names and safe defaults |

## `AppSettings` behavior

- Loads from `.env`, `.env.local`, then environment (Pydantic Settings).
- **Eager validation** at import/instantiation: missing `DATABASE_URL`, `REDIS_URL`, etc. raise immediately.
- `get_settings()` is `@lru_cache` — one parse per process.
- `AUTH_MODE=required` enforces non-empty `JWT_PUBLIC_KEY_PEM`.

### Example: successful config check

```text
config_check: OK
{
  "app_env": "local",
  "database_url_host": "postgresql://localhost:5432/app",
  "redis_url_host": "redis://localhost:6379/0",
  "kafka_brokers": "localhost:19092",
  ...
}
```

(Userinfo in URLs is stripped in logs.)

## `FrameIncomingMessage`

Canonical JSON after ingestion (see [Kafka frame message](../reference/kafka-frame-message.md)):

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "device_id": "doorbell-01",
  "camera_name": "front",
  "timestamp_ms": 1710000000000,
  "s3_key": "raw/doorbell-01/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg",
  "location": "porch",
  "quality_hints": null
}
```

## Configuration variables (Stage 0 scope)

All variables are listed in [Configuration](../configuration.md). Stage 0 code **defines** the schema; later stages **add** variables (ingest limits, voting, notifications) in the same `AppSettings` class.

## Failure modes

| Situation | Behavior |
| --------- | -------- |
| Missing required env | `ValidationError` at startup |
| Invalid `AUTH_MODE` + missing JWT PEM | `ValueError` from model validator |
| Wrong Python version | Install requires `>=3.11` per `pyproject.toml` |

## Verify

```powershell
.\.venv\Scripts\pip install -e .
copy .env.example .env
.\.venv\Scripts\python -m fr_core.config_check
```

## Tests

- `tests/unit/test_settings.py` — parsing and JWT rules
- `tests/unit/test_schemas.py` — `FrameIncomingMessage` validation
- `tests/unit/test_config_check.py` — CLI exit codes

## Next

[Stage 1 — Local stack](stage-1-local-stack.md)
