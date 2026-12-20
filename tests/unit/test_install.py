from __future__ import annotations

import os
import shutil
import ssl
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography import x509

from fr_core.settings import AppSettings
from fr_ops.__main__ import main
from fr_ops.install import SetupError, _write, camera_token, install, new_camera_key, write_certificate

EXAMPLE = Path(__file__).resolve().parents[2] / "infra/production/alertmanager.example.yml"


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("config")
    install(path, ["192.168.1.20", "door.example"], user="501:20", example=EXAMPLE)
    return path


def _values(folder: Path) -> dict[str, str]:
    lines = (folder / ".env").read_text().splitlines()
    return {k: v.strip("'") for k, v in (line.split("=", 1) for line in lines if line and not line.startswith("#"))}


@pytest.mark.unit
def test_every_password_is_long_and_different(folder: Path, tmp_path: Path) -> None:
    values = _values(folder)
    passwords = [v for k, v in values.items() if k.endswith(("_PASSWORD", "_TOKEN"))]
    assert len(passwords) == len(set(passwords)) == 7 and min(map(len, passwords)) >= 48
    assert (values["APP_UID"], values["APP_GID"], values["API_ADDRESS"]) == ("501", "20", "127.0.0.1")
    install(tmp_path, [], user="1:1", example=EXAMPLE)
    assert not set(passwords) & set(_values(tmp_path).values())


@pytest.mark.unit
def test_only_the_owner_can_read_secrets(folder: Path) -> None:
    if os.name == "nt":
        return  # Windows has no such permissions; the programs run in Linux containers there too
    for name in (".env", "alertmanager.yml", "secrets/ca.key", "secrets/camera-signing.key", "tls/api.key",
                 "backups/removed/people.jsonl"):
        assert (folder / name).stat().st_mode & 0o077 == 0, name
    for name in ("secrets", "backups"):
        assert (folder / name).stat().st_mode & 0o077 == 0, name


@pytest.mark.unit
def test_a_second_setup_changes_nothing(folder: Path) -> None:
    before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    with pytest.raises(SetupError, match="set up already"):
        install(folder, [], user="1:1", example=EXAMPLE)
    (folder / ".env").rename(folder / "elsewhere")
    with pytest.raises(SetupError, match="set up already"):  # the keys are still there
        install(folder, [], user="1:1", example=EXAMPLE)
    (folder / "elsewhere").rename(folder / ".env")
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == before


