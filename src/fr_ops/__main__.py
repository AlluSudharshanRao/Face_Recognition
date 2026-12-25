"""python -m fr_ops COMMAND; see docs/how-to/run-in-production.md."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import ssl
import sys
import threading
import time
import urllib.request
from pathlib import Path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fr_ops", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    setup = commands.add_parser("setup", help="create passwords, keys and certificates")
    setup.add_argument("names", nargs="*", help="names or addresses under which cameras reach this computer")
    certificate = commands.add_parser("certificate", help="renew the HTTPS certificate")
    certificate.add_argument("names", nargs="*", help="new names; without any, the current ones stay")
    token = commands.add_parser("camera-token", help="make a token for one camera")
    token.add_argument("device_id")
    token.add_argument("--days", type=int, default=365)
    camera_key = commands.add_parser("new-camera-key", help="make all camera tokens invalid")
    for command in (setup, certificate, token, camera_key):
        command.add_argument("--config", type=Path, default=Path("/config"))
    for command in (setup, certificate):
        command.add_argument("--example", type=Path, default=Path("infra/production/alertmanager.example.yml"))

    commands.add_parser("model", help="download the face model and the model for things if missing, and check them")
    backup = commands.add_parser("backup", help="make a backup now, or keep making them")
    backup.add_argument("--every-hours", type=float)
    restore = commands.add_parser("restore", help="replace the database by a backup")
    restore.add_argument("file", help='name of the backup file, or "latest"')
    restore.add_argument("--discard-current", action="store_true", help="do not back up the current database first")
    check = commands.add_parser("check", help="exit with an error if the API or the worker does not work")
    check.add_argument("service", choices=["api", "worker"])
    return parser


def main(arguments: list[str] | None = None) -> int:
    args = _parser().parse_args(arguments)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        return _COMMANDS[args.command](args) or 0
    except _expected_errors() as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _expected_errors() -> tuple[type[Exception], ...]:
    """Problems for the person who typed the command, who needs the message and not the code."""
    import psycopg
    from botocore.exceptions import BotoCoreError, ClientError
    from redis.exceptions import RedisError

    from fr_ops.backup import BackupError
    from fr_ops.install import SetupError
    from fr_ops.model import ModelError
    from fr_ops.vault import UnreadableBackup

    return (
        SetupError, ModelError, BackupError, UnreadableBackup, OSError, psycopg.Error, BotoCoreError, ClientError,
        RedisError,
    )


def _setup(args: argparse.Namespace) -> None:
    from fr_ops.install import install

    install(args.config, args.names, user=f"{os.getuid()}:{os.getgid()}", example=args.example)
    print("Done. Passwords and settings are in .env, keys are in the folder secrets.")
    print("Copy both to a safe place away from this computer: without them, backups cannot be opened.")


def _certificate(args: argparse.Namespace) -> None:
    from fr_ops.install import write_certificate

    print("The new certificate is for:", ", ".join(write_certificate(args.config, args.names, example=args.example)))
    print("Restart the API to use it.")


def _camera_token(args: argparse.Namespace) -> None:
    from fr_ops.install import camera_token

    print(camera_token(args.config, args.device_id, days=args.days))


def _new_camera_key(args: argparse.Namespace) -> None:
    from fr_ops.install import new_camera_key

    print(new_camera_key(args.config))


def _model(_args: argparse.Namespace) -> None:
    from fr_ops.model import ensure_model, ensure_object_model

    ensure_model(Path.home() / ".insightface")
    ensure_object_model(Path.home() / ".insightface")


def _backup(args: argparse.Namespace) -> None:
    from fr_ops.backup import make_backup, serve, store_from_environment

    store = store_from_environment(dict(os.environ))
    if args.every_hours is None:
        print(f"Backup written and proven: {make_backup(store).name}")
        return
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    serve(store, every_hours=args.every_hours, metrics_port=int(os.getenv("BACKUP_METRICS_PORT", "9102")), stop=stop)


def _restore(args: argparse.Namespace) -> None:
    import redis

    from fr_core.settings import get_settings
    from fr_ops.backup import BackupError, restore, store_from_environment
    from fr_worker.deps import get_s3_client

    settings = get_settings()
    if not settings.erasure_ledger_file:
        raise BackupError("ERASURE_LEDGER_FILE is not set, so removed people would come back")
    with redis.Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=10) as client:
        restored = restore(
            store_from_environment(dict(os.environ)), args.file, ledger=Path(settings.erasure_ledger_file),
            s3=get_s3_client(settings), bucket=settings.s3_bucket_raw, redis_client=client,
            discard_current=args.discard_current,
        )
    print(f"Restored {restored.name}. Start the API and the worker again.")


def _check(args: argparse.Namespace) -> int:
    if args.service == "api":
        # It only asks itself, so whose certificate it is does not matter.
        context = ssl._create_unverified_context()  # noqa: S323
        with urllib.request.urlopen("https://127.0.0.1:8000/healthz", timeout=15, context=context) as answer:
            return 0 if answer.status == 200 else 1
    with urllib.request.urlopen("http://127.0.0.1:9101/metrics", timeout=5) as answer:
        lines = answer.read().decode().splitlines()
    alive = [float(line.split()[1]) for line in lines if line.startswith("fr_worker_alive_timestamp_seconds ")]
    return 0 if alive and time.time() - alive[0] < 60 else 1


_COMMANDS = {
    "setup": _setup, "certificate": _certificate, "camera-token": _camera_token,
    "new-camera-key": _new_camera_key, "model": _model, "backup": _backup,
    "restore": _restore, "check": _check,
}

if __name__ == "__main__":
    raise SystemExit(main())
