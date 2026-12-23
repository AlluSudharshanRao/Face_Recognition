"""The production installation, started for real and then broken on purpose.

    python -m pytest -m production        (about 6 minutes; needs Docker and the face model)

It runs next to everything else on this computer: own project name, ports, passwords and data, and
all of it is removed at the end. The tests build on each other and run in this order.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.production, pytest.mark.timeout(420)]

REPO = Path(__file__).resolve().parents[2]
FOLDER = REPO / "infra/production"
PROJECT = "fr-production-test"
IMAGE = "face-recognition:test"
MODEL = Path.home() / ".insightface"
PORTS = {"API_PORT": "18443", "PROMETHEUS_PORT": "19090", "ALERTS_PORT": "19093"}
CRASH = {  # how to end each program at once, from inside its container
    "api": "kill -9 -1", "worker": "kill -9 -1", "backup": "kill -9 -1", "redpanda": "kill -9 -1",
    "postgres": "kill -QUIT 1", "redis": "kill -SEGV 1", "minio": "kill -QUIT 1",
    "prometheus": "kill -QUIT 1", "alertmanager": "kill -QUIT 1",
}


def run(*command: str, ok: bool = True, seconds: float = 300) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(command, capture_output=True, text=True, timeout=seconds)
    if ok and done.returncode:
        raise AssertionError(f"{' '.join(command)[:300]}\n{done.stdout[-3000:]}\n{done.stderr[-3000:]}")
    return done


def wait_for(check: Callable[[], Any], seconds: float, what: str) -> Any:
    deadline, problem = time.monotonic() + seconds, None
    while time.monotonic() < deadline:
        try:
            if result := check():
                return result
        except (httpx.HTTPError, AssertionError, json.JSONDecodeError) as exc:
            problem = exc
        time.sleep(0.5)
    raise AssertionError(f"still waiting for this after {seconds:.0f} s: {what} ({problem!r})")


class Installation:
    def __init__(self, config: Path) -> None:
        self.config = config
        self.settings: dict[str, str] = {}
        self.tokens: dict[str, str] = {}

    def set_up(self) -> None:
        user = f"{os.getuid()}:{os.getgid()}"
        run("docker", "run", "--rm", "--network", "none", "--user", user, "--volume", f"{self.config}:/config",
            IMAGE, "python", "-m", "fr_ops", "setup", "door.example", "192.0.2.7")
        path = self.config / ".env"
        text = path.read_text()
        for name, value in {**PORTS, "BACKUP_DIR": str(self.config / "backups")}.items():
            text = re.sub(rf"^{name}=.*$", f"{name}={value}", text, flags=re.M)
        path.write_text(
            f"{text}COMPOSE_PROJECT_NAME={PROJECT}\nCONFIG_DIR={self.config}\nMODEL_DIR={MODEL}\nAPP_IMAGE={IMAGE}\n"
        )
        self.settings = dict(line.split("=", 1) for line in path.read_text().splitlines() if re.match(r"\w+=", line))

    def compose(self, *args: str, ok: bool = True, seconds: float = 300) -> subprocess.CompletedProcess[str]:
        return run("docker", "compose", "--project-directory", str(FOLDER), "--env-file", str(self.config / ".env"),
                   *args, ok=ok, seconds=seconds)

    def ops(self, *args: str, ok: bool = True) -> subprocess.CompletedProcess[str]:
        return self.compose("run", "--rm", "--no-deps", "backup", *args, ok=ok)

    def container(self, service: str) -> dict[str, Any]:
        return json.loads(run("docker", "inspect", f"{PROJECT}-{service}-1").stdout)[0]

    def client(self, token: str | None = None) -> httpx.Client:
        trusted = ssl.create_default_context(cafile=str(self.config / "tls/ca.crt"))
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.Client(base_url=f"https://127.0.0.1:{PORTS['API_PORT']}", verify=trusted, headers=headers, timeout=20)

    def admin(self, method: str, path: str, **kwargs: Any) -> Any:
        with self.client(self.settings["ADMIN_API_TOKEN"]) as client:
            answer = client.request(method, path, **kwargs)
        assert answer.status_code < 300, answer.text
        return answer.json()

    def register(self, name: str, photo: bytes) -> str:
        return self.admin("POST", "/identities/register", data={"display_name": name, "separate_person": "true"},
                          files={"frame": ("p.jpg", photo, "image/jpeg")})["identity_id"]

    def token(self, device: str) -> str:
        if device not in self.tokens:
            self.tokens[device] = self.compose("run", "--rm", "ops", "camera-token", device).stdout.strip()
        return self.tokens[device]

    def send(self, photo: bytes, device: str = "door") -> str:
        with self.client(self.token(device)) as client:
            answer = client.post(
                "/ingest/frame", files={"frame": ("f.jpg", photo, "image/jpeg")},
                data={"device_id": device, "camera_name": "front", "timestamp_ms": str(int(time.time() * 1000))},
            )
        assert answer.status_code == 202, answer.text
        return answer.json()["request_id"]

    def result(self, request_id: str, device: str = "door", seconds: float = 60) -> dict[str, Any]:
        def finished() -> dict[str, Any] | None:
            with self.client(self.token(device)) as client:
                answer = client.get(f"/ingest/result/{request_id}").json()
            return answer if answer.get("match_status", "pending") != "pending" else None

        return wait_for(finished, seconds, "the result of a photo")

    def who(self, photo: bytes) -> str | None:
        return self.result(self.send(photo)).get("display_name")

    def health(self) -> str:
        with self.client() as client:
            return client.get("/healthz").json()["status"]

    def sql(self, statement: str) -> str:
        return self.compose("exec", "-T", "postgres", "psql", "-U", "app", "-d", "app", "-Atc", statement).stdout.strip()


@pytest.fixture(scope="module")
def faces() -> dict[str, bytes]:
    """Portraits cut from the photo of six people that ships with insightface."""
    import cv2
    import insightface

    from fr_core.embeddings.insightface_embedder import InsightFaceEmbedder
    from fr_core.embeddings.quality import PhotoNotUsableError, embed_reference_photo

    model, names = InsightFaceEmbedder(), ["alice", "bob", "carol", "dora"]
    group = cv2.imread(str(Path(insightface.__file__).parent / "data/images/t1.jpg"))
    portraits = {}
    for face in model.embed_all(cv2.imencode(".jpg", group)[1].tobytes(), max_faces=20):
        x1, y1, x2, y2 = (int(v) for v in face.bbox)
        pad = (x2 - x1) // 2
        crop = group[max(0, y1 - pad) : y2 + pad, max(0, x1 - pad) : x2 + pad]
        photo = cv2.imencode(".jpg", crop, [1, 95])[1].tobytes()
        try:
            embed_reference_photo(model, photo)
        except PhotoNotUsableError:
            continue  # looks away
        portraits[names.pop(0)] = photo
        if not names:
            return portraits
    raise AssertionError(f"not enough usable faces, still missing {names}")


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory):
    run("docker", "build", "--tag", IMAGE, str(REPO), seconds=900)
    installation = Installation(tmp_path_factory.mktemp("production"))
    installation.set_up()
    # Alerts go to a small web server, which prints what it receives.
    hook = f"{PROJECT}-hook"
    config = installation.config / "alertmanager.yml"
    config.write_text(config.read_text().replace(
        "  - name: me\n", f"  - name: me\n    webhook_configs:\n      - url: http://{hook}:8000\n", 1,
    ))
    try:
        installation.compose("up", "-d")
        wait_for(lambda: installation.health() == "ok", 120, "the first start")
        run("docker", "run", "-d", "--name", hook, "--network", f"{PROJECT}_outside", IMAGE, "python", "-uc", _HOOK)
        yield installation
    finally:
        if os.environ.get("KEEP_PRODUCTION_TEST") != "1":
            run("docker", "rm", "-f", hook, ok=False)
            installation.compose("down", "-v", "--remove-orphans", ok=False)
            shutil.rmtree(installation.config, ignore_errors=True)


_HOOK = """
import http.server, json
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        for a in json.loads(self.rfile.read(int(self.headers["Content-Length"])))["alerts"]:
            print(a["status"], a["labels"]["alertname"], a["annotations"]["summary"], flush=True)
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
http.server.HTTPServer(("", 8000), H).serve_forever()
"""


def received() -> str:
    return run("docker", "logs", f"{PROJECT}-hook").stdout


def test_a_visitor_is_recognised(live: Installation, faces: dict[str, bytes]) -> None:
    live.register("Alice", faces["alice"])
    assert live.who(faces["alice"]) == "Alice"
    assert live.who(faces["bob"]) is None


def test_the_dashboard_works_in_the_installed_program(live: Installation, faces: dict[str, bytes]) -> None:
    with live.client() as client:
        for name in ("", "/app.js", "/app.css"):
            assert client.get(f"/dashboard{name}").status_code == 200, name  # the files are in the image
        assert client.post("/dashboard/api/photo", files={"frame": ("p.jpg", faces["alice"], "image/jpeg")}).status_code == 401
    tried = live.admin("POST", "/dashboard/api/photo", files={"frame": ("p.jpg", faces["alice"], "image/jpeg")})
    assert tried["display_name"] == "Alice" and tried["timing_ms"]["total"] > 0
    seen = live.admin("POST", "/dashboard/api/live", files={"frame": ("p.jpg", faces["alice"], "image/jpeg")})
    assert [face.get("display_name") for face in seen["faces"]] == ["Alice"]  # the API has the model too
    assert "Alice" in [person["display_name"] for person in live.admin("GET", "/dashboard/api/people")]
    assert "totals" in live.admin("GET", "/dashboard/api/overview", params={"since": "2026-01-01T00:00:00Z"})
    recorded = live.admin("POST", "/dashboard/api/live/record", files={"frame": ("p.jpg", faces["alice"], "image/jpeg")})
    assert recorded["camera_name"] == "Live view" and recorded["request_id"]

    # Round B: the registered face photo is kept, and groups and settings work with the new table.
    [alice] = [p for p in live.admin("GET", "/dashboard/api/people") if p["display_name"] == "Alice"]
    assert alice["has_photo"]
    with live.client(live.settings["ADMIN_API_TOKEN"]) as client:
        photo = client.get(f"/dashboard/api/people/{alice['identity_id']}/photo")
    assert photo.status_code == 200 and photo.content[:2] == b"\xff\xd8"
    assert live.admin("PUT", f"/dashboard/api/people/{alice['identity_id']}/group", json={"group": "vip"})["group"] == "vip"
    assert live.admin("GET", "/dashboard/api/settings")["alerts"]["vip"]["popup"] is True
    assert "alerts" in live.admin("GET", "/dashboard/api/alerts", params={"since": "2026-01-01T00:00:00Z"})
    live.admin("PUT", f"/dashboard/api/people/{alice['identity_id']}/group", json={"group": None})

    # Round C: an account signs in with a cookie (HTTPS only), has its role, and is in the access record;
    # search by photo finds Alice and her visits; consent is recorded.
    # A visit of Alice, closed at once, so that there is one to find.
    with live.client(live.token("door")) as camera:
        sent = camera.post("/ingest/frame", files={"frame": ("f.jpg", faces["alice"], "image/jpeg")}, data={
            "device_id": "door", "camera_name": "Search check", "timestamp_ms": str(int(time.time() * 1000)),
            "visit_id": "search-check", "visit_end": "true"})
    assert sent.status_code == 202, sent.text
    wait_for(lambda: live.admin("GET", "/dashboard/api/events", params={"camera": "Search check"}) or None, 60, "the visit")
    live.admin("POST", "/dashboard/api/users", json={
        "username": "prod-operator", "display_name": "Operator", "role": "operator", "password": "First-pass-123"})
    with live.client() as browser:
        signed_in = browser.post("/dashboard/api/sign-in", json={"username": "prod-operator", "password": "First-pass-123"})
        assert signed_in.status_code == 200, signed_in.text
        assert "secure" in signed_in.headers["set-cookie"].lower()
        assert browser.post("/dashboard/api/me/password", json={
            "current_password": "First-pass-123", "new_password": "Own-pass-456789"}).status_code == 200
        found = browser.post("/dashboard/api/search", files={"frame": ("a.jpg", faces["alice"], "image/jpeg")})
        assert found.status_code == 200, found.text
        assert found.json()["people"][0]["display_name"] == "Alice"
        assert any(e["likely"] and e["camera_name"] == "Search check" for e in found.json()["events"]), found.text
        consent = browser.post(f"/dashboard/api/people/{alice['identity_id']}/consent", json={"action": "given", "method": "written"})
        assert consent.status_code == 201, consent.text
        assert browser.put("/dashboard/api/settings", json={"unknown_retention_days": 3}).status_code == 403
    log = live.admin("GET", "/dashboard/api/access-log", params={"actor": "prod-operator"})
    assert {row["action"] for row in log} >= {"sign in", "POST /dashboard/api/search", "PUT /dashboard/api/settings"}


def test_nothing_is_open_without_signing_in(live: Installation) -> None:
    with live.client() as client:
        assert client.get("/identities").status_code == 401
        assert client.get("/ingest/result/x").status_code == 401
        assert client.get("/tools/register").status_code == 403
    with live.client(live.token("door")) as camera:
        assert camera.get("/identities").status_code == 401  # a camera is not an administrator
        other = {"device_id": "other", "camera_name": "x", "timestamp_ms": "1710000000000"}
        assert camera.post("/ingest/frame", data=other, files={"frame": b"x"}).status_code == 403
    with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
        httpx.get(f"https://127.0.0.1:{PORTS['API_PORT']}/healthz")
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"http://127.0.0.1:{PORTS['API_PORT']}/healthz")

    published = {}
    for service in CRASH:
        info = live.container(service)
        published[service] = {p["HostIp"] for ports in (info["NetworkSettings"]["Ports"] or {}).values() for p in ports or []}
        assert info["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped"
        arguments = json.dumps([info["Path"], *info["Args"]])
        assert not [name for name, value in live.settings.items() if "PASSWORD" in name and value in arguments]
    assert {name: ips for name, ips in published.items() if ips} == dict.fromkeys(
        ("api", "prometheus", "alertmanager"), {"127.0.0.1"},
    )


def test_the_parts_ask_each_other_for_a_password(live: Installation) -> None:
    """Asked from inside, where somebody would be who got into one of the containers."""
    attempt = """
