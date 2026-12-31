# SPDX-License-Identifier: AGPL-3.0-only
# services/job_lifecycle.py
"""
State transitions of analysis jobs and slice jobs after admission, shared by the workers,
the API (cancel) and the reconciler. Every transition locks the job row and checks the
admission slot's generation (fencing, PVIZ-RELAUNCH-003 §2):

  claim       queued -> running. Only if the slot still holds this job at the job's
              admission_generation; sets the run lease. A duplicate or stale queue entry,
              or one for a job the reconciler already gave up on, claims nothing.
  heartbeat   extends the run lease every HEARTBEAT seconds while the worker runs; if the
              slot no longer holds the job at that generation, the worker is FENCED.
  finish      running/cancel_requested/queued -> a terminal state (completed, failed,
              canceled), the usage reservation settled and the slot released, in ONE
              transaction, and only by the holder of the current generation. A fenced
              worker's finish changes nothing (it must not publish).
  requeue     running -> queued for the next attempt (worker retry): same job, same slot,
              same generation, same reservation; retry_count + 1.
  requeue_lost  running -> queued after the attempt's WORKER was lost (its process died, or
              its lease expired): same job, same slot and reservation, retry_count + 1, but a
              NEW generation, so whatever is left of the lost worker is fenced exactly as if
              the job had been failed. Only while retry_count < max_retries.

Job status vocabulary: queued, running, completed, failed, cancel_requested, canceled.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Union

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from s0.models import AdmissionSlot, Job, SliceJob
from services.admission import POOL, QUEUE_LEASE, release_slot, settle_usage
from services.job_secrets import discard_job_token
from services.redaction import redact
from services.security_events import security_event

log = logging.getLogger(__name__)

# Outcomes that mean a job hit a resource limit or lost its worker (security_event
# "worker_resource_failure": repeated ones from one user are an abuse signal).
RESOURCE_FAILURES = frozenset({"WORKER_LOST", "QUEUE_TIMEOUT", "ANALYSIS_TIMEOUT", "ANALYSIS_MEMORY_LIMIT",
                               "CLONE_TIMEOUT", "SLICE_BUDGET_EXCEEDED",
                               "REPO_TOO_LARGE_BYTES", "REPO_TOO_MANY_FILES", "REPO_TOO_MANY_SLOC",
                               "BUNDLE_TOO_LARGE", "SLICE_TIMEOUT"})

HEARTBEAT_SECONDS = int(os.getenv("PVIZ_LEASE_HEARTBEAT_SECONDS", "60"))
# A running job's slot lease; extended by the heartbeat. If the worker dies, the
# reconciler reclaims the slot once this has passed without a heartbeat.
RUN_LEASE = timedelta(seconds=int(os.getenv("PVIZ_RUN_LEASE_SECONDS", "300")))

Target = Union[Job, SliceJob]
TERMINAL = ("completed", "failed", "canceled")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _model(kind: str):
    return Job if kind == "analysis" else SliceJob


def _holder_column(kind: str):
    return AdmissionSlot.job_id if kind == "analysis" else AdmissionSlot.slice_job_id


def _locked(db: Session, kind: str, target_id: uuid.UUID) -> Optional[Target]:
    return db.execute(select(_model(kind)).where(_model(kind).id == target_id).with_for_update()
                      .execution_options(populate_existing=True)).scalar_one_or_none()


def _slot_holds(db: Session, kind: str, target: Target) -> bool:
    if target.admission_slot_no is None:
        return False
    slot = db.execute(select(AdmissionSlot).where(
        AdmissionSlot.pool == POOL[kind], AdmissionSlot.slot_no == target.admission_slot_no).with_for_update()
    ).scalar_one_or_none()
    return (slot is not None and slot.generation == target.admission_generation
            and getattr(slot, "job_id" if kind == "analysis" else "slice_job_id") == target.id)


def _set_lease(db: Session, kind: str, target: Target, lease: timedelta) -> None:
    db.execute(text(
        "UPDATE admission_slots SET leased_until = now() + make_interval(secs => :s) "
        "WHERE pool = :pool AND slot_no = :slot AND generation = :gen"),
        {"s": lease.total_seconds(), "pool": POOL[kind], "slot": target.admission_slot_no,
         "gen": target.admission_generation})


@dataclass
class Claim:
    target: Target
    generation: int


def claim(db: Session, kind: str, target_id: uuid.UUID, *, run_lease: timedelta = RUN_LEASE) -> Optional[Claim]:
    """queued -> running, fenced by the slot generation. None if this delivery must not run."""
    try:
        target = _locked(db, kind, target_id)
        if target is None or target.status != "queued" or not _slot_holds(db, kind, target):
            db.rollback()
            return None
        target.status = "running"
        if target.started_at is None:
            target.started_at = _now()
        _set_lease(db, kind, target, run_lease)
        generation = target.admission_generation
        db.commit()
        return Claim(target, generation)
    except BaseException:
        db.rollback()
        raise


def still_holder(db: Session, kind: str, target_id: uuid.UUID, generation: int) -> bool:
    """Without locks: is this worker still the slot's holder at `generation`?"""
    row = db.execute(text(
        f"SELECT 1 FROM admission_slots s JOIN {'jobs' if kind == 'analysis' else 'slice_jobs'} t "
        "ON t.admission_slot_no = s.slot_no WHERE t.id = :t AND s.pool = :pool AND s.generation = :gen "
        f"AND s.{'job_id' if kind == 'analysis' else 'slice_job_id'} = :t"),
        {"t": target_id, "pool": POOL[kind], "gen": generation}).first()
    db.rollback()
    return row is not None


