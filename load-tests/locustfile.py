"""Load test: 20 students take their vivas at once (M19, PBI-55, design section 16).

A lecturer watches the Vivas list meanwhile. The run fails (exit code 1) if a student
ever gets an error, if more vivas run at once than the assignment's cap, or if a viva
is not submitted and scored at the end. Set-up and commands: engineering guide 7.3.

LOAD_TEST_SPEED=10 makes the students 10 times faster, for a quick check of the script.
Multiply FAKE_TOKENS_PER_MINUTE by the same number. Bursts are then easier on the limit
than in real time, so the result that counts comes from a run at speed 1.
"""

import logging
import os
import random
import time
from datetime import UTC, datetime
from itertools import count

import gevent
from gevent.lock import Semaphore
from locust import HttpUser, constant, events, task
from locust.exception import StopUser

logger = logging.getLogger(__name__)

API = "/api/v1"
PASSWORD = "VivaCode-Demo-2026"
LECTURER = "lecturer@vivacode.test"
COURSE_CODE = "LOAD101"
STUDENTS = 20
ORIGIN = os.environ.get("FRONTEND_URL", "http://localhost:3000")
SPEED = float(os.environ.get("LOAD_TEST_SPEED", "1"))

# Seconds, as in the browser (ST4), with the default timings.
QUEUE_POLL = 5
READ_ALOUD = 4
THINKING = (3, 10)
ANSWERING = (20, 80)
TRANSCRIPT_SHOWN = 3
# About 45 seconds of speech; the fake provider doesn't listen to it.
ANSWER_AUDIO = os.urandom(180_000)

SCORING_WAIT = 300
WATCH_EVERY = 1


class Progress:
    """What the students and the lecturer have seen, for the checks at the end."""

    def __init__(self) -> None:
        self.numbers = count(1)
        self.lock = Semaphore()
        self.submitted = 0
        self.stopped = 0
        self.queued: set[int] = set()
        self.longest_wait = 0.0
        self.cap = 0
        self.most_in_progress = 0
        self.most_waiting = 0
        self.scored = 0
        self.lecturer_done = False
        self.problems: list[str] = []


progress = Progress()


def pause(seconds: float) -> None:
    time.sleep(seconds / SPEED)


class ApiUser(HttpUser):
    """Signs in and calls the API the way the browser does."""

    abstract = True
    wait_time = constant(0)

    def sign_in(self, email: str) -> None:
        self.client.headers["Origin"] = ORIGIN
        # A new connection each time. The server closes an idle one after 5 seconds, just as
        # a waiting student asks again; a browser then sends the request again by itself.
        self.client.headers["Connection"] = "close"
        self.client.get(f"{API}/health", name="GET /health")
        self.send("POST", "/auth/login", json={"email": email, "password": PASSWORD})

    def send(self, method: str, path: str, *, name: str | None = None, **kwargs):
        """One API call. Any error stops this user: the test has already failed."""
        headers = {"X-CSRF-Token": self.client.cookies.get("csrf_token", "")}
        headers |= kwargs.pop("headers", {})
        with self.client.request(
            method,
            API + path,
            name=f"{method} {name or path}",
            headers=headers,
            catch_response=True,
            **kwargs,
        ) as response:
            # 0: no answer at all. `ok` would raise then, and Locust would run the task again.
            if response.status_code == 0:
                error = f"no answer ({response.error})"
            elif response.ok:
                return response.json() if response.content else None
            else:
                error = f"{response.status_code} {response.text[:200]}"
            response.failure(error)
        progress.problems.append(f"{method} {name or path}: {error}")
        raise StopUser


