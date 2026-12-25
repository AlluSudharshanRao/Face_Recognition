"""Finding animals, vehicles, things people carry, and people whose face cannot be seen.

The model is YOLOX-s (Megvii, Apache 2.0), as an ONNX file run by onnxruntime, like the face model.
It is not part of the program: ``python -m fr_ops model`` downloads it and checks that it is the one
this project was tested with.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from fr_core.detection.kinds import BY_KEY, KINDS, PERSON
from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.detection")

MODEL_FILE = "yolox_s.onnx"
MODEL_NAME = "yolox-s"
_STRIDES = (8, 16, 32)
_PAD = 114  # the grey YOLOX pads with
_SAME_THING_OVERLAP = 0.45  # boxes of one kind that overlap more are one thing
# Boxes of one category this much on top of each other are one thing the model was unsure about, such as a
# truck also taken for a car, or a dog for a cat: the surer is kept.
_ONE_THING_TWO_NAMES = 0.7


def default_model_path() -> Path:
    """Beside the face model, so that the same folder holds both (``MODEL_DIR`` in production)."""
    return Path.home() / ".insightface" / "models" / "yolox_s" / MODEL_FILE


@dataclass(frozen=True)
class Thing:
    kind: str  # "dog"
    category: str  # "animal"
    confidence: float
    bbox: list[float]  # x1, y1, x2, y2 in pixels of the photo

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "confidence": round(self.confidence, 3), "bbox": [round(v, 1) for v in self.bbox]}


class ObjectDetector(Protocol):
    @property
    def model_name(self) -> str:
        ...

    def detect(self, image_bytes: bytes) -> list[Thing]:
        """The things in a photo, the surest first."""
        ...


class YoloxDetector:
    def __init__(self, path: Path, *, size: int = 640, min_confidence: float = 0.5, threads: int = 0) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        if threads:
            options.intra_op_num_threads = threads
        self._session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self._input = self._session.get_inputs()[0].name
        self._size = size
        self._min_confidence = min_confidence

    @property
    def model_name(self) -> str:
        return MODEL_NAME

    def detect(self, image_bytes: bytes) -> list[Thing]:
        import cv2
        import numpy as np

        image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return []
        tensor, ratio = letterbox(image, self._size)
        output = self._session.run(None, {self._input: tensor})[0][0]
        return decode(output, size=self._size, ratio=ratio, min_confidence=self._min_confidence,
                      width=image.shape[1], height=image.shape[0])


def letterbox(image: Any, size: int) -> tuple[Any, float]:
    """The photo scaled to fit a square, top left, the rest grey; YOLOX takes BGR values of 0–255."""
    import cv2
    import numpy as np

    ratio = min(size / image.shape[0], size / image.shape[1])
    scaled = cv2.resize(image, (round(image.shape[1] * ratio), round(image.shape[0] * ratio)),
                        interpolation=cv2.INTER_LINEAR)
    square = np.full((size, size, 3), _PAD, dtype=np.uint8)
    square[: scaled.shape[0], : scaled.shape[1]] = scaled
    return square.transpose(2, 0, 1)[None].astype(np.float32), ratio


@lru_cache(maxsize=4)
def _grid(size: int) -> tuple[Any, Any]:
    import numpy as np

    cells, strides = [], []
    for stride in _STRIDES:
        n = size // stride
        ys, xs = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
        cells.append(np.stack((xs, ys), 2).reshape(-1, 2))
        strides.append(np.full((n * n, 1), stride))
    return np.concatenate(cells), np.concatenate(strides)


def decode(output: Any, *, size: int, ratio: float, min_confidence: float, width: int, height: int) -> list[Thing]:
    """Turn the model's 8400 guesses into things: kept kinds only, sure enough, one box each."""
    import numpy as np

    cells, strides = _grid(size)
    centres = (output[:, :2] + cells) * strides
    sides = np.exp(np.clip(output[:, 2:4], -10, 10)) * strides
    scores = output[:, 4:5] * output[:, 5:]
    classes, confidences = scores.argmax(1), scores.max(1)
    keep = (confidences >= min_confidence) & np.isin(classes, list(KINDS))
    boxes = np.concatenate([centres - sides / 2, centres + sides / 2], 1)[keep] / ratio
    boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, width)
    boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, height)
    things = []
    for cls in sorted(set(classes[keep].tolist())):
        mine = np.flatnonzero(classes[keep] == cls)
        for index in _one_box_each(boxes[mine], confidences[keep][mine]):
            kind = KINDS[cls]
            box = boxes[mine][index]
            things.append(Thing(kind.key, kind.category, float(confidences[keep][mine][index]), box.tolist()))
    kept: list[Thing] = []
    for thing in sorted(things, key=lambda t: -t.confidence):
        if not any(k.category == thing.category and _overlap(k.bbox, thing.bbox) > _ONE_THING_TWO_NAMES for k in kept):
            kept.append(thing)
    return kept