import redis, psycopg, boto3, urllib.request, socket, sys
from confluent_kafka.admin import AdminClient
def refused(what, action):
    try: action()
    except Exception as e: print(what, "refused", type(e).__name__)
    else: print(what, "OPEN")
refused("redis", lambda: redis.Redis("redis").ping())
refused("postgres", lambda: psycopg.connect("host=postgres user=app dbname=app password=app"))
refused("queue", lambda: AdminClient({"bootstrap.servers": "redpanda:9092", "log_level": 0}).list_topics(timeout=5))
refused("storage", lambda: boto3.client("s3", endpoint_url="http://minio:9000", aws_access_key_id="admin",
    aws_secret_access_key="minioadmin").list_buckets())
for port in (8081, 8082, 9644, 33145):
    refused(f"redpanda {port}", lambda: socket.create_connection(("redpanda", port), 3))
refused("internet", lambda: socket.create_connection(("1.1.1.1", 443), 3))
refused("program files", lambda: open("/app/alembic.ini", "a"))
"""
    lines = live.compose("exec", "-T", "worker", "python", "-c", attempt).stdout.splitlines()
    assert len(lines) == 10 and not [line for line in lines if "refused" not in line], lines


def test_the_app_can_only_use_its_own_buckets(live: Installation) -> None:
    code = """
