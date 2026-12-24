"""Load test: starts a throw-away copy of the app, puts it under load with Locust, checks the results.

    python loadtest/run.py              all tests (about 35 minutes)
    python loadtest/run.py smoke rush   only these

Your own app and data are not touched: the copy has its own services, ports and empty database, and
all of it is removed at the end. See README.md in this folder.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import boto3
import httpx
import psycopg
import redis

REPO = Path(__file__).resolve().parents[1]
PROJECT = "fr-loadtest"
SERVICES = ["postgres", "redis", "minio", "minio-init", "redpanda", "redpanda-init"]
PORTS = {"5433": "15433", "6379": "16379", "9000": "19100", "9001": "19101", "19092": "29092",
         "9644": "19644", "18081": "28081", "18082": "28082"}
API = "http://127.0.0.1:8030"
DATABASE = "postgresql://app:app@127.0.0.1:15433/app"
ENV = {
    "DATABASE_URL": DATABASE.replace("postgresql:", "postgresql+psycopg:"),
    "REDIS_URL": "redis://127.0.0.1:16379/0", "KAFKA_BROKERS": "127.0.0.1:29092",
    "S3_ENDPOINT": "http://127.0.0.1:19100", "S3_ACCESS_KEY": "minioadmin", "S3_SECRET_KEY": "minioadmin",
    "S3_BUCKET_RAW": "frames-raw", "S3_BUCKET_CROPS": "frames-crops", "S3_BUCKET_EVENTS": "frames-events",
    "S3_BUCKET_MODELS": "models", "AUTH_MODE": "disabled", "ADMIN_API_TOKEN": "loadtest",
    "EMBEDDING_BACKEND": "insightface", "EMBEDDING_MODEL_NAME": "insightface-buffalo_l",
    "MATCH_MIN_SIMILARITY": "0.40", "METRICS_ENABLED": "true", "MLFLOW_ENABLED": "false",
    "INGEST_HOST": "127.0.0.1", "INGEST_PORT": "8030",
    # All pretend cameras share one address, and these tests look for the app's own limits.
    "RATE_LIMIT_REQUESTS": "0", "RATE_LIMIT_PHOTOS": "0", "RATE_LIMIT_ADMIN_FAILURES": "0",
}


class Copy:
    """The temporary services, the API and the worker."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.processes: dict[str, subprocess.Popen] = {}
        text = (REPO / "infra/docker-compose.yml").read_text()
        for old, new in PORTS.items():
            text = text.replace(f'"127.0.0.1:{old}:', f'"127.0.0.1:{new}:')
        text = text.replace("external://127.0.0.1:19092", f"external://127.0.0.1:{PORTS['19092']}")
        (folder / "compose.yml").write_text(text)

    def compose(self, *args: str) -> str:
        command = ["docker", "compose", "-p", PROJECT, "--project-directory", str(REPO / "infra"),
                   "-f", str(self.folder / "compose.yml"), *args]
        done = subprocess.run(command, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"docker compose {args[0]} failed: {done.stderr[-600:]}")
        return done.stdout

    def start(self, name: str, module: str, **env: str) -> None:
        log = open(self.folder / f"{name}.log", "a")  # noqa: SIM115
        # Started in the temporary folder, so that the project's .env is not read.
        self.processes[name] = subprocess.Popen(
            [sys.executable, "-W", "ignore", "-m", module], cwd=self.folder, stdout=log, stderr=log,
            env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "PYTHONPATH": str(REPO / "src"), **ENV, **env},
        )

    def start_worker(self, number: int = 1) -> None:
        self.start(f"worker{number}", "fr_worker", WORKER_METRICS_PORT=str(9130 + number))

    def stop(self, name: str, how: int = signal.SIGTERM) -> None:
        process = self.processes.pop(name)
        process.send_signal(how)
        process.wait(60)

    def up(self) -> None:
        self.compose("up", "-d", "--wait", *[s for s in SERVICES if not s.endswith("-init")])
        self.compose("up", "-d", "minio-init", "redpanda-init")
        self.compose("wait", "minio-init", "redpanda-init")
        done = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=REPO, env={**os.environ, **ENV},
            capture_output=True, text=True,
        )
        if done.returncode:
            raise RuntimeError(done.stderr[-600:])
        self.start("api", "fr_ingest", EMBEDDING_THREADS="2")  # as the production installation
        self.start_worker()
        wait_until(lambda: httpx.get(f"{API}/healthz", timeout=5).status_code == 200, 60)

    def down(self, *, keep: bool = False) -> None:
        """Stops the API and the workers; removes the services and their data unless ``keep``."""
        for name in list(self.processes):
            with contextlib.suppress(Exception):
                self.stop(name)
        if not keep:
            self.compose("down", "-v")


def wait_until(check, seconds: float, every: float = 0.5) -> float:
    started = time.time()
    while True:
        with contextlib.suppress(httpx.HTTPError, psycopg.Error):
            if check():
                return time.time() - started
        if time.time() - started > seconds:
            raise TimeoutError(f"still waiting after {seconds:.0f} s")
        time.sleep(every)


def query(sql: str, *values: Any) -> list[tuple]:
    with psycopg.connect(DATABASE, connect_timeout=5) as conn:
        return conn.execute(sql, values or None).fetchall()


def percentile(values: list[float], share: float) -> float | None:
    return round(sorted(values)[min(len(values) - 1, int(len(values) * share))], 2) if values else None


