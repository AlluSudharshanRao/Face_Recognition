# S3 key layout

Object keys are **deterministic** so local MinIO and cloud S3 use the same convention.

## Raw frames (Stage 3+)

Produced by `fr_ingest.s3_keys.raw_frame_key()`:

```text
raw/{device_slug}/{camera_slug}/{yyyy}/{mm}/{dd}/{request_id}.jpg
```

| Segment | Source |
| ------- | ------ |
| `device_slug` | `device_id` with unsafe chars replaced by `_` (max 80) |
| `camera_slug` | `camera_name` (same rules) |
| date path | UTC date from `timestamp_ms` |
| `request_id` | HTTP correlation id (hex UUID without dashes from middleware) |

**Example:**

```text
raw/doorbell-01/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg
```

**Bucket:** `S3_BUCKET_RAW` (default `frames-raw`).

**Expiry:** the worker sets a lifecycle rule (`fr-delete-old-frames`) on this bucket when it starts, so objects under `raw/` are deleted after `FRAME_RETENTION_DAYS` days (default 30, `0` = never). Other rules of the bucket are left alone. Events keep their `raw_s3_key` after the photo is gone.

## Future buckets (reserved)

| Env variable | Typical use |
| ------------ | ----------- |
| `S3_BUCKET_CROPS` | Face crops after detection |
| `S3_BUCKET_EVENTS` | Event thumbnails |
| `S3_BUCKET_MODELS` | ONNX / model artifacts |

Not written by current worker stages; reserved for production ML pipeline.
