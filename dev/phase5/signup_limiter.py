#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase5/signup_limiter.py - inspect or reset the LOCAL signup rate-limit counters.

Runs inside a pviz-local backend container (dev/local-stack.sh exec backend-api
python - < this file, or with args via `python /harness/...`). It touches only
the fastapi-limiter keys of POST /auth/signup (`fastapi-limiter:<ip>:/auth/signup:<route>:<n>`)
in the local Valkey; the limiter logic, its limits and every other key are left
alone. It refuses to run unless REDIS_URL points at the dev stack's `valkey`
service.

usage: signup_limiter.py status|reset
"""
from __future__ import annotations

import json
import os
import sys
from urllib.parse import urlsplit

import redis

PATTERN = "fastapi-limiter:*:/auth/signup:*"


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("status", "reset"):
        print(__doc__, file=sys.stderr)
        return 2
    url = os.environ.get("REDIS_URL", "")
    if urlsplit(url).hostname != "valkey":
        print("refused: REDIS_URL is not the pviz-local dev stack's valkey service", file=sys.stderr)
        return 3
    r = redis.from_url(url)
    keys = sorted(k.decode() for k in r.scan_iter(match=PATTERN, count=1000))
    state = {k: {"count": int(r.get(k) or 0), "ttl_s": round(r.pttl(k) / 1000)} for k in keys}
    out = {"action": sys.argv[1], "keys": state}
    if sys.argv[1] == "reset":
        out["deleted"] = r.delete(*keys) if keys else 0
        out["remaining"] = sorted(k.decode() for k in r.scan_iter(match=PATTERN, count=1000))
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
