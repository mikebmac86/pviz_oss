# SPDX-License-Identifier: AGPL-3.0-only
"""S2 usage accounting and atomic admission through the real API (services/admission.py):
per-user quotas, overrides, kill switches, the global slot pool and daily ceiling, idempotency,
concurrent submissions across users, and enqueue failure / ambiguity."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from helpers import job_payload, make_db_user, rq_queue_ids

pytestmark = pytest.mark.current


def _post(client, user, repo="octo-org/hello-world", key=None, peer=None, **body):
    headers = dict(user.headers)
    if key:
        headers["Idempotency-Key"] = key
    if peer:
        headers["X-Test-Peer"] = peer          # the request's client address (per-IP limiters)
    return client.post("/jobs/github", json=job_payload(repo, **body), headers=headers)


def _counts(db):
    db.expire_all()
    return dict(db.execute(text(
        "SELECT 'jobs', count(*) FROM jobs UNION ALL SELECT 'reserved', count(*) FROM usage_events "
        "WHERE state = 'reserved' UNION ALL SELECT 'held', count(*) FROM admission_slots "
        "WHERE job_id IS NOT NULL UNION ALL SELECT 'daily', coalesce(sum(admitted), 0) FROM admission_daily "
        "WHERE pool = 'analysis' UNION ALL SELECT 'idem', count(*) FROM idempotency_records")).all())


def _slots(db, pool="analysis", n=None):
    from s0.admission import sync_admission_slots
    sync_admission_slots(db, {pool: n})
    db.commit()


def _concurrently(fn, n):
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        barrier.wait()
        try:
            out[i] = fn(i)
        except Exception as e:  # noqa: BLE001
            out[i] = e
    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join(120) for t in threads]
    return out


# ------------------------------------------------------------------------------ the admission record

def test_admission_creates_job_slot_daily_count_and_reservation_atomically(client, db, verified_user):
    from s0.models import AdmissionSlot, Job, UsageEvent
    r = _post(client, verified_user)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "queued" and body["dispatch"] == "queued" and body["usage_state"] == "reserved"
    job = db.get(Job, uuid.UUID(body["id"]))
    slot = db.query(AdmissionSlot).filter(AdmissionSlot.job_id == job.id).one()
    assert (slot.pool, slot.slot_no, slot.generation) == ("analysis", job.admission_slot_no, job.admission_generation)
    assert slot.leased_until > datetime.now(timezone.utc)
    ev = db.query(UsageEvent).filter(UsageEvent.job_id == job.id).one()
    assert (ev.kind, ev.state, str(ev.user_id)) == ("analysis", "reserved", verified_user.id)
    assert _counts(db) == {"jobs": 1, "reserved": 1, "held": 1, "daily": 1, "idem": 0}
    assert rq_queue_ids("analysis") == [f"pviz-analysis-{job.id}-0"]


# ------------------------------------------------------------------------------ per-user quotas

def test_per_user_concurrency_limit(client, db, verified_user, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_CONCURRENT_ANALYSES", "1")
    assert _post(client, verified_user).status_code == 201
    r = _post(client, verified_user, "octo-org/second")
    assert r.status_code == 409 and r.json()["error"] == "concurrency_limit"
    assert r.json()["limit"] == 1 and r.json()["active"] == 1
    assert _counts(db)["jobs"] == 1                                      # the refusal left nothing behind


def test_daily_quota_counts_reserved_and_consumed_not_released(client, db, verified_user, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_ANALYSES_PER_DAY", "2")
    first = _post(client, verified_user).json()["id"]
    db.execute(text("UPDATE usage_events SET state = 'released', reason = 'test' WHERE job_id = :j"), {"j": first})
    db.commit()
    assert _post(client, verified_user, "o/b").status_code == 201        # the released one does not count
    assert _post(client, verified_user, "o/c").status_code == 201
    r = _post(client, verified_user, "o/d")
    assert r.status_code == 429 and r.json()["error"] == "quota_exhausted" and r.json()["window"] == "24h"
    assert 0 < int(r.headers["Retry-After"]) <= 86400 and r.json()["resets_at"]


def test_rolling_windows_age_out(client, db, verified_user, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_ANALYSES_PER_DAY", "1")
    monkeypatch.setenv("PVIZ_QUOTA_ANALYSES_PER_30D", "2")
    j1 = _post(client, verified_user).json()["id"]
    db.execute(text("UPDATE usage_events SET created_at = now() - interval '25 hours', state = 'consumed' "
                    "WHERE job_id = :j"), {"j": j1})
    db.commit()
    assert _post(client, verified_user, "o/b").status_code == 201        # the 24 h window moved on
    r = _post(client, verified_user, "o/c")
    assert r.status_code == 429 and r.json()["window"] == "24h"
    db.execute(text("UPDATE usage_events SET created_at = now() - interval '26 hours' WHERE state = 'reserved'"))
    db.commit()
    r = _post(client, verified_user, "o/d")
    assert r.status_code == 429 and r.json()["window"] == "30d"           # 2 in 30 days


def test_new_accounts_get_the_reduced_first_day_allowance(client, db, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_ANALYSES_PER_DAY", "5")
    monkeypatch.setenv("PVIZ_QUOTA_NEW_ACCOUNT_ANALYSES_PER_DAY", "1")
    fresh = make_db_user(db, tag="fresh")                                 # verified just now
    assert _post(client, fresh).status_code == 201
    assert _post(client, fresh, "o/b").json()["error"] == "quota_exhausted"
    old = make_db_user(db, tag="old")
    db.execute(text("UPDATE users SET verified_at = now() - interval '3 days' WHERE id = :u"), {"u": old.id})
    db.commit()
    assert _post(client, old).status_code == 201 and _post(client, old, "o/b").status_code == 201


def test_repeated_rejected_submissions_are_throttled(client, db, verified_user, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_REJECTED_PER_DAY", "2")
    uid = uuid.UUID(verified_user.id)
    from s0.models import UsageEvent
    db.add_all([UsageEvent(user_id=uid, kind="analysis", state="rejected", reason="REPO_TOO_MANY_SLOC")
                for _ in range(2)])
    db.commit()
    r = _post(client, verified_user)
    assert r.status_code == 429 and r.json()["error"] == "too_many_rejected_submissions"


def test_override_raises_or_blocks_a_users_limits(client, db, verified_user, other_user, monkeypatch):
    from s0.models import UsagePolicyOverride
    monkeypatch.setenv("PVIZ_QUOTA_CONCURRENT_ANALYSES", "1")
    db.add(UsagePolicyOverride(user_id=uuid.UUID(verified_user.id), concurrent_analyses=3))
    db.add(UsagePolicyOverride(user_id=uuid.UUID(other_user.id), analyses_per_day=0, note="blocked"))
    db.commit()
    assert [_post(client, verified_user, f"o/r{i}").status_code for i in range(4)] == [201, 201, 201, 409]
    r = _post(client, other_user)
    assert r.status_code == 429 and r.json()["error"] == "quota_exhausted"     # 0 = nothing allowed
    u = client.get("/usage", headers=verified_user.headers).json()
    assert u["analyses"]["concurrent_limit"] == 3 and u["overridden"] == ["concurrent_analyses"]


def test_usage_endpoint_reports_policy_counts_and_switches(client, db, verified_user, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_ANALYSES_PER_DAY", "7")
    _post(client, verified_user)
    u = client.get("/usage", headers=verified_user.headers).json()
    assert u["analyses"]["active"] == 1 and u["analyses"]["last_24h"]["used"] == 1
    assert u["analyses"]["last_24h"]["limit"] == 7 and u["analyses"]["last_24h"]["resets_at"]
    assert u["limits"] == {"max_sloc": 150000, "max_files": 7000, "max_repo_bytes": 250 * 1024 * 1024}
    assert u["service"] == {"submissions_enabled": True, "slicing_enabled": True}


def test_default_policy_values_and_validation(monkeypatch):
    from services.usage_policy import DEFAULTS, default_policy, global_daily_limit
    assert DEFAULTS == {"concurrent_analyses": 1, "analyses_per_day": 3, "analyses_per_30d": 30,
                        "new_account_analyses_per_day": 1, "new_account_hours": 24, "rejected_per_day": 5,
                        "concurrent_slices": 2, "slices_per_day": 200, "max_sloc": 150_000, "max_files": 7_000,
                        "max_repo_bytes": 250 * 1024 * 1024}
    assert default_policy({}).as_dict() == {**DEFAULTS, "overridden": ()}
    assert global_daily_limit("analysis", {}) == 200 and global_daily_limit("slices", {}) == 5000
    with pytest.raises(ValueError):
        default_policy({"PVIZ_QUOTA_MAX_SLOC": "-1"})


# ------------------------------------------------------------------------------ global capacity

def test_kill_switch_pauses_submissions(client, db, verified_user):
    db.execute(text("UPDATE system_flags SET value = 'false' WHERE key = 'submissions_enabled'"))
    db.commit()
    r = _post(client, verified_user)
    assert r.status_code == 503 and r.json()["error"] == "submissions_paused" and "Retry-After" in r.headers
    assert _counts(db)["jobs"] == 0


def test_global_capacity_is_refused_with_retry_guidance(client, db, verified_user, other_user):
    _slots(db, n=1)
    assert _post(client, verified_user).status_code == 201
    r = _post(client, other_user)
    assert r.status_code == 503 and r.json()["error"] == "capacity_exhausted" and r.headers["Retry-After"] == "60"
    assert _counts(db) == {"jobs": 1, "reserved": 1, "held": 1, "daily": 1, "idem": 0}   # rolled back fully


def test_global_daily_ceiling(client, db, verified_user, other_user, monkeypatch):
    monkeypatch.setenv("PVIZ_GLOBAL_DAILY_ANALYSIS", "1")
    assert _post(client, verified_user).status_code == 201
    r = _post(client, other_user)
    assert r.status_code == 503 and r.json()["error"] == "daily_capacity_exhausted"
    assert 0 < int(r.headers["Retry-After"]) <= 86400
    assert _counts(db)["daily"] == 1 and _counts(db)["held"] == 1            # the refused count was rolled back


@pytest.mark.parametrize("iteration", range(3))
def test_concurrent_users_never_oversubscribe_the_slots(client, db, iteration, monkeypatch):
    """003 §2: 25 users, 50 concurrent submissions, 5 slots -> exactly 5 admitted, 45 refused, through
    the real API (threads against the running app and PostgreSQL)."""
    _slots(db, n=5)
    users = [make_db_user(db, tag=f"race{i}") for i in range(25)]
    codes = _concurrently(lambda i: _post(client, users[i % 25], f"octo-org/r{i}",
                                          peer=f"198.51.100.{i % 25 + 1}").status_code, 50)
    assert codes.count(201) == 5 and codes.count(503) == 45, codes
    c = _counts(db)
    assert (c["jobs"], c["reserved"], c["held"], c["daily"]) == (5, 5, 5, 5)


def test_concurrent_submissions_cannot_bypass_a_users_quota(client, db, verified_user, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_CONCURRENT_ANALYSES", "2")
    codes = _concurrently(lambda i: _post(client, verified_user, f"octo-org/q{i}").status_code, 12)
    assert codes.count(201) == 2 and codes.count(409) == 10, codes


def test_concurrent_submissions_cannot_bypass_the_daily_ceiling(client, db, monkeypatch):
    monkeypatch.setenv("PVIZ_GLOBAL_DAILY_ANALYSIS", "3")
    users = [make_db_user(db, tag=f"d{i}") for i in range(10)]
    codes = _concurrently(lambda i: _post(client, users[i]).status_code, 10)
    assert codes.count(201) == 3 and codes.count(503) == 7, codes
    assert _counts(db)["daily"] == 3


# ------------------------------------------------------------------------------ idempotency

def test_idempotent_replay_returns_the_same_job_without_new_usage(client, db, verified_user):
    a = _post(client, verified_user, key="k-1")
    b = _post(client, verified_user, key="k-1")
    assert a.status_code == 201 and b.status_code == 200 and b.headers["Idempotent-Replayed"] == "true"
    assert a.json()["id"] == b.json()["id"] and b.json()["dispatch"] == "replayed"
    assert _counts(db) == {"jobs": 1, "reserved": 1, "held": 1, "daily": 1, "idem": 1}
    assert rq_queue_ids("analysis") == [f"pviz-analysis-{a.json()['id']}-0"]          # enqueued once
    from s0.models import IdempotencyRecord
    rec = db.query(IdempotencyRecord).one()
    assert (rec.state, rec.response_status, str(rec.job_id)) == ("completed", 201, a.json()["id"])
    assert rec.expires_at - datetime.now(timezone.utc) > timedelta(hours=23)


def test_same_key_with_a_different_body_is_refused(client, db, verified_user):
    assert _post(client, verified_user, key="k-2").status_code == 201
    r = _post(client, verified_user, "octo-org/other", key="k-2")
    assert r.status_code == 422 and r.json()["error"] == "idempotency_key_reused"
    assert _counts(db)["jobs"] == 1


def test_keys_are_per_user(client, db, verified_user, other_user):
    a = _post(client, verified_user, key="shared")
    b = _post(client, other_user, key="shared")
    assert a.status_code == b.status_code == 201 and a.json()["id"] != b.json()["id"]


def test_concurrent_duplicates_create_one_job(client, db, verified_user):
    codes = _concurrently(lambda i: _post(client, verified_user, key="k-race").status_code, 10)
    assert codes.count(201) == 1 and codes.count(200) == 9, codes
    assert _counts(db) == {"jobs": 1, "reserved": 1, "held": 1, "daily": 1, "idem": 1}
    assert len(rq_queue_ids("analysis")) == 1


def test_a_refused_request_leaves_no_key_behind(client, db, verified_user, monkeypatch):
    monkeypatch.setenv("PVIZ_QUOTA_CONCURRENT_ANALYSES", "1")
    _post(client, verified_user, "o/first")
    assert _post(client, verified_user, key="k-later").status_code == 409
    assert _counts(db)["idem"] == 0
    monkeypatch.setenv("PVIZ_QUOTA_CONCURRENT_ANALYSES", "2")
    assert _post(client, verified_user, key="k-later").status_code == 201        # the same key now succeeds


def test_idempotency_key_length_is_bounded(client, verified_user):
    assert _post(client, verified_user, key="x" * 201).status_code == 422


# ------------------------------------------------------------------------------ enqueue failure

def test_broker_outage_keeps_the_admitted_job_and_the_reconciler_dispatches_it(client, db, verified_user, monkeypatch):
    """An unconfirmed enqueue is not proof that nothing was enqueued: the job stays admitted
    (dispatch=deferred) and the reconciler (re)enqueues it under the deterministic id."""
    import api.jobs
    from db import SessionLocal
    from services.reconciler import reconcile_once

    def down(*a, **kw):
        raise ConnectionError("valkey down")
    monkeypatch.setattr(api.jobs, "enqueue_analysis_job", down)
    r = _post(client, verified_user)
    assert r.status_code == 201 and r.json()["dispatch"] == "deferred" and r.json()["status"] == "queued"
    jid = r.json()["id"]
    assert rq_queue_ids("analysis") == [] and _counts(db)["reserved"] == 1
    monkeypatch.setattr("services.reconciler.DISPATCH_GRACE", timedelta(0))
    summary = reconcile_once(SessionLocal)
    assert summary.get("dispatched_jobs") == 1 and rq_queue_ids("analysis") == [f"pviz-analysis-{jid}-0"]
    assert reconcile_once(SessionLocal).get("dispatched_jobs") is None             # idempotent


def test_ambiguous_enqueue_timeout_does_not_duplicate(client, db, verified_user, monkeypatch):
    """The broker accepted the entry but the API saw a timeout: the reconciler finds the entry
    under the deterministic id and does not enqueue a second one."""
    import api.jobs
    import jobs_queue
    from db import SessionLocal
    from services.reconciler import reconcile_once
    real = jobs_queue.enqueue_analysis_job

    def accepted_then_timeout(job_id, *, attempt=0):
        real(job_id, attempt=attempt)
        raise TimeoutError("no reply from broker")
    monkeypatch.setattr(api.jobs, "enqueue_analysis_job", accepted_then_timeout)
    r = _post(client, verified_user)
    assert r.json()["dispatch"] == "deferred"
    monkeypatch.setattr("services.reconciler.DISPATCH_GRACE", timedelta(0))
    assert reconcile_once(SessionLocal).get("dispatched_jobs") is None
    assert rq_queue_ids("analysis") == [f"pviz-analysis-{r.json()['id']}-0"]