import os, boto3
s3 = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], aws_access_key_id="app", aws_secret_access_key=os.environ["S3_SECRET_KEY"])
s3.head_bucket(Bucket="frames-raw")
print(s3.get_bucket_lifecycle_configuration(Bucket="frames-raw")["Rules"][0]["Expiration"]["Days"])
try: s3.create_bucket(Bucket="mine")
except Exception as e: print(e.response["Error"]["Code"])
"""
    assert live.compose("exec", "-T", "worker", "python", "-c", code).stdout.split() == ["30", "AccessDenied"]


@pytest.mark.parametrize("service", CRASH)
def test_everything_starts_again_after_a_crash(live: Installation, faces: dict[str, bytes], service: str) -> None:
    before = live.container(service)["State"]["StartedAt"]
    live.compose("exec", "-T", service, "sh", "-c", CRASH[service], ok=False)

    def is_back() -> bool:
        state = live.container(service)["State"]
        return state["Running"] and state["StartedAt"] != before

    wait_for(is_back, 60, f"{service} to start again")
    if service in {"prometheus", "alertmanager", "backup"}:
        return
    # For a few seconds uploads can still be refused with 502; cameras then send the photo again.
    wait_for(lambda: live.who(faces["alice"]) == "Alice", 90, "everything to work again")


def test_starting_in_the_wrong_order_works(live: Installation, faces: dict[str, bytes]) -> None:
    """After a power cut Docker starts everything at once, and the databases may be last."""
    live.compose("kill")
    first, last = ["worker", "api", "backup"], ["redis", "minio", "redpanda", "postgres", "prometheus", "alertmanager"]
    run("docker", "start", *[f"{PROJECT}-{name}-1" for name in first])
    time.sleep(12)
    run("docker", "start", *[f"{PROJECT}-{name}-1" for name in last])
    wait_for(lambda: live.health() == "ok", 120, "everything to work again")
    assert live.who(faces["alice"]) == "Alice"


def test_a_photo_waits_for_the_worker_and_somebody_is_told(live: Installation, faces: dict[str, bytes]) -> None:
    live.compose("stop", "worker")
    waiting = live.send(faces["alice"])
    wait_for(lambda: live.health() == "degraded", 75, "the health page to notice")
    wait_for(lambda: "firing WorkerDown Nobody is being recognised" in received(), 180, "the alert")
    live.compose("start", "worker")
    assert live.result(waiting)["display_name"] == "Alice"
    wait_for(lambda: "resolved WorkerDown" in received(), 120, "the all-clear")


def test_a_worker_that_hangs_is_noticed(live: Installation) -> None:
    live.compose("exec", "-T", "worker", "sh", "-c", "kill -STOP -1", ok=False)
    wait_for(lambda: live.health() == "degraded", 75, "the health page to notice")
    live.compose("restart", "-t", "1", "worker")
    wait_for(lambda: live.health() == "ok", 60, "the worker")


def test_backup_and_restore_after_losing_everything(live: Installation, faces: dict[str, bytes]) -> None:
    people = {name: live.register(name.title(), faces[name]) for name in ("bob", "carol", "dora")}
    people["alice"] = next(p["identity_id"] for p in live.admin("GET", "/identities") if p["display_name"] == "Alice")
    for name in people:
        assert live.who(faces[name]) == name.title()
    history = live.sql("SELECT count(*) FROM audit_log")

    assert "written and proven" in live.ops("backup").stdout
    backups = sorted((live.config / "backups").glob("*.backup"))
    newest = backups[-1]
    content = newest.read_bytes()
    assert newest.stat().st_mode & 0o777 == 0o600
    assert not [word for word in (b"Alice", b"PGDMP", b"identities") if word in content]  # encrypted

    # Both after the backup: Bob wants every trace gone, Carol is only no longer recognised.
    live.admin("DELETE", f"/identities/{people['bob']}?erase=true")
    live.admin("DELETE", f"/identities/{people['carol']}")
    ledger = (live.config / "backups/removed/people.jsonl").read_text()
    assert people["bob"] in ledger and people["carol"] in ledger and "Bob" not in ledger

    # While it is in use, nothing is replaced.
    refused = live.ops("restore", newest.name, ok=False)
    assert refused.returncode == 1 and "stop the API and the worker first" in refused.stderr

    # The disk with the database and the photos is gone.
    live.compose("down")
    for volume in ("postgres_data", "minio_data", "redis_data", "redpanda_data"):
        run("docker", "volume", "rm", f"{PROJECT}_{volume}")
    live.compose("up", "-d", "postgres", "redis", "minio", "minio-init", "migrate")
    wait_for(lambda: live.container("migrate")["State"]["Status"] == "exited"
             and live.container("minio-init")["State"]["Status"] == "exited", 90, "an empty database")
    assert live.sql("SELECT count(*) FROM identities") == "0"
    refused = live.ops("backup", ok=False)  # or "latest" would be a backup of nothing
    assert refused.returncode == 1 and "the database is empty although there are backups" in refused.stderr

    restored = live.ops("restore", "latest")
    assert newest.name in restored.stdout and "2 people were removed after this backup" in restored.stderr
    assert sorted((live.config / "backups").glob("*.backup"))[-1] == newest
    live.compose("up", "-d")
    wait_for(lambda: live.health() == "ok", 120, "everything to work again")
    assert live.sql("SELECT count(*) FROM audit_log") == history
    assert live.who(faces["alice"]) == "Alice" and live.who(faces["dora"]) == "Dora"
    assert live.who(faces["bob"]) is None and live.who(faces["carol"]) is None
    for table, column in (("events", "metadata_json"), ("audit_log", "detail_json"), ("notifications", "payload_json")):
        assert live.sql(f"SELECT count(*) FROM {table} WHERE {column}::text LIKE '%Bob%'") == "0"
    assert live.sql("SELECT string_agg(display_name, ',' ORDER BY display_name) FROM identities") == "Alice,Carol,Dora,erased person"
    assert live.sql("SELECT count(DISTINCT identity_id) FROM identity_embeddings") == "2"
    assert live.sql("SELECT datname FROM pg_database WHERE datname LIKE 'app%'") == "app"  # nothing left lying around


def test_a_bad_backup_changes_nothing(live: Installation, faces: dict[str, bytes]) -> None:
    folder = live.config / "backups"
    good = sorted(folder.glob("*.backup"))[-1]
    content = bytearray(good.read_bytes())
    content[len(content) // 2] ^= 1
    (folder / "damaged.backup").write_bytes(content)
    (folder / "cut-short.backup").write_bytes(good.read_bytes()[:-100])
    (folder / "newer.backup").write_bytes(b"something else")
    live.compose("stop", "api", "worker")
    try:
        for name, reason in (("damaged.backup", "damaged"), ("cut-short.backup", "damaged"),
                             ("newer.backup", "not a backup file"), ("missing.backup", "there is no backup called")):
            done = live.ops("restore", name, ok=False)
            assert done.returncode == 1 and reason in done.stderr, done.stderr
        wrong = live.compose("run", "--rm", "--no-deps", "-e", "BACKUP_PASSWORD=" + "x" * 32, "backup", "restore",
                             good.name, ok=False)
        assert wrong.returncode == 1 and "wrong BACKUP_PASSWORD" in wrong.stderr
        ledger = folder / "removed/people.jsonl"
        ledger.rename(folder / "hidden")
        unknown = live.ops("restore", good.name, ok=False)
        assert unknown.returncode == 1 and "without it they would come back" in unknown.stderr
        (folder / "hidden").rename(ledger)

        # Going back on purpose keeps the state before it, too.
        before = set(folder.glob("face-recognition-*.backup"))
        live.ops("restore", good.name)
        assert len(set(folder.glob("face-recognition-*.backup")) - before) == 1
    finally:
        for name in ("damaged", "cut-short", "newer"):
            (folder / f"{name}.backup").unlink()
        live.compose("start", "api", "worker")
    wait_for(lambda: live.health() == "ok", 90, "everything to work again")
    assert live.who(faces["alice"]) == "Alice" and live.who(faces["bob"]) is None


def test_a_new_certificate_is_used_after_a_restart(live: Installation) -> None:
    def serial() -> str:
        address = ("127.0.0.1", int(PORTS["API_PORT"]))
        return ssl.get_server_certificate(address, ca_certs=str(live.config / "tls/ca.crt"))

    before = serial()
    said = live.compose("run", "--rm", "ops", "certificate").stdout
    assert "door.example" in said and "192.0.2.7" in said
    live.compose("restart", "api")
    wait_for(lambda: live.health() == "ok", 60, "the API")
    assert serial() != before


def test_the_alert_rules_and_examples_are_valid(live: Installation, tmp_path: Path) -> None:
    prometheus, alertmanager = (
        re.search(rf"image: (prom/{name}\S+)", (FOLDER / "docker-compose.yml").read_text())[1]
        for name in ("prometheus", "alertmanager")
    )
    tool = ("docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}")
    run(*tool, "-v", f"{FOLDER}:/rules:ro", "--entrypoint", "promtool", prometheus, "test", "rules", "/rules/alerts.test.yml")
    example = (FOLDER / "alertmanager.example.yml").read_text()
    (tmp_path / "all.yml").write_text(re.sub(r"^    # (?=(telegram|email|webhook)_configs:|  )", "    ", example, flags=re.M))
    said = run(*tool, "-v", f"{tmp_path}:/c:ro", "--entrypoint", "amtool", alertmanager, "check-config", "/c/all.yml").stdout
    assert "2 receivers" in said and (tmp_path / "all.yml").read_text().count("_configs:") == 4
