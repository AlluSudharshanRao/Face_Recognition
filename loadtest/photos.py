"""Makes the test photos and clips from the group photo that comes with the insightface package.

Six people are in it. The first four get registered; the other two are strangers.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any

import cv2
import insightface
import numpy as np

REGISTERED = ["Alice", "Bob", "Carol", "Dave"]
PEOPLE = 6
VARIANTS = 10


def _crops(finder: Any) -> list[np.ndarray]:
    path = os.path.join(os.path.dirname(insightface.__file__), "data", "images", "t1.jpg")
    group = cv2.imread(path)
    boxes = sorted((f.bbox for f in finder.get(group)), key=lambda b: b[0])
    assert len(boxes) == PEOPLE, f"expected {PEOPLE} faces in {path}, found {len(boxes)}"
    crops = []
    for x1, y1, x2, y2 in boxes:
        w, h = x2 - x1, y2 - y1
        crops.append(group[int(max(0, y1 - h * 0.6)) : int(y2 + h * 0.5), int(max(0, x1 - w * 0.35)) : int(x2 + w * 0.35)])
    return crops


def _scene(width: int = 1280, height: int = 720) -> np.ndarray:
    """A plain wall, as a 720p doorbell camera would show it."""
    wall = np.tile(np.linspace(90, 150, width, dtype=np.float32), (height, 1))[..., None].repeat(3, axis=2)
    return np.clip(wall + np.random.default_rng(1).normal(0, 4, wall.shape), 0, 255).astype(np.uint8)


def _place(scene: np.ndarray, crop: np.ndarray, *, x: int, y: int, height: int) -> None:
    crop = cv2.resize(crop, (int(crop.shape[1] * height / crop.shape[0]), height))
    h, w = min(height, scene.shape[0] - y), min(crop.shape[1], scene.shape[1] - x)
    scene[y : y + h, x : x + w] = crop[:h, :w]


def _jpeg(image: np.ndarray) -> bytes:
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def make_photos(folder: Path, finder: Any) -> dict[str, dict[str, Any]]:
    folder.mkdir(parents=True, exist_ok=True)
    crops, rnd, about = _crops(finder), random.Random(7), {}

    def save(name: str, data: bytes, **info: Any) -> None:
        (folder / name).write_bytes(data)
        about[name] = info

    def names(people: list[int]) -> list[str]:
        return sorted(REGISTERED[p] for p in people if p < len(REGISTERED))

    for person, crop in enumerate(crops):
        save(f"reference-{person}.jpg", _jpeg(cv2.resize(crop, None, fx=2, fy=2)), kind="reference", person=person,
             names=names([person]), faces=1)
        for i in range(VARIANTS):
            scene = _scene()
            _place(scene, crop, x=rnd.randint(100, 800), y=rnd.randint(20, 200), height=rnd.randint(330, 500))
            scene = cv2.convertScaleAbs(scene, alpha=rnd.uniform(0.6, 1.25), beta=rnd.randint(-15, 15))
            if i % 3 == 2:
                scene = cv2.GaussianBlur(scene, (5, 5), 0)
            save(f"single-{person}-{i}.jpg", _jpeg(scene), kind="single", person=person, names=names([person]), faces=1)

    everyone = list(range(PEOPLE))
    six = _scene()
    for p in everyone:
        _place(six, crops[p], x=30 + p * 205, y=200 + (p % 2) * 60, height=270)
    save("six.jpg", _jpeg(six), kind="six", names=names(everyone), faces=PEOPLE)
    crowd = _scene(1920, 1080)
    for i in range(20):
        _place(crowd, crops[i % PEOPLE], x=20 + (i % 5) * 380, y=5 + (i // 5) * 268, height=255)
    save("crowd.jpg", _jpeg(crowd), kind="crowd", names=names(everyone), faces=20)

    for i, people in enumerate([[0], [1], [2, 3], [0, 4], [5]]):
        path = folder / f"clip-{i}.mp4"
        video = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (1280, 720))
        for n in range(100):  # ten seconds; everybody walks from left to right in their own row of time
            scene = _scene()
            person = people[n * len(people) // 100]
            _place(scene, crops[person], x=100 + n * 6, y=120, height=420)
            video.write(scene)
        video.release()
        save(path.name, path.read_bytes(), kind="video", names=names(people), faces=1)
    (folder / "manifest.json").write_text(json.dumps(about, indent=1))
    return about
