#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/rate_limit_identity.py - SEC-5 / A1 / A3 rate-limit identity (services/rate_limit.py).

Runs INSIDE the backend image on the dev pviz-local network, through the real app
(TestClient, real Valkey). The settings are read at import, so each mode runs in its
own child process:

  default  no PVIZ_RATE_LIMIT_* variables: the accepted behaviour. The first
           X-Forwarded-For entry is the identity (a client can choose it), and the two
           stacked artifact-links limiters share one per-job key (A1, documented).
  on       PVIZ_RATE_LIMIT_CLIENT_IP=xff-last, PVIZ_RATE_LIMIT_ROUTE_KEYS=1,
           PVIZ_SLICE_RATE_LIMIT=3/60: varying the first X-Forwarded-For entry does not
           escape the limit; the declared 10/min applies per route; POST /api/slices is
           limited per user.

Client identities are unique per run (random strings in X-Forwarded-For), so no real
counter is touched; the keys expire by themselves.

usage: rate_limit_identity.py --out OUT_DIR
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
    import main as app_main
    from api.auth import _build_jwt
    from bank_ops import _ensure_token_bank
    from db import SessionLocal
    from fastapi.testclient import TestClient
    from jobs_queue import redis_conn
    from models import PlanEnum, User
    from security import hash_password
    from services import rate_limit
    from starlette.requests import Request

    def user():
        db = SessionLocal()
        u = User(email=f"phase6b-rl-{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("x" * 12),
                 plan=PlanEnum.FREE, is_active=True)
        u.is_verified = True
        db.add(u)
        db.flush()
        _ensure_token_bank(db, u.id)
        db.commit()
        db.refresh(u)
        tok = _build_jwt(u)
        db.close()
        return tok

    def fake_request(xff):
        return Request({"type": "http", "headers": [(b"x-forwarded-for", xff.encode())], "client": ("10.0.0.5", 1),
                        "path": "/x", "method": "GET", "query_string": b""})

    import inspect
    import security
    out = {"mode": mode, "client_ip_source": rate_limit.CLIENT_IP_SOURCE, "route_keys": rate_limit.ROUTE_KEYS,
           "get_current_user_is_sync": not inspect.iscoroutinefunction(security.get_current_user)}
    out["ip_of_two_hops"] = rate_limit.client_ip(fake_request("client-chosen, edge-set"))
    tok_a, tok_b = user(), user()
    trusted = f"phase6b-{uuid.uuid4().hex[:10]}"
    with TestClient(app_main.app, raise_server_exceptions=False) as c:
        # artifact-links: same job id each time, the first XFF entry varies per request.
        job = str(uuid.uuid4())
        codes = []
        for i in range(12):
            r = c.get(f"/jobs/{job}/artifact-links", headers={"Authorization": f"Bearer {tok_a}",
                                                              "X-Forwarded-For": f"spoof-{uuid.uuid4().hex[:6]}, {trusted}"})
            codes.append(r.status_code)
        out["artifact_links_varying_first_hop"] = codes
        # artifact-links: one client, a different job id each time.
        other = f"phase6b-{uuid.uuid4().hex[:10]}"
        codes2 = []
        for i in range(12):
            r = c.get(f"/jobs/{uuid.uuid4()}/artifact-links", headers={"Authorization": f"Bearer {tok_a}",
                                                                        "X-Forwarded-For": other})
            codes2.append(r.status_code)
        out["artifact_links_one_client_many_jobs"] = codes2
        # same job, one client, both identity fields fixed: the stacked limiters.
        third = f"phase6b-{uuid.uuid4().hex[:10]}"
        codes3 = []
        for i in range(12):
            r = c.get(f"/jobs/{job}/artifact-links", headers={"Authorization": f"Bearer {tok_a}",
                                                              "X-Forwarded-For": third})
            codes3.append(r.status_code)
        out["artifact_links_one_client_one_job"] = codes3
        out["keys_for_client"] = sorted(k.decode().replace(third, "<client>").replace(job, "<job>")
                                        for k in redis_conn.scan_iter(match=f"*{third}*"))
        # slices per user
        sa = [c.post("/api/slices", json={}, headers={"Authorization": f"Bearer {tok_a}"}).status_code for _ in range(5)]
        sb = [c.post("/api/slices", json={}, headers={"Authorization": f"Bearer {tok_b}"}).status_code for _ in range(2)]
        out["slices_user_a"], out["slices_user_b"] = sa, sb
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
    for mode, env in (("default", {}), ("on", {"PVIZ_RATE_LIMIT_CLIENT_IP": "xff-last",
                                               "PVIZ_RATE_LIMIT_ROUTE_KEYS": "1",
                                               "PVIZ_SLICE_RATE_LIMIT": "3/60"})):
        e = {k: v for k, v in os.environ.items() if not k.startswith("PVIZ_RATE_LIMIT") and k != "PVIZ_SLICE_RATE_LIMIT"}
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

    d, o = runs["default"], runs["on"]
    first_429 = lambda codes: codes.index(429) + 1 if 429 in codes else None  # noqa: E731
    check("get_current_user_runs_in_threadpool_PERF1", d["get_current_user_is_sync"] and o["get_current_user_is_sync"])
    check("default_identity_is_first_hop", d["ip_of_two_hops"] == "client-chosen")
    check("default_spoofed_first_hop_escapes_limit", 429 not in d["artifact_links_varying_first_hop"],
          {"codes": d["artifact_links_varying_first_hop"]})
    check("default_stacked_limiters_share_key_A1", first_429(d["artifact_links_one_client_one_job"]) in (5, 6)
          and len(d["keys_for_client"]) == 1,
          {"first_429_at": first_429(d["artifact_links_one_client_one_job"]), "keys": d["keys_for_client"]})
    check("default_slices_unlimited", 429 not in d["slices_user_a"], {"codes": d["slices_user_a"]})
    check("on_identity_is_last_hop", o["ip_of_two_hops"] == "edge-set")
    check("on_spoofed_first_hop_still_limited", first_429(o["artifact_links_varying_first_hop"]) == 11,
          {"codes": o["artifact_links_varying_first_hop"]})
    check("on_declared_limit_per_route", first_429(o["artifact_links_one_client_one_job"]) == 11
          and first_429(o["artifact_links_one_client_many_jobs"]) == 11 and len(o["keys_for_client"]) == 2
          and all("{job_id}" in k for k in o["keys_for_client"]),
          {"one_job": first_429(o["artifact_links_one_client_one_job"]),
           "many_jobs": first_429(o["artifact_links_one_client_many_jobs"]), "keys": o["keys_for_client"]})
    check("on_slices_limited_per_user", o["slices_user_a"][:3].count(429) == 0 and o["slices_user_a"][3] == 429
          and 429 not in o["slices_user_b"], {"user_a": o["slices_user_a"], "user_b": o["slices_user_b"]})

    passed = sum(r["ok"] for r in results)
    verdict = "PASS" if passed == len(results) else "FAIL"
    (out / "rate-limit-identity.json").write_text(json.dumps(
        {"runs": runs, "results": results, "passed": passed, "total": len(results), "verdict": verdict}, indent=2))
    print(f"RATE_LIMIT_IDENTITY={verdict} ({passed}/{len(results)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
