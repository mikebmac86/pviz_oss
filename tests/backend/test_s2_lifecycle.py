# SPDX-License-Identifier: AGPL-3.0-only
"""S2 job lifecycle on S0: cancellation, lease expiry and the reconciler, zombie fencing, duplicate
deliveries, retries, resource limits and outcome settlement (services/job_lifecycle.py,
services/reconciler.py, workers/analysis_task.py). The only stub of the real worker is the
network clone (a copy of tests/engine/fixtures/polyglot-mini)."""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from helpers import job_payload, make_job, rq_queue_ids

pytestmark = pytest.mark.current

FIXTURE = Path("/tests/engine/fixtures/polyglot-mini")
BUCKET = os.environ["PVIZ_ARTIFACTS_BUCKET"]   # one per xdist worker (conftest.py)


@pytest.fixture
def local_clone(monkeypatch, replayed_engine):
    """The clone stub. These tests are about the job's life around an analysis, so the analyzer child is the
    session's replayed run of the fixture (conftest.replayed_engine); tests that replace the analyzer call do so
    after this fixture."""
    import workers.analysis_task as at
    clones = []

    def fake_clone(repo_url, branch=None, **kw):
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        shutil.copytree(FIXTURE, d, dirs_exist_ok=True)
        clones.append(d)
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", fake_clone)
    return clones


def _submit(client, user, repo="octo-org/hello-world"):
    r = client.post("/jobs/github", json=job_payload(repo), headers=user.headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _state(db, jid):
    db.expire_all()
    return db.execute(text(
        "SELECT j.status, j.error_code, u.state, (SELECT count(*) FROM admission_slots s WHERE s.job_id = j.id), "
        "j.artifact_path FROM jobs j LEFT JOIN usage_events u ON u.job_id = j.id WHERE j.id = :j"), {"j": jid}).one()


def _expire_lease(db, jid):
    db.execute(text("UPDATE admission_slots SET leased_until = now() - interval '1 second' WHERE job_id = :j"),
               {"j": jid})
    db.commit()


def _reconcile():
    from db import SessionLocal
    from services.reconciler import reconcile_once
    return reconcile_once(SessionLocal)


def _no_retries(db, jid):
    """The job has no retry left, so a lost worker ends it (REMEDIATION Phase 2 item 4 retries otherwise)."""
    db.execute(text("UPDATE jobs SET max_retries = 0 WHERE id = :j"), {"j": jid})
    db.commit()


def _objects(prefix):
    from services.artifacts import s3_internal
    return [o["Key"] for o in s3_internal.list_objects_v2(Bucket=BUCKET, Prefix=prefix).get("Contents", [])]


def _claim(db, jid):
    from services import job_lifecycle as life
    return life.claim(db, "analysis", uuid.UUID(jid))


# ------------------------------------------------------------------------------ cancellation

def test_cancel_queued_releases_everything_and_a_late_delivery_does_nothing(client, db, verified_user, local_clone):
    from workers.analysis_task import run_full_analysis_job
    jid = _submit(client, verified_user)
    r = client.post(f"/jobs/{jid}/cancel", headers=verified_user.headers)
    assert r.status_code == 200 and r.json() == {"status": "canceled"}
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert rq_queue_ids("analysis") == []                               # queued entry discarded
    run_full_analysis_job(jid, 0)                                         # a delivery that raced the cancel
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None) and local_clone == []
    assert client.post(f"/jobs/{jid}/cancel", headers=verified_user.headers).json() == {"status": "canceled"}


def test_cancel_running_is_completed_by_the_worker_at_its_next_checkpoint(client, db, verified_user, monkeypatch):
    import workers.analysis_task as at
    jid = _submit(client, verified_user)

    def clone_then_user_cancels(repo_url, branch=None, **kw):
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        shutil.copytree(FIXTURE, d, dirs_exist_ok=True)
        r = client.post(f"/jobs/{jid}/cancel", headers=verified_user.headers)   # while the job runs
        assert r.json() == {"status": "cancel_requested"}
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", clone_then_user_cancels)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert _objects(f"artifacts/{verified_user.id}/{jid}") == []


