"""InsightFace (buffalo_*) recognition embedder — optional ``[ml]`` extra."""

from __future__ import annotations

import logging
from typing import Any

from fr_core.embeddings.embedder import FaceEmbedding, FaceNotFoundError, _l2_normalize

logger = logging.getLogger("fr_core.embeddings.insightface")

# buffalo_l / buffalo_s recognition heads emit 512-d embeddings.
INSIGHTFACE_EMBEDDING_DIM = 512


class InsightFaceEmbedder:
    """Detect faces and return L2-normalized recognition embeddings."""

    def __init__(
        self,
        *,
        model_pack: str = "buffalo_l",
        model_name: str = "insightface-buffalo_l",
        det_size: int = 640,
        providers: list[str] | None = None,
        threads: int = 0,
    ) -> None:
        try:
            import cv2  # noqa: F401
            import numpy as np  # noqa: F401
            from insightface.app import FaceAnalysis
            from insightface.utils import face_align
        except ImportError as exc:
            raise ImportError(
                'InsightFace backend requires optional deps: pip install -e ".[ml]"'
            ) from exc

        self._cv2 = cv2
        self._np = np
        self._align = face_align
        self._model_pack = model_pack
        self._model_name = model_name
        self._dim = INSIGHTFACE_EMBEDDING_DIM
        options: dict[str, Any] = {}
        if threads > 0:
            import onnxruntime

            # At most this many cores for each of the model's parts, however many photos come at once.
            session = onnxruntime.SessionOptions()
            session.intra_op_num_threads = threads
            session.inter_op_num_threads = 1
            options["sess_options"] = session
        self._app: Any = FaceAnalysis(
            name=model_pack,
            providers=providers or ["CPUExecutionProvider"],
            **options,
        )
        # ctx_id=-1 → CPU
        self._app.prepare(ctx_id=-1, det_size=(det_size, det_size))
        logger.info(
            "InsightFace embedder ready",
            extra={"model_pack": model_pack, "model_name": model_name, "det_size": det_size, "threads": threads or "all"},
        )

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def model_name(self) -> str:
        return self._model_name

    def embed(self, image_bytes: bytes) -> list[float]:
        faces = self.embed_all(image_bytes, max_faces=1)
        return faces[0].embedding

    def embed_all(self, image_bytes: bytes, *, max_faces: int = 5) -> list[FaceEmbedding]:
        arr = self._np.frombuffer(image_bytes, dtype=self._np.uint8)
        try:
            img = self._cv2.imdecode(arr, self._cv2.IMREAD_COLOR)
        except self._cv2.error as exc:
            raise FaceNotFoundError("could not decode image bytes as a color JPEG/PNG") from exc
        if img is None:
            raise FaceNotFoundError("could not decode image bytes as a color JPEG/PNG")

        detected = self._app.get(img)
        if not detected:
            raise FaceNotFoundError("no face detected in image")

        def _area(face: Any) -> float:
            bbox = face.bbox
            return float((bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))

        ordered = sorted(detected, key=_area, reverse=True)
        if 0 < max_faces < len(ordered):
            if max_faces > 1:
                logger.warning("%d faces in one image; only the largest %d are used", len(ordered), max_faces)
            ordered = ordered[:max_faces]

        results: list[FaceEmbedding] = []
        for face in ordered:
            emb = face.normed_embedding
            if emb is None:
                emb = face.embedding
            vec = [float(x) for x in emb]
            if len(vec) != self._dim:
                raise RuntimeError(f"unexpected embedding dim {len(vec)}; expected {self._dim}")
            bbox = [float(x) for x in face.bbox]
            det_score = float(getattr(face, "det_score", 0.0) or 0.0)
            quality = det_score if det_score > 0 else min(1.0, _area(face) / 100_000.0)
            pose = getattr(face, "pose", None)  # (pitch, yaw, roll); not in every model pack
            results.append(
                FaceEmbedding(
                    bbox=bbox,
                    embedding=_l2_normalize(vec),
                    quality=quality,
                    sharpness=self._sharpness(img, face.kps),
                    pitch=float(pose[0]) if pose is not None else None,
                    yaw=float(pose[1]) if pose is not None else None,
                )
            )
        return results

    def _sharpness(self, img: Any, landmarks: Any) -> float:
        """Fine detail in the face, in the direction that has least of it.

        Motion blur keeps edges along the movement sharp, so an average would miss it.
        Contrast is normalized, so a dark face is not mistaken for a blurry one.
        """
        cv2, np = self._cv2, self._np
        crop = self._align.norm_crop(img, landmarks, 112)
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32)[20:100, 16:96]
        gray = cv2.GaussianBlur((gray - gray.mean()) / (gray.std() + 4), (0, 0), 1)
        detail = []
        for dy, dx in ((1, 0), (0, 1), (1, 1), (1, -1)):
            curve = np.roll(gray, (dy, dx), (0, 1)) + np.roll(gray, (-dy, -dx), (0, 1)) - 2 * gray
            detail.append(float(curve[2:-2, 2:-2].var()) / (dy * dy + dx * dx) ** 2)
        return min(detail) * 10_000
