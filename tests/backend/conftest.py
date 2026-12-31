# SPDX-License-Identifier: AGPL-3.0-only
"""Backend regression suite: shared fixtures.

Runs INSIDE the backend image (cwd /app, the application code) against the isolated
services of tests/compose.test.yml. The database starts EMPTY and is migrated once per
session with the real migration step (python -m s0.migrate: the S0 history + admission
slots); the application only checks the schema at startup. After every test the S0 tables
are truncated, the flags restored and the slots re-synced, so tests are independent.
Tests substitute only external effects (git network access, OAuth providers).
"""
from __future__ import annotations

import glob
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

# Parallel runs (pytest-xdist, tests/run_backend_tests.sh): every worker process gets its own database
# (pvizdb_gw<N>, created empty here and migrated by `migrated`), Valkey database (<N>+1), artifact bucket,
# work directory and e-mail directory. Each database restarts job ids at 1, so the bucket and the work
# directory must be per worker too, or two workers' job 1 would share keys and scratch. This runs at import,
# before the application reads its settings; subprocesses (migrations, the analyzer child) inherit it.
XDIST_WORKER = os.environ.get("PYTEST_XDIST_WORKER")
if XDIST_WORKER:
    _n = int(XDIST_WORKER.removeprefix("gw"))
    if _n >= 15:
        raise RuntimeError("the backend suite runs at most 15 workers (Valkey has 16 databases; 0 is unused)")
    _db = os.environ["DATABASE_URL"]
    os.environ["DATABASE_URL"] = f"{_db.rsplit('/', 1)[0]}/pvizdb_{XDIST_WORKER}"
    for _k in ("REDIS_URL", "VALKEY_URL"):
        if _k in os.environ:
            os.environ[_k] = f"{os.environ[_k].rsplit('/', 1)[0]}/{_n + 1}"
    for _k in ("PVIZ_ARTIFACTS_BUCKET", "PVIZ_WORK_DIR", "PVIZ_EMAIL_OUTPUT_DIR"):
        os.environ[_k] = f"{os.environ[_k]}-{XDIST_WORKER}"
    import psycopg
    with psycopg.connect(_db.replace("postgresql+psycopg://", "postgresql://", 1), autocommit=True) as _c:
        _c.execute(f'DROP DATABASE IF EXISTS "pvizdb_{XDIST_WORKER}" WITH (FORCE)')
        _c.execute(f'CREATE DATABASE "pvizdb_{XDIST_WORKER}"')

EMAIL_DIR = Path(os.environ.get("PVIZ_EMAIL_OUTPUT_DIR", "/tmp/pviz-emails"))

S0_TABLES = ("usage_events", "idempotency_records", "admission_slots", "admission_daily", "slice_jobs", "jobs",
             "usage_policy_overrides", "user_identities", "admin_audit", "users")


