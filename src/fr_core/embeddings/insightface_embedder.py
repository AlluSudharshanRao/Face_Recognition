"""InsightFace (buffalo_*) recognition embedder — optional ``[ml]`` extra."""

from __future__ import annotations

import logging
from typing import Any

from fr_core.embeddings.embedder import FaceNotFoundError, _l2_normalize

logger = logging.getLogger("fr_core.embeddings.insightface")

# buffalo_l / buffalo_s recognition heads emit 512-d embeddings.
INSIGHTFACE_EMBEDDING_DIM = 512


class InsightFaceEmbedder:
    """Detect the largest face and return an L2-normalized recognition embedding."""

    def __init__(
        self,
        *,
        model_pack: str = "buffalo_l",
        model_name: str = "insightface-buffalo_l",
        det_size: int = 640,
        providers: list[str] | None = None,
    ) -> None:
        try:
            import cv2  # noqa: F401
            import numpy as np  # noqa: F401
            from insightface.app import FaceAnalysis
        except ImportError as exc:
            raise ImportError(
                'InsightFace backend requires optional deps: pip install -e ".[ml]"'
            ) from exc

        self._cv2 = cv2
        self._np = np
        self._model_pack = model_pack
        self._model_name = model_name
        self._dim = INSIGHTFACE_EMBEDDING_DIM
        self._app: Any = FaceAnalysis(
            name=model_pack,
            providers=providers or ["CPUExecutionProvider"],
        )
        # ctx_id=-1 → CPU
        self._app.prepare(ctx_id=-1, det_size=(det_size, det_size))
        logger.info(
            "InsightFace embedder ready",
            extra={"model_pack": model_pack, "model_name": model_name, "det_size": det_size},
        )

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def model_name(self) -> str:
        return self._model_name

    def embed(self, image_bytes: bytes) -> list[float]:
        arr = self._np.frombuffer(image_bytes, dtype=self._np.uint8)
        img = self._cv2.imdecode(arr, self._cv2.IMREAD_COLOR)
        if img is None:
            raise FaceNotFoundError("could not decode image bytes as a color JPEG/PNG")

        faces = self._app.get(img)
        if not faces:
            raise FaceNotFoundError("no face detected in image")

        # Largest face by bbox area.
        face = max(faces, key=lambda f: float((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])))
        emb = face.normed_embedding
        if emb is None:
            emb = face.embedding
        vec = [float(x) for x in emb]
        if len(vec) != self._dim:
            raise RuntimeError(f"unexpected embedding dim {len(vec)}; expected {self._dim}")
        return _l2_normalize(vec)
