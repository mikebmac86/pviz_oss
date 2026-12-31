#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase5/backend_fixes.py - focused checks for small backend corrections.

Runs INSIDE the backend image, offline, against the image's /app.

  imports                 every non-vendored backend module imports
  (retired in PVIZ-RELAUNCH-007: db_setup_seed_catalog - scripts/db_setup.py and the
  product catalog were removed with billing)

usage: backend_fixes.py
"""
from __future__ import annotations

import importlib
import pathlib
import sys

sys.path.insert(0, "/app")


def main() -> int:
    ok = True
    failed = []
    for p in sorted(pathlib.Path("/app").rglob("*.py")):
        rel = p.relative_to("/app")
        # migrations/ holds the Alembic environment (env.py runs only under Alembic); the S0
        # migrations are exercised by tests/s0 instead.
        if rel.parts[0] in ("pviz_engine", "scripts", "migrations") \
                or "__pycache__" in rel.parts:
            continue
        name = ".".join(rel.with_suffix("").parts)
        try:
            importlib.import_module(name)
        except Exception as e:
            failed.append(f"{name}: {e!r}"[:200])
    print(f"[{'PASS' if not failed else 'FAIL'}] imports failed={failed}")
    ok &= not failed
    print(f"BACKEND_FIXES={'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
