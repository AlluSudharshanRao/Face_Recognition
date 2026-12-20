"""Makes sure the face model is there, and is the one this project was tested with."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

logger = logging.getLogger("fr_ops.model")

_NAME = "buffalo_l"


class ModelError(Exception):
    pass


def ensure_model(home: Path) -> None:
    """``home`` is the folder of insightface, usually ~/.insightface."""
    folder = home / "models" / _NAME
    if not problems(folder):
        logger.info("the face model is there and correct")
        return
    logger.info("downloading the face model (about 280 MB); it may only be used for non-commercial research")
    from insightface.utils.storage import ensure_available

    ensure_available("models", _NAME, root=str(home))
    if wrong := problems(folder):
        raise ModelError(f"the downloaded face model is not the expected one: {', '.join(wrong)}")


def problems(folder: Path) -> list[str]:
    wrong = []
    for line in (Path(__file__).parent / f"{_NAME}.sha256").read_text().splitlines():
        expected, name = line.split()
        path = folder / name
        if not path.is_file():
            wrong.append(f"{name} is missing")
            continue
        with path.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                wrong.append(f"{name} has the wrong content")
    return wrong
