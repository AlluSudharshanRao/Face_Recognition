"""A flood against a real API process, while a camera keeps sending."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

PHOTO = b"\xff\xd8" + (b"\xff\xfe\xfa\x02" + b"x" * 64_000) * 3 + b"\xff\xd9"  # about 190 KB
SECONDS = 5


@pytest.fixture
def api(stack, repo_root: str, tmp_path):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    limits = {"RATE_LIMIT_REQUESTS": "120", "RATE_LIMIT_PHOTOS": "90", "RATE_LIMIT_ADMIN_FAILURES": "10"}
    with open(tmp_path / "api.log", "w+") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "fr_ingest"], cwd=repo_root, stdout=log, stderr=log,
            env={**os.environ, "INGEST_HOST": "127.0.0.1", "INGEST_PORT": str(port), "ADMIN_API_TOKEN": "right", **limits},
        )
        try:
            url, deadline = f"http://127.0.0.1:{port}", time.monotonic() + 30
            while True:
                try:
                    if httpx.get(f"{url}/healthz", timeout=5).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                log.seek(0)
                assert process.poll() is None and time.monotonic() < deadline, log.read()
                time.sleep(0.2)
            yield url
        finally:
            process.terminate()
            process.wait(20)


def _upload(client: httpx.Client, url: str, device: str) -> int | str:
    try:
        return client.post(
            f"{url}/ingest/frame", data={"device_id": device, "camera_name": "front", "timestamp_ms": 1_710_000_000_000},
            files={"frame": ("f.jpg", PHOTO, "image/jpeg")},
        ).status_code
    except httpx.TransportError as exc:
        return type(exc).__name__  # refused and closed while the photo was still being sent


@pytest.mark.integration
def test_a_camera_keeps_working_during_a_flood(api: str, stack) -> None:
    """The flood comes from another address, which a proxy on this machine would report like this."""
    suffix, _ = stack
    until = time.monotonic() + SECONDS

    def flood(number: int) -> Counter:
        seen: Counter = Counter()
        with httpx.Client(headers={"X-Forwarded-For": "203.0.113.9"}, timeout=20) as client:
            while time.monotonic() < until:
                # Invents a new device every time, so only the limit per address can stop it.
                seen[_upload(client, api, f"flood-{suffix}-{number}-{sum(seen.values())}")] += 1
        return seen

    def camera() -> list[tuple[int | str, float]]:
        answers = []
        with httpx.Client(timeout=20) as client:
            while time.monotonic() < until:
                started = time.monotonic()
                answers.append((_upload(client, api, f"door-{suffix}"), time.monotonic() - started))
                time.sleep(0.5)
        return answers

    with ThreadPoolExecutor(9) as pool:
        photos = pool.submit(camera)
        flooded = sum((f.result() for f in [pool.submit(flood, n) for n in range(8)]), Counter())
        answers = photos.result()

    assert {status for status, _ in answers} == {202} and len(answers) >= 3, answers
    assert max(seconds for _, seconds in answers) < 5
    assert 0 < flooded[202] <= 120 + 2 * SECONDS + 2, flooded
    assert flooded[429] > 0, flooded
    assert set(flooded) <= {202, 429, "ReadError", "WriteError", "RemoteProtocolError"}, flooded

    # The token is not guessed in the meantime, and the owner, at another address, still gets in.
    with httpx.Client(headers={"X-Forwarded-For": "198.51.100.7"}, timeout=20) as guesser:
        codes = [guesser.get(f"{api}/identities", headers={"X-Admin-Token": f"guess-{i}"}).status_code for i in range(15)]
        assert codes == [401] * 10 + [429] * 5
        assert guesser.get(f"{api}/identities", headers={"X-Admin-Token": "right"}).status_code == 429
    assert httpx.get(f"{api}/identities", headers={"X-Admin-Token": "right"}, timeout=20).status_code == 200
