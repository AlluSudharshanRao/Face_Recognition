"""MLflow experiment tracking (optional; uses MinIO for artifacts)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.mlflow")


def mlflow_enabled(settings: AppSettings) -> bool:
    return settings.mlflow_enabled


def _configure_mlflow_env(settings: AppSettings) -> None:
    os.environ.setdefault("MLFLOW_TRACKING_URI", settings.mlflow_tracking_uri)
    endpoint = settings.mlflow_s3_endpoint_url or settings.s3_endpoint
    os.environ.setdefault("MLFLOW_S3_ENDPOINT_URL", endpoint)
    os.environ.setdefault("AWS_ACCESS_KEY_ID", settings.s3_access_key)
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", settings.s3_secret_key)
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")


def log_enroll_run(
    *,
    settings: AppSettings,
    display_name: str,
    image_path: Path,
    identity_id: UUID,
    image_bytes: int,
) -> None:
    """Log enrollment as an MLflow run (parameters + optional artifact)."""
    if not mlflow_enabled(settings):
        return
    try:
        import mlflow

        _configure_mlflow_env(settings)
        mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
        mlflow.set_experiment(settings.mlflow_experiment_name)

        with mlflow.start_run(run_name=f"enroll-{display_name}"):
            mlflow.log_param("display_name", display_name)
            mlflow.log_param("identity_id", str(identity_id))
            mlflow.log_param("embedding_model", settings.embedding_model_name)
            mlflow.log_param("embedding_dim", settings.embedding_dim)
            mlflow.log_metric("reference_image_bytes", float(image_bytes))
            mlflow.log_artifact(str(image_path))
    except Exception:
        logger.warning("MLflow enroll logging failed", exc_info=True)


def log_match_metrics(
    *,
    settings: AppSettings,
    request_id: str,
    matched: bool,
    similarity: float | None,
    identity_id: UUID | None,
) -> None:
    """Optional per-frame match logging (disabled unless MLFLOW_LOG_MATCHES=true)."""
    if not mlflow_enabled(settings) or not settings.mlflow_log_matches:
        return
    try:
        import mlflow

        _configure_mlflow_env(settings)
        mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
        mlflow.set_experiment(settings.mlflow_experiment_name)

        with mlflow.start_run(run_name=f"match-{request_id[:12]}"):
            mlflow.log_param("request_id", request_id)
            mlflow.log_param("matched", str(matched))
            if identity_id:
                mlflow.log_param("identity_id", str(identity_id))
            if similarity is not None:
                mlflow.log_metric("similarity", similarity)
    except Exception:
        logger.debug("MLflow match logging failed", exc_info=True)
