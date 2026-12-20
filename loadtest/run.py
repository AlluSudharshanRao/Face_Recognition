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
        self.start("api", "fr_ingest")
        self.start_worker()
        wait_until(lambda: httpx.get(f"{API}/healthz", timeout=5).status_code == 200, 60)

    def down(self) -> None:
        for name in list(self.processes):
            with contextlib.suppress(Exception):
                self.stop(name)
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
    """Memory (MB) and processor use (% of one core) of the API and the worker every few seconds."""

    def __init__(self, copy: Copy, every: float) -> None:
        super().__init__(daemon=True)
        self.copy, self.every, self.done = copy, every, threading.Event()
        self.rows: list[dict[str, Any]] = []

    @staticmethod
    def _seconds(text: str) -> float:
        total = 0.0
        for part in text.replace("-", ":").split(":"):
            total = total * 60 + float(part)
        return total

    def run(self) -> None:
        before: dict[int, tuple[float, float]] = {}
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
            with contextlib.suppress(psycopg.Error):
                row["done"] = query("SELECT count(*) FROM audit_log WHERE stage='stage5.match' AND status='succeeded'")[0][0]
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

    def load(self, name: str, users: dict[str, int], seconds: float, during=None, sample: float = 2, **config: Any):
        """Run Locust, wait until the worker is done with everything, and compare with what was sent."""
        with psycopg.connect(DATABASE, autocommit=True) as conn:
            conn.execute("TRUNCATE audit_log, notifications, events CASCADE")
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
            "--csv", str(folder / "locust"), "--html", str(folder / "report.html"), "--exit-code-on-error", "0",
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
            wait_until(lambda: waiting <= self._finished(), 420, every=1)
        except TimeoutError:
            notes["not_finished"] = len(waiting - self._finished())
        sampler.done.set()
        result = self._compare(name, rows, waiting, started, load_ended, skew)
        result.update(users=users, web=self._web(folder), notes=notes, use=self._use(sampler.rows), samples=sampler.rows)
        self.results.append(result)
        (self.out / "results.json").write_text(json.dumps(self.results, indent=1, default=str))
        show(result)
        return result

    @staticmethod
    def _finished() -> set[str]:
        return {
            r[0] for r in query(
                "SELECT request_id FROM audit_log WHERE (stage='stage6.voting' AND status='succeeded') "
                "OR stage='worker.failed'"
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
        for rid, at, detail in query(
            "SELECT request_id, created_at, detail_json FROM audit_log WHERE stage='stage5.match' AND status='succeeded'"
        ):
            answers[rid].append((at.timestamp() - skew, detail))
        votes = Counter(
            r[0] for r in query("SELECT request_id FROM audit_log WHERE stage='stage6.voting' AND status='succeeded'")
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
            "SELECT (SELECT count(*) FROM events), (SELECT count(*) FROM notifications WHERE status='sent')"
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


TESTS = {
    f.__name__.replace("_", "-"): f
    for f in (smoke, normal, cameras, rush, two_workers, groups, visits, many_people, register_and_erase, pages,
              bad_input, restart_worker, crash_worker, failures, steady)
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tests", nargs="*", metavar="test", help="one or more of: " + ", ".join(TESTS))
    parser.add_argument("--out", type=Path, default=REPO / "loadtest/results", help="where to write the results")
    parser.add_argument("--locust", default=shutil.which("locust"), help="path of the locust command")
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
            copy.down()
            for log in Path(folder).glob("*.log"):
                shutil.copy(log, args.out)


if __name__ == "__main__":
    main()