class Sampler(threading.Thread):
    """Memory (MB) and processor use (% of one core) of the API, the worker and the database every few seconds."""

    def __init__(self, copy: Copy, every: float) -> None:
        super().__init__(daemon=True)
        self.copy, self.every, self.done = copy, every, threading.Event()
        self.started = time.time()
        self.rows: list[dict[str, Any]] = []

    @staticmethod
    def _seconds(text: str) -> float:
        total = 0.0
        for part in text.replace("-", ":").split(":"):
            total = total * 60 + float(part)
        return total

    def run(self) -> None:
        before: dict[int | str, tuple[float, float]] = {}
        while not self.done.wait(self.every):
            row: dict[str, Any] = {"at": time.time()}
            for name, process in list(self.copy.processes.items()):
                out = subprocess.run(
                    ["ps", "-o", "rss=,time=", "-p", str(process.pid)], capture_output=True, text=True,
                ).stdout.split()
                if len(out) != 2:
                    continue
                now, used = time.time(), self._seconds(out[1])
                row[f"{name}_mb"] = int(out[0]) // 1024
                if process.pid in before:
                    then, earlier = before[process.pid]
                    row[f"{name}_cpu"] = round(100 * (used - earlier) / (now - then))
                before[process.pid] = (now, used)
            # The database's container: microseconds of processor time so far.
            stat = subprocess.run(["docker", "exec", "fr-loadtest-postgres-1", "cat", "/sys/fs/cgroup/cpu.stat"],
                                  capture_output=True, text=True).stdout.split()
            if len(stat) >= 2 and stat[0] == "usage_usec":
                now, used = time.time(), int(stat[1]) / 1e6
                if "database" in before:
                    then, earlier = before["database"]
                    row["database_cpu"] = round(100 * (used - earlier) / (now - then))
                before["database"] = (now, used)
            with contextlib.suppress(psycopg.Error):
                # Since the start only, by the index on created_at: the audit log can have millions of rows.
                row["done"] = query("SELECT count(*) FROM audit_log WHERE created_at >= to_timestamp(%s)"
                                    " AND stage='stage5.match' AND status='succeeded'", self.started)[0][0]
            self.rows.append(row)


class LoadTest:
    def __init__(self, copy: Copy, out: Path, locust: str) -> None:
        self.copy, self.out, self.locust = copy, out, locust
        self.results: list[dict[str, Any]] = []
        self.s3 = boto3.client(
            "s3", endpoint_url=ENV["S3_ENDPOINT"], aws_access_key_id="minioadmin",
            aws_secret_access_key="minioadmin", region_name="us-east-1",
        )

    def prepare(self) -> None:
        sys.path.insert(0, str(REPO / "loadtest"))
        from insightface.app import FaceAnalysis
        from photos import make_photos

        with contextlib.redirect_stdout(open(os.devnull, "w")):
            finder = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"], allowed_modules=["detection"])
            finder.prepare(-1)
        self.photos = self.copy.folder / "photos"
        self.manifest = make_photos(self.photos, finder)
        for name, about in self.manifest.items():
            if about["kind"] == "reference" and about["names"]:
                answer = self.register(about["names"][0], name)
                assert answer.status_code == 201, answer.text

    def register(self, person: str, photo: str, **fields: str) -> httpx.Response:
        return httpx.post(
            f"{API}/identities/register", data={"display_name": person, **fields}, timeout=60,
            files={"frame": (photo, (self.photos / photo).read_bytes(), "image/jpeg")},
            headers={"X-Admin-Token": ENV["ADMIN_API_TOKEN"]},
        )

    def load(self, name: str, users: dict[str, int], seconds: float, during=None, sample: float = 2, *,
             keep: bool = False, keep_audit: bool = False, **config: Any):
        """Run Locust, wait until the worker is done with everything, and compare with what was sent.

        ``keep`` keeps the events of earlier tests, such as the made-up history; otherwise each test starts empty.
        ``keep_audit`` keeps the audit log as well.
        """
        with psycopg.connect(DATABASE, autocommit=True) as conn:
            if not keep_audit:
                conn.execute("TRUNCATE audit_log" if keep else "TRUNCATE audit_log, notifications, events CASCADE")
            skew = conn.execute("SELECT clock_timestamp()").fetchone()[0].timestamp() - time.time()
        redis.from_url(ENV["REDIS_URL"]).flushdb()
        folder = self.out / name
        folder.mkdir(parents=True, exist_ok=True)
        sent = folder / "sent.jsonl"
        sent.write_text("")
        env = {
            **os.environ, "LOADTEST_PHOTOS": str(self.photos), "LOADTEST_SENT": str(sent),
            "ADMIN_API_TOKEN": ENV["ADMIN_API_TOKEN"], "LOADTEST_CONFIG": json.dumps({"seconds": seconds, **config}),
        }
        # One start-up class per kind of user; the counts are given as "Camera:5".
        command = [
            self.locust, "-f", str(REPO / "loadtest/locustfile.py"), *users, "--headless", "--host", API,
            "-u", str(sum(users.values())), "-r", "100", "-t", f"{int(seconds) + 60}s", "--only-summary",
            "--config-users", json.dumps([{"user_class_name": k, "fixed_count": n} for k, n in users.items()]),
            "--csv", str(folder / "locust"), "--csv-full-history", "--html", str(folder / "report.html"), "--exit-code-on-error", "0",
        ]
        sampler = Sampler(self.copy, sample)
        sampler.start()
        started = time.time()
        with open(folder / "locust.log", "w") as log:
            locust = subprocess.Popen(command, env=env, stdout=log, stderr=log, cwd=folder)
            notes = during() if during else {}
            locust.wait()
        load_ended = time.time()
        rows = [json.loads(line) for line in sent.read_text().splitlines()]
        if not rows and "Reader" not in users:
            raise RuntimeError((folder / "locust.log").read_text()[-1500:])
        waiting = {r["request_id"] for r in rows if r.get("request_id")}
        waiting |= {i for r in rows for i in r.get("request_ids", [])}
        try:
            wait_until(lambda: waiting <= self._finished(started + skew), 420, every=1)
        except TimeoutError:
            notes["not_finished"] = len(waiting - self._finished(started + skew))
        sampler.done.set()
        result = self._compare(name, rows, waiting, started, load_ended, skew)
        result.update(users=users, web=self._web(folder), notes=notes, use=self._use(sampler.rows), samples=sampler.rows)
        self.results.append(result)
        (self.out / "results.json").write_text(json.dumps(self.results, indent=1, default=str))
        show(result)
        return result

    @staticmethod
    def _finished(since: float) -> set[str]:
        # Rows of this test only (from ``since`` on the database's clock, less a margin), by the index on
        # created_at: the audit log can hold millions of rows from before (``keep_audit``).
        return {
            r[0] for r in query(
                "SELECT request_id FROM audit_log WHERE created_at >= to_timestamp(%s) "
                "AND ((stage='stage6.voting' AND status='succeeded') OR stage='worker.failed')", since - 5,
            )
        }

    @staticmethod
    def _web(folder: Path) -> dict[str, dict[str, Any]]:
        import csv

        with open(folder / "locust_stats.csv") as file:
            return {
                r["Name"]: {
                    "count": int(r["Request Count"]), "failed": int(r["Failure Count"]),
                    "p50_ms": float(r["50%"] or 0), "p95_ms": float(r["95%"] or 0), "max_ms": round(float(r["Max Response Time"])),
                }
                for r in csv.DictReader(file)
            }

    @staticmethod
    def _use(samples: list[dict[str, Any]]) -> dict[str, Any]:
        use: dict[str, Any] = {}
        for key in sorted({k for row in samples for k in row if k.endswith(("_mb", "_cpu"))}):
            values = [row[key] for row in samples if key in row]
            use[key] = {"mean": round(statistics.mean(values)), "max": max(values)}
        return use

    @staticmethod
    def _compare(name: str, rows: list[dict], ids: set[str], started: float, ended: float, skew: float) -> dict[str, Any]:
        answers: dict[str, list] = defaultdict(list)
        since = started + skew - 5  # this test's rows only, as in _finished
        for rid, at, detail in query(
            "SELECT request_id, created_at, detail_json FROM audit_log WHERE created_at >= to_timestamp(%s) "
            "AND stage='stage5.match' AND status='succeeded'", since,
        ):
            answers[rid].append((at.timestamp() - skew, detail))
        votes = Counter(
            r[0] for r in query("SELECT request_id FROM audit_log WHERE created_at >= to_timestamp(%s) "
                                "AND stage='stage6.voting' AND status='succeeded'", since)
        )
        delays, wrong, checked = defaultdict(list), [], 0
        for row in rows:
            if not row.get("names") and "faces" not in row or not row.get("request_id"):
                continue
            for at, detail in answers.get(row["request_id"], [])[:1]:
                delays[row["kind"]].append(at - row["sent_at"])
                if row["kind"] == "photo of somebody erased":
                    continue
                checked += 1
                got = sorted({f["display_name"] for f in detail.get("faces") or [] if f.get("matched")})
                if got != row["names"] or detail.get("face_count") != row["faces"]:
                    wrong.append({"request_id": row["request_id"], "want": [row["names"], row["faces"]], "got": [got, detail.get("face_count")]})
        done = sorted(a[0][0] for a in answers.values())
        everything = [d for values in delays.values() for d in values]
        events, notified = query(
            "SELECT (SELECT count(*) FROM events WHERE request_id NOT LIKE 'history:%%'), "
            "(SELECT count(*) FROM notifications n JOIN events e ON e.id = n.event_id "
            " WHERE n.status='sent' AND e.request_id NOT LIKE 'history:%%')"
        )[0]
        return {
            "test": name, "seconds": round(ended - started, 1),
            "uploads": len([r for r in rows if "status" in r and r["kind"] != "erased"]),
            "refused": dict(Counter(str(r["status"]) for r in rows if r.get("status") not in (None, 200, 202))),
            "accepted": len(ids), "refused_but_done": len(set(answers) - ids), "lost": len(ids - set(answers)), "twice": sum(1 for i in ids if len(answers[i]) > 1 or votes[i] > 1),
            "names_checked": checked, "names_wrong": len(wrong), "wrong": wrong[:5],
            "delay_p50": percentile(everything, 0.5), "delay_p95": percentile(everything, 0.95), "delay_max": percentile(everything, 1),
            "by_kind": {k: {"count": len(v), "p50": percentile(v, 0.5), "p95": percentile(v, 0.95)} for k, v in delays.items()},
            "done_per_second": round((len(done) - 1) / (done[-1] - done[0]), 1) if len(done) > 1 else None,
            "caught_up_after": round(max(0.0, done[-1] - ended), 1) if done else None,
            "events": events, "notified": notified,
        }