@pytest.fixture(scope="session")
def migrated():
    """Apply the S0 migrations to the empty test database (the deployment's migration step)."""
    r = subprocess.run([sys.executable, "-m", "s0.migrate"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip().splitlines()[-1]


@pytest.fixture(scope="session")
def app(migrated):
    import main  # noqa: WPS433  (import after env is set by the container)
    return main.app


TEST_PEER_HEADER = "x-test-peer"


def with_test_peer(app):
    """ASGI wrapper (test harness only, not part of the app): a request carrying `X-Test-Peer: <addr>`
    arrives from TCP peer <addr> instead of the TestClient's fixed "testclient" (models a reverse proxy
    on the Docker network for the rate-limit identity tests). The header is removed before the app."""
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            peer = next((v.decode() for k, v in scope["headers"] if k == TEST_PEER_HEADER.encode()), None)
            if peer is not None:
                scope = dict(scope, client=(peer, 40000),
                             headers=[(k, v) for k, v in scope["headers"] if k != TEST_PEER_HEADER.encode()])
        await app(scope, receive, send)
    return wrapped


@pytest.fixture(scope="session")
def client(app):
    from fastapi.testclient import TestClient
    with TestClient(with_test_peer(app), base_url="http://api.test") as c:   # runs startup: config checks,
        yield c                                                               # schema check, limiter


@pytest.fixture(scope="session", autouse=True)
def _artifact_bucket(migrated):
    """The artifact bucket exists before any test. Tests that list it used to rely on an earlier test's upload
    having created it, which a parallel worker with a bucket of its own does not have."""
    from services import artifacts
    artifacts._ensure_bucket()


@pytest.fixture(scope="session")
def redis_conn():
    import redis
    return redis.Redis.from_url(os.environ["REDIS_URL"])


def reset_database() -> None:
    from sqlalchemy import text
    from db import SessionLocal
    from s0.admission import configured_slot_counts, sync_admission_slots
    with SessionLocal() as s:
        # system_flags references users (updated_by), so the CASCADE empties it too: restore the seeds.
        s.execute(text(f"TRUNCATE {', '.join(S0_TABLES)} RESTART IDENTITY CASCADE"))
        s.execute(text("INSERT INTO system_flags (key, value) VALUES ('submissions_enabled', 'true'), "
                       "('slicing_enabled', 'true') ON CONFLICT (key) DO UPDATE SET value = 'true'"))
        sync_admission_slots(s, configured_slot_counts())
        s.commit()


@pytest.fixture(autouse=True)
def _isolate(redis_conn, client):
    """Fresh limiter counters, queues and database per test; cookies never leak between tests."""
    redis_conn.flushdb()
    client.cookies.clear()
    yield
    client.cookies.clear()
    reset_database()


@pytest.fixture
def db():
    from db import SessionLocal
    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


def unique_email(tag: str = "user") -> str:
    return f"{tag}-{uuid.uuid4().hex[:12]}@example.com"


def latest_email_to(address: str) -> str:
    """Body of the most recent file-mode email sent to `address`."""
    files = sorted(glob.glob(str(EMAIL_DIR / "*")), key=os.path.getmtime)
    for f in reversed(files):
        text = Path(f).read_text(encoding="utf-8", errors="replace")
        if address in text:
            return text
    raise AssertionError(f"no email for {address} in {EMAIL_DIR}")


def token_from_email(text: str, param: str = "token") -> str:
    m = re.search(rf"[?&]{param}=([A-Za-z0-9_\-\.%]+)", text)
    assert m, "no token link in email"
    return m.group(1)


# ---------------------------------------------------------------------------
# Markers (also listed in pytest.ini so --strict-markers works from any rootdir)
# ---------------------------------------------------------------------------

def pytest_configure(config):
    for line in (
        "current: contract of the CURRENT behaviour; must pass",
        "known_defect: tied to a PVIZ-RELAUNCH-002 attack point (xfail = desired behaviour, "
        "test_current_* = defective behaviour today)",
        "future: desired relaunch behaviour that is not a defect fix (strict xfail)",
    ):
        config.addinivalue_line("markers", line)


# ---------------------------------------------------------------------------
# Offline guards: no test may reach GitHub / Google / git remotes
# ---------------------------------------------------------------------------

def _forbidden(name):
    def _raise(*a, **kw):
        raise AssertionError(f"test attempted a real external call: {name}")
    return _raise


class _NoHttpx:
    post = staticmethod(_forbidden("httpx.post (OAuth)"))
    get = staticmethod(_forbidden("httpx.get (OAuth)"))


@pytest.fixture(autouse=True)
def _no_external_calls(monkeypatch, app):
    """The API never reaches git (S2: the worker clones); OAuth provider calls fail unless a
    test patches api.auth.httpx explicitly. Enqueueing goes to the isolated Valkey."""
    import api.auth
    monkeypatch.setattr(api.auth, "httpx", _NoHttpx)
    yield


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

@pytest.fixture
def verified_user(client):
    """Signed up + verified (via the e-mailed link) + logged in, through the API."""
    from helpers import make_api_user
    return make_api_user(client, verified=True, tag="verified")


@pytest.fixture
def unverified_user(client):
    """Signed up + logged in through the API, never verified."""
    from helpers import make_api_user
    return make_api_user(client, verified=False, tag="unverified")


@pytest.fixture
def other_user(db):
    """A second verified user, created directly in the DB (does not use the signup limit)."""
    from helpers import make_db_user
    return make_db_user(db, verified=True, tag="other")


@pytest.fixture
def admin_user(db):
    from helpers import make_db_user
    return make_db_user(db, verified=True, tag="admin", admin=True)


@pytest.fixture(scope="session")
def openapi(app):
    return app.openapi()


@pytest.fixture(scope="session")
def raw_client(app, client):
    """Like `client` but unhandled server errors become HTTP 500 responses (as in production).

    Depends on `client` so the app's startup (schema check, limiter) has already run.
    """
    from fastapi.testclient import TestClient
    return TestClient(app, base_url="http://api.test", raise_server_exceptions=False)


# ---------------------------------------------------------------------------------- replayed engine
# Most worker tests are about what happens around an analysis (admission, retries, publication, limits,
# slices of a finished job), not about its content. Each real run of the analyzer child costs 12 to 15
# seconds, and dozens of tests ran it on the same fixture. `replayed_engine` runs the real child once
# per distinct source tree in a session and afterwards hands the worker a copy of that run's output.
# It is opt-in: a test that is about the analyzer process itself (its start, stop, memory or leftovers)
# or that changes what the engine does must not use it.
_ENGINE_RUNS: dict = {}


def _tree_digest(root) -> str:
    import hashlib
    h = hashlib.sha256()
    root = Path(root)
    for f in sorted(x for x in root.rglob("*") if x.is_file() and ".git" not in x.relative_to(root).parts):
        h.update(f.relative_to(root).as_posix().encode("utf-8") + b"\0")
        h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


@pytest.fixture
def replayed_engine(monkeypatch, tmp_path_factory):
    """The worker's analyzer call: the real child the first time a source tree is seen in this session, then a
    copy of that run's output directory. Returns the list of calls as (job_id, "real" | "replayed")."""
    import dataclasses
    import shutil
    import workers.analysis_task as at
    from services.analyzer import job_work_root
    real = at.run_analyzer_isolated
    calls = []

    def run(*, repo_path, job_id, **kw):
        key = _tree_digest(repo_path)
        hit = _ENGINE_RUNS.get(key)
        if hit is None:
            result = real(repo_path=repo_path, job_id=job_id, **kw)
            store = tmp_path_factory.mktemp("engine-run") / "work"
            shutil.copytree(job_work_root(str(job_id)), store, symlinks=True)   # before the worker edits the bundle
            _ENGINE_RUNS[key] = (store, str(job_work_root(str(job_id))), result)
            calls.append((str(job_id), "real"))
            return result
        store, old_root, old = hit
        root = job_work_root(str(job_id))
        shutil.copytree(store, root, symlinks=True, dirs_exist_ok=True)

        def moved(path):
            return str(path).replace(old_root, str(root), 1) if path else path
        calls.append((str(job_id), "replayed"))
        return dataclasses.replace(old, standard_json=moved(old.standard_json),
                                   artifacts_root=moved(old.artifacts_root),
                                   side_files={k: moved(v) for k, v in (old.side_files or {}).items()})
    monkeypatch.setattr(at, "run_analyzer_isolated", run)
    return calls
