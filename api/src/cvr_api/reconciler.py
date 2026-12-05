"""Moves every unfinished job forward, and makes sure its machine ends up destroyed.

The API process runs `tick` on a timer. All state lives in the database, so a
restarted container picks up where the last one stopped.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .db import Event, Job, as_utc, utcnow
from .orchestrator import Orchestrator, Phase
from .spec import parse_duration

log = logging.getLogger("cvr.reconciler")

FINAL_STATES = ("succeeded", "failed", "cancelled")
TEARDOWN_RETRY_SECONDS = 120


def add_event(job: Job, kind: str, message: str = "") -> None:
    job.events.append(Event(kind=kind, message=message))


def begin_teardown(job: Job, outcome: str, reason: str = "") -> None:
    """Record how the job ended and start destroying its machine. First outcome wins."""
    if job.state in FINAL_STATES or job.state == "tearing_down":
        return
    now = utcnow()
    job.outcome = outcome
    job.reason = reason or None
    job.state = "tearing_down"
    job.finished_at = now
    job.teardown_started_at = now
    add_event(job, outcome, reason)


class Reconciler:
    def __init__(self, sessions: sessionmaker, orchestrator: Orchestrator, settings: Settings):
        self.sessions = sessions
        self.orchestrator = orchestrator
        self.settings = settings
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="reconciler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.wait(self.settings.reconcile_interval_seconds):
            try:
                self.tick()
            except Exception:
                log.exception("reconciler tick failed")

    def tick(self) -> None:
        with self.sessions() as db:
            ids = db.scalars(select(Job.id).where(Job.state.not_in(FINAL_STATES))).all()
        for job_id in ids:
            # One transaction per job, so one job's failure cannot hold up the others.
            try:
                with self.sessions.begin() as db:
                    job = db.get(Job, job_id, with_for_update=True)
                    if job is not None:
                        self._step(db, job)
            except Exception:
                log.exception("reconcile failed for %s", job_id)

    def _step(self, db: Session, job: Job) -> None:
        now = utcnow()
        if job.state in ("launching", "running"):
            if job.cancel_requested:
                begin_teardown(job, "cancelled", "cancelled on request")
            elif self._overdue(job, now):
                pass  # _overdue began the teardown
            else:
                self._follow(job, now)
        if job.state == "tearing_down":
            self._teardown(job, now)

    def _overdue(self, job: Job, now: dt.datetime) -> bool:
        started = as_utc(job.started_at)
        if job.state == "running" and started:
            limit = parse_duration(job.spec.get("max_runtime", "1h"))
            if now > started + dt.timedelta(seconds=limit):
                begin_teardown(job, "failed", f"ran past max_runtime ({job.spec['max_runtime']})")
                return True
        created = as_utc(job.created_at)
        if job.state == "launching" and created:
            limit = self.settings.launch_timeout_seconds
            if now > created + dt.timedelta(seconds=limit):
                begin_teardown(job, "failed", f"no machine was running after {limit // 60} min")
                return True
        return False

    def _follow(self, job: Job, now: dt.datetime) -> None:
        status = self.orchestrator.poll(job.cluster, job.launch_ref)
        if status.phase is Phase.LAUNCHING:
            return
        if status.phase is Phase.RUNNING:
            mark_running(job, now)
        elif status.phase is Phase.SUCCEEDED:
            mark_running(job, now)
            begin_teardown(job, "succeeded")
        elif status.phase is Phase.FAILED:
            begin_teardown(job, "failed", status.detail)
        elif status.phase is Phase.CANCELLED:
            begin_teardown(job, "cancelled", status.detail)
        elif status.phase is Phase.GONE:
            begin_teardown(job, "failed", status.detail or "the machine disappeared")

    def _teardown(self, job: Job, now: dt.datetime) -> None:
        requested = as_utc(job.teardown_requested_at)
        if requested is None or (now - requested).total_seconds() > TEARDOWN_RETRY_SECONDS:
            try:
                self.orchestrator.teardown(job.cluster, job.launch_ref)
            except Exception as exc:
                add_event(job, "teardown_error", str(exc)[:500])
                log.exception("teardown failed for %s", job.id)
            job.teardown_requested_at = now
        if not self.orchestrator.exists(job.cluster, job.launch_ref):
            job.state = job.outcome or "failed"
            job.torn_down_at = utcnow()
            add_event(job, "torn_down", "machine confirmed gone")


def mark_running(job: Job, now: dt.datetime) -> None:
    if job.state == "launching":
        job.state = "running"
        job.started_at = now
        add_event(job, "running")