@pytest.mark.parametrize("failure", ["timeout", "transient"])
def test_cancel_requested_during_a_failing_stage_ends_canceled_not_failed(client, db, verified_user, monkeypatch,
                                                                         failure):
    """Found by the Gate E run: a cancel requested while a slow clone was running ended as
    CLONE_TIMEOUT / rejected (counted against the user). The pending cancel now wins over the
    attempt's failure: canceled, released, no retry."""
    import workers.analysis_task as at
    jid = _submit(client, verified_user)
    message = {"timeout": "Git clone timeout after 20 seconds for repo 'x'",            # -> CLONE_TIMEOUT (rejected)
               "transient": "Git clone failed: The requested URL returned error: 500"}[failure]  # -> CLONE_FAILED (retry)

    def clone_fails_after_cancel(repo_url, branch=None, **kw):
        assert client.post(f"/jobs/{jid}/cancel", headers=verified_user.headers).json() == {"status": "cancel_requested"}
        raise RuntimeError(message)
    monkeypatch.setattr(at, "clone_repo_to_temp", clone_fails_after_cancel)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)
    assert db.execute(text("SELECT retry_count FROM jobs WHERE id = :j"), {"j": jid}).scalar() == 0


def test_cancel_running_with_a_dead_worker_completes_at_lease_expiry(client, db, verified_user):
    jid = _submit(client, verified_user)
    assert _claim(db, jid) is not None                                    # a worker took it, then died
    assert client.post(f"/jobs/{jid}/cancel", headers=verified_user.headers).json() == {"status": "cancel_requested"}
    _expire_lease(db, jid)
    assert _reconcile().get("lease_expired_analysis_canceled") == 1
    assert _state(db, jid) == ("canceled", "CANCELED", "released", 0, None)


def test_terminal_jobs_cannot_be_canceled(client, db, verified_user):
    job = make_job(db, verified_user.id, status="completed")
    r = client.post(f"/jobs/{job.id}/cancel", headers=verified_user.headers)
    assert r.status_code == 409 and r.json()["error"] == "job_not_cancelable"


# ------------------------------------------------------------------------------ leases and fencing

def test_worker_crash_lease_expiry_marks_worker_lost_and_releases(client, db, verified_user):
    from s0.models import AdmissionSlot
    jid = _submit(client, verified_user)
    _no_retries(db, jid)        # Phase 2 item 4: with retries left a lost worker is retried (test_p2_lifecycle.py)
    claim = _claim(db, jid)
    gen = claim.generation
    _expire_lease(db, jid)
    assert _reconcile().get("lease_expired_analysis_worker_lost") == 1
    assert _state(db, jid) == ("failed", "WORKER_LOST", "released", 0, None)
    slot = db.query(AdmissionSlot).filter(AdmissionSlot.slot_no == claim.target.admission_slot_no,
                                          AdmissionSlot.pool == "analysis").one()
    assert slot.generation == gen + 1                                     # fenced
    # The zombie can neither extend its lease nor finish.
    from services import job_lifecycle as life
    from db import SessionLocal
    hb = life.Heartbeat(SessionLocal, "analysis", claim.target, gen)
    hb._beat()
    assert hb.fenced.is_set()
    assert life.finish(db, "analysis", uuid.UUID(jid), generation=gen, status="completed", usage_state="consumed") is False
    assert _state(db, jid)[0] == "failed"


def test_queued_lease_expiry_fails_the_job_and_a_late_delivery_does_nothing(client, db, verified_user, local_clone):
    from workers.analysis_task import run_full_analysis_job
    jid = _submit(client, verified_user)
    _expire_lease(db, jid)
    assert _reconcile().get("lease_expired_analysis_queue_timeout") == 1
    assert _state(db, jid) == ("failed", "QUEUE_TIMEOUT", "released", 0, None)
    run_full_analysis_job(jid, 0)
    assert _state(db, jid)[0] == "failed" and local_clone == []


def test_zombie_worker_publishes_nothing_after_its_slot_was_reclaimed(client, db, verified_user, local_clone,
                                                                      monkeypatch):
    """The worker is paused inside the analysis while the reconciler reclaims its slot; when it
    resumes it is fenced: no artifact is published and the job keeps the reconciler's outcome."""
    import workers.analysis_task as at
    real = at.run_analyzer_isolated
    entered, resume = threading.Event(), threading.Event()

    def paused(**kw):
        entered.set()
        assert resume.wait(60)
        return real(**kw)
    monkeypatch.setattr(at, "run_analyzer_isolated", paused)
    jid = _submit(client, verified_user)
    _no_retries(db, jid)        # Phase 2 item 4: with retries left a lost worker is retried (test_p2_lifecycle.py)
    worker = threading.Thread(target=at.run_full_analysis_job, args=(jid, 0))
    worker.start()
    assert entered.wait(60)
    _expire_lease(db, jid)
    assert _reconcile().get("lease_expired_analysis_worker_lost") == 1
    resume.set()
    worker.join(120)
    assert _state(db, jid) == ("failed", "WORKER_LOST", "released", 0, None)
    assert _objects(f"artifacts/{verified_user.id}/{jid}") == []


