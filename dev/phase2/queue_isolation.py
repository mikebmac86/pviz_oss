#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase2/queue_isolation.py - the API process must not import analyzer code.

Runs INSIDE the backend image (cwd /app). Imports the FastAPI app module the
way uvicorn does, then calls enqueue_analysis_job / enqueue_slice_job against
an in-memory stand-in queue and asserts that no analyzer, slicer runner or
worker task module was imported, and that the tasks are enqueued by dotted
name with unchanged arguments and timeouts. Exit 0 = isolated.
"""
from __future__ import annotations

import json
import sys

sys.path.insert(0, "/app")

# Engine top-level modules (backend/pviz_engine, folder-as-root imports) plus the workers.
WATCH = ("analyzer.", "analyzer_store", "core.", "adapters.", "i_o.", "pviz_slicer", "workers.analysis_task", "workers.slice_task", "services.analyzer",
         "services.slice_runner", "tree_sitter_language_pack")


def loaded():
    return sorted(m for m in sys.modules if m.startswith(WATCH))


class RecordingQueue:
    def __init__(self, name):
        self.name, self.calls, self.connection = name, [], None

    def enqueue(self, f, *args, **kwargs):
        self.calls.append({"queue": self.name, "func": f if isinstance(f, str) else repr(f),
                           "args": list(args), "job_timeout": kwargs.get("job_timeout"),
                           "job_id": kwargs.get("job_id")})


def main() -> int:
    import main as app_main  # noqa: F401  (the module uvicorn loads)
    import jobs_queue

    after_import = loaded()
    aq, sq = RecordingQueue("analysis"), RecordingQueue("slices")
    jobs_queue.analysis_queue, jobs_queue.slice_queue = aq, sq
    jobs_queue.rq_job_state = lambda *a, **k: None   # no Redis here: every id is new
    jobs_queue.enqueue_analysis_job("job-1", attempt=0)
    jobs_queue.enqueue_slice_job("slice-1")
    after_enqueue = loaded()
    calls = aq.calls + sq.calls
    ok = (not after_import and not after_enqueue
          and calls[0]["func"] == "workers.analysis_task.run_full_analysis_job"
          and calls[0]["args"] == ["job-1", 0] and calls[0]["job_timeout"] == 1800   # ids only (S2)
          and calls[1]["func"] == "workers.slice_task.run_slice_job" and calls[1]["args"] == ["slice-1"])
    print(json.dumps({"ok": ok, "loaded_after_import_main": after_import,
                      "loaded_after_enqueue": after_enqueue, "enqueued": calls}, indent=2))
    print(f"QUEUE_ISOLATION={'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
