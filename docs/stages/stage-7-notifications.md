# Stage 7 — Notifications

## Purpose

When Stage 6 commits a **new** `events` row, notify the homeowner (or downstream automation). Stage 7 persists a **`notifications`** record and dispatches through a pluggable channel. Locally we use the **`log`** stub — structured JSON at INFO — instead of FCM/APNs/SMS.

## Gate

| Check | Evidence |
| ----- | -------- |
| One row per event | `COUNT(notifications)` = `COUNT(events)` for test device after first commit |
| Idempotent | Re-processing same event does not insert second notification |
| Audit | `stage7.notify` → `succeeded` on consensus frame |

## Architecture

```mermaid
flowchart LR
  event[New events row] --> persist[persist_and_dispatch_notification]
  persist --> dispatch[LogNotificationDispatcher]
  persist --> pg[(notifications)]
  dispatch --> logs[Application logs]
```

## Sequence

```mermaid
sequenceDiagram
  participant W as fr_worker
  participant PG as PostgreSQL
  participant D as LogNotificationDispatcher

  Note over W: Only when event_created=true
  W->>PG: stage7.notify STARTED
  W->>PG: SELECT notification by event_id
  alt already exists
    W->>PG: audit skipped
  else
    W->>PG: load Event
    W->>D: dispatch(payload)
    D-->>W: provider_message_id log-...
    W->>PG: INSERT notifications status=sent
    W->>PG: stage7.notify SUCCEEDED
  end
```

## Notification payload (example)

Stored in `notifications.payload_json` and logged:

```json
{
  "event_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "device_id": "doorbell-01",
  "camera_name": "front",
  "recognition_status": "matched",
  "matched_identity_id": "550e8400-e29b-41d4-a716-446655440000",
  "confidence": 0.9567,
  "observed_at": "2024-03-09T12:00:00+00:00",
  "raw_s3_key": "raw/doorbell-01/front/2024/03/09/a1b2c3d4.jpg",
  "location": "porch"
}
```

## `notifications` row (example)

| Column | Example |
| ------ | ------- |
| `channel` | `log` |
| `destination` | `local://log` |
| `status` | `sent` |
| `provider_message_id` | `log-a1b2c3d4...` |
| `sent_at` | UTC timestamp |

```sql
SELECT n.channel, n.status, n.provider_message_id, e.request_id
FROM notifications n
JOIN events e ON e.id = n.event_id
ORDER BY n.created_at DESC
LIMIT 5;
```

## Things and animals

Whether an event is sent depends on its people and on its things: it is sent if any of them asks for it. Each category of thing, or one kind on its own, has its pop-up, sound and send rules (*Settings → Animals and things* on the dashboard). The payload then has `things` (the kinds not ignored) and `alerted_by_things` (those whose rules said send). An event with no people and no things is sent, as before. See [the rules](../how-to/things-and-animals.md#rules-watch-keep-or-ignore).

## Configuration

| Variable | Default | Notes |
| -------- | ------- | ----- |
| `NOTIFICATION_CHANNEL` | `log` | Only `log` implemented |
| `NOTIFICATION_DESTINATION` | `local://log` | Opaque string on row |

Future channels (`push`, `sms`, `webhook`) exist as enums in DB but `build_dispatcher()` raises until implemented.

## Log output

Search worker logs for:

```text
notification dispatched
```

`extra` fields include `destination`, `provider_message_id`, and JSON `payload`.

## Failure modes

| Situation | Behavior |
| --------- | -------- |
| Event insert failed earlier | Notify never runs |
| Duplicate worker delivery | `notification_exists_for_event` → skip insert |
| Cooldown suppresses event | No notification (no new event) |

How-to: [Notifications](../how-to/notifications.md)

## Tests

- `tests/unit/test_notifications.py` (dispatcher)
- `tests/integration/test_stage7_notifications.py`

## Future (Stage 9+)

- Real push/SMS providers behind `NotificationDispatcher`
- Retry / `failed` status + dead letter
- Link to mobile deep links in payload

## Pipeline complete

See [Full pipeline sequence](../reference/full-pipeline-sequence.md) for Stages 0–8 together.
