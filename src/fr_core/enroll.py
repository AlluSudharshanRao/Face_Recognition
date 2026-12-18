"""CLI to enroll a known identity with a reference face image."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from uuid import UUID

from fr_core.embeddings import get_embedder
from fr_core.embeddings.embedder import FaceNotFoundError
from fr_core.embeddings.quality import PhotoNotUsableError, embed_reference_photo
from fr_core.embeddings.registration import RegistrationConflict, register_face
from fr_core.observability.mlflow_tracking import log_enroll_run
from fr_core.settings import AppSettings
from fr_worker.db import session_scope


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enroll a known identity (Stage 5).")
    parser.add_argument("--name", required=True, help="Display name for the identity")
    parser.add_argument("--image", required=True, type=Path, help="Reference JPEG file")
    parser.add_argument(
        "--separate-person",
        action="store_true",
        help="Register somebody new even if the name or the face is already known",
    )
    args = parser.parse_args(argv)

    if not args.image.is_file():
        print(f"image not found: {args.image}", file=sys.stderr)
        return 1

    settings = AppSettings()
    image_bytes = args.image.read_bytes()
    embedder = get_embedder(settings)

    try:
        vector = embed_reference_photo(embedder, image_bytes)
        with session_scope() as session:
            result = register_face(
                session,
                display_name=args.name,
                vector=vector,
                model_name=embedder.model_name,
                min_similarity=settings.match_min_similarity,
                max_photos=settings.identity_max_photos,
                separate_person=args.separate_person,
            )
    except (FaceNotFoundError, PhotoNotUsableError) as exc:
        print(f"enroll failed: {exc}", file=sys.stderr)
        return 2
    except RegistrationConflict as exc:
        print(f"enroll failed: {exc} (use --separate-person if this is somebody else)", file=sys.stderr)
        return 3
    identity_id = UUID(result["identity_id"])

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