def show(result: dict[str, Any]) -> None:
    keys = ("uploads", "refused", "accepted", "lost", "twice", "refused_but_done", "names_wrong", "delay_p50", "delay_p95", "delay_max",
            "done_per_second", "caught_up_after", "events", "notified")
    print(f"\n[{result['test']}] " + "  ".join(f"{k}={result[k]}" for k in keys), flush=True)
    for name, web in result["web"].items():
        if name != "Aggregated":
            print(f"    {name}: {web}")
    for name, kind in result["by_kind"].items():
        print(f"    result of {name}: {kind}")
    print(f"    use: {result['use']}  notes: {result['notes']}", flush=True)


# --- the tests ---------------------------------------------------------------------------------


def smoke(t: LoadTest) -> None:
    t.load("smoke", {"Camera": 1}, 8)


def normal(t: LoadTest) -> None:
    t.load("normal", {"Camera": 1}, 45)


def cameras(t: LoadTest) -> None:
    for count in (2, 3, 4, 5, 10, 20):
        t.load(f"cameras-{count}", {"Camera": count}, {10: 20, 20: 15}.get(count, 40))


def rush(t: LoadTest) -> None:
    t.load("rush", {"Rush": 1}, 5, photos=500)


def two_workers(t: LoadTest) -> None:
    t.copy.start_worker(2)
    time.sleep(12)  # joins the queue and takes over some of the cameras
    t.load("two-workers", {"Camera": 20}, 15)
    t.copy.stop("worker2")
    time.sleep(15)  # until the first worker has all the cameras again


def groups(t: LoadTest) -> None:
    for kind in ("six", "crowd"):
        t.load(f"group-{kind}", {"Camera": 1}, 30, kinds=[kind], rate=0.5)


