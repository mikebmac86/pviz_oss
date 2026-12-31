# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 2, item 4: job lifecycle.

1. Slice outputs expire with their job: when a job's artifacts pass artifacts_expire_at the
   reconciler deletes the stored outputs of every slice job made from it.
2. A job whose WORKER was lost (lease expiry while running; a dead work-horse that was not an OOM
   kill) gets its next attempt while retries are left, under a new slot generation, so whatever is
   left of the lost worker is fenced. Without retries left it fails WORKER_LOST as before.
3. The completion e-mail links to the job's page in the app, never to a presigned storage URL.

Real PostgreSQL / Valkey / S3 of tests/compose.test.yml; nothing is mocked but the clock (leases
and expiry dates are moved in the database).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from helpers import emails_to, job_payload, make_job, rq_queue_ids

pytestmark = pytest.mark.current
BUCKET = os.environ["PVIZ_ARTIFACTS_BUCKET"]   # one per xdist worker (conftest.py)


def _submit(client, user, repo="octo-org/hello-world"):
    r = client.post("/jobs/github", json=job_payload(repo), headers=user.headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _row(db, jid):
    db.expire_all()
    return db.execute(text(
        "SELECT j.status, j.error_code, u.state, j.retry_count, j.admission_generation, "
        "(SELECT count(*) FROM admission_slots s WHERE s.job_id = j.id AND s.generation = j.admission_generation) "
        "FROM jobs j LEFT JOIN usage_events u ON u.job_id = j.id WHERE j.id = :j"), {"j": jid}).one()


def _expire_lease(db, jid):
    db.execute(text("UPDATE admission_slots SET leased_until = now() - interval '1 second' WHERE job_id = :j"),
               {"j": jid})
    db.commit()


def _reconcile():
    from db import SessionLocal
    from services.reconciler import reconcile_once
    return reconcile_once(SessionLocal)


def _claim(db, jid):
    from services import job_lifecycle as life
    return life.claim(db, "analysis", uuid.UUID(jid))


def _objects(prefix):
    from services.artifacts import s3_internal
    return [o["Key"] for o in s3_internal.list_objects_v2(Bucket=BUCKET, Prefix=prefix).get("Contents", [])]


# ------------------------------------------------------------------------------ 2. lost worker -> next attempt

def test_lease_expiry_of_a_running_job_queues_the_next_attempt_and_fences_the_lost_worker(client, db, verified_user):
    from db import SessionLocal
    from services import job_lifecycle as life
    jid = _submit(client, verified_user)
    claim = _claim(db, jid)
    gen = claim.generation
    _expire_lease(db, jid)
    s = _reconcile()
    assert s.get("lease_expired_analysis_worker_lost_requeued") == 1 and "lease_expired_analysis_worker_lost" not in s
    status, code, usage, attempt, new_gen, holds = _row(db, jid)
    assert (status, code, usage, attempt) == ("queued", "WORKER_LOST", "reserved", 1)
    assert new_gen == gen + 1 and holds == 1                    # same slot, new generation
    assert f"pviz-analysis-{jid}-1" in rq_queue_ids("analysis")  # the next attempt is on the queue
    # whatever is left of the lost worker is fenced: no heartbeat, no finish, no retry of its own
    hb = life.Heartbeat(SessionLocal, "analysis", claim.target, gen)
    hb._beat()
    assert hb.fenced.is_set()
    assert life.finish(db, "analysis", uuid.UUID(jid), generation=gen, status="completed",
                       usage_state="consumed") is False
    assert life.requeue(db, uuid.UUID(jid), generation=gen, error_code="X", error_message="x") is None
    assert _row(db, jid)[0] == "queued"
    # and the new attempt can be claimed by a worker
    again = _claim(db, jid)
    assert again is not None and again.generation == gen + 1


def test_the_retry_limit_ends_it_failed_worker_lost_and_released(client, db, verified_user):
    jid = _submit(client, verified_user)
    limit = db.execute(text("SELECT max_retries FROM jobs WHERE id = :j"), {"j": jid}).scalar()
    assert limit >= 1
    for attempt in range(limit):
        assert _claim(db, jid) is not None
        _expire_lease(db, jid)
        assert _reconcile().get("lease_expired_analysis_worker_lost_requeued") == 1
        assert _row(db, jid)[:4] == ("queued", "WORKER_LOST", "reserved", attempt + 1)
    assert _claim(db, jid) is not None                           # the last attempt's worker is lost too
    _expire_lease(db, jid)
    assert _reconcile().get("lease_expired_analysis_worker_lost") == 1
    status, code, usage, attempt, _gen, holds = _row(db, jid)
    assert (status, code, usage, attempt, holds) == ("failed", "WORKER_LOST", "released", limit, 0)


def test_a_cancel_requested_job_is_canceled_not_retried(client, db, verified_user):
    jid = _submit(client, verified_user)
    assert _claim(db, jid) is not None
    assert client.post(f"/jobs/{jid}/cancel", headers=verified_user.headers).json() == {"status": "cancel_requested"}
    _expire_lease(db, jid)
    assert _reconcile().get("lease_expired_analysis_canceled") == 1
    assert _row(db, jid)[:4] == ("canceled", "CANCELED", "released", 0)


def test_a_queued_job_that_no_worker_took_is_not_retried(client, db, verified_user):
    """QUEUE_TIMEOUT is not a lost worker: nobody ever started the job."""
    jid = _submit(client, verified_user)
    _expire_lease(db, jid)
    assert _reconcile().get("lease_expired_analysis_queue_timeout") == 1
    assert _row(db, jid)[:4] == ("failed", "QUEUE_TIMEOUT", "released", 0)


def test_requeue_lost_changes_nothing_for_a_stale_attempt_or_a_foreign_generation(client, db, verified_user):
    from services import job_lifecycle as life
    jid = _submit(client, verified_user)
    claim = _claim(db, jid)
    j = uuid.UUID(jid)
    assert life.requeue_lost(db, j, generation=claim.generation + 5, error_message="x") is None      # not the holder
    assert life.requeue_lost(db, j, generation=claim.generation, error_message="x", expect_attempt=3) is None
    assert _row(db, jid)[:4] == ("running", None, "reserved", 0)
    assert life.requeue_lost(db, j, generation=claim.generation, error_message="x", expect_attempt=0) == 1
    assert life.requeue_lost(db, j, generation=claim.generation + 1, error_message="x") is None      # queued now
    assert _row(db, jid)[:4] == ("queued", "WORKER_LOST", "reserved", 1)


def test_a_dead_work_horse_queues_the_next_attempt(client, db, verified_user):
    """workers.analysis_task.handle_lost_work_horse: killed by a signal, no OOM kill recorded."""
    import workers.analysis_task as at
    from services.analyzer_process import oom_kill_count
    jid = _submit(client, verified_user)
    claim = _claim(db, jid)
    assert at.handle_lost_work_horse(jid, 0, 9, oom_kill_count()) == "WORKER_LOST"
    status, code, usage, attempt, gen, holds = _row(db, jid)
    assert (status, code, usage, attempt, holds) == ("queued", "WORKER_LOST", "reserved", 1, 1)
    assert gen == claim.generation + 1
    assert f"pviz-analysis-{jid}-1" in rq_queue_ids("analysis")
    # a second report for the same dead attempt does nothing (the job is at attempt 1 now)
    assert at.handle_lost_work_horse(jid, 0, 9, oom_kill_count()) is None
    assert _row(db, jid)[:4] == ("queued", "WORKER_LOST", "reserved", 1)


# ------------------------------------------------------------------------------ 1. slice outputs expire with the job

def _slice(db, user_id, job_id, keys, status="completed"):
    from s0.models import SliceJob
    sj = SliceJob(user_id=uuid.UUID(str(user_id)), source_job_id=job_id, mode="nodes", output_format="standard",
                  slices=["node-summary"], params={}, status=status,
                  completed_at=datetime.now(timezone.utc) if status == "completed" else None)
    db.add(sj)
    db.flush()
    sj.manifest = {"sliceJobId": str(sj.id), "status": "completed", "expiresAt": None, "error": None,
                   "errorCode": None, "engineVersion": "test",
                   "artifacts": [{"sliceId": "node-summary", "format": "standard", "artifactKey": k,
                                  "filename": k.rsplit("/", 1)[-1], "downloadUrl": "http://old.invalid/x"}
                                 for k in keys]}
    db.commit()
    return sj


def test_slice_outputs_are_deleted_when_their_jobs_artifacts_expire(client, db, verified_user):
    from services.artifacts import save_text_artifact
    uid = verified_user.id
    expired_key, live_key = (f"artifacts/{uid}/{uuid.uuid4()}.json" for _ in range(2))
    for k in (expired_key, live_key):
        save_text_artifact(text="{}", key=k, content_type="application/json")
    expired = make_job(db, uid, status="completed", artifact_path=expired_key)
    live = make_job(db, uid, status="completed", artifact_path=live_key)
    s1 = [f"slices/{uid}/{uuid.uuid4()}/a.json", f"slices/{uid}/{uuid.uuid4()}/b.json"]
    s2 = [f"slices/{uid}/{uuid.uuid4()}/c.json"]
    keep = [f"slices/{uid}/{uuid.uuid4()}/keep.json"]
    for k in s1 + s2 + keep:
        save_text_artifact(text="{}", key=k, content_type="application/json")
    sj1, sj2 = _slice(db, uid, expired.id, s1), _slice(db, uid, expired.id, s2)
    kept = _slice(db, uid, live.id, keep)
    db.execute(text("UPDATE jobs SET artifacts_expire_at = now() - interval '1 minute' WHERE id = :j"), {"j": expired.id})
    db.commit()

    s = _reconcile()
    assert s.get("artifacts_expired") == 1 and s.get("slice_outputs_expired") == 2
    assert [_objects(k) for k in s1 + s2] == [[], [], []]                 # gone from storage
    assert _objects(keep[0]) == keep and _objects(live_key) == [live_key]  # another job's outputs are untouched
    db.expire_all()
    rows = dict(db.execute(text("SELECT id, manifest IS NULL FROM slice_jobs WHERE id IN (:a, :b, :c)"),
                           {"a": sj1.id, "b": sj2.id, "c": kept.id}).all())
    assert rows == {sj1.id: True, sj2.id: True, kept.id: False}
    # the API says what happened instead of returning an empty "complete" result or dead links
    body = client.get(f"/api/slices/{sj1.id}", headers=verified_user.headers).json()
    assert body["status"] == "complete" and body["artifacts"] == [] and body["errorCode"] == "ARTIFACT_EXPIRED"
    ok = client.get(f"/api/slices/{kept.id}", headers=verified_user.headers).json()
    assert ok["status"] == "complete" and len(ok["artifacts"]) == 1 and ok.get("errorCode") is None
    assert _reconcile().get("slice_outputs_expired") is None              # idempotent


def test_slice_outputs_left_behind_by_an_earlier_expiry_are_swept(client, db, verified_user):
    """A job whose artifacts were deleted before this rule existed (artifact_path already NULL)."""
    from services.artifacts import save_text_artifact
    uid = verified_user.id
    job = make_job(db, uid, status="completed")
    db.execute(text("UPDATE jobs SET artifacts_expire_at = now() - interval '1 day' WHERE id = :j"), {"j": job.id})
    db.commit()
    key = f"slices/{uid}/{uuid.uuid4()}/old.json"
    save_text_artifact(text="{}", key=key, content_type="application/json")
    sj = _slice(db, uid, job.id, [key])
    assert _reconcile().get("slice_outputs_expired") == 1
    assert _objects(key) == []
    db.expire_all()
    assert db.execute(text("SELECT manifest IS NULL, error_code FROM slice_jobs WHERE id = :s"),
                      {"s": sj.id}).one() == (True, "ARTIFACT_EXPIRED")


# ------------------------------------------------------------------------------ 3. the completion e-mail

def test_completion_email_links_to_the_job_page_and_carries_no_storage_url(db, verified_user):
    import os
    from services.emailer import job_page_url, send_job_complete_email
    jid = str(uuid.uuid4())
    url = job_page_url(jid)
    assert url == os.environ["PVIZ_APP_FRONT_URL"].rstrip("/") + f"/jobs/{jid}"
    send_job_complete_email(to_email=verified_user.email, job_id=jid, job_url=url,
                            expires_at=datetime(2026, 12, 1, tzinfo=timezone.utc))
    m = emails_to(verified_user.email)[0]               # newest first (file mode names a mail by second + recipient)
    assert f"Subject: Your PViz analysis is ready (Job {jid})" in m
    assert url in m and "2026-12-01" in m
    for leak in ("X-Amz-", "Signature=", "AWSAccessKeyId", os.environ["PVIZ_S3_ENDPOINT_PUBLIC"], "expires in one hour"):
        assert leak not in m, leak


def test_the_worker_notifies_with_the_job_page_not_a_presigned_url(db, verified_user, monkeypatch):
    import workers.analysis_task as at
    job = make_job(db, verified_user.id, status="completed", artifact_path=f"artifacts/{verified_user.id}/x.json")
    sent = {}
    monkeypatch.setattr(at, "send_job_complete_email", lambda **kw: sent.update(kw))
    at._notify(db, job, job.artifact_path)
    assert sent["job_url"].endswith(f"/jobs/{job.id}") and sent["to_email"] == verified_user.email
    assert "download_url" not in sent and sent["expires_at"] is not None
    assert not hasattr(at, "generate_artifact_download_url")     # the worker cannot mint a link at all
