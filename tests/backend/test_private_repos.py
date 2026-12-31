# SPDX-License-Identifier: AGPL-3.0-only
"""Private repositories: a GitHub access token for ONE analysis job.

The token is a credential. These tests pin how it is handled: validated by shape, encrypted and
short-lived in Valkey (never in PostgreSQL, the queue, a response, a log or a command line),
handed only to the worker's git process, removed on every path that does not keep the job alive,
and failing closed when the deployment key is missing. Public analyses never need the key."""
from __future__ import annotations

import base64
import shutil
import uuid

import pytest
from sqlalchemy import text

from helpers import FAKE_GITHUB_PAT, job_payload, rq_fetch, valkey_contains

pytestmark = pytest.mark.current

TOKEN = FAKE_GITHUB_PAT
FINE_GRAINED = "github_pat_" + "A1b2C3d4E5f6G7h8I9j0K1" + "_" + "x" * 59
BAD_TOKENS = ["ghp_x@169.254.169.254/", "ghp_abc/def", "ghp_a b", "notatoken", "ghp_", "ghp_x:y",
              "ghp_" + "a" * 35, "github_pat_short", "x" * 300, "Bearer " + TOKEN, "ghp_" + "é" * 36]


def _post(client, user, *, token=TOKEN, repo="octo-org/hello-world", headers=None, **kw):
    body = job_payload(repo, **kw)
    if token is not None:
        body["github_token"] = token
    return client.post("/jobs/github", json=body, headers={**user.headers, **(headers or {})})


def _token_keys(redis_conn):
    return sorted(k.decode() for k in redis_conn.scan_iter(match="pviz:jobtoken:*"))


