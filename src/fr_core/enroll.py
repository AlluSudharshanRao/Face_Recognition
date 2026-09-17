"""CLI to enroll a known identity with a reference face image."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fr_core.embeddings import enroll_identity, get_embedder
from fr_core.embeddings.embedder import FaceNotFoundError
from fr_core.observability.mlflow_tracking import log_enroll_run
from fr_core.settings import AppSettings
from fr_worker.db import session_scope


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enroll a known identity (Stage 5).")
    parser.add_argument("--name", required=True, help="Display name for the identity")
    parser.add_argument("--image", required=True, type=Path, help="Reference JPEG file")
    args = parser.parse_args(argv)

    if not args.image.is_file():
        print(f"image not found: {args.image}", file=sys.stderr)
        return 1

    settings = AppSettings()
    image_bytes = args.image.read_bytes()
    embedder = get_embedder(settings)

    try:
        with session_scope() as session:
            identity_id = enroll_identity(
                session,
                display_name=args.name,
                image_bytes=image_bytes,
                embedder=embedder,
                model_name=settings.embedding_model_name,
            )
    except FaceNotFoundError as exc:
        print(f"enroll failed: {exc}", file=sys.stderr)
        return 2

    log_enroll_run(
        settings=settings,
        display_name=args.name,
        image_path=args.image,
        identity_id=identity_id,
        image_bytes=len(image_bytes),
    )
    print(str(identity_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
