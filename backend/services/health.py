# SPDX-License-Identifier: AGPL-3.0-only
"""Liveness and dependency-readiness probes (SEC-12 / HEALTH-1).

The database probe uses the application's own engine (`db.engine`), so it runs on
the same driver, URL and connection pool as every other request; the previous
probe opened its own psycopg2 connection, which failed on the production
`postgresql+psycopg://` URL and returned the driver's message (the DSN, password
included) to the caller.

Probe results carry only a status per dependency. Exception text never reaches a
response; logs get the exception class and a redacted message.

All blocking probes are synchronous: callers run them in the threadpool. Each is
single-flight, so a hung dependency ties up at most one worker thread.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Callable

from sqlalchemy import text

from services.redaction import describe

log = logging.getLogger(__name__)

HEALTHY = "healthy"
UNHEALTHY = "unhealthy"
WARNING = "warning"
SKIPPED = "skipped"

_locks: dict[str, threading.Lock] = {
    "database": threading.Lock(),
    "storage": threading.Lock(),
    "filesystem": threading.Lock(),
}
_s3_client = None
_s3_client_lock = threading.Lock()


def _single_flight(name: str, probe: Callable[[], str], failed: str) -> str:
    lock = _locks[name]
    if not lock.acquire(blocking=False):
        # A previous probe is still waiting on this dependency.
        log.warning("health: %s probe still in progress", name)
        return failed
    try:
        return probe()
    except Exception as e:  # noqa: BLE001 - every failure is a probe result
        log.warning("health: %s check failed (%s)", name, describe(e))
        return failed
    finally:
        lock.release()


def check_database() -> str:
    """SELECT 1 through the application engine and its pool."""
    def probe() -> str:
        from db import engine

        with engine.connect() as conn:
            if conn.execute(text("SELECT 1")).scalar_one() != 1:
                raise RuntimeError("unexpected SELECT 1 result")
        return HEALTHY

    return _single_flight("database", probe, UNHEALTHY)


def _storage_client():
    global _s3_client
    with _s3_client_lock:
        if _s3_client is None:
            import boto3
            from botocore.config import Config

            _s3_client = boto3.client(
                "s3",
                endpoint_url=os.getenv("PVIZ_S3_ENDPOINT_INTERNAL"),
                aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
                aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
                region_name=os.getenv("AWS_REGION", "us-east-1"),
                config=Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 1}),
            )
        return _s3_client


def check_storage() -> str:
    """HeadBucket on the artifacts bucket. Not critical: WARNING on failure."""
    if not os.getenv("PVIZ_S3_ENDPOINT_INTERNAL"):
        return SKIPPED

    def probe() -> str:
        _storage_client().head_bucket(Bucket=os.getenv("PVIZ_ARTIFACTS_BUCKET", "pviz-artifacts-dev"))
        return HEALTHY

    return _single_flight("storage", probe, WARNING)


def check_filesystem() -> str:
    """Write and remove a file in the work directory. Not critical."""
    def probe() -> str:
        work_dir = os.getenv("PVIZ_WORK_DIR", "/tmp/pviz_jobs")
        os.makedirs(work_dir, exist_ok=True)
        path = os.path.join(work_dir, ".health_check")
        with open(path, "w") as f:
            f.write("health_check")
        os.remove(path)
        return HEALTHY

    return _single_flight("filesystem", probe, WARNING)