def visits(t: LoadTest) -> None:
    result = t.load("visits", {"Visitor": 50, "Clip": 5, "Camera": 1}, 5)
    rows = [json.loads(line) for line in (t.out / "visits/sent.jsonl").read_text().splitlines()]
    want = {(r["device"], r["visit_id"]): r["names"] for r in rows if r.get("visit_id")}
    got: dict[tuple, list] = defaultdict(list)
    for device, metadata in query("SELECT device_id, metadata_json FROM events WHERE request_id LIKE 'visit:%%' OR metadata_json ? 'visit_id'"):
        got[device, metadata.get("visit_id")].append(sorted({p["display_name"] for p in metadata.get("identities", [])}))
    result["notes"].update(
        visits=len(want), one_event=sum(1 for v in want if len(got[v]) == 1),
        right_names=sum(1 for v, names in want.items() if got[v] == [names]),
        wrong=[(v, want[v], got[v]) for v in want if got[v] != [want[v]]][:5],
    )
    print("    visits:", result["notes"], flush=True)


def many_people(t: LoadTest) -> None:
    import numpy as np

    rnd, have = np.random.default_rng(3), 0
    for count in (100, 1_000, 10_000):
        with psycopg.connect(DATABASE) as conn, conn.cursor() as cursor:
            people = [uuid.uuid4() for _ in range(count - have)]
            with cursor.copy("COPY identities (id, display_name, status) FROM STDIN") as copy:
                for i, person in enumerate(people):
                    copy.write_row((person, f"Made-up {have + i}", "active"))
            with cursor.copy("COPY identity_embeddings (id, identity_id, model_name, embedding) FROM STDIN") as copy:
                for person in people:
                    vector = rnd.normal(size=512)
                    vector /= np.linalg.norm(vector)
                    copy.write_row((uuid.uuid4(), person, ENV["EMBEDDING_MODEL_NAME"], "[" + ",".join(f"{x:.6f}" for x in vector) + "]"))
        have = count
        t.load(f"people-{count}", {"Camera": 2}, 25)
        started = time.time()
        answer = t.register("Alice", "single-0-0.jpg")
        t.results[-1]["notes"]["adding a photo"] = f"{answer.status_code} in {time.time() - started:.2f} s"
        print("   ", t.results[-1]["notes"], flush=True)
    with psycopg.connect(DATABASE) as conn:
        conn.execute("DELETE FROM identities WHERE display_name LIKE 'Made-up %'")


def register_and_erase(t: LoadTest) -> None:
    result = t.load("register-erase", {"Registrar": 2, "Camera": 1}, 40, people=5)
    with ThreadPoolExecutor(12) as pool:
        codes = Counter(a.status_code for a in pool.map(lambda i: t.register("Eve", f"single-5-{i % 10}.jpg"), range(12)))
    left = sum(
        query(f"SELECT count(*) FROM {table} x WHERE x::text LIKE '%%Temp-%%'")[0][0]
        for table in ("identities", "events", "notifications", "audit_log")
    )
    client = redis.from_url(ENV["REDIS_URL"], decode_responses=True)
    in_redis = sum("Temp-" in (client.get(k) or "") for k in client.scan_iter("fr:*") if client.type(k) == "string")
    erased = [r["identity_id"] for r in map(json.loads, (t.out / "register-erase/sent.jsonl").read_text().splitlines()) if r["kind"] == "erased"]
    keys = [r[0] for r in query(
        "SELECT DISTINCT detail_json->>'s3_key' FROM audit_log WHERE stage='stage5.match' AND status='succeeded' "
        "AND detail_json->>'identity_id' = ANY(%s)", erased)]
    stored = {o["Key"] for page in t.s3.get_paginator("list_objects_v2").paginate(Bucket=ENV["S3_BUCKET_RAW"]) for o in page.get("Contents", [])}
    result["notes"].update(
        erased=len(erased), names_left_in_database=left, names_left_in_redis=in_redis,
        their_photos=len(keys), their_photos_left=len(stored & set(keys)),
        face_data_left=query("SELECT count(*) FROM identity_embeddings e JOIN identities i ON i.id=e.identity_id WHERE i.status<>'active'")[0][0],
        twelve_at_once_same_name=dict(codes),
        people_created=query("SELECT count(*) FROM identities WHERE display_name='Eve'")[0][0],
    )
    print("    erase:", result["notes"], flush=True)
    with psycopg.connect(DATABASE) as conn:
        conn.execute("DELETE FROM identities WHERE display_name='Eve'")


def pages(t: LoadTest) -> None:
    t.load("pages", {"Reader": 10, "Camera": 2}, 40)


def bad_input(t: LoadTest) -> None:
    result = t.load("bad-input", {"BadInput": 4, "Camera": 2}, 40)
    rows = [json.loads(line) for line in (t.out / "bad-input/sent.jsonl").read_text().splitlines()]
    repeated: dict[str, set] = defaultdict(set)
    for r in rows:
        if r["kind"] == "repeated":
            repeated[r["key"]].add(r["request_id"])
    stored = t.s3.list_objects_v2(Bucket=ENV["S3_BUCKET_RAW"], Prefix="raw/badinput").get("KeyCount", 0)
    result["notes"].update(
        repeated_uploads=sum(1 for r in rows if r["kind"] == "repeated"), different_keys=len(repeated),
        keys_with_several_results=sum(1 for ids in repeated.values() if len(ids) > 1), photos_stored=stored,
    )
    print("    bad input:", result["notes"], flush=True)


def outage(stop, start, seconds: float = 10):
    def during() -> dict[str, Any]:
        time.sleep(12)
        stop()
        stopped = time.time()
        time.sleep(seconds)
        start()
        return {"outage_seconds": round(time.time() - stopped, 1)}

    return during


def restart_worker(t: LoadTest) -> None:
    """An ordinary restart, as after an update; "crash-worker" is the sudden one."""
    t.load("restart-worker", {"Camera": 2}, 30, outage(lambda: t.copy.stop("worker1"), t.copy.start_worker, 1))


def crash_worker(t: LoadTest) -> None:
    t.load(
        "crash-worker", {"Camera": 2}, 30,
        outage(lambda: t.copy.stop("worker1", signal.SIGKILL), t.copy.start_worker, 1),
    )


