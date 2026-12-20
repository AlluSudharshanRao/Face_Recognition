"""Creates everything a new installation needs: passwords, keys and certificates."""

from __future__ import annotations

import ipaddress
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
)
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

# "api" is its name for the other containers.
_ALWAYS = ("localhost", "127.0.0.1", "api")
_CERTIFICATE_DAYS = 397  # the most that browsers and phones accept
_AUTHORITY_DAYS = 3650
MAX_TOKEN_DAYS = 3650

_FOLDERS = {"secrets": 0o700, "tls": 0o755, "backups": 0o700, "backups/removed": 0o700, "model": 0o755}
LEDGER = "backups/removed/people.jsonl"


class SetupError(Exception):
    pass


def _write(path: Path, content: bytes, mode: int) -> None:
    """Refuses to replace a file: a new password or key would lock out what uses the old one."""
    binary = getattr(os, "O_BINARY", 0)  # only exists, and only matters, on Windows
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | binary, mode)
    with open(descriptor, "wb") as file:
        file.write(content)
    path.chmod(mode)


def _private(key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())


def install(folder: Path, names: list[str], *, user: str, example: Path) -> None:
    if (folder / ".env").exists() or (folder / "secrets").exists():
        raise SetupError(
            f"{folder} is set up already. New passwords would lock you out of the existing data. "
            "To change the names in the certificate, use: certificate NAME ..."
        )
    _check_names(names)
    for name, mode in _FOLDERS.items():
        (folder / name).mkdir(mode=mode, parents=True, exist_ok=True)
    (folder / LEDGER).touch(mode=0o600)

    authority_key = ec.generate_private_key(ec.SECP256R1())
    _write(folder / "secrets/ca.key", _private(authority_key), 0o600)
    _write(folder / "secrets/ca.crt", _authority(authority_key).public_bytes(Encoding.PEM), 0o644)
    write_certificate(folder, names, example=example)

    public = new_camera_key(folder)

    # Last, because it marks the setup as complete.
    _write(folder / ".env", _environment(user, public).encode(), 0o600)


def new_camera_key(folder: Path) -> str:
    """Tokens signed with an earlier key stop working. Returns the setting that belongs to the new one."""
    path = folder / "secrets/camera-signing.key"
    if path.exists():
        raise SetupError(f"{path} exists. Delete it if all camera tokens made so far should stop working")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    _write(path, _private(key), 0o600)
    public = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    one_line = public.strip().replace("\n", "\\n")
    return f"JWT_PUBLIC_KEY_PEM='{one_line}'"


def _environment(user: str, camera_key_setting: str) -> str:
    uid, gid = user.split(":")
    password = secrets.token_hex
    return f"""\
# Made by the setup. Whoever has this file has full access: do not share it, do not commit it.
# Keep a copy of it and of the folder "secrets" away from this computer. Without BACKUP_PASSWORD
# your backups cannot be opened.

# Who can reach the API. 127.0.0.1 = only this computer, 0.0.0.0 = the whole network.
API_ADDRESS=127.0.0.1
API_PORT=8443
# Pages for this computer only: measurements and alerts.
PROMETHEUS_PORT=9090
ALERTS_PORT=9093

# Needed to register and remove people.
ADMIN_API_TOKEN={password(32)}

BACKUP_PASSWORD={password(32)}
# Better on another disk than the one your data is on.
BACKUP_DIR=./backups
BACKUP_KEEP_DAYS=30
FRAME_RETENTION_DAYS=30

POSTGRES_PASSWORD={password(24)}
REDIS_PASSWORD={password(24)}
KAFKA_PASSWORD={password(24)}
S3_ADMIN_PASSWORD={password(24)}
S3_PASSWORD={password(24)}

# Checks the tokens of cameras. The key that signs them is in the folder "secrets".
{camera_key_setting}

# The user the programs run as, so that your files stay yours.
APP_UID={uid}
APP_GID={gid}
"""


def _check_names(names: list[str]) -> None:
    for name in names:
        if not name or set(name) & set("/:*@ ") and not _address(name):
            raise SetupError(f"{name!r} must be a plain host name or address, without https:// or a port")


def _address(name: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(name)
    except ValueError:
        return None


def _authority(key: ec.EllipticCurvePrivateKey) -> x509.Certificate:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Face recognition {secrets.token_hex(3)}")])
    now = datetime.now(UTC)
    return (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=_AUTHORITY_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(key_cert_sign=True, crl_sign=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )


def _key_usage(**allowed: bool) -> x509.KeyUsage:
    everything = (
        "digital_signature", "content_commitment", "key_encipherment", "data_encipherment", "key_agreement",
        "key_cert_sign", "crl_sign", "encipher_only", "decipher_only",
    )
    return x509.KeyUsage(**{use: allowed.get(use, False) for use in everything})


def write_certificate(folder: Path, names: list[str], *, example: Path) -> list[str]:
    """Make the certificate of the API. Without names, it keeps those of the current one.

    Also makes everything else that is missing when only .env, secrets and backups were saved from a
    lost computer. Cameras keep trusting the new certificate, because the same authority signs it.
    """
    _check_names(names)
    authority_key = load_pem_private_key((folder / "secrets/ca.key").read_bytes(), password=None)
    authority = x509.load_pem_x509_certificate((folder / "secrets/ca.crt").read_bytes())
    for name in ("tls", "model"):
        (folder / name).mkdir(mode=_FOLDERS[name], exist_ok=True)
    if not (folder / "tls/ca.crt").exists():
        _write(folder / "tls/ca.crt", authority.public_bytes(Encoding.PEM), 0o644)
    if not (folder / "alertmanager.yml").exists():
        _write(folder / "alertmanager.yml", example.read_bytes(), 0o600)
    current = folder / "tls/api.crt"
    if not names and current.exists():
        certificate = x509.load_pem_x509_certificate(current.read_bytes())
        listed = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [str(entry.value) for entry in listed]
    names = list(dict.fromkeys([*_ALWAYS, *names]))
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Face recognition API")]))
        .issuer_name(authority.subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=_CERTIFICATE_DAYS))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_key_usage(digital_signature=True), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ip) if (ip := _address(name)) else x509.DNSName(name) for name in names]
            ),
            critical=False,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(authority_key.public_key()), critical=False,
        )
        .sign(authority_key, hashes.SHA256())
    )
    # Both are written completely before either replaces the one in use.
    for name, content, mode in (
        ("api.key", _private(key), 0o600), ("api.crt", certificate.public_bytes(Encoding.PEM), 0o644),
    ):
        (folder / f"tls/{name}.new").unlink(missing_ok=True)
        _write(folder / f"tls/{name}.new", content, mode)
    for name in ("api.key", "api.crt"):
        (folder / f"tls/{name}.new").replace(folder / f"tls/{name}")
    return names


def camera_token(folder: Path, device_id: str, *, days: int) -> str:
    """A token that can only send photos and read results for this one camera."""
    if not device_id.strip():
        raise SetupError("the camera needs a name")
    if not 1 <= days <= MAX_TOKEN_DAYS:
        raise SetupError(f"a token can be valid for 1 to {MAX_TOKEN_DAYS} days")
    key = load_pem_private_key((folder / "secrets/camera-signing.key").read_bytes(), password=None)
    now = datetime.now(UTC)
    return jwt.encode(
        {"device_id": device_id, "sub": device_id, "iat": now, "exp": now + timedelta(days=days)}, key, algorithm="RS256",
    )
