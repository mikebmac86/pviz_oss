#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase5/rate_limit_check.py - normal rate limiting is still enforced.

Runs inside the pviz-local backend-api container (dev/local-stack.sh exec
backend-api python - < this file), against the real API at http://backend-api:8000,
so requests carry the same client address as every other local test.

Precondition: the signup counters were just reset (dev/phase5/signup_limiter.py
reset), so the hourly signup window is empty.

Checks:
  signup_hourly_limit     POST /auth/signup x4 with fresh example.com emails:
                          201, 201, 201, then 429 (3 per hour); the limiter's
                          hourly and daily counters both advanced
  artifact_links_limit    GET /jobs/{id}/artifact-links x11 as the job owner:
                          the 11th within a minute is 429 (10 per 60 s)
Prints JSON and RATE_LIMITS=PASS|FAIL.

usage: rate_limit_check.py JOB_ID   (a completed job; its owner's JWT is minted)
"""
from __future__ import annotations

import json
import os
import sys
import uuid

import httpx
import redis

sys.path.insert(0, "/app")
API = "http://backend-api:8000"


def main() -> int:
    job_id = sys.argv[1]
    r = redis.from_url(os.environ["REDIS_URL"])
    out: dict = {}
    client = httpx.Client(base_url=API, timeout=30)

    codes = []
    for _ in range(4):
        resp = client.post("/auth/signup", json={"email": f"ratelimit-{uuid.uuid4().hex[:8]}@example.com",
                                                 "password": uuid.uuid4().hex})
        codes.append(resp.status_code)
    counters = {k.decode(): int(r.get(k) or 0) for k in r.scan_iter(match="fastapi-limiter:*:/auth/signup:*")}
    out["signup_hourly_limit"] = {"ok": codes == [201, 201, 201, 429] and len(counters) == 2
                                  and all(v >= 3 for v in counters.values()),
                                  "status_codes": codes, "counters": counters}

    from api.auth import _build_jwt
    from db import SessionLocal
    from models import Job, User

    db = SessionLocal()
    job = db.get(Job, uuid.UUID(job_id))
    user = db.get(User, job.user_id)
    hdr = {"Authorization": f"Bearer {_build_jwt(user)}"}
    db.close()
    links = [client.get(f"/jobs/{job_id}/artifact-links", headers=hdr).status_code for _ in range(11)]
    out["artifact_links_limit"] = {"ok": links[:10].count(200) >= 1 and links[-1] == 429 and 429 in links,
                                   "status_codes": links}

    ok = all(v["ok"] for v in out.values())
    print(json.dumps(out, indent=1))
    print(f"RATE_LIMITS={'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