def failures(t: LoadTest) -> None:
    def service(name: str):
        return outage(lambda: t.copy.compose("kill", name), lambda: t.copy.compose("up", "-d", "--wait", name))

    t.load("crash-queue", {"Camera": 2}, 40, service("redpanda"))
    t.load("crash-database", {"Camera": 2}, 40, service("postgres"))


def steady(t: LoadTest) -> None:
    t.load("steady", {"Camera": 2, "Reader": 1}, 600, sample=10, reads=2)


# --- the dashboard, with a month of a busy site -----------------------------------------------------------

# 20 cameras for 30 days: a million events, each with a face; 20,000 registered people, 100,000 strangers.
HISTORY = {"events": 1_000_000, "people": 20_000, "strangers": 100_000, "days": 30, "cameras": 20}
PASSWORD = "Load-test-password-1"


def admin(method: str, path: str, **kwargs: Any) -> Any:
    answer = httpx.request(method, API + path, headers={"X-Admin-Token": ENV["ADMIN_API_TOKEN"]}, timeout=900, **kwargs)
    if answer.status_code >= 400:
        raise RuntimeError(f"{method} {path}: {answer.status_code} {answer.text[:300]}")
    return answer.json() if answer.content else None


def dashboard_config() -> dict[str, Any]:
    """What the pretend analysts look at: people, visits and cameras of the history."""
    return {
        "people_ids": [str(r[0]) for r in query("SELECT matched_identity_id FROM events WHERE matched_identity_id IS NOT NULL "
                                                 "ORDER BY random() LIMIT 300")],
        "event_ids": [str(r[0]) for r in query("SELECT id FROM events ORDER BY random() LIMIT 300")],
        "cameras": [r[0] for r in query("SELECT DISTINCT camera_name FROM events LIMIT 50")],
    }


def big_history(t: LoadTest) -> None:
    people = {p["display_name"]: p["identity_id"] for p in admin("GET", "/dashboard/api/people")}
    admin("PUT", f"/dashboard/api/people/{people['Bob']}/group", json={"group": "blocked"})
    admin("PUT", f"/dashboard/api/people/{people['Carol']}/group", json={"group": "vip"})
    t.load("history-real", {"Visitor": 30, "Camera": 2}, 20, kinds=["single", "six"])
    sys.path.insert(0, str(REPO / "loadtest"))
    from history import seed

    took = seed(DATABASE, model=ENV["EMBEDDING_MODEL_NAME"], **HISTORY)
    t.results.append({"test": "big-history", **HISTORY, **took})
    (t.out / "results.json").write_text(json.dumps(t.results, indent=1, default=str))
    print("\n[big-history]", took, flush=True)


def _timed(call, times: int) -> dict[str, Any]:
    spent, codes, size = [], Counter(), 0
    for _ in range(times):
        started = time.perf_counter()
        answer = call()
        spent.append(1000 * (time.perf_counter() - started))
        codes[answer.status_code] += 1
        size = len(answer.content)
    return {"p50_ms": percentile(spent, 0.5), "p95_ms": percentile(spent, 0.95), "max_ms": round(max(spent)),
            "codes": dict(codes), "bytes": size}