@pytest.mark.unit
def test_a_password_file_is_never_replaced(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("mine")
    with pytest.raises(FileExistsError):
        _write(tmp_path / ".env", b"new", 0o600)
    assert (tmp_path / ".env").read_text() == "mine"


@pytest.mark.unit
@pytest.mark.parametrize("name", ["https://door", "door:8443", "*.example", "", "a b", "you@door"])
def test_names_that_cannot_work_are_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(SetupError, match="plain host name"):
        install(tmp_path / "new", [name], user="1:1", example=EXAMPLE)
    assert not (tmp_path / "new").exists()


@pytest.mark.unit
def test_the_settings_it_makes_are_accepted_for_production(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    values = _values(folder)
    for name in list(os.environ):
        if name in AppSettings.model_fields or name.isupper() and name.startswith(("KAFKA_", "INGEST_TLS")):
            monkeypatch.delenv(name)
    settings = AppSettings(
        _env_file=None, APP_ENV="prod", AUTH_MODE="required", JWT_PUBLIC_KEY_PEM=values["JWT_PUBLIC_KEY_PEM"],
        ADMIN_API_TOKEN=values["ADMIN_API_TOKEN"], DATABASE_URL=f"postgresql+psycopg://app:{values['POSTGRES_PASSWORD']}@h/app",
        REDIS_URL=f"redis://:{values['REDIS_PASSWORD']}@h/0", KAFKA_BROKERS="h:9092", KAFKA_USERNAME="app",
        KAFKA_PASSWORD=values["KAFKA_PASSWORD"], S3_ENDPOINT="http://h", S3_ACCESS_KEY="app",
        S3_SECRET_KEY=values["S3_PASSWORD"], S3_BUCKET_RAW="a", S3_BUCKET_CROPS="b", S3_BUCKET_EVENTS="c",
        S3_BUCKET_MODELS="d", EMBEDDING_BACKEND="insightface", TOOLS_REGISTER_ENABLED="false",
    )
    assert settings.production_problems() == []
    claims = jwt.decode(camera_token(folder, "door", days=30), settings.jwt_public_key_pem, algorithms=["RS256"])
    assert claims["device_id"] == "door"
    assert 29 * 86400 < claims["exp"] - datetime.now(UTC).timestamp() <= 30 * 86400


@pytest.mark.unit
def test_a_new_camera_key_ends_all_tokens(tmp_path: Path) -> None:
    install(tmp_path, [], user="1:1", example=EXAMPLE)
    stolen = camera_token(tmp_path, "door", days=30)
    with pytest.raises(SetupError, match="exists"):
        new_camera_key(tmp_path)  # not by accident
    (tmp_path / "secrets/camera-signing.key").unlink()
    name, value = new_camera_key(tmp_path).split("=", 1)
    public = value.strip("'").replace("\\n", "\n")
    assert name == "JWT_PUBLIC_KEY_PEM"
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(stolen, public, algorithms=["RS256"])
    assert jwt.decode(camera_token(tmp_path, "door", days=1), public, algorithms=["RS256"])["device_id"] == "door"


@pytest.mark.unit
def test_tokens_without_a_name_or_end_are_refused(folder: Path) -> None:
    for device, days in ((" ", 30), ("door", 0), ("door", 5000)):
        with pytest.raises(SetupError):
            camera_token(folder, device, days=days)


@pytest.mark.unit
def test_the_certificate_works_for_the_names_and_for_nothing_else(folder: Path) -> None:
    import http.server

    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "tls/api.crt", folder / "tls/api.key")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        trusted = ssl.create_default_context(cafile=str(folder / "tls/ca.crt"))
        trusted.verify_flags |= ssl.VERIFY_X509_STRICT
        with httpx.Client(verify=trusted) as client:
            for name in ("192.168.1.20", "door.example", "localhost", "api", "127.0.0.1"):
                request = client.build_request(
                    "GET", f"https://127.0.0.1:{server.server_port}", extensions={"sni_hostname": name},
                )
                assert client.send(request).status_code == 501
            with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
                client.send(client.build_request(
                    "GET", f"https://127.0.0.1:{server.server_port}", extensions={"sni_hostname": "bank.example"},
                ))
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.unit
def test_renewing_keeps_the_names_unless_new_ones_are_given(tmp_path: Path) -> None:
    install(tmp_path, ["door.example"], user="1:1", example=EXAMPLE)
    old = (tmp_path / "tls/api.crt").read_bytes()
    assert "door.example" in write_certificate(tmp_path, [], example=EXAMPLE)
    assert (tmp_path / "tls/api.crt").read_bytes() != old
    assert write_certificate(tmp_path, ["10.0.0.5"], example=EXAMPLE) == ["localhost", "127.0.0.1", "api", "10.0.0.5"]
    certificate = x509.load_pem_x509_certificate((tmp_path / "tls/api.crt").read_bytes())
    assert timedelta(days=390) < certificate.not_valid_after_utc - datetime.now(UTC) < timedelta(days=398)
    assert not list((tmp_path / "tls").glob("*.new"))


@pytest.mark.unit
def test_the_copies_people_keep_are_enough_for_a_new_computer(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    install(old, [], user="1:1", example=EXAMPLE)
    new.mkdir()
    shutil.copy(old / ".env", new)
    for name in ("secrets", "backups"):
        shutil.copytree(old / name, new / name)
    write_certificate(new, ["192.168.1.30"], example=EXAMPLE)
    files = {str(p.relative_to(folder)) for folder in (old, new) for p in folder.rglob("*")}
    assert files == {str(p.relative_to(new)) for p in new.rglob("*")}
    assert (new / "tls/ca.crt").read_bytes() == (old / "tls/ca.crt").read_bytes()  # cameras keep trusting it


@pytest.mark.unit
def test_mistakes_are_explained_without_a_stack_trace(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["camera-token", "door", "--days", "0", "--config", str(folder)]) == 1
    said = capsys.readouterr()
    assert said.err.startswith("error: a token can be valid for") and "Traceback" not in said.err and not said.out
