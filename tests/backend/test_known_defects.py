# SPDX-License-Identifier: AGPL-3.0-only
"""Known defects from PVIZ-RELAUNCH-002 (assessment/PVIZ_RELAUNCH_002_ATTACK_PLAN.md).

Convention (see README.md):
  * test_current_*  (markers: current, known_defect) assert today's DEFECTIVE behaviour and pass now.
  * every other test (marker: known_defect, strict xfail) asserts the DESIRED behaviour; it xfails
    now and turns into a failing XPASS once the defect is fixed. Fixing AP-X means: delete its
    test_current_* tests and remove the xfail marker from its desired-behaviour tests.
"""
from __future__ import annotations

import uuid

import pytest
import jwt
from sqlalchemy import text

from helpers import (unverified_claims, FAKE_GITHUB_PAT, api_login, api_signup, give_password_in_db, bearer, job_payload, make_job, reset_token, user_id_for,
                     rq_fetch, unique_email, valkey_contains, verification_token)

pytestmark = pytest.mark.known_defect
current = pytest.mark.current


def defect(ap: str, why: str):
    return pytest.mark.xfail(strict=True, reason=f"KNOWN DEFECT {ap}: {why}")


# =========================================================================== AP-A02-01  FIXED in P2a
# Was: no backend route checked is_verified; CurrentUserResponse had id/email/plan only.
# Fixed by security.require_verified_user (PVIZ-RELAUNCH-004); the former strict-xfail tests below
# now run as ordinary regression tests. Full coverage: test_p2a_verified.py.

@pytest.fixture
def unverified_completed_job(db, unverified_user):
    return make_job(db, unverified_user.id, status="completed",
                    artifact_path=f"artifacts/{unverified_user.id}/bundle.json")


def test_unverified_user_cannot_create_job(client, db, unverified_user):
    from s0.models import Job
    r = client.post("/jobs/github", json=job_payload(), headers=unverified_user.headers)
    assert r.status_code == 403 and r.json()["error"] == "email_unverified"
    assert db.query(Job).count() == 0


def test_unverified_user_cannot_create_slice(client, unverified_user, unverified_completed_job):
    r = client.post("/api/slices", json={"bundleJobId": str(unverified_completed_job.id), "mode": "nodes",
                                         "slices": ["node-summary"]}, headers=unverified_user.headers)
    assert r.status_code == 403


def test_unverified_user_cannot_get_artifact_links(client, unverified_user, unverified_completed_job):
    r = client.get(f"/jobs/{unverified_completed_job.id}/artifact-links", headers=unverified_user.headers)
    assert r.status_code == 403


def test_me_reports_is_verified(client, unverified_user, verified_user):
    assert client.get("/auth/me", headers=unverified_user.headers).json().get("is_verified") is False
    assert client.get("/auth/me", headers=verified_user.headers).json().get("is_verified") is True


# =========================================================================== AP-A02-02  FIXED in P2a
# Was: /estimate/github ran git on any http(s) URL; validate_repo_url_or_raise kept userinfo + port.
# Fixed by the shared boundary services/repo_validation.py + services/git_safe.py (PVIZ-RELAUNCH-004);
# S2 removed /estimate/github and every git call from the API. Full coverage: test_p2a_repo_security.py.

EVIL_REPOS = [
    "https://evil.example.com/owner/repo",
    "http://169.254.169.254/latest/meta-data",
    "http://github.com/owner/repo",
    "https://127.0.0.1/owner/repo",
]


