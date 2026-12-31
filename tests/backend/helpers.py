# SPDX-License-Identifier: AGPL-3.0-only
"""Plain helpers shared by the backend regression tests (no fixtures here; see conftest.py).

Everything runs inside the backend test image (cwd /app) against the isolated
Postgres / Valkey / S3 of tests/compose.test.yml. Nothing here talks to the internet.
"""
from __future__ import annotations

import glob
import os
import re
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

EMAIL_DIR = Path(os.environ.get("PVIZ_EMAIL_OUTPUT_DIR", "/tmp/pviz-emails"))

# Test-only password; never a real credential.
PASSWORD = "test-only-Passw0rd"

# A syntactically valid but fake GitHub PAT (ghp_ + 36 chars). Never a real credential.
FAKE_GITHUB_PAT = "ghp_" + "T3stOnlyNotARealToken0000000000000000"[:36]



# ---------------------------------------------------------------------------
# e-mail (PVIZ_EMAIL_MODE=file)
# ---------------------------------------------------------------------------

def unique_email(tag: str = "user") -> str:
    return f"{tag}-{uuid.uuid4().hex[:12]}@example.com"


def emails_to(address: str) -> list[str]:
    """Bodies of every file-mode e-mail to `address`, newest first."""
    files = sorted(glob.glob(str(EMAIL_DIR / "*")), key=os.path.getmtime, reverse=True)
    out = []
    for f in files:
        text = Path(f).read_text(encoding="utf-8", errors="replace")
        if f"To: {address}\n" in text:
            out.append(text)
    return out


def link_token(address: str, link_path: str) -> str:
    """Token from the newest e-mail to `address` containing `<front>/<link_path>?token=`."""
    for text in emails_to(address):
        m = re.search(rf"/{re.escape(link_path.strip('/'))}\?token=([A-Za-z0-9_\-]+)", text)
        if m:
            return m.group(1)
    raise AssertionError(f"no {link_path} link e-mailed to {address} in {EMAIL_DIR}")


def verification_token(address: str) -> str:
    return link_token(address, "verify")


def reset_token(address: str) -> str:
    return link_token(address, "reset-password")


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def api_routes(app) -> list:
    """Every API operation of the app as an object with .path (full), .methods, .endpoint, .dependant
    and .include_in_schema. FastAPI up to 0.115 copied the routes of an included router into
    app.routes as APIRoute objects; since the upgrade (REMEDIATION Phase 2 item 5) an included
    router is ONE entry of app.routes and its operations are its effective route contexts. A route
    object of a kind this helper does not know fails loudly: the security tests built on it
    (default-deny verification gate, admin and job-id coverage) must never see fewer routes than exist."""
    from fastapi.routing import APIRoute
    from starlette.routing import Mount, Route
    out = []
    for r in app.routes:
        if isinstance(r, APIRoute):
            out.append(r)
        elif hasattr(r, "effective_route_contexts"):
            ctxs = r.effective_route_contexts() if callable(r.effective_route_contexts) else r.effective_route_contexts
            for c in ctxs:
                assert hasattr(c, "endpoint") and hasattr(c, "dependant") and c.methods, f"unknown route context {c!r}"
                out.append(c)
        else:
            assert isinstance(r, (Route, Mount)), f"unknown kind of route in app.routes: {type(r).__name__}"
    return out


def unverified_claims(token: str) -> dict:
    """The claims of a JWT without checking its signature (PyJWT; was python-jose's get_unverified_claims)."""
    import jwt
    return jwt.decode(token, options={"verify_signature": False})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@dataclass
class TUser:
    email: str
    password: str
    id: str
    token: str
    verified: bool

    @property
    def headers(self) -> dict[str, str]:
        return bearer(self.token)


def user_id_for(address: str) -> str:
    """The account id for an address (signup answers 202 without it since P6b)."""
    from db import SessionLocal
    from s0.models import User
    from s0.normalization import normalize_email
    with SessionLocal() as s:
        return str(s.query(User.id).filter(User.email_normalized == normalize_email(address)).scalar())


def api_signup(client, email: str, headers: Optional[dict] = None):
    """Signup takes an address only; the password is chosen when the address is verified (api_verify)."""
    return client.post("/auth/signup", json={"email": email}, headers=headers or {})


def api_verify(client, email: str, password: str = PASSWORD, token: Optional[str] = None):
    """Redeem the e-mailed link (the test mailbox hands the token over) and choose the password."""
    return client.post("/auth/verify", json={"token": token or verification_token(email), "password": password})


def give_password_in_db(address: str, password: str = PASSWORD) -> None:
    """An unverified account has no password until its link is redeemed, so it cannot sign in. Tests that need an
    unverified account that can (to exercise the verified-only gates), or one carrying a password as accounts did
    before the password moved to verification, set it directly in the database."""
    from db import SessionLocal
    from s0.models import User
    from s0.normalization import normalize_email
    from s0.passwords import hash_password
    with SessionLocal() as s:
        u = s.query(User).filter(User.email_normalized == normalize_email(address)).one()
        u.password_hash = hash_password(password)
        s.commit()