def cancel_requested(db: Session, kind: str, target_id: uuid.UUID) -> bool:
    status = db.execute(select(_model(kind).status).where(_model(kind).id == target_id)).scalar_one_or_none()
    db.rollback()
    return status == "cancel_requested"


def finish(db: Session, kind: str, target_id: uuid.UUID, *, generation: Optional[int], status: str,
           usage_state: str, error_code: Optional[str] = None, error_message: Optional[str] = None,
           reason: Optional[str] = None, measured: Optional[dict[str, Optional[int]]] = None,
           fields: Optional[dict[str, Any]] = None, from_statuses: tuple[str, ...] = ("running", "cancel_requested"),
           require_holder: bool = True, expect_attempt: Optional[int] = None) -> bool:
    """Move the target to a terminal `status`, settle its usage and free its slot — all or
    nothing. With require_holder, only the holder of `generation` may do it (fencing); with
    expect_attempt, only while the job is still at that attempt (retry_count)."""
    assert status in TERMINAL
    try:
        target = _locked(db, kind, target_id)
        if target is None or target.status not in from_statuses:
            db.rollback()
            return False
        if require_holder and (target.admission_generation != generation or not _slot_holds(db, kind, target)):
            db.rollback()
            return False
        if expect_attempt is not None and getattr(target, "retry_count", None) != expect_attempt:
            db.rollback()
            return False
        now = _now()
        target.status = status
        target.error_code = error_code
        target.error_message = redact(error_message)[:4000] if error_message else None
        target.completed_at = now                       # the time the job ended, whatever the outcome
        if status == "canceled" and kind == "analysis":
            target.canceled_at = now
        for k, v in (fields or {}).items():
            setattr(target, k, v)
        settle_usage(db, kind=kind, target_id=target.id, state=usage_state, reason=reason or error_code,
                     **(measured or {}))
        release_slot(db, pool=POOL[kind], slot_no=target.admission_slot_no,
                     generation=target.admission_generation, target_id=target.id)
        user_id = getattr(target, "user_id", None)
        db.commit()
        if error_code in RESOURCE_FAILURES:
            security_event("worker_resource_failure", kind=kind, target=str(target_id), user=str(user_id),
                           code=error_code, usage=usage_state)
        if kind == "analysis":
            # The job has ENDED, by whichever route got here (the worker, the reconciler, a lost work horse): a private
            # repository's access token has no further use, so delete it now instead of leaving it until its expiry
            # (2026-12 security review: only the worker's own exit did). A requeue for another attempt never comes
            # through here, so a retry still finds its token. Best effort: the state above is already committed.
            try:
                discard_job_token(target_id)
            except Exception as _exc:
                log.warning("could not discard the access token of job %s: %s", target_id, redact(repr(_exc)))
        return True
    except BaseException:
        db.rollback()
        raise


