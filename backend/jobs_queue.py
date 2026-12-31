# SPDX-License-Identifier: AGPL-3.0-only
# jobs_queue.py
"""
RQ queues (on Valkey) for the two workers.

RQ is only the delivery mechanism. Capacity and state live in PostgreSQL (admission_slots,
jobs, slice_jobs): a queue entry carries only ids, and a worker runs a job only if it can
claim it under the slot's generation (services/job_lifecycle.py). So:
  * a duplicate entry (an enqueue retried after a timeout, a reconciler resubmission) is
    claimed by at most one delivery; the others do nothing;
  * an entry that arrives after the job was canceled or given up on does nothing;
  * no credential is ever an RQ argument (AP-A02-07: public repositories only).

RQ job ids are deterministic per attempt, so "is this attempt queued?" has one answer for
the API, the worker's retry path and the reconciler.
"""
from __future__ import annotations

from services.trace import swallowed, warn_swallowed  # trace component (docs/DEBUGGING.md)

import os
from typing import Optional

import redis
from rq import Queue
from rq.exceptions import NoSuchJobError
from rq.job import Job as RQJob

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

# Bounded socket operations: an unreachable broker fails the enqueue within seconds instead
# of hanging the API request (the reconciler enqueues later).
redis_conn = redis.from_url(REDIS_URL, socket_connect_timeout=5, socket_timeout=5)

analysis_queue = Queue("analysis", connection=redis_conn)
slice_queue = Queue("slices", connection=redis_conn)

# Task functions are enqueued by dotted path: the API never imports the workers (and,
# through them, the analyzer and slicer).
ANALYSIS_TASK = "workers.analysis_task.run_full_analysis_job"
SLICE_TASK = "workers.slice_task.run_slice_job"

# RQ job timeout of one analysis attempt (clone + analysis + upload); exceeding it ends the
# attempt with ANALYSIS_TIMEOUT.
ANALYSIS_JOB_TIMEOUT = int(os.getenv("PVIZ_ANALYSIS_JOB_TIMEOUT_SECONDS", "1800"))
SLICE_JOB_TIMEOUT = int(os.getenv("PVIZ_SLICE_JOB_TIMEOUT_SECONDS", "900"))

# RQ states in which a job will still run (or is running).
LIVE_RQ_STATES = frozenset({"created", "queued", "started", "deferred", "scheduled"})


def analysis_rq_job_id(job_id: str, attempt: int = 0) -> str:
    return f"pviz-analysis-{job_id}-{attempt}"


def slice_rq_job_id(slice_job_id: str) -> str:
    return f"pviz-slice-{slice_job_id}"


def rq_job_state(rq_job_id: str, connection=None) -> Optional[str]:
    """RQ status of a job id, or None if RQ has no such job."""
    try:
        job = RQJob.fetch(rq_job_id, connection=connection or redis_conn)
    except NoSuchJobError as _exc:
        swallowed("jobs_queue:rq_job_state", _exc)
        return None
    status = job.get_status(refresh=False)
    return getattr(status, "value", status)


def _enqueue_once(queue: Queue, func: str, args: tuple, rq_job_id: str, timeout: int) -> bool:
    """Enqueue unless RQ already has this job id. Returns True if enqueued."""
    if rq_job_state(rq_job_id, connection=queue.connection) is not None:
        return False
    queue.enqueue(func, *args, job_id=rq_job_id, job_timeout=timeout, result_ttl=3600, failure_ttl=7 * 86400)
    return True


def enqueue_analysis_job(job_id: str, *, attempt: int = 0) -> bool:
    """Enqueue one attempt of an admitted analysis job. Idempotent per (job_id, attempt);
    raises if the broker is unavailable or does not answer in time."""
    return _enqueue_once(analysis_queue, ANALYSIS_TASK, (job_id, attempt), analysis_rq_job_id(job_id, attempt),
                         ANALYSIS_JOB_TIMEOUT)


def enqueue_slice_job(slice_job_id: str) -> bool:
    """Enqueue an admitted slice job (idempotent per slice job)."""
    return _enqueue_once(slice_queue, SLICE_TASK, (slice_job_id,), slice_rq_job_id(slice_job_id), SLICE_JOB_TIMEOUT)


def discard_rq_job(rq_job_id: str) -> bool:
    """Best effort: remove a queued entry that must not run (canceled or reclaimed job). A
    running or already-removed entry is left alone; the claim fencing makes it harmless."""
    try:
        job = RQJob.fetch(rq_job_id, connection=redis_conn)
    except NoSuchJobError as _exc:
        swallowed("jobs_queue:discard_rq_job", _exc)
        return False
    except Exception as _exc:
        warn_swallowed("jobs_queue:discard_rq_job", _exc)
        return False
    try:
        if job.get_status(refresh=False) in ("queued", "deferred", "scheduled"):
            job.cancel()
            job.delete()
            return True
    except Exception:
        pass
    return False