def api_login(client, email: str, password: str = PASSWORD, headers: Optional[dict] = None):
    return client.post("/auth/login", json={"email": email, "password": password}, headers=headers or {})


def make_api_user(client, *, verified: bool, tag: str = "user") -> TUser:
    """Sign up through the API, optionally verify via the e-mailed link, then log in."""
    email = unique_email(tag)
    r = api_signup(client, email)
    assert r.status_code == 202, r.text          # signup answers 202 without account details (P6b)
    if verified:
        v = api_verify(client, email)
        assert v.status_code == 200, v.text
    else:
        give_password_in_db(email)
    r = api_login(client, email)
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    user_id = client.get("/auth/me", headers=bearer(token)).json()["id"]
    return TUser(email=email, password=PASSWORD, id=user_id, token=token, verified=verified)


def make_db_user(db, *, verified: bool = True, tag: str = "dbuser", admin: bool = False) -> TUser:
    """Create a user directly in the S0 database (no signup rate limit), token minted by the app."""
    from datetime import datetime, timezone
    from s0.models import User
    from s0.normalization import normalize_email
    from s0.passwords import hash_password
    from security import session_token_for

    email = unique_email(tag)
    u = User(email=email, email_normalized=normalize_email(email), password_hash=hash_password(PASSWORD),
             is_verified=verified, verified_at=datetime.now(timezone.utc) if verified else None, is_admin=admin)
    db.add(u)
    db.commit()
    db.refresh(u)
    return TUser(email=email, password=PASSWORD, id=str(u.id), token=session_token_for(u), verified=verified)


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

def job_payload(repo: str = "octo-org/hello-world", **extra) -> dict[str, Any]:
    """The S2 submission body: {"repo": ..., "branch"?: ...}."""
    return {"repo": repo, **extra}


def make_job(db, user_id, *, status="completed", artifact_path=None, **kw):
    """Insert a Job row directly (state tests). Holds no admission slot."""
    from datetime import datetime, timedelta, timezone
    from s0.models import Job
    now = datetime.now(timezone.utc)
    stamps = {"completed": "completed_at", "canceled": "canceled_at", "cancel_requested": "cancel_requested_at"}
    if status in stamps:
        kw.setdefault(stamps[status], now)
    if status in ("completed", "failed", "canceled"):
        kw.setdefault("completed_at", now)
    if status == "completed" and artifact_path:
        kw.setdefault("artifacts_expire_at", now + timedelta(days=30))
    job = Job(user_id=uuid.UUID(str(user_id)), repo_url=kw.pop("repo_url", "https://github.com/octo-org/hello-world"),
              branch=kw.pop("branch", "main"), status=status, artifact_path=artifact_path, **kw)
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


# ---------------------------------------------------------------------------
# RQ / Valkey
# ---------------------------------------------------------------------------

def rq_fetch(rq_job_id: str):
    import jobs_queue
    from rq.job import Job as RQJob
    return RQJob.fetch(rq_job_id, connection=jobs_queue.redis_conn)


def rq_queue_ids(name: str) -> list[str]:
    import jobs_queue
    from rq import Queue
    return Queue(name, connection=jobs_queue.redis_conn).job_ids


def _maybe_decompress(b: bytes) -> bytes:
    try:
        return zlib.decompress(b)
    except Exception:
        return b


def valkey_contains(redis_conn, needle: str) -> list[str]:
    """Keys whose stored value contains `needle` (raw or zlib-decompressed, as RQ stores job data)."""
    nb = needle.encode()
    hits = []
    for key in redis_conn.scan_iter(count=500):
        t = redis_conn.type(key).decode()
        values: list[bytes] = []
        if t == "string":
            values = [redis_conn.get(key) or b""]
        elif t == "hash":
            values = list(redis_conn.hgetall(key).values())
        elif t == "list":
            values = redis_conn.lrange(key, 0, -1)
        elif t == "set":
            values = list(redis_conn.smembers(key))
        elif t == "zset":
            values = [m for m, _ in redis_conn.zrange(key, 0, -1, withscores=True)]
        for v in values:
            if nb in v or nb in _maybe_decompress(v):
                hits.append(key.decode())
                break
    return hits


# ---------------------------------------------------------------------------
# OpenAPI-based response validation
# ---------------------------------------------------------------------------

def openapi_response_schema(openapi: dict, path: str, method: str, status: str = "200") -> dict:
    op = openapi["paths"][path][method.lower()]
    return op["responses"][status]["content"]["application/json"]["schema"]


def assert_matches_schema(openapi: dict, schema: dict, instance: Any) -> None:
    import jsonschema
    root = {**schema, "components": openapi.get("components", {})}
    jsonschema.Draft202012Validator(root).validate(instance)