def requeue(db: Session, job_id: uuid.UUID, *, generation: int, error_code: str, error_message: str) -> Optional[int]:
    """Worker retry: running -> queued for the next attempt, keeping slot and reservation.
    Returns the new attempt number, or None if this worker is no longer the holder."""
    try:
        job = _locked(db, "analysis", job_id)
        if job is None or job.status != "running" or job.admission_generation != generation \
                or not _slot_holds(db, "analysis", job):
            db.rollback()
            return None
        job.retry_count += 1
        job.status = "queued"
        job.error_code = error_code
        job.error_message = redact(error_message)[:4000]
        _set_lease(db, "analysis", job, QUEUE_LEASE)
        attempt = job.retry_count
        db.commit()
        return attempt
    except BaseException:
        db.rollback()
        raise


def requeue_lost(db: Session, job_id: uuid.UUID, *, generation: Optional[int], error_message: str,
                 require_holder: bool = True, expect_attempt: Optional[int] = None) -> Optional[int]:
    """The worker of a RUNNING analysis attempt is gone (REMEDIATION Phase 2, item 4): give the job
    its next attempt instead of failing it, while it has retries left. The slot stays with the job
    under a new generation (the lost worker, if any of it is still alive, is fenced: its heartbeat,
    checkpoints and finish all fail and it publishes nothing); the reservation stays reserved; the
    queue lease starts again. Returns the new attempt number, or None when nothing was changed
    (not running, a cancel is pending, no retry left, not the holder, another attempt): the
    caller then finishes the job as before."""
    try:
        job = _locked(db, "analysis", job_id)
        if job is None or job.status != "running" or job.retry_count >= job.max_retries:
            db.rollback()
            return None
        if expect_attempt is not None and job.retry_count != expect_attempt:
            db.rollback()
            return None
        if require_holder and job.admission_generation != generation:
            db.rollback()
            return None
        if not _slot_holds(db, "analysis", job):
            db.rollback()
            return None
        bumped = db.execute(text(
            "UPDATE admission_slots SET generation = generation + 1, "
            "leased_until = now() + make_interval(secs => :s) "
            "WHERE pool = :pool AND slot_no = :slot AND generation = :gen AND job_id = :job"),
            {"s": QUEUE_LEASE.total_seconds(), "pool": POOL["analysis"], "slot": job.admission_slot_no,
             "gen": job.admission_generation, "job": job.id}).rowcount
        if bumped != 1:
            db.rollback()
            return None
        job.admission_generation += 1
        job.retry_count += 1
        job.status = "queued"
        job.error_code = "WORKER_LOST"
        job.error_message = redact(error_message)[:4000]
        attempt, user_id = job.retry_count, job.user_id
        db.commit()
        security_event("worker_resource_failure", kind="analysis", target=str(job_id), user=str(user_id),
                       code="WORKER_LOST", usage="reserved", retry=attempt)
        return attempt
    except BaseException:
        db.rollback()
        raise


class Heartbeat:
    """Extends the run lease every HEARTBEAT_SECONDS on its own connection; `fenced` is set
    as soon as the slot no longer holds (target, generation)."""

    def __init__(self, session_factory, kind: str, target: Target, generation: int,
                 *, interval: int = HEARTBEAT_SECONDS, lease: timedelta = RUN_LEASE):
        self.kind, self.target_id, self.generation = kind, target.id, generation
        self.slot_no, self.interval, self.lease = target.admission_slot_no, interval, lease
        self._factory, self._stop = session_factory, threading.Event()
        self.fenced = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"lease-{target.id}", daemon=True)

    def _beat(self) -> None:
        column = "job_id" if self.kind == "analysis" else "slice_job_id"
        with self._factory() as db:
            n = db.execute(text(
                "UPDATE admission_slots SET leased_until = now() + make_interval(secs => :s) "
                f"WHERE pool = :pool AND slot_no = :slot AND generation = :gen AND {column} = :t"),
                {"s": self.lease.total_seconds(), "pool": POOL[self.kind], "slot": self.slot_no,
                 "gen": self.generation, "t": self.target_id}).rowcount
            db.commit()
        if n != 1:
            self.fenced.set()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self._beat()
            except Exception as e:  # a missed beat is retried; the lease covers several
                log.warning("lease heartbeat for %s failed: %r", self.target_id, e)
            if self.fenced.is_set():
                log.error("lease lost for %s %s (generation %s): fenced", self.kind, self.target_id, self.generation)
                return

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=10)
