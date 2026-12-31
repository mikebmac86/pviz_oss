#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/rel_recovery.py - REL-1 / REL-2: lost-worker recovery and backlog safeguards.

Runs INSIDE the backend image on the dev pviz-local network (real Postgres, Valkey,
MinIO), with the dev stack's own backend-worker STOPPED (its sweep would race the
assertions). Real RQ workers (dev/phase6b/rel_worker.py) run the real
workers.analysis_task.run_full_analysis_job on a private queue; attempts are made to
hang (to be killed) or to run the real legacy analyzer on the polyglot-mini fixture.
The sweep and the queued pass are the real services.job_reconciler functions; this
process only points the analysis queue at the private queue.

Expects PVIZ_RUNNING_SWEEP_GRACE_SECONDS=5 and PVIZ_RECONCILE_GRACE_SECONDS=5.

Cases: healthy long job untouched; graceful worker shutdown completes the job; work
horse killed (OOM equivalent) with retries left -> re-queued, fresh scratch, completes,
charged once; retries exhausted -> FAILED + tokens refunded once; trial credit restored
once; card-paid -> no refund, operator ERROR; concurrent recoveries (row lock and pass
lock) -> one action; retry race -> one next attempt; whole worker killed (container
death) -> detected after the execution heartbeat expires, re-queued, completes; enqueue
failure mid-recovery -> resubmitted by the next sweep with the queued pass disabled;
stale RUNNING left for review; historical queued job and slice not replayed; fresh
queued job reconciled; flag defaults; backlog report.

Dev rows are left terminal; private RQ keys are removed.

usage: rel_recovery.py --out OUT_DIR
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/app")

RESULTS: list[dict] = []
RUN = uuid.uuid4().hex[:8]
QNAME = f"analysis-6btest-{RUN}"


