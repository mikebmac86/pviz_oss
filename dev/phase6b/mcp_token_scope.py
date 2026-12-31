#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/mcp_token_scope.py - MCP-6: which routes accept a typ=mcp token.

Runs INSIDE the backend image on the dev pviz-local network, through the real FastAPI
app (TestClient). One run per mode; the mode is fixed when `security` is imported:

  --mode off  PVIZ_MCP_TOKEN_SCOPE_ENFORCED unset (the default): behaviour unchanged,
              no route refuses an MCP token for its type.
  --mode on   PVIZ_MCP_TOKEN_SCOPE_ENFORCED=1: an MCP token reaches exactly the
              allowed tool surface (security.MCP_TOKEN_ROUTES); every other route that
              needs a user answers 403; website session tokens are unaffected.

The route inventory is derived from the app itself: every route whose dependency tree
contains security.get_current_user. Request bodies are deliberately invalid or ids
random, so nothing is created or charged; 404/400/422 mean "token accepted".

usage: mcp_token_scope.py --mode off|on --out OUT_DIR
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, "/app")

SCOPE_DETAIL = "MCP tokens cannot be used for this operation"

# pviz-mcp-server api_adapter.py call sites (MCP repo 3801610 / phase6b/mcp-security).
ADAPTER_CALLS = [
    ("GET", "/auth/me"), ("GET", "/tokens/balance"), ("GET", "/tokens/overview"),
    ("GET", "/tokens/transactions"), ("GET", "/trial/entitlement"), ("GET", "/trial/ledger"),
    ("GET", "/store/products"), ("GET", "/store/orders"), ("GET", "/store/orders/{order_id}"),
    ("POST", "/estimate/github"), ("POST", "/jobs/github"), ("GET", "/jobs/{job_id}"), ("GET", "/jobs"),
    ("POST", "/jobs/{job_id}/cancel"), ("GET", "/jobs/{job_id}/artifact-links"),
    ("GET", "/jobs/{job_id}/llm-report"), ("GET", "/jobs/{job_id}/llm-result"),
]


def user_routes(app):
    from fastapi.routing import APIRoute
    from security import get_current_user

    def needs_user(dep) -> bool:
        return any(d.call is get_current_user or needs_user(d) for d in dep.dependencies)

    out = []
    for r in app.routes:
        if isinstance(r, APIRoute) and needs_user(r.dependant):
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                out.append((m, r.path))
    return sorted(out)


def concrete(path: str) -> str:
    return path.replace("{job_id}", str(uuid.uuid4())).replace("{slice_job_id}", str(uuid.uuid4())) \
               .replace("{user_id}", str(uuid.uuid4())).replace("{product_id}", str(uuid.uuid4()))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["off", "on"], required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    want_on = args.mode == "on"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    import main as app_main
    import security
    from api.auth import _build_jwt
    from bank_ops import _ensure_token_bank
    from db import SessionLocal
    from fastapi.testclient import TestClient
    from models import PlanEnum, User

    results = []

    def check(name, ok, detail=None):
        results.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" {json.dumps(detail)}" if detail is not None else ""))

    check("mode_matches_env", security.MCP_TOKEN_SCOPE_ENFORCED == want_on,
          {"enforced": security.MCP_TOKEN_SCOPE_ENFORCED})

    db = SessionLocal()
    u = User(email=f"phase6b-scope-{uuid.uuid4().hex[:8]}@example.com",
             password_hash=security.hash_password(uuid.uuid4().hex), plan=PlanEnum.FREE, is_active=True)
    u.is_verified = True
    db.add(u)
    db.flush()
    _ensure_token_bank(db, u.id)
    db.commit()
    db.refresh(u)
    db.close()

    routes = user_routes(app_main.app)
    allowed = security.MCP_TOKEN_ROUTES
    check("allowed_routes_exist", allowed <= set(routes), sorted(map(" ".join, allowed - set(routes))))
    adapter = {"allowed": [], "missing_in_api": [], "denied": []}
    for m, p in ADAPTER_CALLS:
        key = "allowed" if (m, p) in allowed else ("missing_in_api" if (m, p) not in routes else "denied")
        adapter[key].append(f"{m} {p}")
    check("adapter_calls_covered", not adapter["denied"], adapter)

    rows = []
    with TestClient(app_main.app, raise_server_exceptions=False) as c:
        session = _build_jwt(u)
        mint = c.post("/auth/mcp-token", headers={"Authorization": f"Bearer {session}"})
        mcp = mint.json()["access_token"]
        hm = {"Authorization": f"Bearer {mcp}"}
        for m, p in routes:
            if (m, p) == ("POST", "/auth/logout"):
                continue  # last: it revokes the token
            r = c.request(m, concrete(p), headers=hm, json={})
            scope_403 = r.status_code == 403 and SCOPE_DETAIL in r.text
            rows.append({"route": f"{m} {p}", "allowed": (m, p) in allowed, "status": r.status_code,
                         "scope_refused": scope_403})
        renew = c.post("/auth/mcp-token", headers=hm)
        sess_hist = c.get("/billing/history", headers={"Authorization": f"Bearer {session}"})
        sess_mint = c.post("/auth/mcp-token", headers={"Authorization": f"Bearer {session}"})
        logout_mcp = c.post("/auth/logout", headers=hm)
        me_after = c.get("/auth/me", headers=hm)

    if want_on:
        bad_allowed = [r for r in rows if r["allowed"] and (r["scope_refused"] or r["status"] == 401)]
        bad_denied = [r for r in rows if not r["allowed"] and not r["scope_refused"]]
        check("allowed_surface_reachable", not bad_allowed, bad_allowed or len([r for r in rows if r["allowed"]]))
        check("everything_else_refused_403", not bad_denied, bad_denied or len([r for r in rows if not r["allowed"]]))
        check("no_self_renewal", renew.status_code == 403, {"status": renew.status_code})
        check("logout_refused_token_still_valid", logout_mcp.status_code == 403 and me_after.status_code == 200,
              {"logout": logout_mcp.status_code, "me_after": me_after.status_code})
    else:
        any_scope = [r for r in rows if r["scope_refused"]]
        check("default_no_scope_refusals", not any_scope, any_scope or len(rows))
        check("default_self_renewal_unchanged", renew.status_code == 200, {"status": renew.status_code})
        check("default_logout_unchanged", logout_mcp.status_code == 200 and me_after.status_code == 401,
              {"logout": logout_mcp.status_code, "me_after": me_after.status_code})
    check("session_token_unaffected", sess_hist.status_code == 200 and sess_mint.status_code == 200,
          {"billing_history": sess_hist.status_code, "mint": sess_mint.status_code})

    passed = sum(r["ok"] for r in results)
    verdict = "PASS" if passed == len(results) else "FAIL"
    (out / f"mcp-token-scope-{args.mode}.json").write_text(json.dumps(
        {"mode": args.mode, "routes": rows, "results": results, "passed": passed, "total": len(results),
         "verdict": verdict}, indent=2))
    print(f"MCP_TOKEN_SCOPE_{args.mode.upper()}={verdict} ({passed}/{len(results)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
