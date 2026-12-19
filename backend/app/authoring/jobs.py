"""PostgreSQL work queue for online authoring.

The task lock serialises events, quota reservations, decisions and publication.
I/O takes place outside the lock. Every write (including a heartbeat) is fenced
with the active attempt token and the exact revision that was claimed.
"""

import time
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event, Thread
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.admin.authoring import owned_task
from app.authoring.opencode import RunError
from app.authoring.records import active_run, event, get_draft, repair_validation, usage
from app.db.models import AuthoringRun as Run
from app.db.models import AuthoringTask as Task

TTL = 90


class Stale(Exception):
    """The worker no longer owns this job. No further writes."""


class Rejected(RunError):
    def __init__(self, code, feedback):
        super().__init__(code)
        self.feedback = feedback


@dataclass(frozen=True)
class Budget:
    # Limits per task. Charge unreported attempts at the maximum reservation.
    requests: int = 256
    input: int = 6_000_000
    output: int = 240_000

    def reserve(self, calls, size, limit):
        def tokens(row, field):
            return row["actual"][field] if "actual" in row else row[field]

        if (
            len(calls) >= self.requests
            or sum(tokens(row, "prompt_tokens") for row in calls) + size > self.input
            or sum(tokens(row, "completion_tokens") for row in calls) + limit
            > self.output
        ):
            raise RunError("BUDGET")
        return {"prompt_tokens": size, "completion_tokens": limit}


def claim(factory, budget=Budget()):
    now = int(time.time())
    running = aliased(Run)
    busy = (
        select(running.id)
        .where(running.creator == Run.creator, running.status == "running")
        .exists()
    )
    # Only lock the parent. All other writers use the same lock order. A
    # concurrent transaction for another task of this author can still race us,
    # in which case the unique partial index elects the winner.
    query = (
        select(Task)
        .join(Run, Run.task_id == Task.task_id)
        .where(
            ((Run.status == "queued") & (Run.available_at <= now) & ~busy)
            | ((Run.status == "running") & (Run.deadline <= now))
        )
        .order_by(Run.available_at, Run.created_at, Run.id)
        .with_for_update(of=Task, skip_locked=True)
        .limit(1)
    )
    try:
        with factory.begin() as db:
            task = db.scalar(query)
            if task is None:
                return None
            job = active_run(db, task.task_id)
            if (
                not job
                or job.creator != task.creator
                or job.available_at > now
                or job.deadline > now
            ):
                return None
            job.attempts += 1
            job.lease = uuid4().hex
            job.status = "running"
            job.updated_at = now
            job.step = "resume" if job.attempts > 1 else "start"
            job.deadline = now + TTL
            event(
                db,
                task.task_id,
                job.item_key,
                job.step,
                {"attempt": job.attempts},
                job.id,
            )
            return Lease(factory, job, budget)
    except IntegrityError as exc:
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", "")
            == "ix_authoring_runs_running_author"
        ):
            return None
        raise


