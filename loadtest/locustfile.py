"""Pretend cameras and other clients for the load test. Started by run.py, which explains the setup.

Every upload is written to LOADTEST_SENT with the names it should lead to. The app answers before
the face is recognised, so run.py compares that list with the results afterwards.
"""

from __future__ import annotations

import itertools
import json
import os
import random
import time
import uuid
from pathlib import Path

import gevent
from gevent.pool import Group
from locust import FastHttpUser, task
from locust.exception import StopUser

CONFIG = json.loads(os.environ["LOADTEST_CONFIG"])
PHOTOS = Path(os.environ["LOADTEST_PHOTOS"])
MANIFEST = json.loads((PHOTOS / "manifest.json").read_text())
DATA = {name: (PHOTOS / name).read_bytes() for name in MANIFEST}
SENT = open(os.environ["LOADTEST_SENT"], "a", encoding="utf-8")  # noqa: SIM115
ADMIN = {"X-Admin-Token": os.environ["ADMIN_API_TOKEN"]}
SECONDS = float(CONFIG["seconds"])

numbers = itertools.count()
recent_ids: list[str] = ["none"]
working = 0


def photos(kind: str) -> list[str]:
    return [name for name, about in MANIFEST.items() if about["kind"] == kind]


class Client(FastHttpUser):
    """Works for a fixed time; when the last one is done and has its answers, Locust ends."""

    abstract = True
    concurrency = 64

    def on_start(self) -> None:
        global working
        working += 1
        self.number = next(numbers)
        self.device = f"{type(self).__name__.lower()}-{self.number}"
        self.sending = Group()
        self.until = time.time() + SECONDS

    @task
    def live(self) -> None:
        global working
        try:
            self.work()
            self.sending.join()
        finally:
            working -= 1
            if not working:
                self.environment.runner.quit()
        raise StopUser

    def work(self) -> None:
        raise NotImplementedError

    def on_schedule(self, every: float, do) -> None:
        """Real cameras do not wait for the previous answer, so neither does this."""
        due = time.time() + random.random() * every
        while due < self.until:
            gevent.sleep(max(0.0, due - time.time()))
            self.sending.spawn(do)
            due += every

    def upload(self, photo: str, *, label: str = "photo", **fields) -> str | None:
        sent_at = time.time()
        data = {"device_id": self.device, "camera_name": "front", "timestamp_ms": str(int(sent_at * 1000)), **fields}
        request_id = None
        with self.client.post(
            "/ingest/frame", name=f"send {label}", data=data, catch_response=True,
            files={"frame": (photo, DATA[photo], "image/jpeg")},
        ) as answer:
            if answer.status_code == 202:
                request_id = answer.json()["request_id"]
                recent_ids.append(request_id)
                del recent_ids[:-200]
            else:
                answer.failure(f"HTTP {answer.status_code}")
        about = MANIFEST[photo]
        self.note(
            kind=label, request_id=request_id, sent_at=sent_at, status=answer.status_code,
            names=about["names"], faces=about["faces"], visit_id=fields.get("visit_id"),
        )
        return request_id

    def note(self, **row) -> None:
        SENT.write(json.dumps({"device": self.device, **row}) + "\n")
        SENT.flush()