class Student(ApiUser):
    fixed_count = STUDENTS

    def on_start(self) -> None:
        self.number = next(progress.numbers)
        self.sign_in(f"loadtest{self.number:02d}@vivacode.test")

    def on_stop(self) -> None:
        with progress.lock:
            progress.stopped += 1

    @task
    def run_viva(self) -> None:
        try:
            self.take_viva()
        except StopUser:
            raise
        except Exception as error:
            # Not raised: Locust would run the task again and again.
            logger.exception("Student %s stopped", self.number)
            progress.problems.append(f"Student {self.number}: {error!r}")
        raise StopUser

    def take_viva(self) -> None:
        viva = self.send("GET", "/me/vivas")[0]["id"]
        self.viva = viva
        details = self.on_viva("GET", "")
        self.on_viva(
            "POST", "/consent", json={"consent_version": details["consent"]["version"]}
        )
        pause(random.uniform(5, 30))
        self.on_viva(
            "POST",
            "/mic-check",
            files={"file": ("check.webm", ANSWER_AUDIO[:20_000], "audio/webm")},
        )
        self.on_viva("POST", "/mic-check/confirm")
        self.tab = {"X-Viva-Tab": self.on_viva("POST", "/attach")["tab_token"]}

        started = self.on_viva("POST", "/start", headers=self.tab)
        if started["state"] == "waiting":
            self.wait_for_a_place()
        while (following := self.on_viva("GET", "/next", headers=self.tab))["turn"]:
            self.answer(following["turn"]["id"])
        if following["state"] != "deciding":
            progress.problems.append(
                f"A viva ended in {following['state']}, not after its last question."
            )
            raise StopUser
        self.on_viva("POST", "/finish", headers=self.tab)
        progress.submitted += 1

    def on_viva(self, method: str, rest: str, **kwargs):
        return self.send(
            method, f"/vivas/{self.viva}{rest}", name=f"/vivas/[id]{rest}", **kwargs
        )

    def wait_for_a_place(self) -> None:
        progress.queued.add(self.number)
        since = time.monotonic()
        while self.on_viva("GET", "/queue", headers=self.tab)["position"] > 0:
            pause(QUEUE_POLL)
        progress.longest_wait = max(progress.longest_wait, time.monotonic() - since)

    def answer(self, turn_id: str) -> None:
        pause(READ_ALOUD + random.uniform(*THINKING))
        recorded_at = datetime.now(UTC).isoformat()
        pause(random.uniform(*ANSWERING))
        self.on_viva(
            "POST",
            "/answers",
            headers=self.tab,
            data={
                "turn_id": turn_id,
                "speech_start_ms": random.randint(500, 4000),
                "pauses_ms": "[]",
                "recorded_at": recorded_at,
            },
            files={"audio": ("answer.webm", ANSWER_AUDIO, "audio/webm")},
        )
        pause(TRANSCRIPT_SHOWN)


class Lecturer(ApiUser):
    """Watches the Vivas list, then waits for the last viva to be scored."""

    fixed_count = 1

    def send(self, *args, **kwargs):
        """An error for the lecturer ends the run: nobody else can end it or see the scores."""
        try:
            return super().send(*args, **kwargs)
        except StopUser:
            self.end_run()
            raise

    def end_run(self) -> None:
        """In the background: `quit` stops this user too, and would never get to its end."""
        gevent.spawn(self.environment.runner.quit)

    def on_start(self) -> None:
        self.sign_in(LECTURER)
        courses = self.send("GET", "/courses")["items"]
        course = next((c for c in courses if c["code"] == COURSE_CODE), None)
        if course is None:
            progress.problems.append(
                f"No course {COURSE_CODE}: run python -m vivacode.seed --load-test."
            )
            self.end_run()
            raise StopUser
        details = self.send("GET", f"/courses/{course['id']}", name="/courses/[id]")
        self.assignment = details["assignments"][0]["id"]
        details = self.send(
            "GET", f"/assignments/{self.assignment}", name="/assignments/[id]"
        )
        progress.cap = details["settings"]["concurrency_cap"]
        self.students_done_at: float | None = None

    @task
    def watch(self) -> None:
        listed = self.send(
            "GET",
            f"/assignments/{self.assignment}/vivas",
            name="/assignments/[id]/vivas",
        )
        live = listed["live"]
        progress.most_in_progress = max(progress.most_in_progress, live["in_progress"])
        progress.most_waiting = max(progress.most_waiting, live["waiting"])
        progress.scored = sum(row["averages"] is not None for row in listed["items"])

        if progress.stopped >= STUDENTS and self.students_done_at is None:
            self.students_done_at = time.monotonic()
        if self.students_done_at is not None:
            waited = time.monotonic() - self.students_done_at
            if progress.scored >= progress.submitted or waited > SCORING_WAIT:
                progress.lecturer_done = True
                self.end_run()
                raise StopUser
        time.sleep(WATCH_EVERY)


@events.init.add_listener
def check_users(environment, **_kwargs) -> None:
    """Without -u, Locust starts one student and no lecturer, and never ends."""
    options = environment.parsed_options
    if options and options.headless and options.num_users != STUDENTS + 1:
        raise SystemExit(
            f"Run with -u {STUDENTS + 1}: {STUDENTS} students and the lecturer."
        )


@events.quitting.add_listener
def check(environment, **_kwargs) -> None:
    """Print what happened, and fail the run unless every check passes."""
    checks = {
        "no student or lecturer got an error": not progress.problems,
        f"all {STUDENTS} vivas were submitted": progress.submitted == STUDENTS,
        f"at most {progress.cap} vivas ran at once": 0
        < progress.most_in_progress
        <= progress.cap,
        "the others waited in the queue": len(progress.queued)
        >= STUDENTS - progress.cap
        > 0,
        "every viva was scored": progress.lecturer_done and progress.scored == STUDENTS,
    }
    print(f"\nLoad test at speed {SPEED:g}")
    print(f"  Most vivas at once: {progress.most_in_progress} (cap {progress.cap})")
    print(
        f"  Queued: {len(progress.queued)} students, at most {progress.most_waiting} at a time"
    )
    print(
        f"  Longest wait for a place: {progress.longest_wait * SPEED / 60:.0f} minutes"
    )
    for name, passed in checks.items():
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    for problem in progress.problems[:10]:
        print(f"        {problem}")
    environment.process_exit_code = 0 if all(checks.values()) else 1
