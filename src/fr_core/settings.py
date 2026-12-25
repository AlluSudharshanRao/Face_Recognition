"""Environment-driven configuration. Fails fast when required values are missing."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import unquote, urlsplit

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from fr_core.db.models import DEFAULT_EMBEDDING_DIM, NotificationChannel


COMMON_SETTINGS_CONFIG = SettingsConfigDict(
    env_file=(".env", ".env.local"),
    env_file_encoding="utf-8",
    extra="ignore",
    hide_input_in_errors=True,  # otherwise a refused start writes passwords to the log
)

# Passwords everybody knows: those of infra/docker-compose.yml and common examples.
_KNOWN_PASSWORDS = frozenset({"", "app", "minioadmin", "admin", "postgres", "password", "changeme", "secret"})
_MIN_ADMIN_TOKEN_CHARS = 32


class DatabaseSettings(BaseSettings):
    """Minimal database configuration for tooling like migrations."""

    model_config = COMMON_SETTINGS_CONFIG

    database_url: str = Field(validation_alias="DATABASE_URL")


class AppSettings(DatabaseSettings):
    """Application configuration loaded from the environment.

    Required URLs and credentials are validated eagerly so services fail fast
    instead of partially starting. Use :func:`get_settings` in application code
    to avoid repeated parsing; use :class:`AppSettings` directly in CLIs or
    tests when you need a fresh load per invocation.
    """

    model_config = COMMON_SETTINGS_CONFIG

    app_env: Literal["local", "staging", "prod"] = Field(default="local", validation_alias="APP_ENV")

    redis_url: str = Field(validation_alias="REDIS_URL")
    kafka_brokers: str = Field(validation_alias="KAFKA_BROKERS")
    kafka_username: str | None = Field(default=None, validation_alias="KAFKA_USERNAME")
    kafka_password: str | None = Field(default=None, validation_alias="KAFKA_PASSWORD")
    kafka_tls: bool = Field(
        default=False, validation_alias="KAFKA_TLS", description="Encrypt the connection to the queue.",
    )
    kafka_topic_frames_incoming: str = Field(
        default="frames.incoming",
        validation_alias="KAFKA_TOPIC_FRAMES_INCOMING",
    )

    kafka_topic_frames_failed: str = Field(
        default="frames.failed",
        validation_alias="KAFKA_TOPIC_FRAMES_FAILED",
        description="Messages the worker could not process are copied here, then skipped.",
    )
    worker_retry_seconds: int = Field(
        default=120,
        ge=0,
        le=240,  # stay below Kafka's 5 minute max.poll.interval.ms
        validation_alias="WORKER_RETRY_SECONDS",
        description="How long the worker retries one message during an outage before exiting.",
    )

    s3_endpoint: str = Field(validation_alias="S3_ENDPOINT")
    s3_access_key: str = Field(validation_alias="S3_ACCESS_KEY")
    s3_secret_key: str = Field(validation_alias="S3_SECRET_KEY")
    s3_bucket_raw: str = Field(validation_alias="S3_BUCKET_RAW")
    s3_bucket_crops: str = Field(validation_alias="S3_BUCKET_CROPS")
    s3_bucket_events: str = Field(validation_alias="S3_BUCKET_EVENTS")
    s3_bucket_models: str = Field(validation_alias="S3_BUCKET_MODELS")

    auth_mode: Literal["required", "disabled"] = Field(
        default="required",
        validation_alias="AUTH_MODE",
    )
    jwt_public_key_pem: str | None = Field(default=None, validation_alias="JWT_PUBLIC_KEY_PEM")
    admin_api_token: str | None = Field(
        default=None,
        validation_alias="ADMIN_API_TOKEN",
        description="Shared secret for identity registration APIs (Bearer or X-Admin-Token).",
    )
    dashboard_enabled: bool = Field(
        default=True,
        validation_alias="DASHBOARD_ENABLED",
        description="The page /dashboard for trying out recognition. Everything on it needs ADMIN_API_TOKEN.",
    )
    worker_warm_up: bool = Field(
        default=True,
        validation_alias="WORKER_WARM_UP",
        description="A starting worker reads into the database's memory what the cameras' photos need "
        "(about 0.5 GB with a million visits), so that the first photos do not wait for the disk.",
    )
    live_view_pictures_per_second: float = Field(
        default=3.0,
        gt=0,
        le=50,
        validation_alias="LIVE_VIEW_PICTURES_PER_SECOND",
        description="Pictures a second the live view may have recognised, for all browsers together: each gets "
        "its share. The face model runs in the API for them, beside the workers.",
    )
    live_view_camera_delay_seconds: float = Field(
        default=2.0,
        gt=0,
        le=600,
        validation_alias="LIVE_VIEW_CAMERA_DELAY_SECONDS",
        description="When the cameras' photos wait longer than this, the live view pauses until they are on time.",
    )
    tools_register_enabled: bool | None = Field(
        default=None,
        validation_alias="TOOLS_REGISTER_ENABLED",
        description="Enable GET/POST /tools/register webcam UI. "
        "None = auto (on when AUTH_MODE=disabled, off when required).",
    )

    trusted_hosts: str = Field(
        default="",
        validation_alias="TRUSTED_HOSTS",
        description="Comma-separated host names (a tunnel, for example) under which browsers may use pages "
        "and APIs that need no sign-in. Local names and IP addresses always may.",
    )

    rate_limit_requests: int = Field(
        default=1200,
        ge=0,
        validation_alias="RATE_LIMIT_REQUESTS",
        description="Requests per minute from one network address (0 = no limit).",
    )
    rate_limit_photos: int = Field(
        default=300,
        ge=0,
        validation_alias="RATE_LIMIT_PHOTOS",
        description="Photos per minute from one device; a video counts as its sampled photos (0 = no limit).",
    )
    rate_limit_admin_failures: int = Field(
        default=10,
        ge=0,
        validation_alias="RATE_LIMIT_ADMIN_FAILURES",
        description="Wrong admin tokens per minute from one network address (0 = no limit).",
    )

    log_level: Literal["NOTSET", "DEBUG", "INFO", "WARN", "WARNING", "ERROR", "FATAL", "CRITICAL"] = Field(
        default="INFO", validation_alias="LOG_LEVEL",
    )

    frame_retention_days: int = Field(
        default=30,
        ge=0,
        validation_alias="FRAME_RETENTION_DAYS",
        description="Camera photos are deleted after this many days (0 = never).",
    )

    unknown_retention_days: int = Field(
        default=0,
        ge=0,
        le=3650,
        validation_alias="UNKNOWN_RETENTION_DAYS",
        description="Visits with only unknown people are deleted after this many days, with their photos (0 = never).",
    )

    audit_retention_days: int = Field(
        default=30,
        ge=0,
        le=3650,
        validation_alias="AUDIT_RETENTION_DAYS",
        description="Audit rows (each photo's way through the app) are deleted after this many days, but never "
        "before the photos they lead to (FRAME_RETENTION_DAYS); 0 = never.",
    )

    erasure_ledger_file: str | None = Field(
        default=None,
        validation_alias="ERASURE_LEDGER_FILE",
        description="Removals are also written here, so that restoring a backup can repeat them.",
    )

    ingest_tls_cert_file: str | None = Field(default=None, validation_alias="INGEST_TLS_CERT_FILE")
    ingest_tls_key_file: str | None = Field(default=None, validation_alias="INGEST_TLS_KEY_FILE")

    ingest_max_upload_bytes: int = Field(
        default=5_242_880,
        gt=0,
        validation_alias="INGEST_MAX_UPLOAD_BYTES",
        description="Maximum JPEG upload size in bytes (default 5 MiB).",
    )
    ingest_idempotency_ttl_seconds: int = Field(
        default=86_400,
        gt=0,
        validation_alias="INGEST_IDEMPOTENCY_TTL_SECONDS",
        description="How long duplicate Idempotency-Key responses are cached in Redis.",
    )
    jwt_audience: str | None = Field(default=None, validation_alias="JWT_AUDIENCE")
    jwt_issuer: str | None = Field(default=None, validation_alias="JWT_ISSUER")

    embedding_backend: Literal["deterministic", "insightface"] = Field(
        default="deterministic",
        validation_alias="EMBEDDING_BACKEND",
        description="Embedding provider: deterministic (CI/stub) or insightface (real faces).",
    )
    embedding_dim: int = Field(default=DEFAULT_EMBEDDING_DIM, validation_alias="EMBEDDING_DIM")
    embedding_model_name: str = Field(
        default="deterministic-v1",
        validation_alias="EMBEDDING_MODEL_NAME",
    )
    embedding_insightface_model: str = Field(
        default="buffalo_l",
        validation_alias="EMBEDDING_INSIGHTFACE_MODEL",
        description="InsightFace model pack name (buffalo_l, buffalo_s, …).",
    )
    embedding_threads: int = Field(
        default=0,
        ge=0,
        le=64,
        validation_alias="EMBEDDING_THREADS",
        description="Processor cores the face model may use in this program; 0 = all. On the API, a few (such as 2) "
        "keep the live view, ZIP imports and search by photo from slowing the workers down.",
    )

    embedding_det_size: int = Field(
        default=640,
        ge=32,
        multiple_of=32,  # the detector works on a grid of 32 pixels
        validation_alias="EMBEDDING_DET_SIZE",
        description="InsightFace detector input size (square).",
    )
    match_min_similarity: float = Field(
        default=0.92,
        gt=0,
        le=1,
        validation_alias="MATCH_MIN_SIMILARITY",
        description="Minimum cosine similarity (0–1) to accept a known identity match. "
        "Use ~0.40 for InsightFace; ~0.92 for the deterministic stub.",
    )
    object_detection: Literal["auto", "off", "yolox", "deterministic"] = Field(
        default="auto",
        validation_alias="OBJECT_DETECTION",
        description="Looking for animals, vehicles, things people carry and people whose face is not seen: auto "
        "(the model when the face model is real and the file is there, the stand-in with the stand-in face model), "
        "off, yolox (the file must be there) or deterministic (tests).",
    )
    object_model_path: str = Field(
        default="",
        validation_alias="OBJECT_MODEL_PATH",
        description="The YOLOX-s file; empty = models/yolox_s/yolox_s.onnx beside the face model "
        "(python -m fr_ops model downloads it there).",
    )
    object_detection_size: int = Field(
        default=640,
        ge=320,
        le=1280,
        multiple_of=32,
        validation_alias="OBJECT_DETECTION_SIZE",
        description="Size of the square the photo is scaled to for finding things.",
    )
    object_min_confidence: float = Field(
        default=0.5,
        gt=0,
        lt=1,
        validation_alias="OBJECT_MIN_CONFIDENCE",
        description="How sure the model must be (0–1) that something is there.",
    )
    object_min_frames: int = Field(
        default=2,
        gt=0,
        validation_alias="OBJECT_MIN_FRAMES",
        description="Photos without a visit: in how many photos within VOTE_WINDOW_SECONDS a kind must be seen "
        "before it is reported (at most VOTE_WINDOW_SIZE).",
    )
    object_quiet_seconds: int = Field(
        default=300,
        gt=0,
        validation_alias="OBJECT_QUIET_SECONDS",
        description="Photos without a visit: a kind is reported again only after not being seen for this long, "
        "so that a dog asleep at the door is one visit.",
    )
    embed_max_faces_per_frame: int = Field(
        default=20,
        gt=0,
        validation_alias="EMBED_MAX_FACES_PER_FRAME",
        description="Max faces to match per JPEG, largest first; a warning is logged if more are found.",
    )
    identity_max_photos: int = Field(
        default=10,
        gt=0,
        validation_alias="IDENTITY_MAX_PHOTOS",
        description="Reference photos kept per person and embedding model.",
    )
    visit_max_frames: int = Field(
        default=300,
        gt=0,
        validation_alias="VISIT_MAX_FRAMES",
        description="Close a visit after this many frames; later frames start the next one.",
    )
    visit_min_matches: int = Field(
        default=2,
        gt=0,
        validation_alias="VISIT_MIN_MATCHES",
        description="Frames in which somebody must be recognised before a visit is put in their name.",
    )
    visit_idle_timeout_seconds: int = Field(
        default=60,
        gt=0,
        validation_alias="VISIT_IDLE_TIMEOUT_SECONDS",
        description="Finalize a visit when no frame has arrived for this long (visit_end never sent).",
    )
    visit_redis_ttl_seconds: int = Field(
        default=300,
        gt=0,
        validation_alias="VISIT_REDIS_TTL_SECONDS",
        description="How long a finalized visit is remembered in Redis so late frames are ignored.",
    )
    video_sample_fps: float = Field(
        default=2.0,
        gt=0,
        validation_alias="VIDEO_SAMPLE_FPS",
        description="Target FPS when sampling JPEGs from an uploaded video clip.",
    )
    video_max_frames: int = Field(
        default=240,
        gt=0,
        validation_alias="VIDEO_MAX_FRAMES",
        description="Max frames from one video; longer clips are sampled less often, never cut short.",
    )
    video_max_upload_bytes: int = Field(
        default=52_428_800,
        gt=0,
        validation_alias="VIDEO_MAX_UPLOAD_BYTES",
        description="Max uploaded video size (default 50 MiB).",
    )
    visit_track_iou_threshold: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        validation_alias="VISIT_TRACK_IOU_THRESHOLD",
        description="Min bbox IoU to link a face to an existing visit track.",
    )
    visit_track_emb_threshold: float = Field(
        default=0.40,
        ge=0.0,
        le=1.0,
        validation_alias="VISIT_TRACK_EMB_THRESHOLD",
        description="Min embedding cosine to link a face to an existing visit track.",
    )

    vote_window_size: int = Field(default=5, gt=0, validation_alias="VOTE_WINDOW_SIZE")
    vote_window_seconds: int = Field(default=30, gt=0, validation_alias="VOTE_WINDOW_SECONDS")
    vote_min_matches: int = Field(default=3, gt=0, validation_alias="VOTE_MIN_MATCHES")
    event_cooldown_seconds: int = Field(default=60, gt=0, validation_alias="EVENT_COOLDOWN_SECONDS")

    notification_channel: NotificationChannel = Field(
        default=NotificationChannel.LOG,
        validation_alias="NOTIFICATION_CHANNEL",
    )
    notification_destination: str = Field(
        default="local://log",
        validation_alias="NOTIFICATION_DESTINATION",
    )

    metrics_enabled: bool = Field(default=True, validation_alias="METRICS_ENABLED")
    worker_metrics_port: int = Field(default=9101, ge=1, le=65535, validation_alias="WORKER_METRICS_PORT")

    mlflow_enabled: bool = Field(default=False, validation_alias="MLFLOW_ENABLED")
    mlflow_tracking_uri: str = Field(
        default="http://localhost:5000",
        validation_alias="MLFLOW_TRACKING_URI",
    )
    mlflow_experiment_name: str = Field(
        default="face-recognition",
        validation_alias="MLFLOW_EXPERIMENT_NAME",
    )
    mlflow_s3_endpoint_url: str | None = Field(
        default=None,
        validation_alias="MLFLOW_S3_ENDPOINT_URL",
        description="S3 endpoint for MLflow artifacts; defaults to S3_ENDPOINT.",
    )
    mlflow_log_matches: bool = Field(
        default=False,
        validation_alias="MLFLOW_LOG_MATCHES",
        description="Log each match as an MLflow run (verbose; off by default).",
    )

    @field_validator(
        "database_url", "redis_url", "kafka_brokers", "s3_endpoint", "s3_access_key", "s3_secret_key",
        "s3_bucket_raw", "s3_bucket_crops", "s3_bucket_events", "s3_bucket_models",
        "kafka_topic_frames_incoming", "kafka_topic_frames_failed",
    )
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("trusted_hosts")
    @classmethod
    def _host_names_only(cls, value: str) -> str:
        for name in value.split(","):
            if set(name) & set("/:*"):
                raise ValueError(f"{name.strip()!r} must be a plain host name, without scheme, port or wildcard")
        return value

    @field_validator("embedding_backend", mode="before")
    @classmethod
    def _lower_case(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_case(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("notification_channel", mode="before")
    @classmethod
    def _coerce_notification_channel(cls, value: object) -> object:
        if isinstance(value, str):
            return NotificationChannel(value.lower())
        return value

    @model_validator(mode="after")
    def _jwt_when_required(self) -> AppSettings:
        if self.auth_mode == "required" and not (self.jwt_public_key_pem and self.jwt_public_key_pem.strip()):
            raise ValueError("JWT_PUBLIC_KEY_PEM is required when AUTH_MODE=required")
        if self.auth_mode == "required":
            # Environment variables often carry line breaks as a backslash and an n.
            self.jwt_public_key_pem = self.jwt_public_key_pem.replace("\\n", "\n")
            try:
                key = load_pem_public_key(self.jwt_public_key_pem.strip().encode())
            except ValueError as exc:
                raise ValueError("JWT_PUBLIC_KEY_PEM is not a valid PEM public key") from exc
            if not isinstance(key, RSAPublicKey):
                raise ValueError("JWT_PUBLIC_KEY_PEM must be an RSA key (tokens are RS256)")
        return self

    @model_validator(mode="after")
    def _settings_fit_together(self) -> AppSettings:
        """Refuse combinations that start without an error but can never work."""
        if self.object_min_frames > self.vote_window_size:
            raise ValueError(
                f"OBJECT_MIN_FRAMES ({self.object_min_frames}) is more than VOTE_WINDOW_SIZE "
                f"({self.vote_window_size}) can hold, so nothing would ever be reported"
            )
        if self.vote_min_matches > self.vote_window_size:
            raise ValueError(
                f"VOTE_MIN_MATCHES ({self.vote_min_matches}) is more than VOTE_WINDOW_SIZE "
                f"({self.vote_window_size}) can hold, so nobody would ever be reported"
            )
        if self.embedding_dim != DEFAULT_EMBEDDING_DIM:
            raise ValueError(f"EMBEDDING_DIM={DEFAULT_EMBEDDING_DIM} is the only size the database can store")
        if self.kafka_topic_frames_failed == self.kafka_topic_frames_incoming:
            raise ValueError("KAFKA_TOPIC_FRAMES_FAILED must differ from KAFKA_TOPIC_FRAMES_INCOMING")
        if bool(self.kafka_username) != bool(self.kafka_password):
            raise ValueError("KAFKA_USERNAME and KAFKA_PASSWORD are only useful together")
        if bool(self.ingest_tls_cert_file) != bool(self.ingest_tls_key_file):
            raise ValueError("INGEST_TLS_CERT_FILE and INGEST_TLS_KEY_FILE are only useful together")
        if self.notification_channel != NotificationChannel.LOG:
            raise ValueError(f"NOTIFICATION_CHANNEL={self.notification_channel.value} is not available yet; use log")
        return self

    @model_validator(mode="after")
    def _safe_for_production(self) -> AppSettings:
        if self.app_env == "prod" and (problems := self.production_problems()):
            raise ValueError("APP_ENV=prod refuses to start with unsafe settings: " + "; ".join(problems))
        return self

    def production_problems(self) -> list[str]:
        """What makes these settings unsafe for real use. Never contains a password itself."""
        token = (self.admin_api_token or "").strip()
        checks = [
            (self.auth_mode == "disabled", "AUTH_MODE=disabled lets anybody send photos and read results"),
            (bool(token) and len(token) < _MIN_ADMIN_TOKEN_CHARS,
             f"ADMIN_API_TOKEN is the published example or shorter than {_MIN_ADMIN_TOKEN_CHARS} characters"),
            (self.is_tools_register_enabled(), "TOOLS_REGISTER_ENABLED lets anybody register faces without sign-in"),
            (_has_known_password(self.database_url), "DATABASE_URL has no password or a well-known one"),
            (_has_known_password(self.redis_url), "REDIS_URL has no password or a well-known one"),
            (self.s3_secret_key.strip().lower() in _KNOWN_PASSWORDS, "S3_SECRET_KEY is a well-known password"),
            ((self.kafka_password or "").strip().lower() in _KNOWN_PASSWORDS,
             "KAFKA_PASSWORD is missing or well-known, so anybody who reaches the queue can read and add photos"),
            (self.embedding_backend == "deterministic",
             "EMBEDDING_BACKEND=deterministic is a stand-in for tests that recognises nobody"),
        ]
        return [problem for is_unsafe, problem in checks if is_unsafe]

    def trusted_host_names(self) -> set[str]:
        return {name.strip().lower() for name in self.trusted_hosts.split(",") if name.strip()}

    def is_tools_register_enabled(self) -> bool:
        """Webcam register UI: explicit flag, else only when AUTH_MODE=disabled."""
        if self.tools_register_enabled is not None:
            return self.tools_register_enabled
        return self.auth_mode == "disabled"

    def redacted_summary(self) -> dict[str, str]:
        """Safe fields for startup logs (no secrets)."""
        return {
            "app_env": self.app_env,
            "database_url_host": _host_only(self.database_url),
            "redis_url_host": _host_only(self.redis_url),
            "kafka_brokers": self.kafka_brokers,
            "kafka_topic_frames_incoming": self.kafka_topic_frames_incoming,
            "s3_endpoint": self.s3_endpoint,
            "s3_bucket_raw": self.s3_bucket_raw,
            "auth_mode": self.auth_mode,
            "tools_register_enabled": str(self.is_tools_register_enabled()),
            "dashboard_enabled": str(self.dashboard_enabled),
            "worker_warm_up": str(self.worker_warm_up),
            "live_view_pictures_per_second": str(self.live_view_pictures_per_second),
            "live_view_camera_delay_seconds": str(self.live_view_camera_delay_seconds),
            "trusted_hosts": self.trusted_hosts,
            "https": str(bool(self.ingest_tls_cert_file)),
            "kafka_sign_in": str(bool(self.kafka_username)),
            "kafka_tls": str(self.kafka_tls),
            "erasure_ledger_file": self.erasure_ledger_file or "",
            "log_level": self.log_level,
            "frame_retention_days": str(self.frame_retention_days),
            "unknown_retention_days": str(self.unknown_retention_days),
            "audit_retention_days": str(self.audit_retention_days),
            "rate_limit_requests": str(self.rate_limit_requests),
            "rate_limit_photos": str(self.rate_limit_photos),
            "rate_limit_admin_failures": str(self.rate_limit_admin_failures),
            "ingest_max_upload_bytes": str(self.ingest_max_upload_bytes),
            "ingest_idempotency_ttl_seconds": str(self.ingest_idempotency_ttl_seconds),
            "embedding_backend": self.embedding_backend,
            "embedding_model_name": self.embedding_model_name,
            "embedding_dim": str(self.embedding_dim),
            "embedding_threads": str(self.embedding_threads),
            "embed_max_faces_per_frame": str(self.embed_max_faces_per_frame),
            "object_detection": self.object_detection,
            "object_min_confidence": str(self.object_min_confidence),
            "object_min_frames": str(self.object_min_frames),
            "object_quiet_seconds": str(self.object_quiet_seconds),
            "match_min_similarity": str(self.match_min_similarity),
            "visit_max_frames": str(self.visit_max_frames),
            "video_sample_fps": str(self.video_sample_fps),
            "video_max_frames": str(self.video_max_frames),
            "vote_window_size": str(self.vote_window_size),
            "vote_min_matches": str(self.vote_min_matches),
            "event_cooldown_seconds": str(self.event_cooldown_seconds),
            "notification_channel": self.notification_channel.value,
            "notification_destination": self.notification_destination,
            "metrics_enabled": str(self.metrics_enabled),
            "worker_metrics_port": str(self.worker_metrics_port),
            "mlflow_enabled": str(self.mlflow_enabled),
            "mlflow_tracking_uri": self.mlflow_tracking_uri,
        }


def _has_known_password(url: str) -> bool:
    try:
        password = urlsplit(url).password
    except ValueError:
        return False  # not readable here; connecting will say what is wrong with it
    return unquote(password or "").strip().lower() in _KNOWN_PASSWORDS


def _host_only(url: str) -> str:
    """Best-effort mask userinfo in URLs for logs."""
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        hostpart = rest.split("@", 1)[-1]
        return f"{scheme}://{hostpart}"
    return url


@lru_cache
def get_settings() -> AppSettings:
    """Return process-wide settings (cached)."""
    return AppSettings()
