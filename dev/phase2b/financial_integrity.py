#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase2b/financial_integrity.py - regression tests for D1-D3.

Runs INSIDE the backend image (cwd /app) on the pviz-local internal network,
against the real local Postgres and Valkey: API paths go through the real
FastAPI app (TestClient), worker and reconciler paths call the real
functions. The stack's analysis worker (and the reconciler it starts) must
be stopped first so nothing else consumes the test jobs.

Queues are swapped per scenario: "up" = real Valkey under probe queue names
no worker listens on, "down" = redis://127.0.0.1:1 (a genuine
redis.ConnectionError), "flaky" = the enqueue reaches Valkey and *then*
raises (a possibly-successful enqueue). Repository access is stubbed
because the stack is offline. Stripe events are signed with the local dummy
secret; no real Stripe credentials are used and no payment is made.

After every scenario the ledger invariants are checked:
  * token bank balance == initial balance + sum(user's token transactions)
  * per job: sum(job's token transactions) == -tokens_charged
  * mid-repo trial credit balance == sum(ledger) and >= 0
Writes <out>/financial-integrity.json; exit 0 only if every check passes.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/app")

import redis  # noqa: E402
from rq import Queue  # noqa: E402
from rq.job import Job as RQJob, JobStatus  # noqa: E402

import jobs_queue  # noqa: E402

REAL = jobs_queue.redis_conn
DEAD = redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=1)
TAG = uuid.uuid4().hex[:6]
PROBE = {"analysis": f"phase2b-analysis-{TAG}", "slices": f"phase2b-slices-{TAG}"}
SCAN = {"tokens": (19, 83), "trial": (40, 20_000)}


class FlakyQueue(Queue):
    """Enqueue reaches Valkey, then the client sees an error."""

    def enqueue(self, *a, **kw):
        super().enqueue(*a, **kw)
        raise redis.exceptions.TimeoutError("Timeout reading from socket (after write)")


def set_queues(mode: str) -> None:
    cls, conn = {"up": (Queue, REAL), "down": (Queue, DEAD), "flaky": (FlakyQueue, REAL)}[mode]
    jobs_queue.analysis_queue = cls(PROBE["analysis"], connection=conn)
    jobs_queue.slice_queue = cls(PROBE["slices"], connection=conn)


def probe_ids(kind="analysis"):
    return list(Queue(PROBE[kind], connection=REAL).get_job_ids())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)

    import api.jobs as jobs_api
    import api.stripe_webhooks as wh
    import main as app_main
    import workers.analysis_task as at
    from fastapi.testclient import TestClient
    from sqlalchemy import func
    from api.auth import TRIAL_TOTAL_WEEKS, TRIAL_WEEKLY_MID_REPO_CREDITS, TRIAL_WEEKLY_TOKENS, _build_jwt
    from bank_ops import _ensure_token_bank, refund_tokens_for_job, reserve_tokens_for_job
    from db import SessionLocal
    from models import (Job, JobPricingChoiceEnum as P, JobStatusEnum as S, Order, OrderStatusEnum, PlanEnum,
                        Product, SliceJob, SliceJobStatusEnum, TokenBank, TokenTransaction, TrialEntitlement,
                        TrialLedger, TrialLedgerEventEnum, TrialLedgerKindEnum, User)
    from security import hash_password
    from services import job_reconciler
    from services.tokens import compute_tokens_from_metrics

    scan = {"v": SCAN["tokens"]}
    jobs_api.validate_repo_url_or_raise = lambda url: url
    jobs_api.resolve_default_branch = lambda url, token=None: "main"
    jobs_api.shallow_clone_and_measure = lambda **kw: (scan["v"][0], scan["v"][1], 100.0, {"python": scan["v"][1]})

    results, failures = {}, []
    initial = {}

    def new_user(tokens=0, trial=False, trial_tokens=False):
        db = SessionLocal()
        u = User(email=f"phase2b-{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password(uuid.uuid4().hex),
                 plan=PlanEnum.FREE, is_active=True)
        u.is_verified = True
        db.add(u)
        db.flush()
        _ensure_token_bank(db, u.id).current_balance = tokens
        if trial or trial_tokens:
            now = datetime.now(timezone.utc)
            db.add(TrialEntitlement(user_id=u.id, started_at=now, ends_at=now + timedelta(days=7 * TRIAL_TOTAL_WEEKS),
                                    weekly_mid_repo_credits=TRIAL_WEEKLY_MID_REPO_CREDITS if trial else 0,
                                    total_weeks=TRIAL_TOTAL_WEEKS,
                                    weekly_trial_tokens=TRIAL_WEEKLY_TOKENS if trial_tokens else 0, is_active=True))
            db.flush()
            if trial:
                db.add(TrialLedger(user_id=u.id, job_id=None, kind=TrialLedgerKindEnum.MID_REPO_CREDIT,
                                   event=TrialLedgerEventEnum.GRANT, delta=TRIAL_WEEKLY_MID_REPO_CREDITS,
                                   grant_key="week:0", meta_json='{"week_index":0}'))
            if trial_tokens:
                db.add(TrialLedger(user_id=u.id, job_id=None, kind=TrialLedgerKindEnum.TRIAL_TOKENS,
                                   event=TrialLedgerEventEnum.GRANT, delta=TRIAL_WEEKLY_TOKENS,
                                   grant_key="week:0", meta_json='{"week_index":0}'))
        db.commit()
        db.refresh(u)
        db.expunge(u)
        db.close()
        initial[u.id] = tokens
        return u

    def ledger(user_id, job_ids=()):
        db = SessionLocal()
        try:
            bal = db.query(TokenBank.current_balance).filter(TokenBank.user_id == user_id).scalar()
            txs = db.query(func.coalesce(func.sum(TokenTransaction.delta), 0)).filter(TokenTransaction.user_id == user_id).scalar()
            def tl(kind):
                return int(db.query(func.coalesce(func.sum(TrialLedger.delta), 0)).filter(
                    TrialLedger.user_id == user_id, TrialLedger.kind == kind).scalar())
            s = {"bank": bal, "trial_credit": tl(TrialLedgerKindEnum.MID_REPO_CREDIT),
                 "trial_tokens": tl(TrialLedgerKindEnum.TRIAL_TOKENS), "jobs": {}}
            ok = bal == initial[user_id] + int(txs) and s["trial_credit"] >= 0 and s["trial_tokens"] >= 0
            for jid in job_ids:
                j = db.get(Job, jid)
                jtx = [(t.delta, t.reason) for t in db.query(TokenTransaction).filter(TokenTransaction.job_id == jid)]
                jtl = [(r.kind.value, r.event.value, r.delta) for r in db.query(TrialLedger).filter(TrialLedger.job_id == jid)]
                net_tokens = sum(d for d, _ in jtx) + sum(d for k, e, d in jtl if k == "trial_tokens")
                s["jobs"][str(jid)] = {"status": j.status.value, "error_code": j.error_code, "tokens_charged": j.tokens_charged,
                                       "trial_credit_applied": j.trial_credit_applied, "paid": bool(j.paid_at),
                                       "retry_count": j.retry_count, "token_txs": jtx, "trial_ledger": jtl}
                ok = ok and net_tokens == -(j.tokens_charged or 0)
                ok = ok and sum(1 for d, r in jtx if d > 0) <= 1                       # at most one bank refund
                ok = ok and sum(1 for k, e, d in jtl if e == "refund" and k == "mid_repo_credit") <= 1
                ok = ok and sum(1 for k, e, d in jtl if e == "refund" and k == "trial_tokens") <= 1
            s["invariants_ok"] = bool(ok)
            return s
        finally:
            db.close()

    def record(name, ok, detail):
        results[name] = {"ok": bool(ok), **detail}
        if not ok:
            failures.append(name)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}", flush=True)

    def mkjob(user, *, status, pricing, **kw):
        db = SessionLocal()
        j = Job(user_id=user.id, repo_url=f"https://github.com/phase2b/{uuid.uuid4().hex[:6]}", branch="main",
                status=status, estimated_tokens=kw.pop("estimated_tokens", 105), pre_file_count=19, pre_sloc=83,
                pricing_choice=pricing, use_trial_credit_requested=kw.pop("use_trial", False),
                trial_credit_applied=False, **kw)
        db.add(j)
        db.commit()
        jid = j.id
        db.close()
        return jid

    def charge(user, jid, tokens=105):
        """Exactly what the API has committed right before it enqueues a tokens job."""
        db = SessionLocal()
        u, j = db.get(User, user.id), db.get(Job, jid)
        assert reserve_tokens_for_job(db, u, j, tokens)
        db.commit()
        db.close()

    def status_of(jid):
        db = SessionLocal()
        try:
            return db.get(Job, jid).status.value
        finally:
            db.close()

    def rq_state(jid, attempt=0):
        return jobs_queue.rq_job_state(jobs_queue.analysis_rq_job_id(str(jid), attempt), connection=REAL)

    with TestClient(app_main.app, raise_server_exceptions=False) as client:
        auth = lambda u: {"Authorization": f"Bearer {_build_jwt(u)}"}

        def create(u, pricing, key="tokens", extra=None):
            scan["v"] = SCAN[key]
            fc, sloc = SCAN[key]
            body = {"repo_spec": {"repo": f"phase2b/repo-{uuid.uuid4().hex[:6]}", "branch": "main"},
                    "expected_tokens": int(compute_tokens_from_metrics(file_count=fc, sloc=sloc)), "pricing_choice": pricing}
            body.update(extra or {})
            r = client.post("/jobs/github", json=body, headers=auth(u))
            db = SessionLocal()
            jid = db.query(Job.id).filter(Job.user_id == u.id).order_by(Job.created_at.desc()).first()[0]
            db.close()
            return r, jid

        cancel = lambda u, jid: client.post(f"/jobs/{jid}/cancel", headers=auth(u))

        # ================= D1: cancellation =================
        set_queues("up")
        u = new_user(10_000)
        r, jid = create(u, "tokens")
        c1, c2 = cancel(u, jid), cancel(u, jid)
        L = ledger(u.id, [jid])
        record("D1.queued_tokens_cancel_refunds_once", r.status_code == 201 and c1.status_code == 200 and c2.status_code == 400
               and L["bank"] == 10_000 and L["jobs"][str(jid)]["status"] == "canceled" and L["invariants_ok"],
               {"create": r.status_code, "cancel_1": c1.status_code, "cancel_2": c2.status_code, "ledger": L})

        u = new_user(0, trial=True)
        r, jid = create(u, "trial_credit", "trial", {"use_trial_credit_requested": True})
        c1, c2 = cancel(u, jid), cancel(u, jid)
        L = ledger(u.id, [jid])
        record("D1.queued_trial_cancel_restores_credit_once", r.status_code == 201 and c1.status_code == 200
               and c2.status_code == 400 and L["trial_credit"] == 1 and L["invariants_ok"],
               {"create": r.status_code, "cancel_1": c1.status_code, "cancel_2": c2.status_code, "ledger": L})

        u = new_user(0, trial_tokens=True)
        r, jid = create(u, "tokens")
        c1 = cancel(u, jid)
        db = SessionLocal()
        again = refund_tokens_for_job(db, db.get(Job, jid), reason="another_reason")
        db.commit()
        db.close()
        L = ledger(u.id, [jid])
        record("D1.trial_token_job_refunds_once_across_reasons", r.status_code == 201 and c1.status_code == 200
               and again is False and L["trial_tokens"] == TRIAL_WEEKLY_TOKENS and L["invariants_ok"],
               {"create": r.status_code, "cancel": c1.status_code, "second_refund_applied": again, "ledger": L})

        u = new_user(10_000)
        r, jid = create(u, "tokens")
        codes = []
        ts = [threading.Thread(target=lambda: codes.append(cancel(u, jid).status_code)) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        L = ledger(u.id, [jid])
        record("D1.concurrent_cancels_single_refund", sorted(codes) == [200, 400, 400, 400] and L["bank"] == 10_000
               and L["invariants_ok"], {"codes": codes, "ledger": L})

        for st, expect in ((S.RUNNING, (200, "cancel_requested")), (S.COMPLETED, (400, None)), (S.FAILED, (400, None)),
                           (S.CANCELED, (400, None)), (S.CANCEL_REQUESTED, (400, None))):
            u = new_user(10_000)
            jid = mkjob(u, status=S.QUEUED_PRECHECK, pricing=P.TOKENS)
            charge(u, jid)
            db = SessionLocal()
            db.get(Job, jid).status = st
            db.commit()
            db.close()
            c = cancel(u, jid)
            L = ledger(u.id, [jid])
            body = c.json() if c.status_code == 200 else None
            record(f"D1.cancel_{st.value}", c.status_code == expect[0] and (expect[1] is None or body.get("status") == expect[1])
                   and L["bank"] == 10_000 - 105 and L["invariants_ok"], {"cancel": c.status_code, "body": body, "ledger": L})

        # Stale queue entry of a cancelled job never runs.
        u = new_user(10_000)
        r, jid = create(u, "tokens")
        cancel(u, jid)
        ran = {"n": 0}
        orig_clone = at.clone_repo_to_temp
        at.clone_repo_to_temp = lambda *a, **k: ran.__setitem__("n", ran["n"] + 1) or (_ for _ in ()).throw(RuntimeError("must not run"))
        at.run_full_analysis_job(str(jid))
        at.clone_repo_to_temp = orig_clone
        L = ledger(u.id, [jid])
        record("D1.worker_skips_cancelled_job", ran["n"] == 0 and L["jobs"][str(jid)]["status"] == "canceled"
               and L["bank"] == 10_000 and L["invariants_ok"], {"clone_calls": ran["n"], "ledger": L})

        # ================= D2: Stripe webhook =================
        def signed(body, secret=None):
            t = str(int(time.time()))
            sig = hmac.new((secret or wh.STRIPE_WEBHOOK_SECRET).encode(), f"{t}.{body}".encode(), hashlib.sha256).hexdigest()
            return {"Stripe-Signature": f"t={t},v1={sig}", "Content-Type": "application/json"}

        def deliver(event, secret=None):
            body = json.dumps(event)
            return client.post("/billing/stripe-webhook", content=body, headers=signed(body, secret))

        def session_event(obj, etype="checkout.session.completed", eid=None):
            return {"id": eid or f"evt_{uuid.uuid4().hex[:10]}", "object": "event", "type": etype,
                    "data": {"object": {"object": "checkout.session", "payment_status": "paid", **obj}}}

        u = new_user(0)
        jid = mkjob(u, status=S.AWAITING_PAYMENT, pricing=P.ONE_OFF_ANALYSIS, provider="stripe",
                    provider_session_id=f"cs_{uuid.uuid4().hex[:8]}")
        ev = session_event({"id": "cs_bad", "metadata": {"job_id": str(jid)}})
        bad = deliver(ev, secret="whsec_wrong")
        garbage = client.post("/billing/stripe-webhook", content="not json",
                              headers=signed("not json"))
        unsupported = deliver({"id": "evt_x", "object": "event", "type": "invoice.paid", "data": {"object": {}}})
        record("D2.invalid_signature_malformed_unsupported", bad.status_code == 400 and garbage.status_code == 400
               and unsupported.status_code == 200 and status_of(jid) == "awaiting_payment",
               {"bad_signature": [bad.status_code, bad.text[:80]], "malformed": [garbage.status_code, garbage.text[:80]],
                "unsupported": [unsupported.status_code, unsupported.text[:80]]})

        db = SessionLocal()
        prod = Product(sku=f"phase2b-pack-{TAG}", name="phase2b test token pack", description="test only",
                       tokens_granted=1000, price_cents=100, currency="USD", is_active=False,
                       stripe_price_id="price_test_phase2b")
        db.add(prod)
        db.commit()
        granted = prod.tokens_granted
        u = new_user(0)
        order = Order(user_id=u.id, product_id=prod.id, status=OrderStatusEnum.PENDING, price_cents=100,
                      currency="USD", provider="stripe", provider_session_id=f"cs_{uuid.uuid4().hex[:8]}")
        db.add(order)
        db.commit()
        oid, osess = order.id, order.provider_session_id
        db.close()
        ev = session_event({"id": osess, "client_reference_id": str(oid), "payment_intent": "pi_test"})
        d1, d2 = deliver(ev), deliver(ev)
        codes = []
        ts = [threading.Thread(target=lambda: codes.append(deliver(ev).status_code)) for _ in range(3)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        L = ledger(u.id)
        db = SessionLocal()
        ostatus = db.get(Order, oid).status.value
        db.close()
        record("D2.token_purchase_credited_once", d1.status_code == 200 and d2.status_code == 200 and ostatus == "paid"
               and L["bank"] == granted and L["invariants_ok"] and codes == [200, 200, 200],
               {"delivery_1": d1.json(), "delivery_2": d2.json(), "concurrent": codes, "order": ostatus, "ledger": L})

        set_queues("up")
        u = new_user(0)
        jid = mkjob(u, status=S.AWAITING_PAYMENT, pricing=P.ONE_OFF_ANALYSIS, provider="stripe",
                    provider_session_id=f"cs_{uuid.uuid4().hex[:8]}")
        ev = session_event({"id": "cs_j", "payment_intent": "pi_j", "metadata": {"job_id": str(jid)}})
        d1, d2 = deliver(ev), deliver(ev)
        record("D2.one_off_paid_enqueued_once", d1.status_code == 200 and d2.status_code == 200
               and status_of(jid) == "queued_precheck" and rq_state(jid) == "queued"
               and probe_ids().count(jobs_queue.analysis_rq_job_id(str(jid))) == 1,
               {"delivery_1": d1.json(), "delivery_2": d2.json(), "rq": rq_state(jid), "status": status_of(jid)})

        u = new_user(0)
        jid = mkjob(u, status=S.AWAITING_PAYMENT, pricing=P.ONE_OFF_ANALYSIS, provider="stripe",
                    provider_session_id=f"cs_{uuid.uuid4().hex[:8]}")
        cancel(u, jid)
        d = deliver(session_event({"id": "cs_c", "metadata": {"job_id": str(jid)}}))
        record("D2.paid_after_cancel_not_enqueued", d.status_code == 200 and status_of(jid) == "canceled" and rq_state(jid) is None,
               {"delivery": d.json(), "status": status_of(jid)})

        # ================= D3: charge-to-enqueue =================
        set_queues("down")
        u = new_user(10_000)
        r, jid = create(u, "tokens")
        L = ledger(u.id, [jid])
        record("D3.tokens_queue_down_compensated", r.status_code == 503 and L["jobs"][str(jid)]["error_code"] == "ENQUEUE_FAILED"
               and L["jobs"][str(jid)]["status"] == "failed" and L["bank"] == 10_000 and L["invariants_ok"],
               {"create": [r.status_code, r.text[:120]], "ledger": L})

        u = new_user(0, trial=True)
        r, jid = create(u, "trial_credit", "trial", {"use_trial_credit_requested": True})
        L = ledger(u.id, [jid])
        record("D3.trial_queue_down_credit_restored", r.status_code == 503 and L["trial_credit"] == 1
               and L["jobs"][str(jid)]["status"] == "failed" and L["invariants_ok"], {"create": r.status_code, "ledger": L})

        set_queues("flaky")
        u = new_user(10_000)
        r, jid = create(u, "tokens")
        set_queues("up")
        enq = rq_state(jid)
        at.run_full_analysis_job(str(jid))   # the copy that did reach Valkey
        L = ledger(u.id, [jid])
        record("D3.possibly_successful_enqueue_never_runs_uncharged", r.status_code == 503 and enq == "queued"
               and L["jobs"][str(jid)]["status"] == "failed" and L["bank"] == 10_000 and L["invariants_ok"],
               {"create": r.status_code, "rq_after_flaky": enq, "ledger": L})

        set_queues("down")
        u = new_user(0)
        jid = mkjob(u, status=S.AWAITING_PAYMENT, pricing=P.ONE_OFF_ANALYSIS, provider="stripe",
                    provider_session_id=f"cs_{uuid.uuid4().hex[:8]}")
        ev = session_event({"id": "cs_d", "payment_intent": "pi_d", "metadata": {"job_id": str(jid)}})
        d1 = deliver(ev)
        s1 = status_of(jid)
        set_queues("up")
        d2, d3 = deliver(ev), deliver(ev)
        record("D3.paid_job_queue_down_then_stripe_retry", d1.status_code == 500 and s1 == "queued_precheck"
               and d2.status_code == 200 and d3.status_code == 200 and rq_state(jid) == "queued"
               and probe_ids().count(jobs_queue.analysis_rq_job_id(str(jid))) == 1,
               {"delivery_1_down": [d1.status_code, d1.text[:80]], "status_after_1": s1, "retry": d2.json(), "dup": d3.json()})

        # Crash windows: state exactly as committed, enqueue never happened.
        now = datetime.now(timezone.utc)
        g = job_reconciler.GRACE_SECONDS
        set_queues("up")
        u = new_user(10_000)
        tok = mkjob(u, status=S.QUEUED_PRECHECK, pricing=P.TOKENS)
        charge(u, tok)
        u1 = new_user(0)
        paid = mkjob(u1, status=S.QUEUED_PRECHECK, pricing=P.ONE_OFF_ANALYSIS, provider="stripe",
                     paid_at=now, provider_session_id=f"cs_{uuid.uuid4().hex[:8]}")
        u2 = new_user(10_000)
        unpaid = mkjob(u2, status=S.QUEUED_PRECHECK, pricing=P.TOKENS)  # crashed before the charge
        early = job_reconciler.reconcile_once(now=now + timedelta(seconds=5))
        first = job_reconciler.reconcile_once(now=now + timedelta(seconds=g + 30))
        second = job_reconciler.reconcile_once(now=now + timedelta(seconds=g + 90))
        L, L1, L2 = ledger(u.id, [tok]), ledger(u1.id, [paid]), ledger(u2.id, [unpaid])
        ids = probe_ids()
        record("D3.crash_window_recovered_once", rq_state(tok) == "queued" and rq_state(paid) == "queued"
               and ids.count(jobs_queue.analysis_rq_job_id(str(tok))) == 1 and ids.count(jobs_queue.analysis_rq_job_id(str(paid))) == 1
               and L2["jobs"][str(unpaid)]["error_code"] == "CREATE_INCOMPLETE" and L["bank"] == 10_000 - 105
               and L2["bank"] == 10_000 and L["invariants_ok"] and L1["invariants_ok"] and L2["invariants_ok"],
               {"within_grace": early, "pass_1": first, "pass_2": second, "tokens_job": L, "paid_job": L1, "unpaid_job": L2})

        set_queues("down")
        u = new_user(10_000)
        tok = mkjob(u, status=S.QUEUED_PRECHECK, pricing=P.TOKENS)
        charge(u, tok)
        u1 = new_user(0)
        paid = mkjob(u1, status=S.QUEUED_PRECHECK, pricing=P.ONE_OFF_ANALYSIS, provider="stripe", paid_at=now,
                     provider_session_id=f"cs_{uuid.uuid4().hex[:8]}")
        mid = job_reconciler.reconcile_once(now=now + timedelta(seconds=g + 30))
        mid_status = status_of(tok)
        late = job_reconciler.reconcile_once(now=now + timedelta(seconds=job_reconciler.REFUND_AFTER_SECONDS + 60))
        late2 = job_reconciler.reconcile_once(now=now + timedelta(seconds=job_reconciler.REFUND_AFTER_SECONDS + 120))
        L, L1 = ledger(u.id, [tok]), ledger(u1.id, [paid])
        set_queues("up")
        recovered = job_reconciler.reconcile_once(now=now + timedelta(seconds=job_reconciler.REFUND_AFTER_SECONDS + 180))
        record("D3.queue_down_past_deadline_policy", mid_status == "queued_precheck"
               and L["jobs"][str(tok)]["error_code"] == "ENQUEUE_TIMEOUT" and L["bank"] == 10_000
               and L1["jobs"][str(paid)]["status"] == "queued_precheck" and rq_state(paid) == "queued"
               and L["invariants_ok"] and L1["invariants_ok"],
               {"before_deadline": mid, "after_deadline": late, "repeat": late2, "queue_back": recovered,
                "tokens_job": L, "paid_job": ledger(u1.id, [paid])})

        # RQ attempt ended without a claim -> next attempt; repeated passes add nothing.
        u = new_user(10_000)
        jid = mkjob(u, status=S.QUEUED_PRECHECK, pricing=P.TOKENS)
        charge(u, jid)
        jobs_queue.enqueue_analysis_job(str(jid))
        RQJob.fetch(jobs_queue.analysis_rq_job_id(str(jid)), connection=REAL).set_status(JobStatus.FAILED)
        p1 = job_reconciler.reconcile_once(now=now + timedelta(seconds=g + 30))
        p2 = job_reconciler.reconcile_once(now=now + timedelta(seconds=g + 60))
        L = ledger(u.id, [jid])
        record("D3.unclaimed_attempt_requeued_once", L["jobs"][str(jid)]["retry_count"] == 1 and rq_state(jid, 1) == "queued"
               and probe_ids().count(jobs_queue.analysis_rq_job_id(str(jid), 1)) == 1 and L["invariants_ok"],
               {"pass_1": p1, "pass_2": p2, "ledger": L})

        # Claim race: two workers get the same job at once.
        u = new_user(10_000)
        jid = mkjob(u, status=S.QUEUED_PRECHECK, pricing=P.TOKENS)
        charge(u, jid)
        calls = {"n": 0}
        def slow_fail(*a, **k):
            calls["n"] += 1
            time.sleep(1.0)
            raise RuntimeError("simulated clone failure")
        at.clone_repo_to_temp = slow_fail
        ts = [threading.Thread(target=at.run_full_analysis_job, args=(str(jid),)) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        at.clone_repo_to_temp = orig_clone
        L = ledger(u.id, [jid])
        retry_job = RQJob.fetch(jobs_queue.analysis_rq_job_id(str(jid), 1), connection=REAL) if rq_state(jid, 1) else None
        record("D3.concurrent_workers_run_once", calls["n"] == 1 and L["jobs"][str(jid)]["retry_count"] == 1
               and sum(1 for d, r in L["jobs"][str(jid)]["token_txs"] if d > 0) == 1 and L["bank"] == 10_000
               and retry_job is not None and retry_job.timeout == jobs_queue.ANALYSIS_JOB_TIMEOUT and L["invariants_ok"],
               {"clone_calls": calls["n"], "retry_rq_timeout": retry_job.timeout if retry_job else None, "ledger": L})

        # Slices: queue down is marked failed (free); a crashed submission is recovered.
        set_queues("down")
        u = new_user(0)
        src = mkjob(u, status=S.COMPLETED, pricing=P.TOKENS, artifact_path="phase2b/x/bundle.json")
        rs = client.post("/api/slices", headers=auth(u), json={"bundleJobId": str(src), "mode": "nodes",
                                                                "slices": ["node-summary"], "outputFormat": "both"})
        set_queues("up")
        db = SessionLocal()
        sj = SliceJob(user_id=u.id, source_job_id=src, mode="nodes", output_format="both", slices_json='["node-summary"]',
                      params_json="{}", status=SliceJobStatusEnum.QUEUED, created_at=datetime.utcnow())
        db.add(sj)
        db.commit()
        sid = sj.id
        db.close()
        sp = job_reconciler.reconcile_once(now=now + timedelta(seconds=g + 30))
        record("D3.slices", rs.status_code == 500 and jobs_queue.rq_job_state(jobs_queue.slice_rq_job_id(str(sid)), connection=REAL) == "queued",
               {"submit_queue_down": [rs.status_code, rs.text[:80]], "reconcile": sp.get("outcomes")})

    loaded = sorted(m for m in sys.modules if m.startswith(("analyzer.", "core.", "i_o.", "services.analyzer")))
    results["analyzer_modules_in_test_process"] = loaded  # the worker module is imported on purpose here
    for q in PROBE.values():
        Queue(q, connection=REAL).empty()
    (out / "financial-integrity.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print(f"FINANCIAL_INTEGRITY={'PASS' if not failures else 'FAIL'} ({len(results) - 1 - len(failures)}/{len(results) - 1})"
          + (f" failed: {failures}" if failures else ""))
    return 0 if not failures else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
