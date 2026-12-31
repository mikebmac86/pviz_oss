# SPDX-License-Identifier: AGPL-3.0-only
# worker_analysis.py
from __future__ import annotations

import os

import redis
from rq import Worker

from services.analyzer_process import oom_kill_count


class AnalysisWorker(Worker):
    """RQ worker that reports a dead work-horse at once instead of leaving the job to the
    reconciler's lease expiry (P7 finding F-1): workers.analysis_task.handle_lost_work_horse."""

    def execute_job(self, job, queue):
        self._oom_kills_before = oom_kill_count()     # to tell an OOM kill from another death
        return super().execute_job(job, queue)

    def handle_work_horse_killed(self, job, retpid, ret_val, rusage):
        super().handle_work_horse_killed(job, retpid, ret_val, rusage)
        try:
            from workers.analysis_task import handle_lost_work_horse
            job_id, attempt = (list(job.args) + [0])[:2]
            handle_lost_work_horse(str(job_id), int(attempt), ret_val, getattr(self, "_oom_kills_before", None))
        except Exception as e:        # the reconciler's lease expiry remains the backstop
            self.log.exception("lost work-horse handling for %s failed: %r", job.id, e)

from jobs_queue import REDIS_URL, analysis_queue
from services.analyzer_engine import verify_engine_or_exit
from services.grammar_check import verify_grammars_or_exit


def main() -> None:
    # Without the baked-in grammars TS/JS and framework analysis degrade
    # silently, so refuse to take jobs instead.
    verify_grammars_or_exit("worker_analysis")

    # backend/pviz_engine is the only analyzer: refuse to take jobs if its
    # preflight fails or a removed engine-selection setting is present.
    verify_engine_or_exit("worker_analysis")

    # REMEDIATION Phase 2 item 1: with PVIZ_ANALYZER_ISOLATION=container every analysis runs in its
    # own container; refuse to take jobs unless the sandbox really isolates (the launcher answers
    # and the in-sandbox self-test passes). No fallback to the in-process child.
    from services.analyzer_sandbox import verify_sandbox_or_exit
    verify_sandbox_or_exit("worker_analysis")

    # The schema is created only by the migration step (python -m s0.migrate). Imported only
    # now: db needs DATABASE_URL, and a preflight refusal (exit 78) must come first.
    from db import require_schema
    require_schema()

    # The limits this process enforces, for the record (security_event config_effective).
    from services.security_events import configure_process_logging
    from services.usage_policy import log_effective_config
    configure_process_logging()
    log_effective_config("worker_analysis")

    # Recovery (expired leases, lost dispatches) is the separate reconciler service
    # (python -m services.reconciler --loop), not part of this process.
    queue_name = os.getenv("ANALYSIS_QUEUE_NAME", analysis_queue.name)

    # Its own connection: RQ blocks on the queue longer than the API's socket timeout.
    worker = AnalysisWorker([queue_name], connection=redis.from_url(REDIS_URL))
    worker.work()  # blocks and processes jobs forever


if __name__ == "__main__":
    main()
