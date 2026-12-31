# SPDX-License-Identifier: AGPL-3.0-only
"""deploy/ops/backlog_review.py - read-only backlog review (REL-2 gate), any image version.

Aggregate counts only: no ids, emails, repository URLs, session ids or amounts per job.
Runs inside an existing api container through the image's own db / jobs_queue modules
(present in every release), so it needs no new image on the droplet:

    docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' <api container> \
        python - < backlog_review.py > backlog-review.json

Read-only by construction: the database session is read-only twice over (PGOPTIONS above
and SET TRANSACTION READ ONLY below) and ends in a rollback; Valkey is read with LLEN /
ZCOUNT / ZCARD only (no RQ registry cleanup, which would fail abandoned jobs). Same age
bands and grouping as the release's `python -m services.job_reconciler --backlog-report`.
"""
import json
import time
from datetime import datetime, timezone

from sqlalchemy import text

from db import engine

BANDS = ((3600, "<1h"), (6 * 3600, "1-6h"), (24 * 3600, "6-24h"), (7 * 86400, "1-7d"),
         (30 * 86400, "7-30d"), (None, ">30d"))
OPEN = ("awaiting_payment", "queued_precheck", "running", "cancel_requested")


def band(age_s):
    for limit, name in BANDS:
        if limit is None or age_s < limit:
            return name
    return ">30d"


out = {"generated_at": datetime.now(timezone.utc).isoformat(), "read_only": None}
with engine.connect() as c:
    c.execute(text("SET TRANSACTION READ ONLY"))
    out["read_only"] = c.execute(text("SHOW transaction_read_only")).scalar()
    out["jobs_by_status"] = {s: {"count": n, "tokens_charged": int(t or 0)} for s, n, t in c.execute(text(
        "SELECT status::text, count(*), sum(tokens_charged) FROM jobs GROUP BY 1 ORDER BY 1"))}
    rows = c.execute(text(
        "SELECT status::text, coalesce(pricing_choice::text, 'tokens'), (paid_at IS NOT NULL), "
        "       extract(epoch FROM now() - coalesce(paid_at, created_at)), coalesce(tokens_charged, 0), "
        "       coalesce(retry_count, 0) "
        "FROM jobs WHERE status::text = ANY(:open)"), {"open": list(OPEN)}).all()
    detail, paid, tokens, retries = {}, {}, {}, {}
    for status, pricing, is_paid, age, tok, rc in rows:
        k = f"{status}|{pricing}|{band(float(age))}"
        detail[k] = detail.get(k, 0) + 1
        kp = f"{status}|{pricing}|{'paid' if is_paid else 'unpaid'}"
        paid[kp] = paid.get(kp, 0) + 1
        tokens[status] = tokens.get(status, 0) + int(tok)
        retries[f"{status}|retries={rc}"] = retries.get(f"{status}|retries={rc}", 0) + 1
    out["open_jobs"] = dict(sorted(detail.items()))
    out["open_jobs_payment"] = dict(sorted(paid.items()))
    out["open_jobs_tokens_charged"] = dict(sorted(tokens.items()))
    out["open_jobs_retries"] = dict(sorted(retries.items()))
    out["slice_jobs_by_status"] = dict(c.execute(text(
        "SELECT status::text, count(*) FROM slice_jobs GROUP BY 1 ORDER BY 1")).all())
    srows = c.execute(text(
        "SELECT status::text, extract(epoch FROM now() - created_at) FROM slice_jobs "
        "WHERE status::text IN ('queued', 'running')")).all()
    sd = {}
    for status, age in srows:
        k = f"{status}|{band(float(age))}"
        sd[k] = sd.get(k, 0) + 1
    out["open_slice_jobs"] = dict(sorted(sd.items()))
    c.rollback()

try:
    from jobs_queue import redis_conn
    from rq.registry import FailedJobRegistry, StartedJobRegistry
    now = time.time()
    q = {}
    for name in ("analysis", "slices"):
        started = StartedJobRegistry(name, connection=redis_conn).key
        q[name] = {
            "queued": redis_conn.llen(f"rq:queue:{name}"),
            "started_live": redis_conn.zcount(started, now, "+inf"),
            "started_expired": redis_conn.zcount(started, "-inf", now),
            "failed": redis_conn.zcard(FailedJobRegistry(name, connection=redis_conn).key),
        }
    out["rq"] = q
except Exception as e:  # report, never fail the database part
    out["rq"] = {"error": type(e).__name__}

print(json.dumps(out, indent=1, sort_keys=True))