def check(name, ok, detail=None):
    RESULTS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" {json.dumps(detail, default=str)}" if detail is not None else ""),
          flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    logs = out / "workers"
    logs.mkdir(exist_ok=True)

    import jobs_queue
    from rq import Queue
    jobs_queue.analysis_queue = Queue(QNAME, connection=jobs_queue.redis_conn)
    from jobs_queue import analysis_rq_job_id, enqueue_analysis_job, redis_conn, rq_job_state
    from services import job_reconciler as jr
    from sqlalchemy import func, select
    from api.jobs import _atomic_spend_mid_repo_credit
    from bank_ops import _ensure_token_bank, lock_job, refund_job_charges, reserve_tokens_for_job
    from db import SessionLocal
    from models import (Job, JobPricingChoiceEnum, JobStatusEnum, PlanEnum, SliceJob, SliceJobStatusEnum,
                        TokenBank, TrialEntitlement, TrialLedger, TrialLedgerEventEnum, TrialLedgerKindEnum, User)
    from security import hash_password
    from services.analyzer import job_work_root

    assert jr.SWEEP_GRACE_SECONDS == 5 and jr.GRACE_SECONDS == 5, "set the test grace periods"

    # ---------------- helpers ----------------
    def new_user(tokens=10000, trial=False):
        db = SessionLocal()
        u = User(email=f"phase6b-rel-{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("x" * 12),
                 plan=PlanEnum.FREE, is_active=True)
        u.is_verified = True
        db.add(u)
        db.flush()
        _ensure_token_bank(db, u.id).current_balance = tokens
        if trial:
            now = datetime.now(timezone.utc)
            db.add(TrialEntitlement(user_id=u.id, started_at=now, ends_at=now + timedelta(days=28),
                                    weekly_mid_repo_credits=1, total_weeks=4, weekly_trial_tokens=0, is_active=True))
            db.flush()
            db.add(TrialLedger(user_id=u.id, job_id=None, kind=TrialLedgerKindEnum.MID_REPO_CREDIT,
                               event=TrialLedgerEventEnum.GRANT, delta=1, grant_key="week:0",
                               meta_json='{"week_index":0}'))
        db.commit()
        uid = u.id
        db.close()
        return uid

    def mk(uid, *, pricing="tokens", charge=100, retry_count=0, max_retries=3, status=JobStatusEnum.QUEUED_PRECHECK,
           created_ago=0):
        db = SessionLocal()
        user = db.get(User, uid)
        j = Job(user_id=uid, repo_url="https://github.com/example/phase6b-rel", branch="main",
                status=JobStatusEnum.QUEUED_PRECHECK, pre_file_count=24, pre_sloc=1000,
                pricing_choice=JobPricingChoiceEnum(pricing), retry_count=retry_count, max_retries=max_retries)
        db.add(j)
        db.flush()
        if pricing == "tokens":
            assert reserve_tokens_for_job(db, user, j, charge)
        elif pricing == "trial_credit":
            db.commit()  # as the API does: the job row exists before the credit is spent
            user = db.get(User, uid)
            assert _atomic_spend_mid_repo_credit(db, user=user, job=j)
            j.trial_credit_applied = True
            j.trial_credit_kind = TrialLedgerKindEnum.MID_REPO_CREDIT.value
        else:
            j.paid_at = datetime.now(timezone.utc)
        j.status = status
        if created_ago:
            j.created_at = datetime.now(timezone.utc) - timedelta(seconds=created_ago)
            if j.paid_at:
                j.paid_at = j.created_at
        db.commit()
        jid = str(j.id)
        db.close()
        return jid

    def snap(jid):
        db = SessionLocal()
        j = db.get(Job, uuid.UUID(jid))
        bal = db.execute(select(TokenBank.current_balance).where(TokenBank.user_id == j.user_id)).scalar_one()
        credit = db.execute(select(func.coalesce(func.sum(TrialLedger.delta), 0)).where(
            TrialLedger.user_id == j.user_id, TrialLedger.kind == TrialLedgerKindEnum.MID_REPO_CREDIT)).scalar_one()
        refunds = db.execute(select(func.count()).select_from(TrialLedger).where(
            TrialLedger.job_id == j.id, TrialLedger.event == TrialLedgerEventEnum.REFUND)).scalar_one()
        s = {"status": j.status.value, "retry": j.retry_count, "charged": j.tokens_charged, "code": j.error_code,
             "balance": bal, "credit": int(credit), "credit_refunds": refunds}
        db.close()
        return s

    def mode(jid, attempt, m):
        redis_conn.set(f"pviz-6btest:mode:{jid}:{attempt}", m, ex=3600)

    def horse(jid, attempt, timeout=90):
        end = time.time() + timeout
        while time.time() < end:
            v = redis_conn.get(f"pviz-6btest:horse:{jid}:{attempt}")
            if v:
                return int(v)
            time.sleep(0.3)
        raise SystemExit(f"attempt {attempt} of {jid} never reached the analyzer")

    def wait(jid, statuses, timeout=240):
        end = time.time() + timeout
        while time.time() < end:
            s = snap(jid)
            if s["status"] in statuses:
                return s
            time.sleep(1)
        return snap(jid)

    def wait_rq(jid, attempt, states, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            st = rq_job_state(analysis_rq_job_id(jid, attempt))
            if st in states:
                return st
            time.sleep(0.3)
        return rq_job_state(analysis_rq_job_id(jid, attempt))

    def sweep(*jids):
        return jr.sweep_running_once(job_ids=[uuid.UUID(j) for j in jids], queue_name=QNAME)

    def outcome(report, kind="running"):
        return sorted(k.split(":", 1)[1] for k in (report.get("outcomes") or {}) if k.startswith(kind + ":"))

    workers = {}

    def start_worker(name):
        log = open(logs / f"{name}.log", "w")
        workers[name] = subprocess.Popen([sys.executable, "/devtools/phase6b/rel_worker.py", QNAME, f"{name}-{RUN}"],
                                         cwd="/app", stdout=log, stderr=subprocess.STDOUT)
        time.sleep(3)
        return workers[name]

    def kill_horse(jid, attempt):
        os.kill(horse(jid, attempt), signal.SIGKILL)

    def concurrently(fn, n=2):
        res, barrier = [None] * n, threading.Barrier(n)

        def run(i):
            barrier.wait()
            res[i] = fn()
        ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        return res

    def recover_direct(jid):
        db = SessionLocal()
        try:
            return jr._recover_running(db, uuid.UUID(jid), datetime.now(timezone.utc), QNAME)
        finally:
            db.close()

    created = []
    uid = new_user()
    t0 = time.time()
    try:
        start_worker("w1")

        # 1. Healthy long-running job: never touched by the sweep.
        j1 = mk(uid); created.append(j1)
        mode(j1, 0, "sleepreal:25")
        enqueue_analysis_job(j1, attempt=0)
        horse(j1, 0)
        before = snap(j1)
        seen = []
        for _ in range(3):
            seen += outcome(sweep(j1))
            time.sleep(5)
        done = wait(j1, {"completed", "failed"})
        check("healthy_long_running_untouched", seen == ["live"] * 3 and done["status"] == "completed"
              and done["charged"] == before["charged"] == 100 and done["balance"] == before["balance"],
              {"sweeps": seen, "final": done})

        # 2. Horse killed (OOM equivalent), retries left: re-queued, fresh scratch, completes, charged once.
        j3 = mk(uid); created.append(j3)
        mode(j3, 0, "sleep:300")
        mode(j3, 1, "sleepreal:5")
        enqueue_analysis_job(j3, attempt=0)
        horse(j3, 0)
        time.sleep(2)
        b3 = snap(j3)
        kill_horse(j3, 0)
        rq_state = wait_rq(j3, 0, {"failed"})
        root_left = job_work_root(j3).exists()
        o_first = outcome(sweep(j3))
        time.sleep(6)
        o_second = outcome(sweep(j3))
        s_after = snap(j3)
        time.sleep(1.5)
        fresh_root = not job_work_root(j3).exists()
        done3 = wait(j3, {"completed", "failed"})
        check("horse_killed_retry_requeued_and_completes",
              rq_state == "failed" and o_first == ["abandoned_within_grace"] and o_second == ["requeued"]
              and s_after["status"] in ("queued_precheck", "running") and s_after["retry"] == 1
              and s_after["code"] == jr.WORKER_LOST and done3["status"] == "completed"
              and done3["balance"] == b3["balance"] and done3["charged"] == 100 and root_left and fresh_root,
              {"rq_state_after_kill": rq_state, "first_sweep": o_first, "second_sweep": o_second,
               "after_requeue": s_after, "killed_attempt_left_work_root": root_left,
               "work_root_removed_before_attempt1": fresh_root, "final": done3})

        # 3. Retries exhausted: FAILED (WORKER_LOST) + tokens refunded once.
        j4 = mk(uid, retry_count=1, max_retries=1); created.append(j4)
        mode(j4, 1, "sleep:300")
        enqueue_analysis_job(j4, attempt=1)
        horse(j4, 1)
        b4 = snap(j4)
        kill_horse(j4, 1)
        wait_rq(j4, 1, {"failed"})
        time.sleep(6)
        o4 = outcome(sweep(j4))
        a4 = snap(j4)
        o4b = outcome(sweep(j4))
        a4b = snap(j4)
        check("exhausted_failed_refunded_once", o4 == ["failed_refunded"] and a4["status"] == "failed"
              and a4["code"] == jr.WORKER_LOST and a4["charged"] == 0 and a4["balance"] == b4["balance"] + 100
              and o4b == [] and a4b["balance"] == a4["balance"],
              {"sweep": o4, "after": a4, "second_sweep": o4b, "balance_delta": a4["balance"] - b4["balance"]})

        # 4. Duplicate recovery attempts: row lock and pass lock; refund idempotent.
        j5 = mk(uid, retry_count=0, max_retries=0); created.append(j5)
        mode(j5, 0, "sleep:300")
        enqueue_analysis_job(j5, attempt=0)
        horse(j5, 0)
        b5 = snap(j5)
        kill_horse(j5, 0)
        wait_rq(j5, 0, {"failed"})
        time.sleep(6)
        rows = sorted(concurrently(lambda: recover_direct(j5)))
        a5 = snap(j5)
        db = SessionLocal()
        jj = lock_job(db, uuid.UUID(j5))
        again = refund_job_charges(db, jj, reason="phase6b duplicate refund probe")
        db.commit()
        db.close()
        a5b = snap(j5)
        passes = concurrently(lambda: sweep(j5))
        skipped = sum(1 for p in passes if "skipped" in p)
        check("duplicate_recovery_single_refund",
              rows == ["failed_refunded", "skipped_locked_or_changed"] and a5["balance"] == b5["balance"] + 100
              and again == {"tokens_refunded": False, "trial_credit_restored": False}
              and a5b["balance"] == a5["balance"] and skipped >= 1,
              {"row_level": rows, "balance_delta": a5["balance"] - b5["balance"], "second_refund": again,
               "concurrent_passes_skipped": skipped})

        # 5. Retry race: two recoveries of the same abandoned attempt -> one next attempt.
        j6 = mk(uid); created.append(j6)
        mode(j6, 0, "sleep:300")
        mode(j6, 1, "real")
        enqueue_analysis_job(j6, attempt=0)
        horse(j6, 0)
        kill_horse(j6, 0)
        wait_rq(j6, 0, {"failed"})
        time.sleep(6)
        rows6 = sorted(concurrently(lambda: recover_direct(j6)))
        a6 = snap(j6)
        att1, att2 = rq_job_state(analysis_rq_job_id(j6, 1)), rq_job_state(analysis_rq_job_id(j6, 2))
        done6 = wait(j6, {"completed", "failed"})
        check("retry_race_single_next_attempt", rows6 == ["requeued", "skipped_locked_or_changed"]
              and a6["retry"] == 1 and att1 is not None and att2 is None and done6["status"] == "completed",
              {"row_level": rows6, "retry_count": a6["retry"], "attempt1": att1, "attempt2": att2, "final": done6})

        # 6. Trial credit restored once.
        tu = new_user(tokens=0, trial=True)
        j7 = mk(tu, pricing="trial_credit", max_retries=0); created.append(j7)
        mode(j7, 0, "sleep:300")
        enqueue_analysis_job(j7, attempt=0)
        horse(j7, 0)
        b7 = snap(j7)
        kill_horse(j7, 0)
        wait_rq(j7, 0, {"failed"})
        time.sleep(6)
        o7 = outcome(sweep(j7))
        a7 = snap(j7)
        sweep(j7)
        a7b = snap(j7)
        check("trial_credit_restored_once", o7 == ["failed_refunded"] and b7["credit"] == 0 and a7["credit"] == 1
              and a7["credit_refunds"] == 1 and a7b["credit"] == 1,
              {"credit_before": b7["credit"], "credit_after": a7["credit"], "refund_rows": a7["credit_refunds"]})

        # 7. Card-paid: no refund, operator ERROR.
        j8 = mk(uid, pricing="one_off_analysis", max_retries=0); created.append(j8)
        mode(j8, 0, "sleep:300")
        enqueue_analysis_job(j8, attempt=0)
        horse(j8, 0)
        b8 = snap(j8)
        kill_horse(j8, 0)
        wait_rq(j8, 0, {"failed"})
        time.sleep(6)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            o8 = outcome(sweep(j8))
        a8 = snap(j8)
        check("card_paid_escalated_not_refunded", o8 == ["failed_card_operator"] and a8["status"] == "failed"
              and a8["code"] == jr.WORKER_LOST and a8["balance"] == b8["balance"]
              and "ERROR card-paid job" in buf.getvalue() and "operator" in buf.getvalue(),
              {"sweep": o8, "balance_unchanged": a8["balance"] == b8["balance"]})

        # 8. Whole worker killed (container death / host OOM of both processes).
        j9 = mk(uid); created.append(j9)
        mode(j9, 0, "sleep:600")
        mode(j9, 1, "real")
        enqueue_analysis_job(j9, attempt=0)
        horse(j9, 0)
        b9 = snap(j9)
        os.kill(horse(j9, 0), signal.SIGKILL)
        workers["w1"].kill()
        workers["w1"].wait()
        killed_at = time.time()
        timeline, final = [], None
        while time.time() - killed_at < 200:
            o = outcome(sweep(j9))
            timeline.append((round(time.time() - killed_at), o[0] if o else "none",
                             rq_job_state(analysis_rq_job_id(j9, 0))))
            if o == ["requeued"]:
                final = time.time() - killed_at
                break
            time.sleep(5)
        start_worker("w2")
        done9 = wait(j9, {"completed", "failed"})
        early = [t for t in timeline if t[0] < 30]
        check("container_death_detected_and_recovered",
              final is not None and all(t[1] == "live" for t in early) and done9["status"] == "completed"
              and done9["retry"] == 1 and done9["balance"] == b9["balance"],
              {"detected_after_s": round(final) if final else None, "timeline": timeline[:3] + timeline[-2:],
               "final": done9})

        # 9. Graceful shutdown (SIGTERM, as `docker stop`): the running job completes first.
        j2 = mk(uid); created.append(j2)
        mode(j2, 0, "sleepreal:10")
        enqueue_analysis_job(j2, attempt=0)
        horse(j2, 0)
        workers["w2"].send_signal(signal.SIGTERM)
        during = outcome(sweep(j2))
        rc = workers["w2"].wait(timeout=240)
        done2 = snap(j2)
        check("graceful_shutdown_completes_job", during == ["live"] and done2["status"] == "completed" and rc == 0,
              {"sweep_during_shutdown": during, "worker_rc": rc, "final": done2})
        start_worker("w3")

        # 10. Enqueue fails mid-recovery (worker/Valkey restarting): the next sweep resubmits.
        j10 = mk(uid); created.append(j10)
        mode(j10, 0, "sleep:300")
        mode(j10, 1, "real")
        enqueue_analysis_job(j10, attempt=0)
        horse(j10, 0)
        kill_horse(j10, 0)
        wait_rq(j10, 0, {"failed"})
        time.sleep(6)
        real_enqueue = jr.enqueue_analysis_job

        def failing(*_a, **_k):
            raise ConnectionError("simulated Valkey restart")
        jr.enqueue_analysis_job = failing
        try:
            o10a = outcome(sweep(j10))
        finally:
            jr.enqueue_analysis_job = real_enqueue
        mid = snap(j10)
        mid_rq = rq_job_state(analysis_rq_job_id(j10, 1))
        time.sleep(6)
        r10 = sweep(j10)
        o10b = outcome(r10, "requeued")
        done10 = wait(j10, {"completed", "failed"})
        check("enqueue_failure_resubmitted_by_next_sweep",
              o10a == ["requeued_enqueue_pending"] and mid["status"] == "queued_precheck" and mid_rq is None
              and o10b == ["enqueued"] and done10["status"] == "completed" and not jr.reconciler_enabled(),
              {"first": o10a, "after_first": mid, "attempt1_rq_after_first": mid_rq, "second": o10b,
               "queued_pass_enabled": jr.reconciler_enabled(), "final": done10})

        # 11. Stale RUNNING (older than the recovery max age): reported, not touched.
        j11 = mk(uid, status=JobStatusEnum.RUNNING, created_ago=3 * 86400); created.append(j11)
        b11 = snap(j11)
        o11 = outcome(sweep(j11))
        check("stale_running_left_for_review", o11 == ["stale_running_review"] and snap(j11) == b11,
              {"sweep": o11})

        # 12. REL-2: historical queued job and slice never replayed; a fresh one is reconciled.
        j12 = mk(uid, created_ago=10 * 86400); created.append(j12)
        j13 = mk(uid, created_ago=300); created.append(j13)
        mode(j13, 0, "real")
        db = SessionLocal()
        sj = SliceJob(user_id=uid, source_job_id=uuid.UUID(j1), mode="full", output_format="compressed",
                      slices_json="[]", params_json="{}", status=SliceJobStatusEnum.QUEUED,
                      created_at=datetime.now(timezone.utc) - timedelta(days=10))
        db.add(sj)
        db.commit()
        sid = str(sj.id)
        db.close()
        b12 = snap(j12)
        rep = jr.reconcile_once()
        outs = rep.get("outcomes", {})
        a12 = snap(j12)
        from jobs_queue import slice_rq_job_id
        check("historical_queued_not_replayed",
              outs.get("job:stale_review", 0) >= 1 and a12 == b12 and rq_job_state(analysis_rq_job_id(j12, 0)) is None
              and outs.get("slice:stale_review", 0) >= 1 and rq_job_state(slice_rq_job_id(sid)) is None,
              {"outcomes": outs})
        done13 = wait(j13, {"completed", "failed"})
        # reconcile_once is global: other fresh queued dev rows (e.g. left by earlier suites)
        # are reconciled too. Judge this case by the test's own job; report the rest.
        acted = {a.get("job_id"): a.get("outcome") for a in rep.get("actions", []) if a.get("job_id")}
        check("fresh_queued_reconciled_when_enabled", acted.get(j13) == "enqueued" and j12 not in acted
              and done13["status"] == "completed",
              {"final": done13, "other_dev_rows_acted_on": len([k for k in acted if k not in (j12, j13)]),
               "other_slices_enqueued": outs.get("slice:enqueued", 0)})

        # 13. Backlog report: counts only.
        report = jr.backlog_report()
        text = json.dumps(report)
        check("backlog_report_counts_only", any("queued_precheck|tokens|7-30d" in k for k in report["jobs"])
              and "queued|7-30d" in report["slice_jobs"] and j12 not in text and "@" not in text,
              {"jobs": report["jobs"], "slice_jobs": report["slice_jobs"]})

        # Test cleanup of the review rows (dev only).
        db = SessionLocal()
        for jid in (j11, j12):
            j = lock_job(db, uuid.UUID(jid))
            j.status = JobStatusEnum.FAILED
            j.error_code = "PHASE6B_TEST_CLEANUP"
            refund_job_charges(db, j, reason="phase6b rel test cleanup")
        s = db.get(SliceJob, uuid.UUID(sid))
        s.status = SliceJobStatusEnum.FAILED
        db.commit()
        db.close()

        # 14. Flags: queued pass off by default; sweep on by default; process start.
        def flags(env):
            e = {k: v for k, v in os.environ.items() if k not in ("PVIZ_RECONCILER_ENABLED", "PVIZ_RUNNING_SWEEP_ENABLED")}
            e.update(env)
            r = subprocess.run([sys.executable, "-c",
                                "import services.job_reconciler as j; p=j.start_background(); "
                                "print('FLAGS', j.reconciler_enabled(), j.running_sweep_enabled(), p is not None); "
                                "import time; time.sleep(2); p and p.terminate()"],
                               cwd="/app", env=e, capture_output=True, text=True, timeout=60)
            return r.stdout
        f_default = flags({})
        f_on = flags({"PVIZ_RECONCILER_ENABLED": "1"})
        f_off = flags({"PVIZ_RUNNING_SWEEP_ENABLED": "0"})
        check("flag_defaults",
              "FLAGS False True True" in f_default and "queued pass disabled" in f_default
              and "queued pass off" in f_default
              and "FLAGS True True True" in f_on and "queued pass on" in f_on
              and "FLAGS False False False" in f_off and "disabled (PVIZ_RUNNING_SWEEP_ENABLED=0" in f_off,
              {"default": [ln for ln in f_default.splitlines() if "FLAGS" in ln or "RECONCILER" in ln],
               "enabled": [ln for ln in f_on.splitlines() if "FLAGS" in ln or "RECONCILER" in ln],
               "all_off": [ln for ln in f_off.splitlines() if "FLAGS" in ln or "RECONCILER" in ln]})
    finally:
        for p in workers.values():
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
                try:
                    p.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    p.kill()
        db = SessionLocal()
        for jid in created:
            j = lock_job(db, uuid.UUID(jid))
            if j and j.status in (JobStatusEnum.RUNNING, JobStatusEnum.QUEUED_PRECHECK):
                j.status = JobStatusEnum.FAILED
                j.error_code = "PHASE6B_TEST_CLEANUP"
                refund_job_charges(db, j, reason="phase6b rel test cleanup")
        db.commit()
        db.close()
        for pattern in ("pviz-6btest:*", f"rq:*{QNAME}*"):
            for k in redis_conn.scan_iter(match=pattern):
                redis_conn.delete(k)

    passed = sum(r["ok"] for r in RESULTS)
    verdict = "PASS" if passed == len(RESULTS) else "FAIL"
    (out / "rel-recovery.json").write_text(json.dumps(
        {"queue": QNAME, "elapsed_s": round(time.time() - t0), "results": RESULTS, "passed": passed,
         "total": len(RESULTS), "verdict": verdict}, indent=2, default=str))
    print(f"REL_RECOVERY={verdict} ({passed}/{len(RESULTS)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
