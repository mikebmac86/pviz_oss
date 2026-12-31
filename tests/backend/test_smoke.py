# SPDX-License-Identifier: AGPL-3.0-only
"""Infrastructure smoke tests: the app starts against isolated Postgres, Valkey and S3."""

import os


def test_root(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.json()["service"] == "PViz API"


def test_db_and_redis_reachable(db, redis_conn):
    from sqlalchemy import text
    assert db.execute(text("select 1")).scalar() == 1
    assert redis_conn.ping()


def test_s3_reachable():
    from services import artifacts
    artifacts._ensure_bucket()
    names = [b["Name"] for b in artifacts.s3_internal.list_buckets()["Buckets"]]
    assert os.environ["PVIZ_ARTIFACTS_BUCKET"] in names   # one per xdist worker (conftest.py)
