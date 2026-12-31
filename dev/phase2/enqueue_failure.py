#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase2/enqueue_failure.py - what happens when the job queue is down.

Runs INSIDE the backend image (cwd /app) on the pviz-local internal network,
against the real local Postgres and Valkey, through the real FastAPI app
(fastapi.testclient, app startup included). Only the RQ queues are swapped:

  * "queue down": the analysis/slice queues use redis://127.0.0.1:1, so
    enqueue raises the same redis.ConnectionError as a Valkey outage, after
    the API has created (and, where applicable, charged) the job;
  * "queue up":   the queues use the real Valkey under probe names that no
    worker consumes, so the enqueued RQ job can be inspected.

Scenarios: tokens job, trial-credit job, one-off Stripe payment (webhook
delivered twice, as Stripe retries a 500), slice job, and a queue-up control.
For each, the HTTP result and the resulting DB state (job status, tokens
charged, token bank, trial ledger, RQ queue) are recorded, plus the user's
only manual recovery path (POST /jobs/{id}/cancel). Nothing here changes
billing behaviour; it documents it. Repository access is the only thing
stubbed (pre-scan, default branch, URL check), because the stack is offline.

Writes <out>/enqueue-failure.json.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
import time
import traceback
import uuid
from pathlib import Path

sys.path.insert(0, "/app")

import redis  # noqa: E402
from rq import Queue  # noqa: E402

import jobs_queue  # noqa: E402

REAL = jobs_queue.redis_conn
DEAD = redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=1)
PROBE = {"analysis": f"phase2-probe-analysis-{uuid.uuid4().hex[:6]}",
         "slices": f"phase2-probe-slices-{uuid.uuid4().hex[:6]}"}
SCAN = {"tokens": (19, 83), "trial": (40, 20_000)}   # (file_count, sloc) returned by the stubbed pre-scan


def set_queues(up: bool) -> None:
    conn = REAL if up else DEAD
    jobs_queue.analysis_queue = Queue(PROBE["analysis"], connection=conn)
    jobs_queue.slice_queue = Queue(PROBE["slices"], connection=conn)


