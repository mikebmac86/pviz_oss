#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/job_idempotency.py - A5: opt-in Idempotency-Key on POST /jobs/github.

Runs INSIDE the backend image on the dev pviz-local network through the real app
(TestClient, real Postgres / Valkey); scan, branch lookup and queue stubbed as in the
Phase 2B financial suite. Each mode is a child process (the switch is read at import):

  off  PVIZ_JOB_IDEMPOTENCY_ENABLED unset: the header is ignored (today: a repeated
       submit creates and charges a second job).
  on   =1: same key + same body -> one job, one charge, the replay answers 200 with the
       same job id; same key + different body -> 422; concurrent same key -> one job;
       a refused request (402) frees the key; no header -> unchanged.

usage: job_idempotency.py --out OUT_DIR
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path

sys.path.insert(0, "/app")


def child(mode: str) -> dict:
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

    jobs_queue.analysis_queue = Queue(f"phase6b-idem-{uuid.uuid4().hex[:6]}", connection=jobs_queue.redis_conn)
    jobs_api.shallow_clone_and_measure = lambda **kw: (19, 83, 100.0, {"python": 83})
    jobs_api.resolve_default_branch = lambda url, token=None: "main"
    jobs_api.validate_repo_url_or_raise = lambda url: url
    tokens = int(compute_tokens_from_metrics(file_count=19, sloc=83))

    def new_user(balance):
        db = SessionLocal()
        u = User(email=f"phase6b-idem-{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("x" * 12),
                 plan=PlanEnum.FREE, is_active=True)
        u.is_verified = True
        db.add(u)
        db.flush()
        _ensure_token_bank(db, u.id).current_balance = balance
        db.commit()
        db.refresh(u)
        out = (u.id, _build_jwt(u))
        db.close()
        return out

    def state(uid):
        db = SessionLocal()
        try:
            return {"jobs": db.query(Job).filter(Job.user_id == uid).count(),
                    "charges": db.query(TokenTransaction).filter(TokenTransaction.user_id == uid,
                                                                  TokenTransaction.delta < 0).count(),
                    "balance": db.query(TokenBank.current_balance).filter(TokenBank.user_id == uid).scalar()}
        finally:
            db.close()

    def body(repo="phase6b/idem"):
        return {"repo_spec": {"repo": repo, "branch": "main"}, "expected_tokens": tokens, "pricing_choice": "tokens"}

    out = {"mode": mode}
    with TestClient(app_main.app, raise_server_exceptions=False) as c:
        uid, tok = new_user(10_000)
        hdr = {"Authorization": f"Bearer {tok}", "Idempotency-Key": f"k-{uuid.uuid4().hex}"}
        r1 = c.post("/jobs/github", json=body(), headers=hdr)
        r2 = c.post("/jobs/github", json=body(), headers=hdr)
        r3 = c.post("/jobs/github", json=body("phase6b/other"), headers=hdr)
        out["same_key"] = {"codes": [r1.status_code, r2.status_code, r3.status_code],
                           "same_job": r1.json().get("job_id") == r2.json().get("job_id"),
                           "replayed_header": r2.headers.get("Idempotent-Replayed"), "state": state(uid)}
        r4 = c.post("/jobs/github", json=body(), headers={**hdr, "Idempotency-Key": f"k-{uuid.uuid4().hex}"})
        r5 = c.post("/jobs/github", json=body(), headers={"Authorization": f"Bearer {tok}"})
        out["other_key_and_no_header"] = {"codes": [r4.status_code, r5.status_code], "state": state(uid)}

        uid2, tok2 = new_user(10_000)
        key = f"k-{uuid.uuid4().hex}"
        codes = [None, None]
        barrier = threading.Barrier(2)

        def go(i):
            barrier.wait()
            codes[i] = c.post("/jobs/github", json=body(), headers={"Authorization": f"Bearer {tok2}",
                                                                    "Idempotency-Key": key}).status_code
        ts = [threading.Thread(target=go, args=(i,)) for i in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        out["concurrent_same_key"] = {"codes": sorted(codes), "state": state(uid2)}

        uid3, tok3 = new_user(0)
        key3 = f"k-{uuid.uuid4().hex}"
        h3 = {"Authorization": f"Bearer {tok3}", "Idempotency-Key": key3}
        f1 = c.post("/jobs/github", json=body(), headers=h3)
        db = SessionLocal()
        _ensure_token_bank(db, uid3).current_balance = 10_000
        db.commit()
        db.close()
        f2 = c.post("/jobs/github", json=body(), headers=h3)
        out["refused_frees_key"] = {"codes": [f1.status_code, f2.status_code], "state": state(uid3)}

        for u, t in ((uid, tok), (uid2, tok2), (uid3, tok3)):
            db = SessionLocal()
            ids = [str(r[0]) for r in db.query(Job.id).filter(Job.user_id == u).all()]
            db.close()
            for jid in ids:
                c.post(f"/jobs/{jid}/cancel", headers={"Authorization": f"Bearer {t}"})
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
    for mode, env in (("off", {}), ("on", {"PVIZ_JOB_IDEMPOTENCY_ENABLED": "1"})):
        e = {k: v for k, v in os.environ.items() if k != "PVIZ_JOB_IDEMPOTENCY_ENABLED"}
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

    off, on = runs["off"], runs["on"]
    check("off_header_ignored_duplicate_charged", off["same_key"]["codes"][:2] == [201, 201]
          and not off["same_key"]["same_job"] and off["same_key"]["state"]["charges"] == 3, off["same_key"])
    s = on["same_key"]
    check("on_same_key_single_job_single_charge", s["codes"] == [201, 200, 422] and s["same_job"]
          and s["replayed_header"] == "true" and s["state"]["jobs"] == 1 and s["state"]["charges"] == 1, s)
    o = on["other_key_and_no_header"]
    check("on_other_key_and_no_header_unchanged", o["codes"] == [201, 201] and o["state"]["jobs"] == 3
          and o["state"]["charges"] == 3, o)
    cc = on["concurrent_same_key"]
    check("on_concurrent_same_key_one_job", cc["state"]["jobs"] == 1 and cc["state"]["charges"] == 1
          and 201 in cc["codes"] and cc["codes"] != [201, 201], cc)
    rf = on["refused_frees_key"]
    check("on_refused_request_frees_key", rf["codes"] == [402, 201] and rf["state"]["charges"] == 1, rf)

    passed = sum(r["ok"] for r in results)
    verdict = "PASS" if passed == len(results) else "FAIL"
    (out / "job-idempotency.json").write_text(json.dumps({"runs": runs, "results": results, "passed": passed,
                                                          "total": len(results), "verdict": verdict}, indent=2))
    print(f"JOB_IDEMPOTENCY={verdict} ({passed}/{len(results)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
