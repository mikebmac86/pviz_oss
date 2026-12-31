#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/size_cap.py - E1/AD-cap: PVIZ_MAX_ANALYSIS_SLOC refuses before any charge.

Runs INSIDE the backend image on the dev pviz-local network through the real app
(TestClient). The repository scan, branch lookup and queue are stubbed (scan results
are chosen per request; the queue is a private one), as in the Phase 2B financial
suite. Each mode runs in a child process (the setting is read at import):

  default  PVIZ_MAX_ANALYSIS_SLOC unset: a 2.5 M SLOC repository is estimated and
           accepted as today.
  capped   PVIZ_MAX_ANALYSIS_SLOC=1000000: 1,000,000 accepted (boundary); 1,000,001
           refused with 413 by /estimate/github and /jobs/github, with no job row, no
           token transaction and an unchanged balance, for tokens, trial and card.

usage: size_cap.py --out OUT_DIR
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, "/app")


def child(mode: str) -> dict:
    import api.estimate as est_api
    import api.jobs as jobs_api
    import jobs_queue
    import main as app_main
    from api.auth import _build_jwt
    from bank_ops import _ensure_token_bank
    from db import SessionLocal
    from fastapi.testclient import TestClient
    from models import Job, PlanEnum, TokenBank, TokenTransaction, User
    from rq import Queue
    from security import hash_password
    from services.tokens import compute_tokens_from_metrics

    jobs_queue.analysis_queue = Queue(f"phase6b-cap-{uuid.uuid4().hex[:6]}", connection=jobs_queue.redis_conn)
    scan = {"sloc": 0}
    measure = lambda **kw: (100, scan["sloc"], 100.0, {"python": scan["sloc"]})  # noqa: E731
    for mod in (jobs_api, est_api):
        mod.shallow_clone_and_measure = measure
        mod.resolve_default_branch = lambda url, token=None: "main"
    jobs_api.validate_repo_url_or_raise = lambda url: url

    db = SessionLocal()
    u = User(email=f"phase6b-cap-{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("x" * 12),
             plan=PlanEnum.FREE, is_active=True)
    u.is_verified = True
    db.add(u)
    db.flush()
    _ensure_token_bank(db, u.id).current_balance = 10_000_000
    db.commit()
    db.refresh(u)
    uid, tok = u.id, _build_jwt(u)
    db.close()
    hdr = {"Authorization": f"Bearer {tok}"}

    def state():
        db = SessionLocal()
        try:
            return {"jobs": db.query(Job).filter(Job.user_id == uid).count(),
                    "txs": db.query(TokenTransaction).filter(TokenTransaction.user_id == uid).count(),
                    "balance": db.query(TokenBank.current_balance).filter(TokenBank.user_id == uid).scalar()}
        finally:
            db.close()

    out = {"mode": mode, "cases": {}}
    with TestClient(app_main.app, raise_server_exceptions=False) as c:
        def run(sloc, pricing):
            scan["sloc"] = sloc
            before = state()
            e = c.post("/estimate/github", json={"repo_spec": {"repo": f"phase6b/cap-{uuid.uuid4().hex[:6]}"}},
                       headers=hdr)
            body = {"repo_spec": {"repo": f"phase6b/cap-{uuid.uuid4().hex[:6]}", "branch": "main"},
                    "expected_tokens": int(compute_tokens_from_metrics(file_count=100, sloc=sloc)),
                    "pricing_choice": pricing}
            if pricing == "trial_credit":
                body["use_trial_credit_requested"] = True
            j = c.post("/jobs/github", json=body, headers=hdr)
            after = state()
            return {"estimate": e.status_code, "create": j.status_code, "before": before, "after": after,
                    "detail": (j.json() or {}).get("detail") if j.status_code >= 400 else None}

        if mode == "default":
            out["cases"]["2.5M_tokens"] = run(2_500_000, "tokens")
        else:
            out["cases"]["1000000_tokens"] = run(1_000_000, "tokens")
            for pricing in ("tokens", "trial_credit", "one_off_analysis"):
                out["cases"][f"1000001_{pricing}"] = run(1_000_001, pricing)
        # Cancel whatever was accepted (tokens refunded by the cancel path).
        db = SessionLocal()
        ids = [str(r[0]) for r in db.query(Job.id).filter(Job.user_id == uid).all()]
        db.close()
        for jid in ids:
            c.post(f"/jobs/{jid}/cancel", headers=hdr)
    return out


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[1] == "--child":
        print("RESULT " + json.dumps(child(sys.argv[2])))
        return 0
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    runs = {}
    for mode, env in (("default", {}), ("capped", {"PVIZ_MAX_ANALYSIS_SLOC": "1000000"})):
        e = {k: v for k, v in os.environ.items() if k != "PVIZ_MAX_ANALYSIS_SLOC"}
        e.update(env)
        p = subprocess.run([sys.executable, __file__, "--child", mode], cwd="/app", env=e, capture_output=True,
                           text=True, timeout=300)
        line = [ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")]
        if not line:
            print(p.stdout[-2000:], p.stderr[-3000:])
            return 1
        runs[mode] = json.loads(line[0][7:])

    results = []

    def check(name, ok, detail=None):
        results.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" {json.dumps(detail)}" if detail is not None else ""))

    d = runs["default"]["cases"]["2.5M_tokens"]
    check("default_no_cap", d["estimate"] == 200 and d["create"] == 201 and d["after"]["jobs"] == d["before"]["jobs"] + 1,
          {"estimate": d["estimate"], "create": d["create"]})
    cap = runs["capped"]["cases"]
    b = cap["1000000_tokens"]
    check("capped_boundary_accepted", b["estimate"] == 200 and b["create"] == 201, {"estimate": b["estimate"], "create": b["create"]})
    for pricing in ("tokens", "trial_credit", "one_off_analysis"):
        r = cap[f"1000001_{pricing}"]
        check(f"capped_refused_before_charge_{pricing}",
              r["estimate"] == 413 and r["create"] == 413 and r["after"] == r["before"]
              and "1,000,000" in (r["detail"] or ""),
              {"estimate": r["estimate"], "create": r["create"], "unchanged": r["after"] == r["before"]})

    passed = sum(r["ok"] for r in results)
    verdict = "PASS" if passed == len(results) else "FAIL"
    (out / "size-cap.json").write_text(json.dumps({"runs": runs, "results": results, "passed": passed,
                                                    "total": len(results), "verdict": verdict}, indent=2))
    print(f"SIZE_CAP={verdict} ({passed}/{len(results)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
