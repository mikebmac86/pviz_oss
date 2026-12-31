# SPDX-License-Identifier: AGPL-3.0-only
# s0/admission.py
"""
Admission slot rows from configuration (003 §2). This module only maintains the rows; the
claim, fencing and reclaim algorithm is in services/admission.py, services/job_lifecycle.py
and services/reconciler.py (P4b/S2).

A pool's global concurrency cap is its number of admission_slots rows. The counts come from
settings (PVIZ_ADMISSION_SLOTS_ANALYSIS, PVIZ_ADMISSION_SLOTS_SLICES) and are applied by
`sync_admission_slots`, which the migration step runs after `alembic upgrade head`
(python -m s0.migrate). It is idempotent:
  * missing rows 1..N are inserted (free);
  * free rows above N are deleted;
  * a held row above N is kept until its job releases it, and is reported; the next sync
    removes it.
Concurrent syncs serialize on a transaction-level advisory lock.
"""
from __future__ import annotations

import os
from typing import Mapping

from sqlalchemy import text
from sqlalchemy.orm import Session

from s0.models import ADMISSION_POOLS

SLOT_SETTINGS = {"analysis": "PVIZ_ADMISSION_SLOTS_ANALYSIS", "slices": "PVIZ_ADMISSION_SLOTS_SLICES"}
# Provisional (P3 capacity: one analysis per 4 GiB slot on the current droplet).
DEFAULT_SLOTS = {"analysis": 1, "slices": 2}
MAX_SLOTS = 64
_LOCK_KEY = 0x50565A53304144  # "PVZS0AD"


def configured_slot_counts(env: Mapping[str, str] = os.environ) -> dict[str, int]:
    out = {}
    for pool in ADMISSION_POOLS:
        raw = env.get(SLOT_SETTINGS[pool], "").strip()
        n = DEFAULT_SLOTS[pool] if raw == "" else int(raw)
        if not 0 <= n <= MAX_SLOTS:
            raise ValueError(f"{SLOT_SETTINGS[pool]}={raw!r}: must be 0..{MAX_SLOTS}")
        out[pool] = n
    return out


def sync_admission_slots(session: Session, counts: Mapping[str, int]) -> dict[str, dict[str, int]]:
    """Make each pool's rows match `counts`; returns per-pool totals after the sync."""
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
    report = {}
    for pool, n in counts.items():
        if pool not in ADMISSION_POOLS or not 0 <= int(n) <= MAX_SLOTS:
            raise ValueError(f"bad slot count {pool}={n!r}")
        inserted = session.execute(text(
            "INSERT INTO admission_slots (pool, slot_no) SELECT :pool, g FROM generate_series(1, :n) AS g "
            "ON CONFLICT (pool, slot_no) DO NOTHING"), {"pool": pool, "n": int(n)}).rowcount
        deleted = session.execute(text(
            "DELETE FROM admission_slots WHERE pool = :pool AND slot_no > :n "
            "AND job_id IS NULL AND slice_job_id IS NULL"), {"pool": pool, "n": int(n)}).rowcount
        rows, held_above = session.execute(text(
            "SELECT count(*), count(*) FILTER (WHERE slot_no > :n) FROM admission_slots WHERE pool = :pool"),
            {"pool": pool, "n": int(n)}).one()
        report[pool] = {"configured": int(n), "inserted": inserted, "deleted": deleted, "rows": rows,
                        "held_above_cap": held_above}
    return report
