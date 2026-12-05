"""Claim processing queue on Postgres, and the worker that drains it.

Why Postgres and not SQS: the job row is written in the same transaction as
the claim, so there is never a claim without a job or a job without a claim,
and no extra service to run locally. `FOR UPDATE SKIP LOCKED` lets any number
of workers take jobs without taking the same one twice.

A job is retried with backoff when processing raises. A job whose worker died
(crash, deploy) is taken again when its lease runs out. After the last attempt
the job is failed and `claim.processing_failed` goes to the audit log, which
ends the claim's live progress stream with an error for an operator to see.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from claimpilot.audit import AuditEvent, record
from claimpilot.db.models import ActorType, Claim, ClaimJob, JobStatus

log = logging.getLogger(__name__)

BACKOFF_SECONDS = (30, 120, 600)


def enqueue(session: Session, claim: Claim, max_attempts: int) -> ClaimJob:
    job = ClaimJob(claim_id=claim.id, max_attempts=max_attempts)
    session.add(job)
    return job


@dataclass(frozen=True)
class Taken:
    job_id: uuid.UUID
    claim_number: str
    attempt: int
    max_attempts: int


def _now() -> datetime:
    return datetime.now(UTC)


def take(session: Session, worker_id: str, lease_seconds: int) -> Taken | None:
    """Lock the next ready job for this worker, or return None."""
    now = _now()
    job = session.scalars(
        select(ClaimJob)
        .where(
            or_(
                (ClaimJob.status == JobStatus.QUEUED) & (ClaimJob.run_after <= now),
                (ClaimJob.status == JobStatus.RUNNING) & (ClaimJob.locked_until < now),
            )
        )
        .order_by(ClaimJob.run_after)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.locked_by = worker_id
    job.locked_until = now + timedelta(seconds=lease_seconds)
    claim = session.get(Claim, job.claim_id)
    if claim is None:  # pragma: no cover - cascade delete
        job.status = JobStatus.FAILED
        return None
    return Taken(job.id, claim.claim_number, job.attempts, job.max_attempts)


def finish(session: Session, taken: Taken, error: BaseException | None) -> JobStatus:
    job = session.get(ClaimJob, taken.job_id)
    if job is None:  # pragma: no cover
        return JobStatus.FAILED
    job.locked_by = job.locked_until = None
    if error is None:
        job.status, job.finished_at, job.last_error = JobStatus.DONE, _now(), None
        return job.status
    message = f"{type(error).__name__}: {error}"[:2000]
    job.last_error = message
    if job.attempts < job.max_attempts:
        delay = BACKOFF_SECONDS[min(job.attempts - 1, len(BACKOFF_SECONDS) - 1)]
        job.status, job.run_after = JobStatus.QUEUED, _now() + timedelta(seconds=delay)
        log.warning(
            "claim %s attempt %d failed, retry in %ds: %s",
            taken.claim_number,
            job.attempts,
            delay,
            message,
        )
        return job.status
    job.status, job.finished_at = JobStatus.FAILED, _now()
    record(
        session,
        AuditEvent(
            actor_type=ActorType.SYSTEM,
            actor_id="worker",
            event_type="claim.processing_failed",
            claim_id=job.claim_id,
            payload={"error": message[:500], "attempts": job.attempts},
        ),
    )
    log.error("claim %s failed after %d attempts: %s", taken.claim_number, job.attempts, message)
    return job.status


class Worker:
    """Takes jobs one at a time and runs `process(claim_number, attempt)` on each."""

    def __init__(
        self,
        open_session: Callable[[], object],
        process: Callable[[str, int], None],
        *,
        lease_seconds: int = 900,
        poll_seconds: float = 1.0,
        name: str | None = None,
    ) -> None:
        self.open_session = open_session
        self.process = process
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self.id = name or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.stop = threading.Event()

    def run_once(self) -> bool:
        """Process one job if there is one. Returns whether a job was processed."""
        with self.open_session() as s:  # type: ignore[attr-defined]
            taken = take(s, self.id, self.lease_seconds)
        if taken is None:
            return False
        error: BaseException | None = None
        try:
            self.process(taken.claim_number, taken.attempt)
        except Exception as e:
            log.exception("claim %s failed to process", taken.claim_number)
            error = e
        with self.open_session() as s:  # type: ignore[attr-defined]
            finish(s, taken, error)
        return True

    def drain(self) -> int:
        """Process jobs until none is ready (tests and the API's quick path)."""
        n = 0
        while self.run_once():
            n += 1
        return n

    def run_forever(self) -> None:
        """Poll until `stop` is set; a job in progress is always finished first."""
        log.info("worker %s started", self.id)
        while not self.stop.is_set():
            try:
                busy = self.run_once()
            except Exception:
                log.exception("worker %s: queue error", self.id)
                busy = False
            if not busy:
                self.stop.wait(self.poll_seconds)
        log.info("worker %s stopped", self.id)