def _one_box_each(boxes: Any, confidences: Any) -> list[int]:
    """Of boxes that overlap a lot, the surest (non-maximum suppression)."""
    import numpy as np

    order = list(np.argsort(-confidences))
    kept: list[int] = []
    while order:
        best = order.pop(0)
        kept.append(best)
        order = [i for i in order if _overlap(boxes[best], boxes[i]) <= _SAME_THING_OVERLAP]
    return kept


def _overlap(a: Any, b: Any) -> float:
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return float(inter / union) if union > 0 else 0.0


class DeterministicDetector:
    """For tests: finds what a photo says it holds, as ``FR-THINGS:dog,2*car;`` anywhere in its bytes."""

    _MARK = re.compile(rb"FR-THINGS:([a-z0-9*,]*);")

    @property
    def model_name(self) -> str:
        return "deterministic-things"

    def detect(self, image_bytes: bytes) -> list[Thing]:
        mark = self._MARK.search(image_bytes)
        if not mark:
            return []
        things = []
        for entry in filter(None, mark.group(1).decode().split(",")):
            count, _, key = entry.rpartition("*")
            if key not in BY_KEY:
                continue
            for n in range(int(count or 1)):
                x = 10.0 + 120 * n
                things.append(Thing(key, BY_KEY[key].category, 0.9, [x, 300.0, x + 100, 400.0]))
        return things


def get_detector(settings: AppSettings) -> ObjectDetector | None:
    """The configured detector, or None when things are not looked for."""
    choice = settings.object_detection
    if choice == "off":
        return None
    if choice == "deterministic" or (choice == "auto" and settings.embedding_backend == "deterministic"):
        return DeterministicDetector()
    path = Path(settings.object_model_path).expanduser() if settings.object_model_path else default_model_path()
    if not path.is_file():
        if choice == "yolox":
            raise FileNotFoundError(f"OBJECT_DETECTION=yolox, but {path} is missing; run: python -m fr_ops model")
        _say_missing(str(path))
        return None
    return _yolox(str(path), settings.object_detection_size, settings.object_min_confidence, settings.embedding_threads)


@lru_cache(maxsize=1)
def _say_missing(path: str) -> None:
    logger.warning("things and animals are not looked for: %s is missing (python -m fr_ops model)", path)


@lru_cache(maxsize=4)
def _yolox(path: str, size: int, min_confidence: float, threads: int) -> YoloxDetector:
    return YoloxDetector(Path(path), size=size, min_confidence=min_confidence, threads=threads)


def things_in(detector: ObjectDetector | None, image_bytes: bytes, face_boxes: list[list[float]]) -> list[Thing]:
    """What the detector finds besides the faces; never stops the faces from being recognised.

    A person whose face was found is left out: the face says more. One whose face was not seen (turned
    away, too far) is kept, as "a person, face not seen".
    """
    if detector is None:
        return []
    try:
        found = detector.detect(image_bytes)
    except Exception:
        logger.exception("looking for things failed; the faces are recognised all the same")
        return []
    return [t for t in found if t.kind != PERSON or not any(_face_inside(face, t.bbox) for face in face_boxes)]


def _face_inside(face: list[float], body: list[float]) -> bool:
    if len(face) < 4 or len(body) < 4:
        return False
    cx, cy = (face[0] + face[2]) / 2, (face[1] + face[3]) / 2
    return body[0] <= cx <= body[2] and body[1] <= cy <= body[3]
