#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""deploy/ops/import_legacy_users.py - carry accounts from the pre-S2 database into the S0 database.

One-off, run by the operator during the S2 cutover window, inside the backend image (it uses
the image's own s0.normalization / s0.db). It READS the legacy database in a read-only
session and WRITES only to the S0 database, in one transaction. Dry run unless --apply.

What is carried (per account): id, email, password_hash, created_at. The account is created
verified (verified_at = the legacy created_at, the best available proxy: the legacy schema
has no verified_at), with token_version = legacy + 1 so every legacy session token stops
working and users sign in again. A pbkdf2_sha256 hash from the legacy app verifies in S0
unchanged (s0/passwords.py). A hash in any other format is dropped (the user resets).

What is NEVER carried: verification and reset tokens, plan, trial/token balances, orders,
jobs, slice jobs, Stripe data, signup IPs. Admin rights only with --keep-admins.

Skipped, with a count in the summary (the summary never contains e-mail addresses, hashes or
connection strings; --report writes ids and reasons only):
  unverified          the account never verified its e-mail (--include-unverified to carry it)
  inactive            is_active = false in the legacy database (--inactive suspend to carry it
                      as a suspended account, which keeps the block; default: skip)
  invalid_email       not an address S0 accepts
  duplicate_normalized  another legacy account has the same S0 identity key (Gmail dots and
                      +tags collapse); the verified, then oldest account wins
  already_present     the target already has that identity key (a re-run is a no-op)

usage (inside the backend image; secrets come from the environment, never argv):
  LEGACY_DATABASE_URL=... DATABASE_URL=... python /ops/import_legacy_users.py            # dry run
  LEGACY_DATABASE_URL=... DATABASE_URL=... python /ops/import_legacy_users.py --apply
Exit: 0 ok; 1 refused or failed (nothing written); 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.environ.get("PVIZ_APP_DIR", "/app"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from s0.normalization import MAX_EMAIL_LENGTH, InvalidEmail, normalize_email  # noqa: E402

PBKDF2_HASH = re.compile(r"^\$pbkdf2-sha256\$")
SUSPEND_REASON = "imported from the previous service: the account was inactive there"

LEGACY_SQL = ("SELECT id, email, password_hash, is_active, is_admin, is_verified, created_at, token_version "
              "FROM users ORDER BY created_at, id")
INSERT_SQL = text(
    "INSERT INTO users (id, email, email_normalized, password_hash, is_active, is_admin, is_verified, "
    "verified_at, token_version, suspended_at, suspended_reason, created_at) "
    "VALUES (:id, :email, :email_normalized, :password_hash, :is_active, :is_admin, :is_verified, "
    ":verified_at, :token_version, :suspended_at, :suspended_reason, :created_at) "
    "ON CONFLICT DO NOTHING")


def _utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def plan_import(rows, existing_keys, *, include_unverified=False, inactive="skip", keep_admins=False):
    """Pure decision step. rows: mappings with the LEGACY_SQL columns; existing_keys: the
    email_normalized values already in the target. Returns (insert_rows, decisions) where a
    decision is (legacy_id, 'insert' | skip reason). No I/O, so it is unit-testable."""
    decisions: list[tuple[str, str]] = []
    candidates = []
    for r in rows:
        rid = str(r["id"])
        try:
            email = (r["email"] or "").strip()
            key = normalize_email(email)
            if not (3 <= len(email) <= MAX_EMAIL_LENGTH):
                raise InvalidEmail("length")
        except InvalidEmail:
            decisions.append((rid, "invalid_email"))
            continue
        if not r["is_verified"] and not include_unverified:
            decisions.append((rid, "unverified"))
            continue
        if not r["is_active"] and inactive == "skip":
            decisions.append((rid, "inactive"))
            continue
        candidates.append((key, email, r))

    # one winner per identity key: verified first, then oldest, then id (deterministic)
    candidates.sort(key=lambda c: (c[0], not c[2]["is_verified"], _utc(c[2]["created_at"]), str(c[2]["id"])))
    seen: set[str] = set()
    out = []
    for key, email, r in candidates:
        rid = str(r["id"])
        if key in seen:
            decisions.append((rid, "duplicate_normalized"))
            continue
        seen.add(key)
        if key in existing_keys:
            decisions.append((rid, "already_present"))
            continue
        created = _utc(r["created_at"])
        verified = bool(r["is_verified"])
        inactive_row = not r["is_active"]
        h = r["password_hash"]
        out.append({
            "id": r["id"], "email": email, "email_normalized": key,
            "password_hash": h if h and PBKDF2_HASH.match(h) else None,
            "is_active": True,   # S0 blocks through suspended_at; is_active stays true as in S0 signup
            "is_admin": bool(r["is_admin"]) and keep_admins,
            "is_verified": verified, "verified_at": created if verified else None,
            "token_version": max(int(r["token_version"] or 1), 1) + 1,
            "suspended_at": datetime.now(timezone.utc) if inactive_row else None,
            "suspended_reason": SUSPEND_REASON if inactive_row else None,
            "created_at": created,
        })
        decisions.append((rid, "insert"))
    return out, decisions


def _engine(url: str, *, read_only: bool):
    kw = {"connect_args": {"options": "-c default_transaction_read_only=on"}} if read_only else {}
    return create_engine(url, pool_pre_ping=True, **kw)


def _same_database(a: str, b: str) -> bool:
    ua, ub = make_url(a), make_url(b)
    return (ua.host, ua.port or 5432, ua.database) == (ub.host, ub.port or 5432, ub.database)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="write to the S0 database (default: dry run)")
    ap.add_argument("--include-unverified", action="store_true")
    ap.add_argument("--inactive", choices=("skip", "suspend"), default="skip")
    ap.add_argument("--keep-admins", action="store_true", help="carry is_admin (default: never)")
    ap.add_argument("--report", help="write per-account decisions (ids and reasons only) to this JSON file")
    args = ap.parse_args(argv)

    legacy_url, s0_url = os.environ.get("LEGACY_DATABASE_URL"), os.environ.get("DATABASE_URL")
    if not legacy_url or not s0_url:
        print("LEGACY_DATABASE_URL and DATABASE_URL (the S0 database) are required", file=sys.stderr)
        return 2
    if _same_database(legacy_url, s0_url):
        print("refused: LEGACY_DATABASE_URL and DATABASE_URL name the same database", file=sys.stderr)
        return 1

    legacy = target = None
    try:
        legacy, target = _engine(legacy_url, read_only=True), _engine(s0_url, read_only=False)
        with legacy.connect() as c:
            cols = {r[0] for r in c.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'users' "
                "AND table_schema = current_schema()"))}
            if "email_normalized" in cols or not {"email", "password_hash", "is_verified", "is_active"} <= cols:
                print("refused: LEGACY_DATABASE_URL is not a pre-S2 (legacy) users table", file=sys.stderr)
                return 1
            rows = [dict(r._mapping) for r in c.execute(text(LEGACY_SQL))]
        from s0.db import SchemaNotCurrent, require_current_schema
        try:
            require_current_schema(target)
        except SchemaNotCurrent:
            print("refused: the S0 database is not at the migration head (run deploy.sh / s0.migrate first)", file=sys.stderr)
            return 1
        with target.connect() as c:
            existing = {r[0] for r in c.execute(text("SELECT email_normalized FROM users"))}

        out, decisions = plan_import(rows, existing, include_unverified=args.include_unverified,
                                     inactive=args.inactive, keep_admins=args.keep_admins)
        counts = Counter(reason for _, reason in decisions)
        summary = {
            "mode": "apply" if args.apply else "dry-run", "legacy_accounts": len(rows),
            "to_insert": counts.get("insert", 0),
            "skipped": {k: v for k, v in sorted(counts.items()) if k != "insert"},
            "hash_dropped_unrecognized": sum(1 for o in out if o["password_hash"] is None),
            "admin_rights_withheld": 0 if args.keep_admins else sum(1 for r in rows if r["is_admin"]),
        }
        if args.report:
            with open(args.report, "w", encoding="utf-8") as f:
                json.dump([{"id": i, "decision": d} for i, d in decisions], f, indent=1)
        if args.apply:
            with target.begin() as c:
                before = c.execute(text("SELECT count(*) FROM users")).scalar_one()
                if out:
                    c.execute(INSERT_SQL, out)
                after = c.execute(text("SELECT count(*) FROM users")).scalar_one()
            summary["inserted"] = after - before
            if summary["inserted"] != summary["to_insert"]:
                summary["warning"] = "inserted differs from planned (a concurrent signup or an id collision)"
        print(json.dumps(summary, indent=1))
        return 0
    except Exception as e:   # never print the exception text: it can carry a connection string
        print(f"failed: {type(e).__name__} (nothing was written)", file=sys.stderr)
        return 1
    finally:
        for e in (legacy, target):
            if e is not None:
                e.dispose()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
