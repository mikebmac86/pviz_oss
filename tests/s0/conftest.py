# SPDX-License-Identifier: AGPL-3.0-only
"""S0 schema suite: shared fixtures (real PostgreSQL 16; no SQLite anywhere).

  * `s0_url` / `engine`: one database migrated with the real migration
    (alembic -c /app/migrations/alembic.ini upgrade head) for the whole session. It is named
    s0_evidence and left in place, so tests/run_s0_tests.sh can dump its schema.
  * `db`: a Session on it; after each test every S0 table is truncated and the system_flags
    seed rows are restored.
  * `empty_db`: a brand-new empty database per test (migration tests), dropped afterwards.
"""
from __future__ import annotations

import os
import threading
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ADMIN_URL = os.environ["S0_ADMIN_URL"]
ALEMBIC_INI = "/app/migrations/alembic.ini"
EVIDENCE_DB = "s0_evidence"
SEED_FLAGS = {"submissions_enabled": True, "slicing_enabled": True}
_env_lock = threading.Lock()


def db_url(name: str) -> str:
    return make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)


def _admin(sql: str) -> None:
    eng = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with eng.connect() as c:
            c.execute(text(sql))
    finally:
        eng.dispose()


def create_database(name: str) -> str:
    _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    _admin(f'CREATE DATABASE "{name}"')
    return db_url(name)


def drop_database(name: str) -> None:
    _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@contextmanager
def database_url_env(url: str):
    """migrations/env.py reads DATABASE_URL; set it for one Alembic command."""
    with _env_lock:
        old = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = url
        try:
            yield
        finally:
            if old is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = old


def alembic(cmd: str, url: str, *args) -> None:
    from alembic import command
    from alembic.config import Config
    with database_url_env(url):
        getattr(command, cmd)(Config(ALEMBIC_INI), *args)


@pytest.fixture
def empty_db():
    name = f"s0_t_{uuid.uuid4().hex[:10]}"
    url = create_database(name)
    yield url
    drop_database(name)


@pytest.fixture(scope="session")
def s0_url():
    url = create_database(EVIDENCE_DB)
    alembic("upgrade", url, "head")
    return url


@pytest.fixture(scope="session")
def engine(s0_url):
    eng = create_engine(s0_url, pool_size=40, max_overflow=40)
    yield eng
    eng.dispose()


S0_TABLES = ("usage_events", "idempotency_records", "admission_slots", "admission_daily", "slice_jobs", "jobs",
             "usage_policy_overrides", "user_identities", "admin_audit", "system_flags", "users")


@pytest.fixture
def db(engine):
    s = Session(bind=engine, autoflush=False, expire_on_commit=False)
    yield s
    s.rollback()
    s.close()
    with engine.begin() as c:
        c.execute(text(f"TRUNCATE {', '.join(S0_TABLES)} RESTART IDENTITY CASCADE"))
        for k, v in SEED_FLAGS.items():
            c.execute(text("INSERT INTO system_flags (key, value) VALUES (:k, CAST(:v AS jsonb))"),
                      {"k": k, "v": "true" if v else "false"})


@pytest.fixture
def new_session(engine, db):
    """Factory for extra Sessions (one per thread in concurrency tests). Depends on `db`, so
    these sessions are closed before db's cleanup truncates the tables."""
    made = []

    def make() -> Session:
        s = Session(bind=engine, autoflush=False, expire_on_commit=False)
        made.append(s)
        return s
    yield make
    for s in made:
        s.rollback()
        s.close()


def run_concurrently(fn, n: int):
    """Run fn(i) in n threads released together; returns [(i, result or exception)]."""
    barrier = threading.Barrier(n)
    results = [None] * n

    def worker(i):
        barrier.wait()
        try:
            results[i] = (i, fn(i))
        except Exception as e:  # noqa: BLE001 - the caller inspects it
            results[i] = (i, e)
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return results


def make_user(db: Session, email: str = None, *, verified: bool = True, password: str | None = "correct horse",
              **kw):
    from datetime import datetime, timezone
    from s0.models import User
    from s0.normalization import normalize_email
    from s0.passwords import hash_password
    email = email or f"user-{uuid.uuid4().hex[:8]}@example.test"
    u = User(email=email, email_normalized=normalize_email(email),
             password_hash=hash_password(password) if password else None,
             is_verified=verified, verified_at=datetime.now(timezone.utc) if verified else None, **kw)
    db.add(u)
    db.flush()
    return u
