# SPDX-License-Identifier: AGPL-3.0-only
# worker_slice.py
from __future__ import annotations

import os

import redis
from rq import Worker

from jobs_queue import REDIS_URL, slice_queue
from services.slicer_engine import verify_slicer_or_exit


def main() -> None:
    # backend/pviz_engine/slicer is the only slicer: refuse to take jobs if it
    # can't run every public slice id or a removed engine-selection setting is present.
    verify_slicer_or_exit("worker_slice")

    # The schema is created only by the migration step (python -m s0.migrate). Imported only
    # now: db needs DATABASE_URL, and a preflight refusal (exit 78) must come first.
    from db import require_schema
    require_schema()

    # The limits this process enforces, for the record (security_event config_effective).
    from services.security_events import configure_process_logging
    from services.usage_policy import log_effective_config
    configure_process_logging()
    log_effective_config("worker_slice")

    queue_name = os.getenv("PVIZ_SLICE_QUEUE_NAME", slice_queue.name)

    # Its own connection: RQ blocks on the queue longer than the API's socket timeout.
    worker = Worker([queue_name], connection=redis.from_url(REDIS_URL))
    worker.work()


if __name__ == "__main__":
    main()