def _db_contains(db, needle):
    """Tables with a row whose text form contains `needle`."""
    db.rollback()
    hits = []
    tables = [r[0] for r in db.execute(text("SELECT table_name FROM information_schema.tables "
                                            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"))]
    for t in tables:
        n = db.execute(text(f'SELECT count(*) FROM "{t}" x WHERE x::text LIKE :p'), {"p": f"%{needle}%"}).scalar()
        if n:
            hits.append(t)
    return hits


# ------------------------------------------------------------------------------ validation

@pytest.mark.parametrize("token", [TOKEN, "gho_" + "a" * 36, "ghs_" + "B" * 40, FINE_GRAINED, "  " + TOKEN + " "])
def test_recognised_token_shapes(token):
    from services.repo_validation import validate_github_token
    assert validate_github_token(token) == token.strip()


@pytest.mark.parametrize("bad", BAD_TOKENS + ["", "   "])
def test_unrecognised_tokens_are_refused_and_never_echoed(bad):
    from services.repo_validation import RepoInputError, validate_github_token
    with pytest.raises(RepoInputError) as ei:
        validate_github_token(bad)
    if bad.strip():
        assert bad.strip() not in str(ei.value)


@pytest.mark.parametrize("bad", BAD_TOKENS)
def test_api_refuses_a_malformed_token_without_echoing_it_or_creating_a_job(client, db, redis_conn, verified_user, bad):
    from s0.models import Job
    r = _post(client, verified_user, token=bad)
    assert r.status_code == 422 and r.json()["error"] in ("invalid_token", "validation_failed"), r.text
    if bad.strip():
        assert bad.strip() not in r.text
    assert db.query(Job).count() == 0 and _token_keys(redis_conn) == []


def test_a_non_string_token_is_a_validation_error_without_the_input_echoed(client, verified_user):
    body = {**job_payload(), "github_token": 1234567}
    r = client.post("/jobs/github", json=body, headers=verified_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "validation_failed"
    assert all("input" not in e and "ctx" not in e for e in r.json()["detail"] if "github_token" in e["loc"])
    assert "1234567" not in r.text


# ------------------------------------------------------------------------------ storage

def test_private_submission_keeps_the_token_encrypted_and_out_of_everything_else(client, db, redis_conn, verified_user):
    from services.job_secrets import load_job_token
    r = _post(client, verified_user)
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    assert TOKEN not in r.text and "github_token" not in r.text
    assert load_job_token(jid) == (TOKEN, True)                          # decryptable with the deployment key
    assert rq_fetch(f"pviz-analysis-{jid}-0").args == (jid, 0)            # the queue still carries ids only
    assert valkey_contains(redis_conn, TOKEN) == []                       # Valkey holds ciphertext only
    assert _token_keys(redis_conn) == [f"pviz:jobtoken:{jid}"]
    assert 0 < redis_conn.ttl(f"pviz:jobtoken:{jid}") <= 4 * 3600
    assert _db_contains(db, TOKEN) == []                                  # no table of the database has it


def test_a_public_submission_stores_no_token_at_all(client, redis_conn, verified_user):
    assert _post(client, verified_user, token=None).status_code == 201
    assert _token_keys(redis_conn) == [] and list(redis_conn.scan_iter(match="pviz:jobtoken-used:*")) == []


def test_without_a_deployment_key_private_repositories_fail_closed_and_public_ones_still_work(
        client, db, redis_conn, verified_user, monkeypatch):
    from s0.models import Job
    monkeypatch.delenv("PVIZ_GITHUB_TOKEN_KEY", raising=False)
    r = _post(client, verified_user)
    assert r.status_code == 503 and r.json()["error"] == "private_repositories_unavailable"
    assert int(r.headers["Retry-After"]) > 0 and TOKEN not in r.text
    assert db.query(Job).count() == 0 and _token_keys(redis_conn) == []
    assert _post(client, verified_user, token=None).status_code == 201


def test_replays_and_refusals_leave_no_orphaned_token(client, db, redis_conn, verified_user, monkeypatch):
    h = {"Idempotency-Key": "private-1"}
    a = _post(client, verified_user, headers=h)
    assert a.status_code == 201
    b = _post(client, verified_user, headers=h)                                      # the same request again
    assert b.status_code == 200 and b.json()["id"] == a.json()["id"]
    assert _token_keys(redis_conn) == [f"pviz:jobtoken:{a.json()['id']}"]
    c = _post(client, verified_user, token=None, headers=h)                          # same key, other request shape
    assert c.status_code == 422 and c.json()["error"] == "idempotency_key_reused"
    assert len(_token_keys(redis_conn)) == 1
    import api.jobs as aj
    from services.api_errors import ApiError

    def refuse(*a_, **k_):
        raise ApiError(409, "concurrency_limit", "no")
    monkeypatch.setattr(aj, "admit", refuse)                                          # admission refuses
    d = _post(client, verified_user, repo="octo-org/another")
    assert d.status_code == 409
    assert len(_token_keys(redis_conn)) == 1                                          # still only the first job's


def test_canceling_a_queued_private_job_discards_its_token(client, redis_conn, verified_user):
    jid = _post(client, verified_user).json()["id"]
    assert _token_keys(redis_conn) == [f"pviz:jobtoken:{jid}"]
    r = client.post(f"/jobs/{jid}/cancel", headers=verified_user.headers)
    assert r.status_code == 200 and r.json()["status"] == "canceled"
    assert _token_keys(redis_conn) == []


# ------------------------------------------------------------------------------ the worker

def _private_job(client, user):
    r = _post(client, user)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _job(db, jid):
    from s0.models import Job
    db.expire_all()
    return db.get(Job, uuid.UUID(jid))


def _usage_state(db, jid):
    from s0.models import UsageEvent
    db.expire_all()
    return db.query(UsageEvent).filter(UsageEvent.job_id == uuid.UUID(jid)).one().state


def test_the_worker_gives_the_token_to_git_only_and_discards_it_when_the_job_ends(
        client, db, redis_conn, verified_user, monkeypatch):
    import workers.analysis_task as at
    seen = {}

    def clone(repo_url, branch=None, **kw):
        seen.update(kw)
        raise RuntimeError("Repository not found, or the access token does not have read access to it.")
    monkeypatch.setattr(at, "clone_repo_to_temp", clone)
    jid = _private_job(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    assert seen["token"] == TOKEN
    job = _job(db, jid)
    assert job.status == "failed" and job.error_code == "REPO_NOT_FOUND" and TOKEN not in (job.error_message or "")
    assert _token_keys(redis_conn) == [] and valkey_contains(redis_conn, TOKEN) == []


def test_a_public_job_reaches_the_clone_without_a_token_even_with_no_key(client, db, verified_user, monkeypatch):
    import workers.analysis_task as at
    seen = {}

    def clone(repo_url, branch=None, **kw):
        seen.update(kw)
        raise RuntimeError("Repository not found, or it is private (add a GitHub access token).")
    monkeypatch.setattr(at, "clone_repo_to_temp", clone)
    jid = _post(client, verified_user, token=None).json()["id"]
    monkeypatch.delenv("PVIZ_GITHUB_TOKEN_KEY", raising=False)
    at.run_full_analysis_job(jid, 0)
    assert seen.get("token") is None and _job(db, jid).error_code == "REPO_NOT_FOUND"


def test_an_expired_token_fails_the_job_cleanly_without_counting_it(client, db, redis_conn, verified_user, monkeypatch):
    import workers.analysis_task as at

    def clone(*a, **k):
        raise AssertionError("the clone must not run without the token")
    monkeypatch.setattr(at, "clone_repo_to_temp", clone)
    jid = _private_job(client, verified_user)
    redis_conn.delete(f"pviz:jobtoken:{jid}")                           # the token expired (the marker remains)
    at.run_full_analysis_job(jid, 0)
    job = _job(db, jid)
    assert job.status == "failed" and job.error_code == "TOKEN_EXPIRED" and "submit" in job.error_message.lower()
    assert _usage_state(db, jid) == "released"


def test_a_token_that_cannot_be_decrypted_fails_the_job_cleanly(client, db, verified_user, monkeypatch):
    import workers.analysis_task as at
    from cryptography.fernet import Fernet

    def clone(*a, **k):
        raise AssertionError("the clone must not run")
    monkeypatch.setattr(at, "clone_repo_to_temp", clone)
    jid = _private_job(client, verified_user)
    monkeypatch.setenv("PVIZ_GITHUB_TOKEN_KEY", Fernet.generate_key().decode())    # the key was replaced
    at.run_full_analysis_job(jid, 0)
    job = _job(db, jid)
    assert job.status == "failed" and job.error_code == "PRIVATE_ACCESS_UNAVAILABLE"
    assert _usage_state(db, jid) == "released"


def test_a_retry_keeps_the_token_and_the_end_of_the_job_removes_it(client, db, redis_conn, verified_user, monkeypatch):
    import workers.analysis_task as at

    tokens = []

    def clone(repo_url, branch=None, **kw):
        tokens.append(kw.get("token"))
        raise RuntimeError("Git clone failed: network unreachable")                  # -> CLONE_FAILED (retried)
    monkeypatch.setattr(at, "clone_repo_to_temp", clone)
    jid = _private_job(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    job = _job(db, jid)
    assert job.status == "queued" and job.retry_count == 1
    assert _token_keys(redis_conn) == [f"pviz:jobtoken:{jid}"]                      # the next attempt still needs it
    for attempt in (1, 2):                                                           # PVIZ_MAX_JOB_RETRIES=2
        at.run_full_analysis_job(jid, attempt)
    assert _job(db, jid).status == "failed" and _token_keys(redis_conn) == []
    assert tokens == [TOKEN, TOKEN, TOKEN]                                           # every attempt had it


# ------------------------------------------------------------------------------ git

def _config(env):
    return {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}


def test_the_token_reaches_git_only_as_a_host_scoped_header_in_its_environment():
    from services.git_safe import GITHUB_AUTH_KEY, hardened_env
    assert GITHUB_AUTH_KEY == "http.https://github.com/.extraheader"
    env = hardened_env(TOKEN)
    cfg = _config(env)
    header = cfg[GITHUB_AUTH_KEY]
    assert header.startswith("AUTHORIZATION: basic ")
    assert base64.b64decode(header.rsplit(" ", 1)[1]).decode() == f"x-access-token:{TOKEN}"
    assert cfg["http.followRedirects"] == "false" and cfg["protocol.https.allow"] == "always"
    assert all(TOKEN not in v for k, v in env.items() if not k.startswith("GIT_CONFIG_VALUE_"))
    assert GITHUB_AUTH_KEY not in _config(hardened_env())                              # no token, no header


def test_run_git_never_puts_the_token_in_the_command_line(monkeypatch):
    import services.git_safe as gs
    seen = {}

    class Proc:
        returncode = 0
        pid = 1

        def __init__(self, cmd, **kw):
            seen["cmd"], seen["env"], seen["cwd"] = cmd, kw["env"], kw.get("cwd")

        def communicate(self, timeout=None):
            return b"", b""
    monkeypatch.setattr(gs.subprocess, "Popen", Proc)
    gs.run_git(["ls-remote", "--", "https://github.com/octo-org/hello-world", "HEAD"], timeout=5, token=TOKEN)
    header = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    assert not any(TOKEN in a or header in a for a in seen["cmd"])
    assert gs.GITHUB_AUTH_KEY in _config(seen["env"])


@pytest.mark.parametrize("ref", [None, "0123456789abcdef0123"])
def test_clone_gives_the_token_to_every_network_call_and_to_no_argument(monkeypatch, ref):
    import services.repo_clone as rc
    calls = []

    class Result:
        stdout = b"ref: refs/heads/main\tHEAD\n"
        stderr = b""

    def fake_run_git(args, *, cwd=None, timeout, should_stop=None, token=None, watch=None, provider="github"):
        assert provider == "github"
        calls.append((list(args), token))
        return Result()
    monkeypatch.setattr(rc, "run_git", fake_run_git)
    d = rc.clone_repo_to_temp("https://github.com/octo-org/hello-world", ref, token=TOKEN)
    shutil.rmtree(d, ignore_errors=True)
    assert calls
    for args, token in calls:
        assert TOKEN not in " ".join(args)
        network = args[0] in ("ls-remote", "clone") or "fetch" in args
        assert (token == TOKEN) if network else (token is None), args
    # the token reached at least one network call, whichever way the ref was fetched (a clone, or for a commit hash an
    # empty repository that fetches only that commit)
    assert any(t == TOKEN and (a[0] in ("clone", "ls-remote") or "fetch" in a) for a, t in calls)
    assert any(a[0] == "clone" for a, _ in calls) or any("fetch" in a for a, _ in calls)


def test_a_malformed_token_is_refused_at_the_worker_boundary_too():
    import services.repo_clone as rc
    with pytest.raises(RuntimeError, match="Refusing to clone"):
        rc.clone_repo_to_temp("https://github.com/octo-org/hello-world", None, token="ghp_x@169.254.169.254/")


def test_failure_messages_name_the_cause_without_secrets():
    from services.repo_clone import _not_accessible
    from workers.analysis_task import _classify_clone_error
    from services.repo_providers import GITHUB
    assert "access token" in _not_accessible(GITHUB, None) and "read access" in _not_accessible(GITHUB, TOKEN)
    for tok in (None, TOKEN):
        msg = _not_accessible(GITHUB, tok)
        assert TOKEN not in msg and _classify_clone_error(RuntimeError(msg)).code == "REPO_NOT_FOUND"


def test_log_redaction_masks_the_token_the_header_and_the_key():
    import os
    from services.redaction import redact
    header = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    out = redact(f"fatal: {TOKEN} / AUTHORIZATION: basic {header} / key={os.environ['PVIZ_GITHUB_TOKEN_KEY']}")
    assert TOKEN not in out and header not in out and os.environ["PVIZ_GITHUB_TOKEN_KEY"] not in out


# ------------------------------------------------------------------------------ the store itself

@pytest.mark.parametrize("raw,want", [("", 4 * 3600), ("abc", 4 * 3600), ("5", 600), ("999999", 86400), ("3600", 3600)])
def test_token_lifetime_is_clamped(monkeypatch, raw, want):
    from services import job_secrets
    monkeypatch.setenv(job_secrets.TTL_ENV, raw)
    assert job_secrets._ttl() == want


def test_key_rotation_new_keys_encrypt_and_old_keys_still_decrypt(monkeypatch):
    from cryptography.fernet import Fernet
    from services.job_secrets import JobTokenUnavailable, KEY_ENV, discard_job_token, load_job_token, store_job_token
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    jid = uuid.uuid4()
    monkeypatch.setenv(KEY_ENV, old)
    store_job_token(jid, TOKEN)
    monkeypatch.setenv(KEY_ENV, f"{new},{old}")
    assert load_job_token(jid) == (TOKEN, True)
    monkeypatch.setenv(KEY_ENV, new)                                                  # the old key was retired
    with pytest.raises(JobTokenUnavailable):
        load_job_token(jid)
    discard_job_token(jid)
    assert load_job_token(jid) == (None, True)                                        # gone, but it had one
