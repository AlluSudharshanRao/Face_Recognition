"""Environment-driven configuration. Fails fast when required values are missing."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


COMMON_SETTINGS_CONFIG = SettingsConfigDict(
    env_file=(".env", ".env.local"),
    env_file_encoding="utf-8",
    extra="ignore",
)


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
    kafka_topic_frames_incoming: str = Field(
        default="frames.incoming",
        validation_alias="KAFKA_TOPIC_FRAMES_INCOMING",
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

    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")

    @model_validator(mode="after")
    def _jwt_when_required(self) -> AppSettings:
        if self.auth_mode == "required" and not (self.jwt_public_key_pem and self.jwt_public_key_pem.strip()):
            raise ValueError("JWT_PUBLIC_KEY_PEM is required when AUTH_MODE=required")
        return self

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
            "log_level": self.log_level,
        }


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