class Camera(Client):
    """Two photos a second, always; somebody else comes to the door every few seconds."""

    def work(self) -> None:
        choices = {kind: photos(kind) for kind in CONFIG.get("kinds", ["single"])}
        kinds, taken = list(choices), itertools.count(self.number)

        def send() -> None:
            count = next(taken)
            kind = kinds[count % len(kinds)]
            pool = choices[kind]
            if kind == "single":
                person = sorted({MANIFEST[p]["person"] for p in pool})[(count // 8 + self.number) % CONFIG.get("people", 6)]
                pool = [p for p in pool if MANIFEST[p]["person"] == person]
            self.upload(random.choice(pool), label=kind if len(kinds) > 1 or kind != "single" else "photo")

        self.on_schedule(1 / CONFIG.get("rate", 2), send)


class Rush(Client):
    """Many photos at the same moment."""

    def work(self) -> None:
        pool = photos("single")
        for i in range(CONFIG["photos"]):
            self.sending.spawn(self.upload, pool[i % len(pool)])


class Visitor(Client):
    """One person walks up to one door: six photos in three seconds."""

    def work(self) -> None:
        person = self.number % 6
        pool = [p for p in photos("single") if MANIFEST[p]["person"] == person]
        for i in range(6):
            self.upload(
                pool[i % len(pool)], label="visit photo", visit_id="evening", visit_end="true" if i == 5 else "false",
            )
            gevent.sleep(0.5)


class Clip(Client):
    """One video clip."""

    def work(self) -> None:
        clips = photos("video")
        clip, sent_at = clips[self.number % len(clips)], time.time()
        with self.client.post(
            "/ingest/video", name="send video", catch_response=True, files={"video": (clip, DATA[clip], "video/mp4")},
            data={"device_id": self.device, "camera_name": "front", "timestamp_ms": str(int(sent_at * 1000))},
        ) as answer:
            body = answer.json() if answer.status_code == 202 else {}
            if not body:
                answer.failure(f"HTTP {answer.status_code}")
        self.note(
            kind="video", sent_at=sent_at, status=answer.status_code, names=MANIFEST[clip]["names"],
            visit_id=body.get("visit_id"), request_ids=body.get("request_ids", []),
        )


class Reader(Client):
    """Pages and results that other programs and people look at."""

    def work(self) -> None:
        def read() -> None:
            path, name, headers = random.choice(
                [
                    (f"/ingest/result/{random.choice(recent_ids)}", "read result", {}),
                    (f"/ingest/result/{random.choice(recent_ids)}", "read result", {}),
                    ("/healthz", "read health", {}),
                    ("/tools/register", "read register page", {}),
                    ("/metrics", "read metrics", {}),
                    ("/identities", "read people", ADMIN),
                ]
            )
            self.client.get(path, name=name, headers=headers)

        self.on_schedule(1 / CONFIG.get("reads", 10), read)


class Registrar(Client):
    """Registers a person, shows them to a camera, and erases them again."""

    def work(self) -> None:
        pool = [p for p in photos("single") if MANIFEST[p]["person"] == 5]
        while time.time() < self.until:
            name = f"Temp-{uuid.uuid4().hex[:8]}"
            with self.client.post(
                "/identities/register", name="register person", headers=ADMIN, catch_response=True,
                data={"display_name": name, "separate_person": "true"},
                files={"frame": ("p.jpg", DATA[random.choice(pool)], "image/jpeg")},
            ) as answer:
                if answer.status_code != 201:
                    answer.failure(f"HTTP {answer.status_code}: {answer.text[:80]}")
                    gevent.sleep(1)
                    continue
                person = answer.json()["identity_id"]
            for photo in random.sample(pool, 3):
                self.upload(photo, label="photo of somebody erased")
            gevent.sleep(random.random() * 2)
            with self.client.delete(
                f"/identities/{person}?erase=true", name="erase person", headers=ADMIN, catch_response=True,
            ) as answer:
                if answer.status_code != 200:
                    answer.failure(f"HTTP {answer.status_code}: {answer.text[:80]}")
            self.note(kind="erased", name=name, identity_id=person, status=answer.status_code)


class BadInput(Client):
    """Uploads that must be refused, and the same upload sent again and again."""

    def work(self) -> None:
        good = DATA[photos("single")[0]]
        cases = {
            "text instead of photo": ("/ingest/frame", "frame", b"hello" * 100, {415, 422}),
            "empty photo": ("/ingest/frame", "frame", b"", {415, 422}),
            "cut-off photo": ("/ingest/frame", "frame", good[: len(good) // 2], {415, 422}),
            "6 MB photo": ("/ingest/frame", "frame", b"\xff\xd8" + b"\x00" * 6_000_000 + b"\xff\xd9", {413, 415}),
            "20 MB photo": ("/ingest/frame", "frame", b"\xff\xd8" + b"\x00" * 20_000_000 + b"\xff\xd9", {413}),
            "broken video": ("/ingest/video", "video", b"\x00" * 50_000, {415, 422}),
        }

        def send(name: str) -> None:
            path, field, data, expected = cases[name]
            with self.client.post(
                path, name=f"refuse {name}", files={field: ("x", data, "image/jpeg")}, catch_response=True,
                data={"device_id": self.device, "camera_name": "front", "timestamp_ms": "1"},
            ) as answer:
                if answer.status_code in expected:
                    answer.success()
                else:
                    answer.failure(f"HTTP {answer.status_code}")

        def repeat(key: str) -> None:
            body = {"device_id": self.device, "camera_name": "front", "timestamp_ms": "1"}
            with self.client.post(
                "/ingest/frame", name="same photo again", data=body, catch_response=True,
                files={"frame": ("x.jpg", good, "image/jpeg")}, headers={"Idempotency-Key": key},
            ) as answer:
                if answer.status_code in {202, 409}:  # 409: the first one is still being stored
                    answer.success()
            if answer.status_code == 202:
                self.note(kind="repeated", key=f"{self.device}/{key}", request_id=answer.json()["request_id"])

        turn = itertools.count()

        def one() -> None:
            i = next(turn)
            if i % 2:
                send(list(cases)[(i // 2) % len(cases)])
            else:
                repeat(str(i // 10))

        self.on_schedule(0.2, one)


# --- people using the dashboard ------------------------------------------------------------------------


class Screen(Client):
    """A control-room screen on the home page, all day: alerts every 4 s, the overview every 15 s, as the page does."""

    def work(self) -> None:
        since = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        midnight = time.strftime("%Y-%m-%dT00:00:00Z", time.gmtime())

        def alerts() -> None:
            with self.client.get("/dashboard/api/alerts", params={"since": since["at"]}, headers=ADMIN,
                                 name="screen: alerts", catch_response=True) as answer:
                if answer.status_code == 200:
                    since["at"] = answer.json()["now"]
                else:
                    answer.failure(f"HTTP {answer.status_code}")

        def overview() -> None:
            self.client.get("/dashboard/api/overview", params={"since": midnight, "hours": 24}, headers=ADMIN,
                            name="screen: overview today")

        self.sending.spawn(self.on_schedule, 15, overview)
        self.on_schedule(4, alerts)


class Analyst(Client):
    """Somebody looking into what happened: filters, pages, a visit, people, a download, a search; 3 s between."""

    def work(self) -> None:
        people, events, cameras = CONFIG["people_ids"], CONFIG["event_ids"], CONFIG["cameras"]
        week = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7 * 86400))
        day = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 86400))
        photo = DATA[photos("reference")[0]]
        asks = [
            ("activity: newest", lambda: self.get("/dashboard/api/events", limit=50)),
            ("activity: page 10", lambda: self.get("/dashboard/api/events", limit=50, offset=450)),
            ("activity: one camera", lambda: self.get("/dashboard/api/events", limit=50, camera=random.choice(cameras))),
            ("activity: one person", lambda: self.get("/dashboard/api/events", limit=50, identity_id=random.choice(people))),
            ("activity: strangers this week", lambda: self.get("/dashboard/api/events", limit=50, who="strangers", since=week)),
            ("activity: blocked group", lambda: self.get("/dashboard/api/events", limit=50, group="blocked")),
            ("activity: not dealt with", lambda: self.get("/dashboard/api/events", limit=50, new_only="true")),
            ("activity: cameras list", lambda: self.get("/dashboard/api/cameras")),
            ("a visit", lambda: self.get(f"/dashboard/api/events/{random.choice(events)}")),
            ("overview: 7 days", lambda: self.get("/dashboard/api/overview", since=week, hours=168)),
            ("people page", lambda: self.get("/dashboard/api/people", limit=100)),
            ("people: search a name", lambda: self.get("/dashboard/api/people", limit=50, search=f"made-up {random.randint(1, 20000)}")),
            ("download: last day", lambda: self.get("/dashboard/api/events.csv", since=day)),
            ("access record", lambda: self.get("/dashboard/api/access-log", limit=100)),
            ("search by photo", lambda: self.client.post("/dashboard/api/search", headers=ADMIN, name="search by photo",
                                                         files={"frame": ("p.jpg", photo, "image/jpeg")})),
        ]
        while time.time() < self.until:
            name, ask = random.choice(asks)
            self.label = name
            ask()
            gevent.sleep(3)

    def get(self, path: str, **params) -> None:
        self.client.get(path, params=params, headers=ADMIN, name=self.label)


class SignIn(Client):
    """Somebody starting their shift: signs in with their own account, then the page asks who they are now and then."""

    def work(self) -> None:
        number = self.number % len(CONFIG["accounts"])
        with self.client.post("/dashboard/api/sign-in", name="sign in", catch_response=True,
                              json={"username": CONFIG["accounts"][number], "password": CONFIG["password"]}) as answer:
            if answer.status_code != 200:
                answer.failure(f"HTTP {answer.status_code}")
                return
            cookie = answer.headers.get("set-cookie", "").split(";")[0]
        while time.time() < self.until:
            self.client.get("/dashboard/api/me", headers={"Cookie": cookie}, name="signed in: who am I")
            gevent.sleep(5)


class LiveViewer(Client):
    """A browser on the live view, as the page sends pictures: the next one when the answer says (its share of
    the live pictures a second, at least 120 ms later), or after Retry-After when it is told to wait."""

    def work(self) -> None:
        pool = photos("single")
        viewer = uuid.uuid4().hex
        while time.time() < self.until:
            began = time.time()
            wait = 0.12
            with self.client.post("/dashboard/api/live", headers=ADMIN, name="live picture", catch_response=True,
                                  data={"viewer": viewer},
                                  files={"frame": ("p.jpg", DATA[random.choice(pool)], "image/jpeg")}) as answer:
                if answer.status_code == 503:
                    answer.success()  # the page says so and sends the next one later
                    self.note(kind="live paused" if "cameras" in answer.text else "live busy")
                    wait = float(answer.headers.get("Retry-After") or 1)
                elif answer.status_code != 200:
                    answer.failure(f"HTTP {answer.status_code}")
                else:
                    self.note(kind="live answered")
                    wait = max(0.12 - (time.time() - began), answer.json().get("next_in_ms", 0) / 1000)
            gevent.sleep(max(0.0, wait))