def test_concurrent_duplicate_deliveries_run_the_job_once(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    calls = []
    real = at.run_analyzer_isolated

    def counting(**kw):
        calls.append(1)
        return real(**kw)
    monkeypatch.setattr(at, "run_analyzer_isolated", counting)
    jid = _submit(client, verified_user)
    threads = [threading.Thread(target=at.run_full_analysis_job, args=(jid, 0)) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(180) for t in threads]
    assert len(calls) == 1
    assert _state(db, jid)[:4] == ("completed", None, "consumed", 0)


# ------------------------------------------------------------------------------ retries

def test_artifact_upload_failure_is_retried_on_the_same_reservation_then_fails(client, db, verified_user,
                                                                              local_clone, monkeypatch):
    import workers.analysis_task as at

    def s3_down(**kw):
        raise ConnectionError("object storage unavailable")
    monkeypatch.setattr(at, "save_artifacts", s3_down)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid)[:4] == ("queued", "ARTIFACT_SAVE_FAILED", "reserved", 1)
    assert f"pviz-analysis-{jid}-1" in rq_queue_ids("analysis")
    at.run_full_analysis_job(jid, 1)
    at.run_full_analysis_job(jid, 2)
    assert _state(db, jid) == ("failed", "ARTIFACT_SAVE_FAILED", "released", 0, None)
    msg = db.execute(text("SELECT error_message FROM jobs WHERE id = :j"), {"j": jid}).scalar()
    assert msg == at.MSG_ARTIFACT_SAVE and "object storage" not in msg and "ConnectionError" not in msg
    from s0.models import UsageEvent
    assert db.query(UsageEvent).filter(UsageEvent.job_id == uuid.UUID(jid)).count() == 1   # never double counted


# ------------------------------------------------------------------------------ limits and outcomes

@pytest.mark.parametrize("override,code", [({"max_sloc": 10}, "REPO_TOO_MANY_SLOC"),
                                           ({"max_files": 3}, "REPO_TOO_MANY_FILES"),
                                           ({"max_repo_bytes": 100}, "REPO_TOO_LARGE_BYTES")])
def test_repository_limits_reject_before_analysis(client, db, verified_user, local_clone, monkeypatch, override, code):
    import workers.analysis_task as at
    from s0.models import UsagePolicyOverride, UsageEvent
    analyzed = []
    monkeypatch.setattr(at, "run_analyzer_isolated", lambda **kw: analyzed.append(1))
    db.add(UsagePolicyOverride(user_id=uuid.UUID(verified_user.id), **override))
    db.commit()
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("failed", code, "rejected", 0, None) and analyzed == []
    ev = db.query(UsageEvent).filter(UsageEvent.job_id == uuid.UUID(jid)).one()
    assert ev.reason == code and ev.measured_bytes > 0
    assert not local_clone[0].exists()


