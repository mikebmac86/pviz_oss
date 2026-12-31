# SPDX-License-Identifier: AGPL-3.0-only
"""S0 jobs, slice jobs, admin audit, idempotency records and system flags."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from conftest import make_user


def _fails(db, sql, match, params=None):
    with pytest.raises(IntegrityError, match=match):
        with db.begin_nested():
            db.execute(text(sql), params or {})


def _job(db, user, **kw):
    from s0.models import Job
    j = Job(user_id=user.id, repo_url="https://github.com/octo/hello", **kw)
    db.add(j)
    db.flush()
    return j


# ------------------------------------------------------------------------------ jobs

def test_job_defaults_and_lifecycle_checks(db):
    u = make_user(db)
    j = _job(db, u)
    db.commit()
    row = db.execute(text("SELECT status, branch, retry_count, max_retries, created_at IS NOT NULL FROM jobs")).one()
    assert row == ("queued", None, 0, 2, True)
    p = {"j": j.id}
    _fails(db, "UPDATE jobs SET status = 'completed' WHERE id = :j", "ck_jobs_completed_at_set", p)
    _fails(db, "UPDATE jobs SET status = 'canceled' WHERE id = :j", "ck_jobs_canceled_at_set", p)
    _fails(db, "UPDATE jobs SET status = 'cancel_requested' WHERE id = :j", "ck_jobs_cancel_requested_at_set", p)
    for retired in ("awaiting_payment", "insufficient_tokens", "queued_precheck"):
        _fails(db, f"UPDATE jobs SET status = '{retired}' WHERE id = :j", "ck_jobs_status_known", p)
    _fails(db, "UPDATE jobs SET repo_url = 'https://evil.example/o/r' WHERE id = :j", "ck_jobs_repo_url_canonical", p)
    _fails(db, "UPDATE jobs SET admission_slot_no = 1 WHERE id = :j", "ck_jobs_admission_pair", p)
    _fails(db, "UPDATE jobs SET sloc = -5 WHERE id = :j", "ck_jobs_metrics_nonnegative", p)
    _fails(db, "UPDATE jobs SET error_code = :c WHERE id = :j", "ck_jobs_error_code_length", {**p, "c": "E" * 65})
    db.execute(text("UPDATE jobs SET status = 'completed', completed_at = now(), file_count = 4100, sloc = 458836, "
                    "admission_slot_no = 1, admission_generation = 7 WHERE id = :j"), p)
    db.commit()


def test_job_and_slice_job_relationships_and_deletion(db):
    from s0.models import Job, SliceJob
    u, other = make_user(db), make_user(db)
    j = _job(db, u)
    s = SliceJob(user_id=u.id, source_job_id=j.id, mode="blast-radius", slices=["blast-radius"],
                 params={"targetNodeId": "a.py"})
    db.add(s)
    db.commit()
    assert db.get(Job, j.id).slice_jobs[0].id == s.id and s.source_job.id == j.id
    assert db.execute(text("SELECT output_format, status, params->>'targetNodeId' FROM slice_jobs")).one() == \
        ("standard", "queued", "a.py")
    _fails(db, "INSERT INTO slice_jobs (user_id, source_job_id, mode, slices) VALUES (:u, :j, 'full', '[]')",
           "fk_slice_jobs_source_job_id_jobs", {"u": u.id, "j": uuid.uuid4()})
    for bad, ck in (("mode = 'llm-report'", "mode_known"), ("output_format = 'zip'", "output_format_known"),
                    ("slices = '{}'::jsonb", "slices_array"), ("params = '[]'::jsonb", "params_object"),
                    ("status = 'complete'", "status_known")):
        _fails(db, f"UPDATE slice_jobs SET {bad}", f"ck_slice_jobs_{ck}")
    db.execute(text("DELETE FROM jobs WHERE id = :j"), {"j": j.id})          # slices go with their job
    db.commit()
    assert db.execute(text("SELECT count(*) FROM slice_jobs")).scalar() == 0
    j2 = _job(db, other)
    db.commit()
    db.execute(text("DELETE FROM users WHERE id = :u"), {"u": other.id})    # jobs go with their user
    db.commit()
    assert db.execute(text("SELECT count(*) FROM jobs WHERE id = :j"), {"j": j2.id}).scalar() == 0


# ------------------------------------------------------------------------------ admin_audit

def test_admin_audit_persists_is_append_only_and_outlives_accounts(db):
    from s0 import audit
    admin, target = make_user(db, is_admin=True), make_user(db)
    row = audit.record(db, "quota.override_set", actor_kind="admin", actor_user_id=admin.id,
                       target_user_id=target.id, details={"analyses_per_day": 10})
    db.commit()
    assert row.id == 1 and row.occurred_at is not None
    _fails(db, "UPDATE admin_audit SET details = '{}'::jsonb", "append-only")
    _fails(db, "INSERT INTO admin_audit (actor_kind, action) VALUES ('admin', 'flag.set')",
           "ck_admin_audit_admin_actor_named")
    _fails(db, "INSERT INTO admin_audit (actor_kind, action) VALUES ('system', 'NotDotted')", "ck_admin_audit_action_form")
    _fails(db, "INSERT INTO admin_audit (actor_kind, action, details) VALUES ('system', 'a.b', '[1]')",
           "ck_admin_audit_details_object")
    with pytest.raises(ProgrammingError, match="GENERATED ALWAYS"):         # ids come only from the identity
        with db.begin_nested():
            db.execute(text("INSERT INTO admin_audit (id, actor_kind, action) VALUES (99, 'system', 'a.b')"))
    db.execute(text("DELETE FROM users"))
    db.commit()
    assert db.execute(text("SELECT actor_user_id, target_user_id, details FROM admin_audit")).one() == \
        (admin.id, target.id, {"analyses_per_day": 10})


# ------------------------------------------------------------------------------ idempotency

def test_idempotency_records_are_unique_per_user_scope_and_key(db):
    from s0.models import IdempotencyRecord
    u, v = make_user(db), make_user(db)
    exp = datetime.now(timezone.utc) + timedelta(hours=24)
    db.add(IdempotencyRecord(user_id=u.id, scope="jobs.create", key="abc", request_sha256=b"\1" * 32, expires_at=exp))
    db.add(IdempotencyRecord(user_id=v.id, scope="jobs.create", key="abc", request_sha256=b"\1" * 32, expires_at=exp))
    db.add(IdempotencyRecord(user_id=u.id, scope="slices.create", key="abc", request_sha256=b"\1" * 32, expires_at=exp))
    db.commit()
    p = {"u": u.id, "e": exp}
    _fails(db, "INSERT INTO idempotency_records (user_id, scope, key, request_sha256, expires_at) "
               "VALUES (:u, 'jobs.create', 'abc', sha256('x'::bytea), :e)", "uq_idempotency_records_user_id_scope_key", p)
    _fails(db, "INSERT INTO idempotency_records (user_id, scope, key, request_sha256, expires_at) "
               "VALUES (:u, 'jobs.create', 'k2', 'short'::bytea, :e)", "ck_idempotency_records_request_digest", p)
    _fails(db, "INSERT INTO idempotency_records (user_id, scope, key, request_sha256, expires_at) "
               "VALUES (:u, 'llm.parse', 'k3', sha256('x'::bytea), :e)", "ck_idempotency_records_scope_known", p)
    _fails(db, "UPDATE idempotency_records SET state = 'completed' WHERE user_id = :u AND scope = 'jobs.create'",
           "ck_idempotency_records_completed_consistent", p)
    _fails(db, "UPDATE idempotency_records SET state = 'completed', completed_at = now() "
               "WHERE user_id = :u AND scope = 'jobs.create'", "ck_idempotency_records_completed_has_status", p)
    _fails(db, "INSERT INTO idempotency_records (user_id, scope, key, request_sha256, expires_at) "
               "VALUES (:u, 'jobs.create', 'k4', sha256('x'::bytea), now() - interval '1 s')",
           "ck_idempotency_records_expires_after_created", p)
    j = _job(db, u)
    db.execute(text("UPDATE idempotency_records SET state = 'completed', completed_at = now(), response_status = 201, "
                    "job_id = :j WHERE user_id = :u AND scope = 'jobs.create'"), {"u": u.id, "j": j.id})
    db.commit()
    db.execute(text("DELETE FROM jobs WHERE id = :j"), {"j": j.id})
    db.commit()
    assert db.execute(text("SELECT state, response_status, job_id FROM idempotency_records "
                           "WHERE user_id = :u AND scope = 'jobs.create'"), {"u": u.id}).one() == ("completed", 201, None)


# ------------------------------------------------------------------------------ system_flags

def test_system_flags_are_seeded_and_typed(db):
    rows = dict(db.execute(text("SELECT key, value FROM system_flags")).all())
    assert rows == {"submissions_enabled": True, "slicing_enabled": True}
    admin = make_user(db, is_admin=True)
    db.execute(text("UPDATE system_flags SET value = 'false', updated_by = :a WHERE key = 'submissions_enabled'"),
               {"a": admin.id})
    db.execute(text("INSERT INTO system_flags (key, value) VALUES ('global_daily_analyses', '300')"))
    db.commit()
    _fails(db, "UPDATE system_flags SET value = '\"off\"' WHERE key = 'slicing_enabled'", "ck_system_flags_boolean_flags")
    _fails(db, "INSERT INTO system_flags (key, value) VALUES ('Bad Key', 'true')", "ck_system_flags_key_form")