def dashboard_alone(t: LoadTest) -> None:
    """Each request of the dashboard on its own, ten times, with nothing else running: the time a person waits."""
    import numpy as np
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from fr_core import event_faces
    from fr_core.embeddings.store import nearest_first, search_matches

    config = dashboard_config()
    headers = {"X-Admin-Token": ENV["ADMIN_API_TOKEN"]}
    now = time.time()
    stamp = lambda seconds: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - seconds))  # noqa: E731
    asks = {
        "alerts (screen, every 4 s)": ("/dashboard/api/alerts", {"since": stamp(10)}),
        "overview today (home, every 15 s)": ("/dashboard/api/overview", {"since": time.strftime("%Y-%m-%dT00:00:00Z", time.gmtime(now)), "hours": 24}),
        "overview 7 days": ("/dashboard/api/overview", {"since": stamp(7 * 86400), "hours": 168}),
        "overview 30 days": ("/dashboard/api/overview", {"since": stamp(30 * 86400), "hours": 720}),
        "activity: newest": ("/dashboard/api/events", {"limit": 50}),
        "activity: page 10": ("/dashboard/api/events", {"limit": 50, "offset": 450}),
        "activity: one camera": ("/dashboard/api/events", {"limit": 50, "camera": config["cameras"][0]}),
        "activity: one person": ("/dashboard/api/events", {"limit": 50, "identity_id": config["people_ids"][0]}),
        "activity: strangers this week": ("/dashboard/api/events", {"limit": 50, "who": "strangers", "since": stamp(7 * 86400)}),
        "activity: blocked group": ("/dashboard/api/events", {"limit": 50, "group": "blocked"}),
        "activity: not dealt with": ("/dashboard/api/events", {"limit": 50, "new_only": "true"}),
        "activity: cameras list": ("/dashboard/api/cameras", {}),
        "a visit": ("/dashboard/api/events/" + config["event_ids"][0], {}),
        "people page (first 100, as the page asks)": ("/dashboard/api/people", {"limit": 100}),
        "people page 100": ("/dashboard/api/people", {"limit": 100, "offset": 9900}),
        "people: search a name": ("/dashboard/api/people", {"limit": 100, "search": "made-up 12"}),
        "people: everybody at once (API)": ("/dashboard/api/people", {}),
        "consent missing": ("/dashboard/api/people/consent-missing", {}),
        "download: last day": ("/dashboard/api/events.csv", {"since": stamp(86400)}),
        "download: everything (newest 10,000)": ("/dashboard/api/events.csv", {}),
        "access record": ("/dashboard/api/access-log", {"limit": 100}),
    }
    found: dict[str, Any] = {}
    for name, (path, params) in asks.items():
        found[name] = _timed(lambda path=path, params=params: httpx.get(API + path, params=params, headers=headers, timeout=300), 10)
        print(f"    {name}: {found[name]}", flush=True)
    photo = (t.photos / next(n for n, a in t.manifest.items() if a["kind"] == "reference")).read_bytes()
    found["search by photo (API, with the face model)"] = _timed(lambda: httpx.post(
        API + "/dashboard/api/search", headers=headers, files={"frame": ("p.jpg", photo, "image/jpeg")}, timeout=300), 10)
    print(f"    search by photo: {found['search by photo (API, with the face model)']}", flush=True)

    # The face searches alone, with the index and without it (exact), and whether they find the same.
    sys.path.insert(0, str(REPO / "loadtest"))
    from history import a_face

    rnd = np.random.default_rng(5)
    model = ENV["EMBEDDING_MODEL_NAME"]
    engine = create_engine(ENV["DATABASE_URL"])
    queries = [("person", int(n)) for n in rnd.integers(0, HISTORY["people"], 50)]
    queries += [("stranger", int(n)) for n in rnd.integers(0, HISTORY["strangers"], 50)]
    people_ids = {r[1]: r[0] for r in query("SELECT id, (regexp_match(display_name, '[0-9]+'))[1]::int FROM identities "
                                            "WHERE display_name LIKE 'Made-up %%'")}
    faces = [(kind, number, a_face(kind, number, rnd)) for kind, number in queries]

    match = float(ENV["MATCH_MIN_SIMILARITY"])

    def run(exact: bool) -> tuple[list, list, list, list, list]:
        people_found, events_found, people_ms, events_ms, as_dashboard = [], [], [], [], []
        with Session(engine) as session:
            if exact:
                session.execute(text("SET LOCAL enable_indexscan = off"))
                session.execute(text("SET LOCAL enable_bitmapscan = off"))
            for _kind, _number, face in faces:
                started = time.perf_counter()
                matches = search_matches(session, face, model_name=model, min_similarity=0.4)
                people_found.append([m.identity_id for m in matches])
                people_ms.append(1000 * (time.perf_counter() - started))
                started = time.perf_counter()
                if exact:  # every face compared: the closest 1,000 faces, then their visits
                    events_found.append([r[0] for r in session.execute(text(
                        "SELECT event_id FROM (SELECT event_id, embedding <=> CAST(:q AS vector) AS d FROM event_faces"
                        " WHERE model_name = :m ORDER BY d LIMIT 1000) x WHERE d <= 0.7"
                        " GROUP BY event_id ORDER BY min(d) LIMIT 50"), {"q": str(face), "m": model})])
                else:
                    events_found.append([f.event_id for f in event_faces.search(session, face, model_name=model, min_similarity=0.3, limit=50)])
                events_ms.append(1000 * (time.perf_counter() - started))
                if exact:  # without indexes it would read every face: not needed for the comparison
                    continue
                # As search by photo does: the faces of the people it looks like are compared as well.
                likely = [m.identity_id for m in matches[:5] if m.similarity >= match]
                as_dashboard.append([f.event_id for f in event_faces.search(
                    session, face, model_name=model, min_similarity=0.3, limit=50, people=likely)])
        return people_found, events_found, people_ms, events_ms, as_dashboard

    fast = run(exact=False)
    slow = run(exact=True)
    with Session(engine) as session:  # with this many people, matching must use the vector index
        nearest_first(session, 100)
        plan = "\n".join(session.execute(text(
            "EXPLAIN SELECT identity_id FROM identity_embeddings WHERE model_name = :m"
            " ORDER BY embedding <=> CAST(:q AS vector) LIMIT 100"), {"m": model, "q": str(faces[0][2])}).scalars())
    named = sum(1 for (kind, number, _), got in zip(faces, fast[0], strict=True)
                if kind == "person" and got[:1] == [people_ids[number]])
    same_people = sum(1 for a, b in zip(fast[0], slow[0], strict=True) if a[:1] == b[:1])
    def recall(found: list, kind: str) -> float | None:
        shares = [len(set(a) & set(b)) / len(b) for (k, _, _), a, b in zip(faces, found, slow[1], strict=True) if b and k == kind]
        return round(statistics.mean(shares), 4) if shares else None

    found["face search"] = {
        "matching a face, 20,000 people": {"index_p50_ms": percentile(fast[2], 0.5), "index_p95_ms": percentile(fast[2], 0.95),
                                           "exact_p50_ms": percentile(slow[2], 0.5), "exact_p95_ms": percentile(slow[2], 0.95),
                                           "right_person": f"{named} of 50", "same_as_exact": f"{same_people} of 100",
                                           "uses_vector_index": "ix_identity_embeddings_embedding_hnsw" in plan},
        "visits like a face, 1M faces": {"fingerprints_p50_ms": percentile(fast[3], 0.5), "fingerprints_p95_ms": percentile(fast[3], 0.95),
                                         "exact_p50_ms": percentile(slow[3], 0.5), "exact_p95_ms": percentile(slow[3], 0.95),
                                         "found_fingerprints_only": {k: recall(fast[1], k) for k in ("person", "stranger")},
                                         "found_as_dashboard": {k: recall(fast[4], k) for k in ("person", "stranger")},
                                         "visits_found_p50": percentile([len(x) for x in fast[1]], 0.5)},
    }
    print("    face search:", found["face search"], flush=True)
    t.results.append({"test": "dashboard-alone", "requests": found})
    (t.out / "results.json").write_text(json.dumps(t.results, indent=1, default=str))


def screens(t: LoadTest) -> None:
    t.load("screens-50", {"Screen": 50, "Camera": 2}, 120, keep=True)


def analysts(t: LoadTest) -> None:
    t.load("analysts-10", {"Analyst": 10, "Screen": 20, "Camera": 2}, 120, keep=True, **dashboard_config())


