"""Requests from other websites, and uploads that are too large."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from fr_ingest.app import create_app
from fr_ingest.deps import get_app_settings
from fr_ingest.guard import cross_site_refusal, is_trusted_host
from test_identities_api import _settings

LOCAL = "127.0.0.1:8000"
EVIL = "evil.example:8000"


def _refused(path: str, method: str = "POST", *, host: str = LOCAL, settings=None, **headers: str) -> bool:
    headers = {"host": host, **{k.replace("_", "-"): v for k, v in headers.items()}}
    scope = {
        "type": "http", "method": method, "path": path, "query_string": b"", "server": ("127.0.0.1", 8000),
        "scheme": "http", "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
    }
    return cross_site_refusal(Request(scope), settings or _settings()) is not None


@pytest.mark.unit
@pytest.mark.parametrize("path", ["/tools/register", "/ingest/frame", "/ingest/video", "/identities/register"])
def test_other_websites_cannot_send_anything(path: str) -> None:
    assert _refused(path, origin="https://evil.example")
    assert _refused(path, origin="null")
    assert _refused(path, origin="http://127.0.0.1:3000")  # another program on this machine
    assert _refused(path, sec_fetch_site="cross-site")
    assert _refused(path, sec_fetch_site="same-site", origin=f"http://{LOCAL}")
    assert _refused(path, "DELETE", origin="https://evil.example")


@pytest.mark.unit
def test_our_own_page_and_programs_are_not_affected() -> None:
    for path in ("/tools/register", "/ingest/frame", "/identities/register"):
        assert not _refused(path)  # cameras, curl
        assert not _refused(path, origin=f"http://{LOCAL}")
        assert not _refused(path, origin=f"http://{LOCAL}", sec_fetch_site="same-origin")
    assert not _refused("/tools/register", "GET", sec_fetch_site="cross-site")  # following a link
    # Cameras and curl through a tunnel, with or without sign-in.
    tunnel, no_token = "x.trycloudflare.com", _settings(ADMIN_API_TOKEN=None)
    for path in ("/tools/register", "/ingest/frame", "/identities/register"):
        assert not _refused(path, host=tunnel, settings=no_token, accept_language="en")
        assert not _refused(path, "GET", host=tunnel, settings=no_token)
    assert not _refused("/identities", "GET", host=tunnel, accept_language="en")  # needs the admin token
    assert not _refused("/healthz", "GET", host=tunnel, accept_language="en")


@pytest.mark.unit
def test_our_page_behind_a_proxy_that_changes_the_host() -> None:
    page = {"origin": "http://nas.example:8080", "host": "nas.example"}
    assert _refused("/tools/register", **page)
    trusted = _settings(TRUSTED_HOSTS="nas.example")
    assert not _refused("/tools/register", settings=trusted, **page)
    assert _refused("/tools/register", settings=trusted, origin="http://evil.example", host="nas.example")
    assert _refused("/tools/register", settings=trusted, origin="http://[bad", host="nas.example")


@pytest.mark.unit
def test_a_foreign_domain_pointed_at_this_machine_gets_nothing() -> None:
    """DNS rebinding: to the browser the attacker's page and our API are the same site."""
    same = {"origin": f"http://{EVIL}", "host": EVIL}
    no_token = _settings(ADMIN_API_TOKEN=None)
    assert _refused("/tools/register", **same)
    reading = {"host": EVIL, "accept_language": ""}  # a page can empty this header, not remove it
    for path in ("/tools/register", "/ingest/visit/1", "/ingest/result/1"):
        assert _refused(path, "GET", **reading)
    assert _refused("/ingest/frame", **same)
    assert _refused("/identities/register", settings=no_token, **same)
    assert _refused("/identities", "GET", settings=no_token, **reading)
    assert not _refused("/identities/register", **same)  # they do not know the admin token

    trusted = _settings(TRUSTED_HOSTS="door.example, Evil.Example")
    assert not _refused("/tools/register", settings=trusted, **same)
    assert _refused("/tools/register", settings=trusted, host="x.evil.example", origin="http://x.evil.example")


@pytest.mark.unit
def test_which_host_names_are_local() -> None:
    for host in ("localhost", "localhost:8000", "127.0.0.1", "192.168.1.5:8000", "[::1]:8000", "ingest", "mac.local"):
        assert is_trusted_host(host, None), host
    for host in ("", "evil.example", "localhost.evil.example", "127.0.0.1.evil.example", "evil.example.", "[::1", "1.2.3.4.5"):
        assert not is_trusted_host(host, None), host


def _client(**settings: object) -> TestClient:
    app = create_app()
    configured = _settings(INGEST_MAX_UPLOAD_BYTES=1000, VIDEO_MAX_UPLOAD_BYTES=2_000_000, **settings)
    app.dependency_overrides[get_app_settings] = lambda: configured
    return TestClient(app)


@pytest.mark.unit
def test_refusals_reach_the_client() -> None:
    client = _client()
    response = client.post("/tools/register", headers={"Origin": "https://evil.example"})
    assert (response.status_code, "other websites" in response.json()["detail"]) == (403, True)
    response = client.get("/tools/register", headers={"Host": "evil.example", "Accept-Language": "en"})
    assert (response.status_code, "TRUSTED_HOSTS" in response.json()["detail"]) == (403, True)
    page = client.get("/tools/register")
    assert (page.status_code, page.headers["x-frame-options"]) == (200, "DENY")


@pytest.mark.unit
def test_large_bodies_are_refused_before_they_are_read() -> None:
    client = _client()
    read = 0

    def body(megabytes: int):
        nonlocal read
        for _ in range(megabytes):
            read += 1
            yield b"x" * 1_000_000

    head = {"Content-Type": "multipart/form-data; boundary=b"}
    # Announced size: refused without reading anything.
    announced = {**head, "Content-Length": "9000000"}
    assert client.post("/ingest/frame", content=body(9), headers=announced).status_code == 413
    assert read <= 1  # the test client hands over one piece before it listens
    # The size is not announced, so it is counted; videos may be larger than photos.
    start = b'--b\r\nContent-Disposition: form-data; name="frame"; filename="f"\r\n\r\n'

    def upload(megabytes: int):
        yield start
        yield from body(megabytes)

    assert client.post("/ingest/frame", content=upload(9), headers=head).status_code == 413
    assert client.post("/ingest/video", content=upload(9), headers=head).status_code == 413
    assert client.post("/ingest/video", content=upload(2), headers=head).status_code != 413
    # The dashboard's Check a video takes videos as large as the cameras' (it once had the photo limit, 6 MB).
    assert client.post("/dashboard/api/video", content=upload(2), headers=head).status_code != 413
    assert client.post("/dashboard/api/video", content=upload(9), headers=head).status_code == 413
    assert client.post("/dashboard/api/photo", content=upload(2), headers=head).status_code == 413


@pytest.mark.unit
def test_without_settings_other_websites_are_still_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("fr_ingest.deps.get_settings", lambda: 1 / 0)
    client = TestClient(create_app(), raise_server_exceptions=False)
    assert client.post("/tools/register", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/nothing").status_code == 404
