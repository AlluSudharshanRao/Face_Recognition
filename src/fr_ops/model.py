"""Makes sure the face model and the model for things are there, and are the ones this project was tested with."""

from __future__ import annotations

import hashlib
import logging
import shutil
import urllib.request
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger("fr_ops.model")

_NAME = "buffalo_l"

# YOLOX-s, for animals, vehicles and things people carry (Megvii, Apache 2.0): see fr_core.detection.
_THINGS_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx"
_THINGS_SHA256 = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"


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


def _download(url: str, target: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as answer, target.open("wb") as file:
        shutil.copyfileobj(answer, file)


def _digest(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def ensure_object_model(home: Path, *, download: Callable[[str, Path], None] = _download) -> None:
    """The model for things and animals, beside the face model in ``home`` (usually ~/.insightface)."""
    path = home / "models" / "yolox_s" / "yolox_s.onnx"
    if _digest(path) == _THINGS_SHA256:
        logger.info("the model for things and animals is there and correct")
        return
    logger.info("downloading the model for things and animals (34 MB, Apache 2.0 licence)")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    try:
        download(_THINGS_URL, partial)
        if _digest(partial) != _THINGS_SHA256:
            raise ModelError("the downloaded model for things and animals is not the expected one")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
