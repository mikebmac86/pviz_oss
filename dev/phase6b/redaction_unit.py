#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/redaction_unit.py - services/redaction.py masks credentials (offline).

Synthetic values only. Runs in the backend image with --network none.
usage: redaction_unit.py [--out OUT_DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, "/app")

PW = "synthetic-db-password-7f3a"
PAT = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
# Synthetic values, split so repository secret scanners do not flag the source.
JWT = "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiJzeW50aGV0aWMifQ" + "." + "c3ludGhldGljLXNpZ25hdHVyZQ"
STRIPE = "sk_" + "live_" + "SyntheticKey123456"
os.environ["DATABASE_URL"] = f"postgresql+psycopg://pviz:{PW}@db.internal:5432/pvizdb"
os.environ["PVIZ_INTERNAL_API_KEY"] = "synthetic-internal-key-0123"

from services.redaction import describe, redact  # noqa: E402

CASES = [
    # (name, input, secrets that must vanish, text that must survive)
    ("psycopg2_invalid_dsn",
     f'invalid dsn: missing "=" after "postgresql+psycopg://pviz:{PW}@db.internal:5432/pvizdb" in connection info string',
     [PW], ["invalid dsn", "db.internal"]),
    ("env_secret_verbatim", f"value was {PW} here", [PW], ["value was"]),
    ("libpq_kv", "host=db user=pviz password=hunter2-synthetic dbname=x", ["hunter2-synthetic"], ["host=db"]),
    ("git_clone_argv",
     f"Command '['git', 'clone', 'https://{PAT}@github.com/o/r.git', '/tmp/x']' timed out after 60 seconds",
     [PAT], ["github.com/o/r.git", "timed out"]),
    ("oauth2_userinfo", f"fatal: unable to access 'https://oauth2:{PAT}@github.com/o/r.git/'", [PAT], ["github.com"]),
    ("bare_pat", f"token {PAT} rejected", [PAT], ["rejected"]),
    ("bearer_header", f"Authorization: Bearer {JWT}", [JWT], ["Authorization"]),
    ("jwt_alone", f"got {JWT}", [JWT], ["got"]),
    ("stripe_key", f"key {STRIPE} invalid", [STRIPE], ["invalid"]),
    ("redis_url", "Error connecting to redis://:valkey-synthetic-pw@valkey:6379/0", ["valkey-synthetic-pw"], ["valkey:6379"]),
    ("internal_key_env", "X-API-Key=synthetic-internal-key-0123", ["synthetic-internal-key-0123"], ["X-API-Key"]),
    ("plain_text_untouched", "Repository or branch 'main' not found or not accessible", [],
     ["Repository or branch 'main' not found or not accessible"]),
    ("token_counts_untouched", "Insufficient tokens: need 12, have 3", [], ["Insufficient tokens: need 12, have 3"]),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    results = []
    for name, text, gone, kept in CASES:
        r = redact(text)
        ok = all(g not in r for g in gone) and all(k in r for k in kept)
        results.append({"name": name, "ok": ok})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    try:
        subprocess.run(["git", "clone", f"https://{PAT}@127.0.0.1:9/o/r.git", "/nonexistent"],
                       check=True, capture_output=True, timeout=10)
    except Exception as e:  # noqa: BLE001
        d = describe(e)
        ok = PAT not in d and PAT in repr(e)  # the raw exception does carry it
        results.append({"name": "describe_real_git_failure", "ok": ok})
        print(f"[{'PASS' if ok else 'FAIL'}] describe_real_git_failure")
    passed = sum(r["ok"] for r in results)
    verdict = "PASS" if passed == len(results) else "FAIL"
    if args.out:
        Path(args.out).mkdir(parents=True, exist_ok=True)
        Path(args.out, "redaction-unit.json").write_text(json.dumps(
            {"results": results, "passed": passed, "total": len(results), "verdict": verdict}, indent=2))
    print(f"REDACTION_UNIT={verdict} ({passed}/{len(results)})")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
