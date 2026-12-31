#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/mcp_fixture_tokens.py - dev-stack users and MCP tokens for the MCP tests.

Runs INSIDE the backend image on the dev pviz-local network. Creates three throwaway,
verified users (A, B, C) and one completed job owned by A, then obtains their tokens
the way a real user does: POST /auth/login, then POST /auth/mcp-token (the website's
MCP token generator) against the running dev API. Two extra tokens for A are signed
by the app's own create_access_token with the same claims as /auth/mcp-token but a
short lifetime (expiring in --short-seconds) and an already-past expiry.

All values are dev-stack values (dev JWT secret, local database). The JSON with the
tokens goes to stdout ONLY, for the caller to redirect into a private file; nothing
here prints or stores a token anywhere else.

usage: mcp_fixture_tokens.py [--api http://backend-api:8000] [--short-seconds 40] > private.json
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
import uuid
from datetime import timedelta

sys.path.insert(0, "/app")


def call(api: str, path: str, *, body: dict | None = None, bearer: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    req = urllib.request.Request(f"{api}{path}", data=json.dumps(body or {}).encode(), headers=headers,
                                 method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://backend-api:8000")
    ap.add_argument("--short-seconds", type=int, default=40)
    args = ap.parse_args()

    from db import SessionLocal
    from models import Job, JobStatusEnum, PlanEnum, User
    from security import create_access_token, hash_password

    db = SessionLocal()
    run = uuid.uuid4().hex[:8]
    users = {}
    try:
        for label in ("A", "B", "C"):
            pw = uuid.uuid4().hex
            u = User(email=f"phase6b-mcp-{label.lower()}-{run}@example.com", password_hash=hash_password(pw),
                     plan=PlanEnum.FREE, is_active=True, is_verified=True)
            db.add(u)
            db.flush()
            users[label] = (u, pw)
        job = Job(user_id=users["A"][0].id, repo_url="https://github.com/example/phase6b-mcp", branch="main",
                  status=JobStatusEnum.COMPLETED)
        db.add(job)
        db.commit()
        out = {"run": run, "job_a": str(job.id), "users": {}}
        for label, (u, pw) in users.items():
            session = call(args.api, "/auth/login", body={"email": u.email, "password": pw})["access_token"]
            mcp = call(args.api, "/auth/mcp-token", bearer=session)["access_token"]
            out["users"][label] = {"email": u.email, "session": session, "mcp": mcp}
        a = users["A"][0]
        claims = {"sub": str(a.id), "ver": a.token_version, "is_verified": True, "is_admin": False,
                  "plan": a.plan.value if a.plan else None, "typ": "mcp"}
        out["users"]["A"]["mcp_short"] = create_access_token(claims, expires_delta=timedelta(seconds=args.short_seconds))
        out["users"]["A"]["mcp_expired"] = create_access_token(claims, expires_delta=timedelta(seconds=-60))
    finally:
        db.close()
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    print(f"fixture users created run={run} (tokens written to stdout only)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
