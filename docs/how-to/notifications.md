# Notifications (Stage 7)

> Stage reference: [stage-7-notifications.md](../stages/stage-7-notifications.md)

When an **event** is committed (temporal voting **or** a finalized visit), the worker creates exactly **one** `notifications` row and dispatches via a configurable channel. Local development uses the **`log`** stub (JSON logged at INFO, no external provider).

Visit notifies include `summary`, `identities`, and `tracks` in the payload — see [Multi-identity visit and video](multi-identity-video.md).

## Flow

1. Stages 4–6 run (fetch, match, vote **or** visit aggregate).
2. On new `events` insert (vote commit or visit finalize), stage **`stage7.notify`** runs.
3. A `notifications` row is written with `status=sent`, `channel=log`, and `provider_message_id` from the stub.
4. Re-processing the same event does not create duplicate notifications (idempotent on `event_id`).

## Configuration

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `NOTIFICATION_CHANNEL` | `log` | Delivery channel (`log` stub implemented; others reserved) |
| `NOTIFICATION_DESTINATION` | `local://log` | Opaque destination string stored on the row |

## Verify

```powershell
.\.venv\Scripts\python -m pytest tests\unit\test_notifications.py -m unit
.\.venv\Scripts\python -m pytest tests\integration\test_stage7_notifications.py -m integration
```

Check logs for `notification dispatched` when the worker commits an event.