def test_oversized_bundle_is_rejected(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    monkeypatch.setattr(at, "MAX_BUNDLE_BYTES", 100)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("failed", "BUNDLE_TOO_LARGE", "rejected", 0, None)


def test_analysis_timeout_is_rejected(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    from rq.timeouts import JobTimeoutException

    def too_slow(**kw):
        raise JobTimeoutException("Task exceeded maximum timeout value (1800 seconds)")
    monkeypatch.setattr(at, "run_analyzer_isolated", too_slow)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("failed", "ANALYSIS_TIMEOUT", "rejected", 0, None)


def test_metrics_mismatch_completes_with_an_explicit_warning(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    from services.validation import ValidationResult
    monkeypatch.setattr(at, "validate_artifact", lambda **kw: ValidationResult(
        False, "SLOC mismatch between analysis scope and JSON: scoped=1, json=3, ratio=2.000 > 0.500"))
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    status, code, usage, held, path = _state(db, jid)
    assert (status, code, usage, held) == ("completed", "VALIDATION_WARNING", "consumed", 0) and path


def test_invalid_artifact_is_never_a_warning(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    from services.validation import ValidationResult
    monkeypatch.setattr(at, "validate_artifact", lambda **kw: ValidationResult(False, "Missing top-level key 'edges'"))
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid) == ("failed", "ARTIFACT_INVALID", "released", 0, None)


# ------------------------------------------------------------------------------ reconciler

def test_consistency_pass_frees_orphan_slots_and_reservations(client, db, verified_user):
    jid = _submit(client, verified_user)
    db.execute(text("UPDATE jobs SET status = 'failed', error_code = 'X', completed_at = now() WHERE id = :j"),
               {"j": jid})
    db.commit()
    s = _reconcile()
    assert s.get("orphan_slots_freed") == 1 and s.get("orphan_reservations_released") == 1
    assert _state(db, jid)[2:4] == ("released", 0)


def test_retention_deletes_expired_artifacts_and_idempotency_records(client, db, verified_user):
    from services.artifacts import save_text_artifact
    key = f"artifacts/{verified_user.id}/{uuid.uuid4()}.json"
    save_text_artifact(text="{}", key=key, content_type="application/json")
    job = make_job(db, verified_user.id, status="completed", artifact_path=key)
    db.execute(text("UPDATE jobs SET artifacts_expire_at = now() - interval '1 minute' WHERE id = :j"), {"j": job.id})
    client.post("/jobs/github", json=job_payload(), headers={**verified_user.headers, "Idempotency-Key": "old"})
    db.execute(text("UPDATE idempotency_records SET created_at = now() - interval '2 days', "
                    "expires_at = now() - interval '1 day'"))
    db.commit()
    s = _reconcile()
    assert s.get("artifacts_expired") == 1 and s.get("idempotency_records_purged") == 1
    assert _objects(key) == []
    db.expire_all()
    assert db.execute(text("SELECT artifact_path FROM jobs WHERE id = :j"), {"j": job.id}).scalar() is None
    r = client.get(f"/jobs/{job.id}/artifact-links", headers=verified_user.headers)
    assert r.status_code == 410 and r.json()["error"] == "artifact_expired"


def test_reconciler_passes_are_serialized(db):
    from db import SessionLocal
    from services.reconciler import _LOCK_KEY, reconcile_once
    holder = SessionLocal()
    try:
        holder.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _LOCK_KEY})
        assert reconcile_once(SessionLocal) == {"skipped": "locked"}
    finally:
        holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LOCK_KEY})
        holder.close()
    assert reconcile_once(SessionLocal) != {"skipped": "locked"}


def test_reconciler_command_runs_one_pass(capfd):
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-m", "services.reconciler", "--once"], cwd="/app", capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1].startswith("RECONCILE {")


def test_the_private_repository_token_is_discarded_when_the_job_ends_not_when_it_is_requeued(
        client, db, verified_user, local_clone, monkeypatch):
    """job_lifecycle.finish is where every terminal transition goes (the worker, the reconciler, a lost work horse),
    so the token is deleted there; a retry still finds it (2026-12 security review)."""
    import workers.analysis_task as at
    import services.job_lifecycle as life
    discarded = []
    monkeypatch.setattr(life, "discard_job_token", lambda job_id: discarded.append(str(job_id)))

    def s3_down(**kw):
        raise ConnectionError("object storage unavailable")
    monkeypatch.setattr(at, "save_artifacts", s3_down)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)                       # requeued for a retry: the token is still needed
    assert _state(db, jid)[0] == "queued" and discarded == []
    at.run_full_analysis_job(jid, 1)
    assert discarded == []
    at.run_full_analysis_job(jid, 2)                       # out of attempts: the job fails, the token goes
    assert _state(db, jid)[0] == "failed" and discarded == [jid]


def test_a_failure_to_discard_the_token_never_undoes_the_finished_job(client, db, verified_user, local_clone, monkeypatch):
    import workers.analysis_task as at
    import services.job_lifecycle as life

    def broken(job_id):
        raise RuntimeError("valkey exploded")
    monkeypatch.setattr(life, "discard_job_token", broken)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert _state(db, jid)[:4] == ("completed", None, "consumed", 0)
