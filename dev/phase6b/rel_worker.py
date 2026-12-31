#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6b/rel_worker.py - a real RQ worker for the REL-1 recovery tests.

Runs the REAL workers.analysis_task.run_full_analysis_job on a private queue, with
two test seams: the clone copies the polyglot-mini fixture, and before the real
analyzer runs, the work horse reads its mode from Valkey:
  pviz-6btest:mode:<job_id>:<attempt> = "real" (default) | "sleep:<s>" | "sleepreal:<s>"
"sleep:<s>" holds the attempt RUNNING for <s> seconds (to be killed); "sleepreal:<s>"
sleeps, then runs the real analyzer. The horse records its pid under
pviz-6btest:horse:<job_id>:<attempt> so the test can kill it.

usage: rel_worker.py QUEUE NAME
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, "/app")

import workers.analysis_task as at  # noqa: E402
from jobs_queue import redis_conn  # noqa: E402
from rq import Worker, get_current_job  # noqa: E402
from services.analyzer import job_work_root  # noqa: E402

_real_analyzer = at.run_pviz_analyzer


def _attempt():
    rq_id = get_current_job().id  # pviz-analysis-<job uuid>-<attempt>
    job_id, attempt = rq_id[len("pviz-analysis-"):].rsplit("-", 1)
    return job_id, attempt


def fake_clone(**_kw):
    dst = tempfile.mkdtemp(prefix="pviz-repo-")
    shutil.copytree("/fixtures/src/polyglot-mini", dst, dirs_exist_ok=True)
    return dst


def analyzer(**kw):
    job_id, attempt = _attempt()
    redis_conn.set(f"pviz-6btest:horse:{job_id}:{attempt}", os.getpid(), ex=3600)
    mode = (redis_conn.get(f"pviz-6btest:mode:{job_id}:{attempt}") or b"real").decode()
    if mode.startswith("sleep:"):
        # Partial analyzer output, as a killed analyzer leaves behind.
        root = job_work_root(job_id)
        root.mkdir(parents=True, exist_ok=True)
        (root / "partial-output.marker").write_text("killed attempt")
        time.sleep(float(mode.split(":", 1)[1]))
        raise RuntimeError("test attempt was meant to be killed")
    if mode.startswith("sleepreal:"):
        time.sleep(float(mode.split(":", 1)[1]))
    return _real_analyzer(**kw)


at.clone_repo_to_temp = fake_clone
at.run_pviz_analyzer = analyzer

if __name__ == "__main__":
    Worker([sys.argv[1]], connection=redis_conn, name=sys.argv[2], job_monitoring_interval=5).work()
