# SPDX-License-Identifier: AGPL-3.0-only
# services/reconciler.py
"""
The reconciler: crash recovery, dispatch recovery and retention for the free service.

Deployment role: its own long-running service (`python -m services.reconciler --loop`,
deploy/docker-compose.yml `reconciler`), one pass every PVIZ_RECONCILE_INTERVAL_SECONDS
(default 60). Passes are serialized across processes by a PostgreSQL advisory lock
(pg_try_advisory_lock): a second instance skips the pass. Every pass is idempotent — every
change is guarded by state (and the slot generation), so a crash mid-pass is repaired by
the next pass. Each pass logs one JSON summary line ("RECONCILE {...}"); exit code 0.

Passes, in order:

 1. Expired leases (admission_slots held, leased_until < now), FOR UPDATE SKIP LOCKED:
      queued job            -> failed QUEUE_TIMEOUT          usage released
      running job           -> queued for its next attempt (WORKER_LOST recorded, usage still
                               reserved, slot kept under a new generation) while it has
                               retries left; then failed WORKER_LOST, usage released
      cancel_requested job  -> canceled                      usage released
      queued/running slice  -> failed WORKER_LOST            usage released
    The slot is freed with generation + 1: a late worker of the old generation is fenced
    (its heartbeat, checkpoints and finish all fail; it publishes nothing). Any RQ entry
    left for the job is discarded.
 2. Dispatch: queued jobs / slice jobs older than PVIZ_DISPATCH_GRACE_SECONDS whose current
    attempt has no live RQ entry are enqueued under the deterministic id (a lost or
    unconfirmed enqueue; duplicates are harmless: the worker claim is fenced).
 3. Consistency: a slot held by a target that is no longer queued/running/cancel_requested
    is freed; a reservation of a terminal target is closed as released ("reconciled").
 4. Retention: expired idempotency records are deleted; signup IP prefixes older than 30
    days are cleared; artifacts past jobs.artifacts_expire_at are deleted from storage and
    unlinked (PVIZ_ARTIFACT_RETENTION_DAYS, set when a job completes), and with them the stored
    outputs of every slice job made from that job (they are excerpts of the same bundle).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, null, select, text, update
from sqlalchemy.orm import Session

from s0.identity import purge_signup_ip_prefixes
from s0.models import AdmissionSlot, IdempotencyRecord, Job, SliceJob, UsageEvent

log = logging.getLogger("reconciler")

INTERVAL_SECONDS = int(os.getenv("PVIZ_RECONCILE_INTERVAL_SECONDS", "60"))
DISPATCH_GRACE = timedelta(seconds=int(os.getenv("PVIZ_DISPATCH_GRACE_SECONDS", "30")))
BATCH = int(os.getenv("PVIZ_RECONCILE_BATCH", "100"))
_LOCK_KEY = 0x50565A5245434E  # "PVZRECN"
ACTIVE = ("queued", "running", "cancel_requested")
# error_code of a COMPLETED slice job whose stored outputs were deleted with its source job's artifacts
SLICE_OUTPUT_EXPIRED = "ARTIFACT_EXPIRED"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expired_leases(db: Session, stats: Counter) -> None:
    from jobs_queue import analysis_rq_job_id, discard_rq_job, enqueue_analysis_job, slice_rq_job_id
    from services import job_lifecycle as life

    rows = db.execute(
        select(AdmissionSlot.pool, AdmissionSlot.slot_no, AdmissionSlot.job_id, AdmissionSlot.slice_job_id)
        .where(AdmissionSlot.leased_until < _now(),
               (AdmissionSlot.job_id.is_not(None)) | (AdmissionSlot.slice_job_id.is_not(None)))
        .limit(BATCH).with_for_update(skip_locked=True)).all()
    db.rollback()       # each target is handled under its own row lock by job_lifecycle.finish
    for pool, slot_no, job_id, slice_job_id in rows:
        kind, target_id = ("analysis", job_id) if job_id else ("slice", slice_job_id)
        model = Job if kind == "analysis" else SliceJob
        target = db.get(model, target_id)
        db.rollback()
        if target is None:
            continue
        if target.status == "queued":
            status, code, msg = "failed", "QUEUE_TIMEOUT", "The job was not started within its queue lease."
        elif target.status == "cancel_requested":
            status, code, msg = "canceled", "CANCELED", "Canceled by user (worker gone)."
        else:
            status, code, msg = "failed", "WORKER_LOST", "The worker stopped responding (crash, restart or memory limit)."
            if kind == "analysis":
                # Phase 2 item 4: a lost worker is not the repository's fault; retry within max_retries.
                lost_attempt = target.retry_count
                nxt = life.requeue_lost(db, target_id, generation=None, require_holder=False,
                                        error_message=msg + " The job was queued again.")
                if nxt is not None:
                    stats["lease_expired_analysis_worker_lost_requeued"] += 1
                    discard_rq_job(analysis_rq_job_id(str(target_id), lost_attempt))
                    try:
                        enqueue_analysis_job(str(target_id), attempt=nxt)
                    except Exception as e:      # the dispatch pass enqueues it
                        log.warning("enqueue of job %s attempt %s failed: %r", target_id, nxt, e)
                    continue
        done = life.finish(db, kind, target_id, generation=None, status=status, usage_state="released",
                           error_code=code, error_message=msg, from_statuses=ACTIVE, require_holder=False)
        if done:
            stats[f"lease_expired_{kind}_{code.lower()}"] += 1
            discard_rq_job(analysis_rq_job_id(str(target_id), getattr(target, "retry_count", 0))
                           if kind == "analysis" else slice_rq_job_id(str(target_id)))


def _dispatch(db: Session, stats: Counter) -> None:
    from jobs_queue import (LIVE_RQ_STATES, analysis_rq_job_id, enqueue_analysis_job, enqueue_slice_job,
                            rq_job_state, slice_rq_job_id)

    cutoff = _now() - DISPATCH_GRACE
    jobs = db.execute(select(Job.id, Job.retry_count).where(Job.status == "queued", Job.created_at < cutoff)
                      .limit(BATCH)).all()
    slices = db.execute(select(SliceJob.id).where(SliceJob.status == "queued", SliceJob.created_at < cutoff)
                        .limit(BATCH)).scalars().all()
    db.rollback()
    for job_id, attempt in jobs:
        if rq_job_state(analysis_rq_job_id(str(job_id), attempt)) not in LIVE_RQ_STATES:
            try:
                if enqueue_analysis_job(str(job_id), attempt=attempt):
                    stats["dispatched_jobs"] += 1
            except Exception as e:
                stats["dispatch_errors"] += 1
                log.warning("dispatch of job %s failed: %r", job_id, e)
    for sid in slices:
        if rq_job_state(slice_rq_job_id(str(sid))) not in LIVE_RQ_STATES:
            try:
                if enqueue_slice_job(str(sid)):
                    stats["dispatched_slice_jobs"] += 1
            except Exception as e:
                stats["dispatch_errors"] += 1
                log.warning("dispatch of slice job %s failed: %r", sid, e)


def _consistency(db: Session, stats: Counter) -> None:
    freed = db.execute(text(
        "UPDATE admission_slots s SET job_id = NULL, slice_job_id = NULL, leased_until = NULL, "
        "generation = s.generation + 1 "
        "WHERE (s.job_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.id = s.job_id "
        "AND j.status IN ('queued','running','cancel_requested'))) "
        "OR (s.slice_job_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM slice_jobs sj WHERE sj.id = s.slice_job_id "
        "AND sj.status IN ('queued','running')))")).rowcount
    closed = db.execute(text(
        "UPDATE usage_events u SET state = 'released', reason = 'reconciled', updated_at = now() "
        "WHERE u.state = 'reserved' AND ("
        "(u.job_id IS NOT NULL AND EXISTS (SELECT 1 FROM jobs j WHERE j.id = u.job_id "
        "AND j.status IN ('completed','failed','canceled'))) OR "
        "(u.slice_job_id IS NOT NULL AND EXISTS (SELECT 1 FROM slice_jobs sj WHERE sj.id = u.slice_job_id "
        "AND sj.status IN ('completed','failed'))) OR (u.job_id IS NULL AND u.slice_job_id IS NULL))")).rowcount
    db.commit()
    if freed:
        stats["orphan_slots_freed"] += freed
    if closed:
        stats["orphan_reservations_released"] += closed


def _retention(db: Session, stats: Counter) -> None:
    from services.artifacts import delete_job_artifacts, delete_slice_artifacts

    n = db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.expires_at < _now())).rowcount
    n_ip = purge_signup_ip_prefixes(db)
    db.commit()
    if n:
        stats["idempotency_records_purged"] += n
    if n_ip:
        stats["signup_ip_prefixes_purged"] += n_ip
    expired = db.execute(select(Job).where(Job.artifacts_expire_at < _now(), Job.artifact_path.is_not(None))
                         .limit(BATCH).with_for_update(skip_locked=True)).scalars().all()
    for job in expired:
        try:
            delete_job_artifacts(job.artifact_path)
        except Exception as e:
            stats["artifact_delete_errors"] += 1
            log.warning("artifact deletion for job %s failed: %r", job.id, e)
            continue
        job.artifact_path = None
        stats["artifacts_expired"] += 1
        # Phase 2 item 4: slice outputs are excerpts of the bundle that just expired; they go with it.
        slices = db.execute(select(SliceJob).where(SliceJob.source_job_id == job.id, SliceJob.manifest.is_not(None))
                            .with_for_update(skip_locked=True)).scalars().all()
        for sj in slices:
            try:
                delete_slice_artifacts(sj.manifest)
            except Exception as e:      # the manifest stays, so the next pass tries again
                stats["slice_artifact_delete_errors"] += 1
                log.warning("slice output deletion for slice job %s failed: %r", sj.id, e)
                continue
            sj.manifest = null()        # SQL NULL: `None` on a JSONB column stores the JSON value null
            if sj.status == "completed":
                sj.error_code = SLICE_OUTPUT_EXPIRED
                sj.error_message = "The slice outputs expired with the source job's artifacts and were deleted."
            stats["slice_outputs_expired"] += 1
    # Leftovers: outputs of slice jobs whose source job lost its artifacts in an earlier pass (or
    # before this rule existed), and of slice jobs that completed after the source expired.
    orphans = db.execute(
        select(SliceJob).join(Job, Job.id == SliceJob.source_job_id)
        .where(SliceJob.manifest.is_not(None), Job.artifact_path.is_(None), Job.artifacts_expire_at < _now())
        .limit(BATCH).with_for_update(of=SliceJob, skip_locked=True)).scalars().all()
    for sj in orphans:
        try:
            delete_slice_artifacts(sj.manifest)
        except Exception as e:
            stats["slice_artifact_delete_errors"] += 1
            log.warning("slice output deletion for slice job %s failed: %r", sj.id, e)
            continue
        sj.manifest = null()
        if sj.status == "completed":
            sj.error_code = SLICE_OUTPUT_EXPIRED
            sj.error_message = "The slice outputs expired with the source job's artifacts and were deleted."
        stats["slice_outputs_expired"] += 1
    db.commit()


def reconcile_once(session_factory) -> dict:
    """One pass; returns the summary. Skips (returns {"skipped": "locked"}) if another
    reconciler holds the advisory lock."""
    stats: Counter = Counter()
    with session_factory() as lock_db:
        if not lock_db.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _LOCK_KEY}).scalar_one():
            lock_db.rollback()
            return {"skipped": "locked"}
        try:
            for step in (_expired_leases, _dispatch, _consistency, _retention):
                with session_factory() as db:
                    try:
                        step(db, stats)
                    except Exception as e:
                        db.rollback()
                        stats[f"{step.__name__.strip('_')}_errors"] += 1
                        log.exception("reconciler step %s failed: %r", step.__name__, e)
        finally:
            lock_db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LOCK_KEY})
            lock_db.commit()
    return dict(stats)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="python -m services.reconciler")
    p.add_argument("--once", action="store_true", help="run one pass and exit")
    p.add_argument("--loop", action="store_true", help="run a pass every --interval seconds until stopped")
    p.add_argument("--interval", type=int, default=INTERVAL_SECONDS)
    args = p.parse_args(argv)
    from db import SessionLocal, require_schema
    from services.process_health import touch_reconciler_heartbeat

    require_schema()
    while True:
        started = time.time()
        summary = reconcile_once(SessionLocal)
        print("RECONCILE " + json.dumps({"at": _now().isoformat(), **summary}, sort_keys=True), flush=True)
        touch_reconciler_heartbeat()     # container health check (services/process_health.py)
        if not args.loop:
            return 0
        time.sleep(max(1.0, args.interval - (time.time() - started)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
