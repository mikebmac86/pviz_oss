# SPDX-License-Identifier: AGPL-3.0-only
# services/process_health.py
"""
Container health checks for the processes that serve no HTTP (REMEDIATION Phase 2, item 2).

    python -m services.process_health worker --queue analysis
    python -m services.process_health reconciler --interval 30

`worker`: healthy while an RQ worker of THIS container (same hostname) is registered on the queue. RQ
registers a worker at start, refreshes the registration with every heartbeat and lets it expire after
the worker TTL, so "registered" means "alive and connected to the broker within the TTL". A worker
that refused to start (preflight exit 78), lost the broker, or hangs without heartbeats is unhealthy.

`reconciler`: healthy while the loop finished a pass recently. The loop touches a heartbeat file after
every pass (`touch_reconciler_heartbeat`); the check compares its age with the pass interval. A
reconciler blocked on the database or stuck in a pass is unhealthy.

Exit code 0 = healthy, 1 = unhealthy (Docker's HEALTHCHECK contract). One line on stdout says why.
Nothing here writes to the database or the broker.
"""
from __future__ import annotations

from services.trace import swallowed, warn_swallowed  # trace component (docs/DEBUGGING.md)

import argparse
import os
import socket
import sys
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

HEARTBEAT_ENV = "PVIZ_RECONCILER_HEARTBEAT"
DEFAULT_HEARTBEAT = "/tmp/pviz-reconciler.heartbeat"
# A pass may run longer than its interval (retention sweeps); three intervals plus a minute of slack.
HEARTBEAT_INTERVALS = 3
HEARTBEAT_SLACK_SECONDS = 60


def heartbeat_path() -> Path:
    return Path(os.environ.get(HEARTBEAT_ENV) or DEFAULT_HEARTBEAT)


def touch_reconciler_heartbeat() -> None:
    """Called by the reconciler loop after every pass. Never raises: a read-only or full scratch
    directory must not stop reconciliation (the health check then reports unhealthy, which is true)."""
    try:
        p = heartbeat_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(int(time.time())), encoding="ascii")
    except OSError as _exc:
        warn_swallowed("services/process_health:touch_reconciler_heartbeat", _exc)
        pass


def reconciler_healthy(interval_seconds: int, *, now: Optional[float] = None) -> tuple[bool, str]:
    limit = HEARTBEAT_INTERVALS * max(1, int(interval_seconds)) + HEARTBEAT_SLACK_SECONDS
    p = heartbeat_path()
    try:
        age = (time.time() if now is None else now) - p.stat().st_mtime
    except OSError as _exc:
        swallowed("services/process_health:reconciler_healthy", _exc)
        return False, f"no heartbeat at {p} (no pass has finished)"
    if age > limit:
        return False, f"last pass finished {int(age)} s ago (limit {limit} s)"
    return True, f"last pass finished {int(age)} s ago"


def worker_healthy(
    queue: str, *, hostname: Optional[str] = None, list_workers: Optional[Callable[[], Iterable]] = None,
) -> tuple[bool, str]:
    host = hostname or socket.gethostname()
    try:
        workers = list(list_workers() if list_workers is not None else _rq_workers())
    except Exception as e:  # broker unreachable, authentication failure
        return False, f"broker not reachable: {type(e).__name__}"
    mine = [w for w in workers if str(getattr(w, "hostname", "") or "") == host]
    for w in mine:
        names = {getattr(q, "name", str(q)) for q in (getattr(w, "queues", None) or ())}
        if queue in names:
            return True, f"worker {getattr(w, 'name', '?')} registered on '{queue}'"
    if mine:
        return False, f"this container's worker is not listening on '{queue}'"
    return False, f"no worker of host {host} is registered ({len(workers)} registered in total)"


def _rq_workers():
    import redis
    from rq import Worker

    url = os.getenv("REDIS_URL", "redis://redis:6379/0")
    conn = redis.from_url(url, socket_connect_timeout=5, socket_timeout=5)
    return Worker.all(connection=conn)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m services.process_health")
    sub = p.add_subparsers(dest="kind", required=True)
    w = sub.add_parser("worker")
    w.add_argument("--queue", required=True)
    r = sub.add_parser("reconciler")
    r.add_argument("--interval", type=int, default=30)
    a = p.parse_args(argv)
    ok, why = worker_healthy(a.queue) if a.kind == "worker" else reconciler_healthy(a.interval)
    print(("healthy: " if ok else "unhealthy: ") + why, flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