def cold_start(t: LoadTest) -> None:
    """Ten analysts and two cameras right after the database started with its memory empty: first without
    any warming up, then as installed (the worker warms up; the database reads in again what it had).

    Empty: the database stops, which empties its own memory, and Docker's file cache is emptied too
    (``drop_caches``, in a container of its own that may do so), as after a reboot of the server.
    """
    config = dashboard_config()  # before: it reads the visits itself
    found = {}
    for name, warm in (("cold-start-not-warmed", False), ("cold-start-warmed", True)):
        for process in ("api", "worker1"):
            t.copy.stop(process)
        with psycopg.connect(DATABASE, autocommit=True) as conn:
            conn.execute("ALTER SYSTEM RESET pg_prewarm.autoprewarm" if warm else "ALTER SYSTEM SET pg_prewarm.autoprewarm = off")
        t.copy.compose("stop", "postgres")
        subprocess.run(["docker", "run", "--rm", "--privileged", "redis:7-alpine", "sh", "-c",
                        "sync && echo 3 > /proc/sys/vm/drop_caches"], check=True, capture_output=True)
        t.copy.compose("up", "-d", "--wait", "postgres")
        t.copy.start("api", "fr_ingest", EMBEDDING_THREADS="2")
        t.copy.start("worker1", "fr_worker", WORKER_METRICS_PORT="9131", WORKER_WARM_UP=str(warm).lower())
        wait_until(lambda: httpx.get(f"{API}/healthz", timeout=5).status_code == 200, 120)
        result = t.load(name, {"Analyst": 10, "Screen": 20, "Camera": 2}, 120, keep=True, **config)
        found[name] = {"delay_p50": result["delay_p50"], "delay_p95": result["delay_p95"], "delay_max": result["delay_max"]}
    with psycopg.connect(DATABASE, autocommit=True) as conn:
        conn.execute("ALTER SYSTEM RESET pg_prewarm.autoprewarm")
    print("    cold start:", found, flush=True)


def sign_in(t: LoadTest) -> None:
    names = [f"loadtest-{n}" for n in range(100)]
    have = {u["username"] for u in admin("GET", "/dashboard/api/users")}
    for name in names:
        if name not in have:
            admin("POST", "/dashboard/api/users", json={"username": name, "display_name": name, "role": "viewer", "password": PASSWORD})
    t.load("sign-in-100", {"SignIn": 100, "Camera": 2}, 30, keep=True, accounts=names, password=PASSWORD)


def live_view(t: LoadTest) -> None:
    """One browser on the live view, then five, while two cameras send: how many pictures each browser gets
    answered a second, and how late the cameras are."""
    for browsers in (1, 5):
        name = f"live-view-{browsers}"
        result = t.load(name, {"LiveViewer": browsers, "Camera": 2}, 40, keep=True)
        rows = [json.loads(line) for line in (t.out / f"{name}/sent.jsonl").read_text().splitlines()]
        answered = sum(1 for r in rows if r["kind"] == "live answered")
        result["notes"].update(
            answered=answered, answered_a_second_each=round(answered / 40 / browsers, 2),
            busy_answers=sum(1 for r in rows if r["kind"] == "live busy"),
            paused_for_cameras=sum(1 for r in rows if r["kind"] == "live paused"),
        )
        print("    live view:", result["notes"], flush=True)


def zip_import(t: LoadTest) -> None:
    """500 photos in 50 folders while two cameras run. The test has only the four registered people's faces, so
    folders under other names are refused as somebody else; every photo is still looked at by the face model,
    which is what costs the time. Strangers' photos are left out: one would be registered under a new name,
    and the cameras' photos of them named so."""
    import io
    import zipfile

    singles = sorted(n for n, a in t.manifest.items() if a["kind"] == "single" and a["names"])
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for folder in range(50):
            for i in range(10):
                z.writestr(f"Import {folder}/{i}.jpg", (t.photos / singles[(folder * 10 + i) % len(singles)]).read_bytes())

    def during() -> dict[str, Any]:
        time.sleep(10)
        started = time.time()
        answer = admin("POST", "/dashboard/api/people/import", data={"consent_method": "written", "consent_confirmed": "true"},
                       files={"archive": ("people.zip", archive.getvalue(), "application/zip")})
        return {"import_seconds": round(time.time() - started, 1), "zip_mb": round(len(archive.getvalue()) / 1e6, 1),
                "totals": answer["totals"]}

    result = t.load("zip-import-500", {"Camera": 2}, 60, during, keep=True)
    for person in admin("GET", "/dashboard/api/people"):
        if person["display_name"].startswith("Import "):
            admin("DELETE", f"/identities/{person['identity_id']}", params={"erase": "true"})
    print("    import:", result["notes"], flush=True)


def delete_strangers(t: LoadTest) -> None:
    """Unknown visitors older than 20 days, deleted by the worker itself while two cameras run.

    The worker deletes in a thread of its own, beside the cameras' photos: for 20 s at a time, 10 s apart,
    while there is more. This shows what the cameras notice and how many visits go a minute. It starts a
    minute after the worker does.
    """
    old = "observed_at < now() - interval '20 days'"
    count = f"SELECT count(*) FILTER (WHERE recognition_status='unknown' AND {old}), count(*) FILTER (WHERE recognition_status<>'unknown') FROM events"
    before = query(count)[0]
    admin("PUT", "/dashboard/api/settings", json={"unknown_retention_days": 20})

    def during() -> dict[str, Any]:
        time.sleep(10)
        t.copy.stop("worker1")
        t.copy.start_worker()
        return {"worker_restarted": True}

    result = t.load("delete-strangers", {"Camera": 2}, 200, during, keep=True)
    after = query(count)[0]
    admin("DELETE", "/dashboard/api/settings")
    result["notes"].update(
        old_unknown_before=before[0], deleted=before[0] - after[0], known_before=before[1], known_after=after[1],
        visits_a_minute=round((before[0] - after[0]) / ((200 - 70) / 60)),
        faces_of_deleted_left=query("SELECT count(*) FROM event_faces f LEFT JOIN events e ON e.id=f.event_id WHERE e.id IS NULL")[0][0],
    )
    print("    delete strangers:", result["notes"], flush=True)


# The history lock of src/fr_core/db/locks.py: erasing holds it alone, and results wait for it.
HISTORY_LOCK = 0x46525246


