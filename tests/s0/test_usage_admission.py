# SPDX-License-Identifier: AGPL-3.0-only
"""S0 usage accounting (AP-A04-01) and global admission (003 §2) persistence contracts.

The quota engine and the admission algorithm (P4b/S2) are tested in tests/backend
(test_s2_usage_admission.py, test_s2_lifecycle.py); these tests prove the schema supports
them: constraints, indexes for the planned queries, and correct behaviour of the
003 claim/count statements under real concurrent PostgreSQL transactions."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from conftest import make_user, run_concurrently


def _job(db, user, **kw):
    from s0.models import Job
    j = Job(user_id=user.id, repo_url="https://github.com/octo/hello", **kw)
    db.add(j)
    db.flush()
    return j


def _slice_job(db, user, job, **kw):
    from s0.models import SliceJob
    s = SliceJob(user_id=user.id, source_job_id=job.id, mode="full", slices=["node-summary"], **kw)
    db.add(s)
    db.flush()
    return s


def _fails(db, obj_or_sql, match, params=None):
    with pytest.raises(IntegrityError, match=match):
        with db.begin_nested():
            if isinstance(obj_or_sql, str):
                db.execute(text(obj_or_sql), params or {})
            else:
                db.add(obj_or_sql)
                db.flush()


# ------------------------------------------------------------------------------ usage_events

def test_usage_event_lifecycle_and_measurements(db):
    from s0.models import UsageEvent
    u = make_user(db)
    j = _job(db, u)
    ev = UsageEvent(user_id=u.id, kind="analysis", job_id=j.id, state="reserved")
    db.add(ev)
    db.flush()
    ev.state, ev.measured_files, ev.measured_sloc, ev.measured_bytes, ev.runtime_ms = \
        "consumed", 4100, 458836, 113_246_208, 609_500
    db.commit()
    row = db.execute(text("SELECT state, measured_sloc, updated_at >= created_at FROM usage_events")).one()
    assert row == ("consumed", 458836, True)


def test_one_usage_event_per_job_slice_job_and_request(db):
    from s0.models import IdempotencyRecord, UsageEvent
    u = make_user(db)
    j = _job(db, u)
    s = _slice_job(db, u, j)
    rec = IdempotencyRecord(user_id=u.id, scope="jobs.create", key="k1", request_sha256=b"\0" * 32,
                            expires_at=datetime.now(timezone.utc) + timedelta(days=1))
    db.add(rec)
    db.flush()
    db.add_all([UsageEvent(user_id=u.id, kind="analysis", job_id=j.id, state="reserved", idempotency_record_id=rec.id),
                UsageEvent(user_id=u.id, kind="slice", slice_job_id=s.id, state="reserved")])
    db.flush()
    _fails(db, UsageEvent(user_id=u.id, kind="analysis", job_id=j.id, state="reserved"), "uq_usage_events_job_id")
    _fails(db, UsageEvent(user_id=u.id, kind="slice", slice_job_id=s.id, state="consumed"),
           "uq_usage_events_slice_job_id")
    _fails(db, UsageEvent(user_id=u.id, kind="analysis", state="rejected", reason="quota",
                          idempotency_record_id=rec.id), "uq_usage_events_idempotency_record_id")


def test_contradictory_or_incomplete_usage_events_are_refused(db):
    from s0.models import UsageEvent
    u = make_user(db)
    j = _job(db, u)
    s = _slice_job(db, u, j)
    _fails(db, UsageEvent(user_id=u.id, kind="slice", job_id=j.id, state="reserved"),
           "ck_usage_events_job_only_for_analysis")
    _fails(db, UsageEvent(user_id=u.id, kind="analysis", slice_job_id=s.id, state="reserved"),
           "ck_usage_events_slice_job_only_for_slice")
    _fails(db, UsageEvent(user_id=u.id, kind="analysis", job_id=j.id, state="released"),
           "ck_usage_events_reason_when_closed")
    _fails(db, UsageEvent(user_id=u.id, kind="analysis", state="rejected", reason=""), "ck_usage_events_reason_length")
    _fails(db, UsageEvent(user_id=u.id, kind="llm_question", state="reserved"), "ck_usage_events_kind_known")
    _fails(db, UsageEvent(user_id=u.id, kind="analysis", state="refunded", reason="x"), "ck_usage_events_state_known")
    _fails(db, UsageEvent(user_id=u.id, kind="analysis", state="reserved", measured_sloc=-1),
           "ck_usage_events_measurements_nonnegative")
    # A rejected request needs no job.
    db.add(UsageEvent(user_id=u.id, kind="analysis", state="rejected", reason="REPO_TOO_MANY_SLOC"))
    db.flush()


def test_usage_history_survives_job_deletion_but_not_account_deletion(db):
    from s0.models import UsageEvent
    u = make_user(db)
    j = _job(db, u)
    db.add(UsageEvent(user_id=u.id, kind="analysis", job_id=j.id, state="consumed"))
    db.commit()
    db.execute(text("DELETE FROM jobs WHERE id = :j"), {"j": j.id})
    db.commit()
    assert db.execute(text("SELECT job_id, state FROM usage_events")).one() == (None, "consumed")
    db.execute(text("DELETE FROM users WHERE id = :u"), {"u": u.id})
    db.commit()
    assert db.execute(text("SELECT count(*) FROM usage_events")).scalar() == 0


def test_quota_window_and_concurrency_queries_use_their_indexes(db):
    """The planned per-user queries (rolling windows, open reservations) are index-backed."""
    from s0.models import UsageEvent
    users = [make_user(db) for _ in range(3)]
    now = datetime.now(timezone.utc)
    db.add_all([UsageEvent(user_id=users[i % 3].id, kind=("analysis", "slice")[i % 2],
                           state=("reserved", "consumed", "released")[i % 3],
                           reason=None if i % 3 != 2 else "worker_lost") for i in range(3000)])
    db.commit()
    db.execute(text("ANALYZE usage_events"))
    db.execute(text("SET enable_seqscan = off"))   # the table is small; check the plan can use the index
    plans = {}
    for name, sql in {
        "window": "SELECT count(*) FROM usage_events WHERE user_id = :u AND kind = 'analysis' "
                  "AND state IN ('reserved', 'consumed') AND created_at >= :since",
        "reserved": "SELECT count(*) FROM usage_events WHERE user_id = :u AND kind = 'analysis' "
                    "AND state = 'reserved'",
    }.items():
        plans[name] = "\n".join(db.execute(text("EXPLAIN " + sql), {"u": users[0].id,
                                                                     "since": now - timedelta(days=1)}).scalars())
    db.rollback()
    assert "ix_usage_events_user_id_kind_created_at" in plans["window"], plans["window"]
    assert "ix_usage_events_reserved" in plans["reserved"], plans["reserved"]


# ------------------------------------------------------------------------------ overrides

def test_policy_overrides_distinguish_unset_from_overridden_and_are_bounded(db):
    from s0.models import UsagePolicyOverride
    admin, u, v = make_user(db, is_admin=True), make_user(db), make_user(db)
    db.add(UsagePolicyOverride(user_id=u.id, analyses_per_day=0, note="blocked", updated_by=admin.id))  # 0 = override
    db.add(UsagePolicyOverride(user_id=v.id, max_sloc=1_150_000, concurrent_analyses=2))
    db.flush()
    row = db.execute(text("SELECT analyses_per_day, analyses_per_30d FROM usage_policy_overrides WHERE user_id = :u"),
                     {"u": u.id}).one()
    assert row == (0, None)                                     # 0 overridden; NULL inherits the default
    w = make_user(db)
    _fails(db, UsagePolicyOverride(user_id=w.id, note="nothing overridden"), "ck_usage_policy_overrides_overrides_something")
    _fails(db, UsagePolicyOverride(user_id=w.id, analyses_per_day=-1), "ck_usage_policy_overrides_analyses_per_day")
    _fails(db, UsagePolicyOverride(user_id=w.id, concurrent_analyses=21), "ck_usage_policy_overrides_concurrent_analyses")
    _fails(db, UsagePolicyOverride(user_id=w.id, max_sloc=10**9), "ck_usage_policy_overrides_max_sloc")
    _fails(db, "INSERT INTO usage_policy_overrides (user_id, slices_per_day) VALUES (:u, 5)",
           "pk_usage_policy_overrides", {"u": u.id})                     # one row per user
    db.commit()
    db.execute(text("DELETE FROM users WHERE id = :a"), {"a": admin.id})
    db.commit()
    assert db.execute(text("SELECT updated_by FROM usage_policy_overrides WHERE user_id = :u"),
                      {"u": u.id}).scalar() is None               # the override stays; the admin link clears


# ------------------------------------------------------------------------------ admission_slots

def _sync(db, **counts):
    from s0.admission import sync_admission_slots
    r = sync_admission_slots(db, counts)
    db.commit()
    return r


def test_slot_rows_are_unique_and_pool_scoped(db):
    _sync(db, analysis=2, slices=1)
    _fails(db, "INSERT INTO admission_slots (pool, slot_no) VALUES ('analysis', 1)", "pk_admission_slots")
    _fails(db, "INSERT INTO admission_slots (pool, slot_no) VALUES ('llm', 1)", "ck_admission_slots_pool_known")
    _fails(db, "INSERT INTO admission_slots (pool, slot_no) VALUES ('analysis', 0)", "ck_admission_slots_slot_no_positive")
    u = make_user(db)
    j = _job(db, u)
    s = _slice_job(db, u, j)
    _fails(db, "UPDATE admission_slots SET slice_job_id = :s, leased_until = now() WHERE pool = 'analysis' "
               "AND slot_no = 1", "ck_admission_slots_slice_job_only_in_slices_pool", {"s": s.id})
    _fails(db, "UPDATE admission_slots SET job_id = :j WHERE pool = 'analysis' AND slot_no = 1",
           "ck_admission_slots_lease_iff_held", {"j": j.id})
    db.execute(text("UPDATE admission_slots SET job_id = :j, leased_until = now() + interval '30 min', "
                    "generation = generation + 1 WHERE pool = 'analysis' AND slot_no = 1"), {"j": j.id})
    _fails(db, "UPDATE admission_slots SET job_id = :j, leased_until = now() WHERE pool = 'analysis' AND slot_no = 2",
           "uq_admission_slots_job_id", {"j": j.id})               # one slot per job
    _fails(db, "INSERT INTO admission_slots (pool, slot_no, job_id, leased_until) "
               "VALUES ('analysis', 9, :r, now())", "fk_admission_slots_job_id_jobs", {"r": uuid.uuid4()})


def test_a_job_holding_a_slot_cannot_be_deleted_until_released(db):
    _sync(db, analysis=1, slices=0)
    u = make_user(db)
    j = _job(db, u)
    db.execute(text("UPDATE admission_slots SET job_id = :j, leased_until = now() + interval '1 hour', "
                    "generation = generation + 1 WHERE pool = 'analysis' AND slot_no = 1"), {"j": j.id})
    db.commit()
    _fails(db, "DELETE FROM jobs WHERE id = :j", "fk_admission_slots_job_id_jobs", {"j": j.id})
    _fails(db, "DELETE FROM users WHERE id = :u", "fk_admission_slots_job_id_jobs", {"u": u.id})
    db.execute(text("UPDATE admission_slots SET job_id = NULL, leased_until = NULL WHERE pool = 'analysis' "
                    "AND slot_no = 1 AND generation = 1"))
    db.execute(text("DELETE FROM jobs WHERE id = :j"), {"j": j.id})
    db.commit()


def test_generation_persists_and_fences_a_stale_release(db):
    _sync(db, analysis=1, slices=0)
    u = make_user(db)
    j1, j2 = _job(db, u), _job(db, u)
    claim = text("UPDATE admission_slots SET job_id = :j, generation = generation + 1, "
                 "leased_until = now() + interval '30 min' WHERE pool = 'analysis' AND slot_no = 1 "
                 "AND job_id IS NULL RETURNING generation")
    reclaim = text("UPDATE admission_slots SET job_id = NULL, leased_until = NULL, generation = generation + 1 "
                   "WHERE pool = 'analysis' AND slot_no = 1 RETURNING generation")
    release = text("UPDATE admission_slots SET job_id = NULL, leased_until = NULL "
                   "WHERE pool = 'analysis' AND slot_no = 1 AND generation = :g")
    g1 = db.execute(claim, {"j": j1.id}).scalar_one()
    db.commit()
    assert db.execute(reclaim).scalar_one() == g1 + 1             # lease expired: reclaimed and fenced
    g3 = db.execute(claim, {"j": j2.id}).scalar_one()
    db.commit()
    assert g3 == g1 + 2
    assert db.execute(release, {"g": g1}).rowcount == 0            # the stale worker cannot free j2's slot
    db.commit()
    assert db.execute(text("SELECT job_id, generation FROM admission_slots")).one() == (j2.id, g3)


def test_concurrent_claims_never_exceed_the_slot_count(new_session, db):
    """003 §2 claim statement under contention: 50 transactions, 25 users, 5 slots."""
    _sync(db, analysis=5, slices=0)
    users = [make_user(db) for _ in range(25)]
    jobs = [_job(db, users[i % 25]) for i in range(50)]
    db.commit()
    claim = text("UPDATE admission_slots SET job_id = :job, generation = generation + 1, "
                 "leased_until = now() + interval '30 min' "
                 "WHERE (pool, slot_no) = (SELECT pool, slot_no FROM admission_slots WHERE pool = 'analysis' "
                 "AND job_id IS NULL ORDER BY slot_no LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING slot_no")

    def admit(i):
        s = new_session()
        slot = s.execute(claim, {"job": jobs[i].id}).scalar_one_or_none()
        s.commit()
        return slot
    results = [r for _, r in run_concurrently(admit, 50)]
    granted = [r for r in results if isinstance(r, int)]
    assert sorted(granted) == [1, 2, 3, 4, 5] and results.count(None) == 45, results
    assert db.execute(text("SELECT count(*) FROM admission_slots WHERE job_id IS NOT NULL")).scalar() == 5


# ------------------------------------------------------------------------------ admission_daily

def test_daily_counter_is_unique_per_pool_and_day_and_counts_concurrently(new_session, db):
    upsert = text("INSERT INTO admission_daily (pool, day, admitted) VALUES ('analysis', :d, 1) "
                  "ON CONFLICT (pool, day) DO UPDATE SET admitted = admission_daily.admitted + 1 RETURNING admitted")
    day = date(2026, 10, 28)

    def admit(i):
        s = new_session()
        n = s.execute(upsert, {"d": day}).scalar_one()
        s.commit()
        return n
    results = sorted(r for _, r in run_concurrently(admit, 30))
    assert results == list(range(1, 31))                           # every increment counted once
    assert db.execute(text("SELECT count(*), max(admitted) FROM admission_daily")).one() == (1, 30)
    _fails(db, "INSERT INTO admission_daily (pool, day) VALUES ('analysis', :d)", "pk_admission_daily", {"d": day})
    _fails(db, "INSERT INTO admission_daily (pool, day, admitted) VALUES ('slices', :d, -1)",
           "ck_admission_daily_admitted_nonnegative", {"d": day})


# ------------------------------------------------------------------------------ slot configuration

def test_slot_initialization_is_configuration_driven_and_repeatable(db):
    from s0.admission import configured_slot_counts
    assert configured_slot_counts({}) == {"analysis": 1, "slices": 2}
    assert configured_slot_counts({"PVIZ_ADMISSION_SLOTS_ANALYSIS": "3", "PVIZ_ADMISSION_SLOTS_SLICES": "0"}) == \
        {"analysis": 3, "slices": 0}
    for bad in ("-1", "65", "many"):
        with pytest.raises(ValueError):
            configured_slot_counts({"PVIZ_ADMISSION_SLOTS_ANALYSIS": bad})
    first = _sync(db, analysis=3, slices=2)
    again = _sync(db, analysis=3, slices=2)
    assert first["analysis"]["inserted"] == 3 and again["analysis"] == {
        "configured": 3, "inserted": 0, "deleted": 0, "rows": 3, "held_above_cap": 0}
    slots = db.execute(text("SELECT pool, slot_no, generation FROM admission_slots ORDER BY 1, 2")).all()
    assert slots == [("analysis", 1, 0), ("analysis", 2, 0), ("analysis", 3, 0), ("slices", 1, 0), ("slices", 2, 0)]


def test_shrinking_keeps_held_slots_until_released(db):
    _sync(db, analysis=3, slices=0)
    u = make_user(db)
    j = _job(db, u)
    db.execute(text("UPDATE admission_slots SET job_id = :j, leased_until = now() + interval '1 hour', "
                    "generation = 4 WHERE pool = 'analysis' AND slot_no = 3"), {"j": j.id})
    db.commit()
    r = _sync(db, analysis=1, slices=0)
    assert r["analysis"] == {"configured": 1, "inserted": 0, "deleted": 1, "rows": 2, "held_above_cap": 1}
    db.execute(text("UPDATE admission_slots SET job_id = NULL, leased_until = NULL WHERE slot_no = 3"))
    db.commit()
    assert _sync(db, analysis=1, slices=0)["analysis"]["rows"] == 1
    assert _sync(db, analysis=4, slices=0)["analysis"]["rows"] == 4   # grows again


def test_concurrent_slot_syncs_serialize(new_session, db):
    from s0.admission import sync_admission_slots

    def sync(i):
        s = new_session()
        r = sync_admission_slots(s, {"analysis": 6, "slices": 2})
        s.commit()
        return r["analysis"]["rows"]
    assert {r for _, r in run_concurrently(sync, 8)} == {6}
    s = new_session()
    assert s.execute(text("SELECT count(*) FROM admission_slots")).scalar() == 8