@pytest.mark.parametrize("repo", EVIL_REPOS + ["https://user:pw@github.com/o/r", "https://github.com:8443/o/r"])
def test_job_rejects_non_github_userinfo_and_port(client, db, verified_user, repo):
    from s0.models import Job
    r = client.post("/jobs/github", json=job_payload(repo), headers=verified_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "invalid_repository"
    assert db.query(Job).count() == 0


def test_estimate_route_is_gone(client, verified_user):
    r = client.post("/estimate/github", json={"repo_spec": {"repo": "o/r"}}, headers=verified_user.headers)
    assert r.status_code == 404


# =========================================================================== AP-A02-03  FIXED (removed in S2)
# Was: repo_scan joined Path(tmpdir) / subpath with no containment check; P2a added containment.
# S2 (D-03) removed the field and the API-side scan entirely.

@pytest.mark.parametrize("sub", ["/etc", "../../etc", "a/../../b", "docs"])
def test_api_refuses_any_subpath(client, db, verified_user, sub):
    from s0.models import Job
    r = client.post("/jobs/github", json=job_payload(subpath=sub), headers=verified_user.headers)
    assert r.status_code == 422 and any(e["loc"] == ["body", "subpath"] for e in r.json()["detail"])
    assert db.query(Job).count() == 0


def test_api_side_scan_is_gone():
    import services.repo_scan as rs
    assert not hasattr(rs, "shallow_clone_and_measure") and not hasattr(rs, "_contained_scan_root")


# =========================================================================== AP-A02-04  FIXED in P2a
# Was: default PVIZ_RATE_LIMIT_CLIENT_IP=xff-first; client_ip() returned the client-chosen hops[0].
# Fixed: X-Forwarded-For is believed only from a trusted proxy peer (PVIZ_TRUSTED_PROXY_CIDRS) and the
# default is xff-last (PVIZ-RELAUNCH-004). Full coverage: test_rate_limits.py, tests/edge (Caddy).
# Model: the edge proxy APPENDS the real client address (10.9.8.7); the client controls the first entry.

def _xff(i):
    return {"X-Forwarded-For": f"198.51.100.{i}, 10.9.8.7"}


def test_rotating_xff_does_not_evade_signup_limit(client):
    codes = [api_signup(client, unique_email("xff"), headers=_xff(i)).status_code for i in range(4)]
    assert codes == [202, 202, 202, 429]


# =========================================================================== AP-A02-05  FIXED in P2a (minimal)
# Was: _find_or_create_oauth_user signed the OAuth user into ANY existing account with that e-mail,
# including an unverified password account (pre-registration hijack). Fixed (PVIZ-RELAUNCH-004): an
# unverified account is taken over with its password neutralized and all sessions revoked. The
# S2 matches on user_identities (provider, subject) first. Full coverage: test_p2a_oauth_session.py
# and test_auth.py.

class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def _fake_github(email):
    class FakeHttpx:
        calls = []

        @staticmethod
        def post(url, **kw):
            FakeHttpx.calls.append(("post", url))
            assert url == "https://github.com/login/oauth/access_token"
            return _Resp({"access_token": "gho_test_only_not_a_token"})

        @staticmethod
        def get(url, **kw):
            FakeHttpx.calls.append(("get", url))
            if url == "https://api.github.com/user":
                return _Resp({"id": 31337, "login": "victim"})
            assert url == "https://api.github.com/user/emails"
            return _Resp([{"email": email, "primary": True, "verified": True}])
    return FakeHttpx


@pytest.fixture
def hijack(client, monkeypatch):
    """Attacker pre-registers the victim's e-mail (unverified); victim then signs in with GitHub."""
    import api.auth
    victim = unique_email("victim")
    attacker_pw = "attacker-Passw0rd"
    signup = api_signup(client, victim)
    give_password_in_db(victim, attacker_pw)        # accounts made before the password moved to verification carried one
    signup_id = user_id_for(victim)
    assert signup.status_code == 202
    attacker_token = api_login(client, victim, attacker_pw).json()["access_token"]
    fake = _fake_github(victim)
    monkeypatch.setattr(api.auth, "httpx", fake)
    r = client.get("/auth/github/callback", params={"code": "c0de", "state": "st4te"},
                   headers={"Cookie": "oauth_state=st4te"})
    assert r.status_code == 200, r.text
    assert [c[0] for c in fake.calls] == ["post", "get", "get"]
    return {"email": victim, "attacker_pw": attacker_pw, "attacker_token": attacker_token,
            "pre_id": signup_id, "oauth_token": r.json()["access_token"]}


def test_oauth_does_not_hand_unverified_account_to_preregistering_attacker(client, hijack):
    oauth_sub = unverified_claims(hijack["oauth_token"])["sub"]
    me = client.get("/auth/me", headers=bearer(hijack["attacker_token"]))
    assert me.status_code == 401 or me.json()["id"] != oauth_sub
    r = api_login(client, hijack["email"], hijack["attacker_pw"])
    assert r.status_code == 401 or unverified_claims(r.json()["access_token"])["sub"] != oauth_sub


# =========================================================================== AP-A02-06  FIXED in S2
# Was: plaintext users.verification_token / reset_token. S0 stores only SHA-256 digests
# (s0/account_tokens.py) and the API uses it; the strict-xfail markers are removed because these
# assertions now pass against the S0 schema through the real API.

def _users_row_text(db, email) -> str:
    db.expire_all()
    row = db.execute(text("select row_to_json(u)::text from users u where email = :e"), {"e": email}).scalar_one()
    return row


def test_verification_token_not_stored_in_plaintext(client, db):
    email = unique_email("hash-v")
    api_signup(client, email)
    assert verification_token(email) not in _users_row_text(db, email)


def test_reset_token_not_stored_in_plaintext(client, db):
    email = unique_email("hash-r")
    api_signup(client, email)
    client.post("/auth/forgot-password", json={"email": email})
    assert reset_token(email) not in _users_row_text(db, email)


# =========================================================================== AP-A02-07  FIXED
# Was: jobs_queue enqueued (job_id, github_token) -> plaintext token in Valkey. Private repositories are
# supported again with the credential handled properly: the RQ arguments are (job_id, attempt) and the token
# is held encrypted and short-lived (services/job_secrets.py; tests/backend/test_private_repos.py).

def test_github_token_never_reaches_valkey_in_plaintext(client, db, redis_conn, verified_user):
    r = client.post("/jobs/github", json=job_payload(github_token=FAKE_GITHUB_PAT), headers=verified_user.headers)
    assert r.status_code == 201, r.text
    job_id = r.json()["id"]
    assert rq_fetch(f"pviz-analysis-{job_id}-0").args == (job_id, 0)
    assert valkey_contains(redis_conn, FAKE_GITHUB_PAT) == []


def test_github_token_not_stored_in_valkey(client, redis_conn, verified_user):
    r = client.post("/jobs/github", json=job_payload(), headers=verified_user.headers)
    assert r.status_code == 201
    job_id = r.json()["id"]
    assert rq_fetch(f"pviz-analysis-{job_id}-0").args == (job_id, 0)
    assert valkey_contains(redis_conn, "ghp_") == [] and valkey_contains(redis_conn, "github_pat_") == []


# =========================================================================== AP-A02-11  FIXED in P2a
# Was: FastAPI(title="PViz SaaS") kept the default docs_url / redoc_url / openapi_url. Fixed: off unless
# PVIZ_API_DOCS_ENABLED=1 (PVIZ-RELAUNCH-004) and blocked at the edge (deploy/caddy/api_edge.caddy).

DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]


@pytest.mark.parametrize("path", DOC_PATHS)
def test_api_docs_not_served(client, path):
    assert client.get(path).status_code == 404