def erase_at_scale(t: LoadTest) -> None:
    """Erasing a person (with their camera photos) when the audit log holds 10 million rows: about 13 hours
    of 20 cameras. Erasing looks through it for the photos that show them."""
    rows = query("SELECT count(*) FROM audit_log")[0][0]
    with psycopg.connect(DATABASE, autocommit=True) as conn:
        real = conn.execute("SELECT count(*) FROM audit_log").fetchone()[0]
        if not real:
            raise RuntimeError("no audit rows to copy: run some load first")
        started = time.time()
        conn.execute(
            """INSERT INTO audit_log (request_id, event_id, stage, status, message, detail_json, created_at)
               SELECT 'history:' || g || ':' || a.request_id, NULL, a.stage, a.status, a.message, a.detail_json,
                      now() - random() * interval '1 day'
               FROM generate_series(1, %(times)s) g CROSS JOIN audit_log a""",
            {"times": max(1, 10_000_000 // real)},
        )
        conn.execute("VACUUM ANALYZE audit_log")
        copied = round(time.time() - started, 1)
        size = conn.execute("SELECT pg_size_pretty(pg_total_relation_size('audit_log')), count(*) FROM audit_log").fetchone()
    person = query("SELECT id FROM identities WHERE display_name = 'Made-up 7'")[0][0]

    def erase() -> dict[str, Any]:
        time.sleep(10)
        held, watching = [], threading.Event()

        def watch() -> None:  # how long cameras could not save their results
            with psycopg.connect(DATABASE, autocommit=True) as conn:
                since = None
                while not watching.is_set():
                    locked = conn.execute(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND mode = 'ExclusiveLock'"
                        " AND granted AND classid = 0 AND objid = %s", (HISTORY_LOCK,),
                    ).fetchone()[0]
                    now = time.time()
                    if locked and since is None:
                        since = now
                    elif not locked and since is not None:
                        held.append(now - since)
                        since = None
                    time.sleep(0.05)

        watcher = threading.Thread(target=watch)
        watcher.start()
        started = time.time()
        admin("DELETE", f"/identities/{person}", params={"erase": "true"})
        seconds = time.time() - started
        time.sleep(0.5)
        watching.set()
        watcher.join()
        return {"erase_seconds": round(seconds, 1), "lock_held_seconds": [round(h, 2) for h in held]}

    # Everything kept: the history and the 10 million audit rows are what erasing has to search.
    loaded = t.load("erase-at-scale", {"Camera": 2}, 60, erase, keep=True, keep_audit=True)
    result = {"test": "erase-at-scale", "audit_rows": size[1], "audit_size": size[0], "copy_seconds": copied,
              "rows_before": rows, **loaded["notes"],
              "camera_delay_p95": loaded["delay_p95"], "camera_delay_max": loaded["delay_max"]}
    with psycopg.connect(DATABASE, autocommit=True) as conn:
        conn.execute("DELETE FROM audit_log WHERE request_id LIKE 'history:%%'")
    t.results.append(result)
    (t.out / "results.json").write_text(json.dumps(t.results, indent=1, default=str))
    print("\n[erase-at-scale]", result, flush=True)


def more_failures(t: LoadTest) -> None:
    def service(name: str):
        return outage(lambda: t.copy.compose("kill", name), lambda: t.copy.compose("up", "-d", "--wait", name))

    t.load("crash-redis", {"Camera": 2}, 40, service("redis"))
    t.load("crash-storage", {"Camera": 2}, 40, service("minio"))


def database_size() -> dict[str, int]:
    return dict(query("SELECT relname, pg_total_relation_size(oid) FROM pg_class WHERE relkind = 'r' AND relnamespace = "
                      "'public'::regnamespace"))


def soak(t: LoadTest) -> None:
    """An hour of two cameras, ten screens and two analysts: memory, and how fast the database grows."""
    before = database_size()
    result = t.load("soak", {"Camera": 2, "Screen": 10, "Analyst": 2}, 3600, sample=30, keep=True, **dashboard_config())
    after = database_size()
    photos = result["accepted"] or 1
    grew = {k: after[k] - before.get(k, 0) for k in after if after[k] - before.get(k, 0) > 0}
    audit_rows = query("SELECT count(*) FROM audit_log")[0][0]
    result["notes"].update(
        bytes_per_photo={k: round(v / photos) for k, v in sorted(grew.items(), key=lambda kv: -kv[1])[:8]},
        audit_rows_per_photo=round(audit_rows / photos, 2),
        gb_a_day_per_camera=round(sum(grew.values()) / photos * 2 * 86400 / 1e9, 2),
    )
    print("    soak:", result["notes"], flush=True)


TESTS = {
    f.__name__.replace("_", "-"): f
    for f in (smoke, normal, cameras, rush, two_workers, groups, visits, many_people, register_and_erase, pages,
              bad_input, restart_worker, crash_worker, failures, steady,
              big_history, dashboard_alone, screens, analysts, cold_start, sign_in, live_view, zip_import, delete_strangers,
              erase_at_scale, more_failures, soak)
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tests", nargs="*", metavar="test", help="one or more of: " + ", ".join(TESTS))
    parser.add_argument("--out", type=Path, default=REPO / "loadtest/results", help="where to write the results")
    parser.add_argument("--locust", default=shutil.which("locust"), help="path of the locust command")
    parser.add_argument("--keep", action="store_true",
                        help="leave the services and their data (Compose project fr-loadtest) for the next run: "
                             "a large history then needs to be made only once. Remove them with "
                             "'docker compose -p fr-loadtest down -v'")
    args = parser.parse_args()
    if unknown := set(args.tests) - set(TESTS):
        parser.error("unknown test: " + ", ".join(sorted(unknown)))
    if not args.locust:
        parser.error("locust is not installed; see loadtest/README.md")
    args.out.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="fr-loadtest-") as folder:
        copy = Copy(Path(folder))
        try:
            copy.up()
            test = LoadTest(copy, args.out.resolve(), args.locust)
            test.prepare()
            for name in args.tests or TESTS:
                try:
                    TESTS[name](test)
                except Exception as exc:  # the other tests can still tell something
                    print(f"\n[{name}] could not be completed: {exc!r}", flush=True)
        finally:
            copy.down(keep=args.keep)
            for log in Path(folder).glob("*.log"):
                shutil.copy(log, args.out)


if __name__ == "__main__":
    main()