class Lease:
    def __init__(self, factory, job, budget):
        self.factory = factory
        self.budget = budget
        self.owner = job.creator
        self.task = job.task_id
        self.item = job.item_key
        self.id = job.id
        self.token = job.lease
        self.action = job.action
        self.attempt = job.attempts
        self.revision = job.revision
        self.digest = job.digest
        self.review_groups: dict[str, str] = {}
        self.lost = Event()
        self.last = 0.0

    @contextmanager
    def transaction(self):
        if self.lost.is_set():
            raise Stale()
        with self.factory.begin() as db:
            owned_task(db, self.task, self.owner, lock=True)
            job = db.get(Run, self.id)
            draft = get_draft(db, self.task, self.item)
            now = int(time.time())
            if (
                not job
                or job.status != "running"
                or job.lease != self.token
                or job.deadline <= now
                or job.creator != self.owner
                or job.item_key != self.item
                or job.task_id != self.task
                or draft.revision != job.revision
                or draft.digest != job.digest
                or job.revision != self.revision
                or job.digest != self.digest
            ):
                raise Stale()
            job.deadline = now + TTL
            yield db, job, draft

    def check(self):
        if self.lost.is_set():
            raise Stale()
        if time.monotonic() - self.last > 1:
            with self.transaction():
                self.last = time.monotonic()

    @contextmanager
    def keep_alive(self):
        stop = Event()

        def pulse():
            while not stop.wait(TTL / 4):
                try:
                    with self.transaction():
                        pass
                except Exception:
                    self.lost.set()
                    return

        thread = Thread(target=pulse, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=3)

    def record(self, db, job, kind, data=None):
        job.updated_at = int(time.time())
        event(db, self.task, self.item, kind, data, self.id)

    def step(self, name, **data):
        with self.transaction() as (db, job, _):
            job.step = name
            group = name.removeprefix("reuse_").partition("_repair")[0]
            if group in self.review_groups:
                data["review_questions"] = self.review_groups[group]
            # Refreshed pages start at the next event cursor. Retain the
            # current unit of work, without any prompt or tool payload.
            current = {
                k: data[k]
                for k in ("sample", "sample_index", "review_questions")
                if k in data
            }
            if current or job.checkpoint.get("progress"):
                job.checkpoint = {**job.checkpoint, "progress": current}
            self.record(db, job, "progress", dict(step=name, **data))

    def save(self, **changes):
        with self.transaction() as (_, job, _draft):
            job.checkpoint = {**job.checkpoint, **changes}

    def capacity(self, db, size, limit):
        rows = db.scalars(select(Run.calls).where(Run.task_id == self.task))
        return self.budget.reserve([c for row in rows for c in row], size, limit)

    def reserve(self, size, limit, *, model=None, effort="none"):
        with self.transaction() as (db, job, _):
            charge = self.capacity(db, size, limit)
            job.calls = [
                *job.calls,
                dict(**charge, role=job.step, model=model, effort=effort),
            ]
            self.record(db, job, "request", dict(count=len(job.calls)))

    def meter(self, actual):
        if (
            any(type(v) is not int or v < 0 for v in actual.values())
            or not actual.get("prompt_tokens")
            or "completion_tokens" not in actual
        ):
            raise RunError("MODEL_USAGE")
        with self.transaction() as (db, job, _):
            if not job.calls or "actual" in job.calls[-1]:
                raise RunError("MODEL_USAGE")
            job.calls = [*job.calls[:-1], {**job.calls[-1], "actual": actual}]
            self.record(db, job, "usage", usage(job.calls))

    def complete(self, db, job):
        job.status = "done"
        job.step = "done"
        job.lease = None
        job.deadline = 0
        self.record(db, job, "done", dict(action=job.action))

    def fail(self, code, feedback=None, *, repair=False):
        with self.transaction() as (db, job, draft):
            job.lease = None
            job.deadline = 0
            job.error_code = code
            job.status = (
                "paused"
                if code
                in (
                    "BUDGET",
                    "MODEL_LIMIT",
                    "MODEL_LENGTH",
                    "MODEL_STALLED",
                    "MODEL_QUOTA",
                    "MODEL_FORBIDDEN",
                    "MODEL_CONFIGURATION",
                    "MODEL_MISMATCH",
                    "INTERRUPTED",
                    "TIMEOUT",
                )
                else "failed"
            )
            if code == "MODEL_LIMIT":
                # Do not replay an unfinished turn. Enforce the delay on the
                # next explicit attempt too, across tasks owned by this account.
                job.available_at = int(time.time()) + min(
                    300, 15 * 2 ** min(4, job.attempts - 1)
                )
            if job.action in ("plan", "draft"):
                draft.session = {}
            if (
                job.action == "release"
                and draft.status == "review"
                and (
                    (
                        job.step == "approval"
                        and code == "MATERIALS"
                        and not job.checkpoint.get("trial_started")
                    )
                    or code == "TRIAL_CONTRAST"
                )
            ):
                # An ordinary release must not silently retry a disputed trial.
                # Only a separate acknowledgement bound to its results can resume it.
                if code == "TRIAL_CONTRAST" and job.checkpoint.get("trials"):
                    job.status = "paused"
                draft.status = "draft"
            if feedback:
                job.checkpoint = {**job.checkpoint, "feedback": feedback}
            draft.updated_at = int(time.time())
            self.record(db, job, job.status, dict(code=code, step=job.step))
            if repair:
                repair_validation(db, draft, job)