def probe_jobs(kind: str) -> list:
    q = Queue(PROBE[kind], connection=REAL)
    return [{"id": j.id, "func_name": j.func_name, "args": list(j.args), "timeout": j.timeout}
            for j in q.get_jobs()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    import api.jobs as jobs_api
    import api.stripe_webhooks as wh
    import main as app_main
    from fastapi.testclient import TestClient
    from api.auth import _build_jwt
    from bank_ops import _ensure_token_bank
    from db import SessionLocal
    from models import (Job, JobPricingChoiceEnum, JobStatusEnum, PlanEnum, SliceJob, TokenBank,
                        TokenTransaction, TrialLedger, TrialLedgerKindEnum, User)
    from security import hash_password
    from services.tokens import compute_tokens_from_metrics
    from api.auth import TRIAL_TOTAL_WEEKS, TRIAL_WEEKLY_MID_REPO_CREDITS, TRIAL_WEEKLY_TOKENS
    from models import TrialEntitlement, TrialLedgerEventEnum
    from datetime import datetime, timedelta, timezone

    # Offline stack: stub only repository access.
    scan = {"value": SCAN["tokens"]}
    jobs_api.validate_repo_url_or_raise = lambda url: url
    jobs_api.resolve_default_branch = lambda url, token=None: "main"
    jobs_api.shallow_clone_and_measure = lambda **kw: (scan["value"][0], scan["value"][1], 100.0, {"python": scan["value"][1]})

    def new_user(tokens: int) -> User:
        db = SessionLocal()
        u = User(email=f"phase2-{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password(uuid.uuid4().hex),
                 plan=PlanEnum.FREE, is_active=True)
        u.is_verified = True
        db.add(u)
        db.flush()
        bank = _ensure_token_bank(db, u.id)
        bank.current_balance = tokens
        db.commit()
        db.refresh(u)
        db.expunge(u)
        db.close()
        return u

    def state(user_id, job_id=None) -> dict:
        db = SessionLocal()
        try:
            s = {"token_balance": db.query(TokenBank.current_balance).filter(TokenBank.user_id == user_id).scalar(),
                 "trial_mid_repo_credit_balance": int(sum(r.delta for r in db.query(TrialLedger).filter(
                     TrialLedger.user_id == user_id, TrialLedger.kind == TrialLedgerKindEnum.MID_REPO_CREDIT).all()))}
            if job_id:
                j = db.get(Job, job_id)
                s["job"] = {"status": j.status.value, "tokens_charged": j.tokens_charged,
                            "trial_credit_applied": j.trial_credit_applied, "paid_at": str(j.paid_at) if j.paid_at else None}
                s["token_transactions"] = [{"delta": t.delta, "reason": t.reason}
                                           for t in db.query(TokenTransaction).filter(TokenTransaction.job_id == job_id)]
                s["trial_ledger_rows"] = [{"kind": getattr(r.kind, "value", str(r.kind)),
                                           "event": getattr(getattr(r, "event", None), "value", None),
                                           "delta": r.delta, "job_id": str(r.job_id) if r.job_id else None}
                                          for r in db.query(TrialLedger).filter(TrialLedger.user_id == user_id)]
            return s
        finally:
            db.close()

    def last_job_id(user_id):
        db = SessionLocal()
        try:
            j = db.query(Job).filter(Job.user_id == user_id).order_by(Job.created_at.desc()).first()
            return j.id if j else None
        finally:
            db.close()

    def call(client, method, url, **kw):
        try:
            r = client.request(method, url, **kw)
            body = r.text[:400]
            return {"http": r.status_code, "body": body}
        except Exception as e:  # TestClient(raise_server_exceptions=False) should not raise
            return {"exception": f"{type(e).__name__}: {e}"[:400]}

    results = {"probe_queues": PROBE}
    with TestClient(app_main.app, raise_server_exceptions=False) as client:
        def auth(u):
            return {"Authorization": f"Bearer {_build_jwt(u)}"}

        def create_job(u, pricing, sloc_key, extra=None):
            scan["value"] = SCAN[sloc_key]
            fc, sloc = SCAN[sloc_key]
            payload = {"repo_spec": {"repo": f"phase2-org/repo-{uuid.uuid4().hex[:6]}", "branch": "main"},
                       "expected_tokens": int(compute_tokens_from_metrics(file_count=fc, sloc=sloc)),
                       "pricing_choice": pricing}
            payload.update(extra or {})
            return call(client, "POST", "/jobs/github", json=payload, headers=auth(u)), payload["expected_tokens"]

        # ---- S1: tokens job, queue down after the charge is committed
        set_queues(False)
        u = new_user(10_000)
        before = state(u.id)
        resp, expected = create_job(u, "tokens", "tokens")
        jid = last_job_id(u.id)
        s1 = {"request": resp, "expected_tokens": expected, "before": before, "after": state(u.id, jid),
              "rq_jobs_enqueued": probe_jobs("analysis")}
        s1["cancel"] = call(client, "POST", f"/jobs/{jid}/cancel", headers=auth(u))
        s1["after_cancel"] = state(u.id, jid)
        results["S1_tokens_queue_down"] = s1

        # ---- S2: trial-credit job, queue down after the credit is spent
        u = new_user(0)
        db = SessionLocal()
        now = datetime.now(timezone.utc)
        # Same entitlement + week-0 grant as signup (api/auth.py).
        db.add(TrialEntitlement(user_id=u.id, started_at=now, ends_at=now + timedelta(days=7 * TRIAL_TOTAL_WEEKS),
                                weekly_mid_repo_credits=TRIAL_WEEKLY_MID_REPO_CREDITS, total_weeks=TRIAL_TOTAL_WEEKS,
                                weekly_trial_tokens=TRIAL_WEEKLY_TOKENS, is_active=True))
        db.flush()
        db.add(TrialLedger(user_id=u.id, job_id=None, kind=TrialLedgerKindEnum.MID_REPO_CREDIT,
                           event=TrialLedgerEventEnum.GRANT, delta=TRIAL_WEEKLY_MID_REPO_CREDITS,
                           grant_key="week:0", meta_json='{"week_index":0}'))
        db.commit()
        db.close()
        before = state(u.id)
        resp, _ = create_job(u, "trial_credit", "trial", {"use_trial_credit_requested": True})
        jid = last_job_id(u.id)
        s2 = {"request": resp, "before": before, "after": state(u.id, jid), "rq_jobs_enqueued": probe_jobs("analysis")}
        s2["cancel"] = call(client, "POST", f"/jobs/{jid}/cancel", headers=auth(u))
        s2["after_cancel"] = state(u.id, jid)
        results["S2_trial_credit_queue_down"] = s2

        # ---- S3: one-off payment confirmed by the Stripe webhook while the queue is down,
        #          then Stripe's retry of the same event after the queue is back.
        u = new_user(0)
        db = SessionLocal()
        job = Job(user_id=u.id, repo_url="https://github.com/phase2-org/paid", branch="main",
                  status=JobStatusEnum.AWAITING_PAYMENT, estimated_tokens=100, pre_file_count=19, pre_sloc=83,
                  pricing_choice=JobPricingChoiceEnum.ONE_OFF_ANALYSIS, use_trial_credit_requested=False,
                  trial_credit_applied=False, provider="stripe", provider_session_id=f"cs_test_phase2_{uuid.uuid4().hex[:8]}")
        db.add(job)
        db.commit()
        jid, sess = job.id, job.provider_session_id
        db.close()
        event = {"id": f"evt_phase2_{uuid.uuid4().hex[:8]}", "object": "event", "type": "checkout.session.completed",
                 "data": {"object": {"id": sess, "object": "checkout.session", "payment_status": "paid",
                                     "payment_intent": "pi_test_phase2", "metadata": {"job_id": str(jid)}}}}
        body = json.dumps(event)

        def signed():
            t = str(int(time.time()))
            sig = hmac.new(wh.STRIPE_WEBHOOK_SECRET.encode(), f"{t}.{body}".encode(), hashlib.sha256).hexdigest()
            return {"Stripe-Signature": f"t={t},v1={sig}", "Content-Type": "application/json"}

        s3 = {"before": state(u.id, jid)}
        set_queues(False)
        s3["delivery_1_queue_down"] = call(client, "POST", "/billing/stripe-webhook", content=body, headers=signed())
        s3["after_delivery_1"] = state(u.id, jid)
        set_queues(True)
        s3["delivery_2_stripe_retry_queue_up"] = call(client, "POST", "/billing/stripe-webhook", content=body, headers=signed())
        s3["after_delivery_2"] = state(u.id, jid)
        s3["rq_jobs_enqueued_for_this_job"] = [j for j in probe_jobs("analysis") if str(jid) in map(str, j["args"])]
        results["S3_stripe_one_off_queue_down_then_retry"] = s3

        # ---- S3b: the same payment through the webhook's own handler. The endpoint
        #           fails before reaching it (S3), so this documents what the
        #           payment path does once event parsing works: delivery 1 with the
        #           queue down, delivery 2 (Stripe retry) with the queue up.
        db = SessionLocal()
        job2 = Job(user_id=u.id, repo_url="https://github.com/phase2-org/paid2", branch="main",
                   status=JobStatusEnum.AWAITING_PAYMENT, estimated_tokens=100, pre_file_count=19, pre_sloc=83,
                   pricing_choice=JobPricingChoiceEnum.ONE_OFF_ANALYSIS, use_trial_credit_requested=False,
                   trial_credit_applied=False, provider="stripe", provider_session_id=f"cs_test_phase2_{uuid.uuid4().hex[:8]}")
        db.add(job2)
        db.commit()
        jid2 = job2.id
        data_object = {"id": job2.provider_session_id, "object": "checkout.session", "payment_status": "paid",
                       "payment_intent": "pi_test_phase2b", "metadata": {"job_id": str(jid2)}}
        db.close()
        s3b = {"before": state(u.id, jid2)}
        for label, up in (("delivery_1_queue_down", False), ("delivery_2_stripe_retry_queue_up", True)):
            set_queues(up)
            db = SessionLocal()
            try:
                r = wh._handle_checkout_session_completed(db, dict(data_object), "evt_phase2b")
                s3b[label] = {"returned": getattr(r, "status_code", None), "body": bytes(r.body).decode()[:300]}
            except Exception as e:
                db.rollback()
                # The endpoint's except-branch maps this to 500 (retry) or 200 (ack).
                s3b[label] = {"raised": f"{type(e).__name__}: {str(e)[:200]}",
                              "endpoint_would_return": 500 if wh._is_retryable_error(e) else 200}
            finally:
                db.close()
            s3b[f"after_{label}"] = state(u.id, jid2)
        s3b["rq_jobs_enqueued_for_this_job"] = [j for j in probe_jobs("analysis") if str(jid2) in map(str, j["args"])]
        results["S3b_stripe_handler_queue_down_then_retry"] = s3b

        # ---- S4: slice job, queue down
        set_queues(False)
        u = new_user(0)
        db = SessionLocal()
        src = Job(user_id=u.id, repo_url="https://github.com/phase2-org/done", branch="main",
                  status=JobStatusEnum.COMPLETED, estimated_tokens=1, pre_file_count=1, pre_sloc=1,
                  pricing_choice=JobPricingChoiceEnum.TOKENS, use_trial_credit_requested=False,
                  trial_credit_applied=False, artifact_path="phase2/probe/bundle.json")
        db.add(src)
        db.commit()
        src_id = src.id
        db.close()
        resp = call(client, "POST", "/api/slices", headers=auth(u),
                    json={"bundleJobId": str(src_id), "mode": "nodes", "slices": ["node-summary"], "outputFormat": "both"})
        db = SessionLocal()
        sj = db.query(SliceJob).filter(SliceJob.source_job_id == src_id).order_by(SliceJob.created_at.desc()).first()
        results["S4_slice_queue_down"] = {"request": resp, "slice_job": {"status": sj.status.value, "error": (sj.error_message or "")[:200]} if sj else None,
                                         "after": state(u.id, src_id), "rq_jobs_enqueued": probe_jobs("slices")}
        db.close()

        # ---- S5: control, queue up: the API enqueues by dotted name
        set_queues(True)
        u = new_user(10_000)
        resp, _ = create_job(u, "tokens", "tokens")
        jid = last_job_id(u.id)
        resp_slice = call(client, "POST", "/api/slices", headers=auth(u),
                          json={"bundleJobId": str(src_id), "mode": "nodes", "slices": ["node-summary"], "outputFormat": "both"})
        results["S5_control_queue_up"] = {"request": resp, "after": state(u.id, jid),
                                          "rq_analysis_jobs": [j for j in probe_jobs("analysis") if str(jid) in map(str, j["args"])],
                                          "slice_request_other_user_source": resp_slice}

    loaded = sorted(m for m in sys.modules if m.startswith(("analyzer.", "core.", "i_o.", "workers.analysis_task",
                                                            "workers.slice_task", "services.analyzer", "services.slice_runner")))
    results["api_process_analyzer_modules_loaded"] = loaded
    # Remove the probe queues' jobs (nothing consumes them).
    for name in PROBE.values():
        Queue(name, connection=REAL).empty()
    (out / "enqueue-failure.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: (v.get("request") or v.get("delivery_1_queue_down")) if isinstance(v, dict) else v
                      for k, v in results.items()}, indent=1, default=str)[:3000])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
