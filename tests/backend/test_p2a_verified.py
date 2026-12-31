# SPDX-License-Identifier: AGPL-3.0-only
"""P2a / AP-A02-01: verified-account enforcement (security.require_verified_user).

Resource routes answer 403 to an authenticated user whose users.is_verified is false. The database
row is the authority (not the JWT claim). Unverified users keep the account/auth surface they need to
finish verification. A route-introspection test makes the gate default-deny for future routes.
"""
from __future__ import annotations

import uuid

import pytest
import jwt

from helpers import bearer, job_payload, make_job, verification_token, unverified_claims, api_routes, api_verify

pytestmark = pytest.mark.current

UNVERIFIED_DETAIL = "Email address not verified. Verify your email to use this feature."

# Every operation that requires a verified account (method, path template). The admin routes are
# here too: require_admin builds on require_verified_user.
VERIFIED_ROUTES = {
    ("POST", "/jobs/github"),
    ("POST", "/jobs/repo"),
    ("GET", "/jobs"),
    ("GET", "/jobs/{job_id}"),
    ("POST", "/jobs/{job_id}/cancel"),
    ("GET", "/jobs/{job_id}/artifact-links"),
    ("GET", "/jobs/{job_id}/slices"),
    ("POST", "/api/slices"),
    ("GET", "/api/slices/capabilities"),
    ("GET", "/api/slices/{slice_job_id}"),
    ("GET", "/usage"),
    ("GET", "/admin/users"), ("GET", "/admin/users/{user_id}"),
    ("POST", "/admin/users/{user_id}/suspend"), ("POST", "/admin/users/{user_id}/unsuspend"),
    ("PUT", "/admin/users/{user_id}/usage-override"), ("DELETE", "/admin/users/{user_id}/usage-override"),
    ("GET", "/admin/flags"), ("PUT", "/admin/flags/{key}"), ("GET", "/admin/usage"),
}

# Operations deliberately NOT gated, with the reason. Any new route must be added to one of the sets.
NOT_GATED = {
    # public / anonymous
    ("GET", "/"): "public", ("GET", "/health"): "probe", ("GET", "/health/live"): "probe",
    ("GET", "/health/ready"): "probe", ("GET", "/live"): "probe", ("GET", "/ready"): "probe",
    ("POST", "/api/contact"): "public",
    # auth flows an unverified (or anonymous) user needs
    ("POST", "/auth/signup"): "auth", ("POST", "/auth/login"): "auth", ("POST", "/auth/token"): "auth",
    ("GET", "/auth/challenge"): "auth",
    ("GET", "/auth/github"): "auth", ("GET", "/auth/github/callback"): "auth",
    ("GET", "/auth/google"): "auth", ("GET", "/auth/google/callback"): "auth",
    ("POST", "/auth/verify"): "auth", ("POST", "/auth/forgot-password"): "auth",
    ("POST", "/auth/reset-password"): "auth",
    # authenticated, verification not required (account state, finishing verification)
    ("GET", "/auth/me"): "account", ("POST", "/auth/logout"): "account",
    ("POST", "/auth/verify/resend"): "account", ("POST", "/auth/change-password"): "account",
}


def _calls(dependant):
    yield dependant.call
    for d in dependant.dependencies:
        yield from _calls(d)


def _ops(app):
    for route in api_routes(app):
        for m in route.methods:
            yield (m, route.path), route


# ---------------------------------------------------------------------------------------- introspection

def test_route_introspection_verified_gate_is_default_deny(app):
    """Every operation either depends on require_verified_user or is on the explicit NOT_GATED list."""
    from security import require_verified_user
    gated, ungated = set(), set()
    for op, route in _ops(app):
        (gated if require_verified_user in set(_calls(route.dependant)) else ungated).add(op)
    assert gated == VERIFIED_ROUTES
    assert ungated == set(NOT_GATED)


def test_verified_gate_runs_before_per_user_limiters(app):
    """Unverified submissions are refused before they can consume the per-user job/slice budgets."""
    from security import require_verified_user
    ops = dict(_ops(app))
    for op in [("POST", "/jobs/github"), ("POST", "/api/slices")]:
        assert ops[op].dependant.dependencies[0].call is require_verified_user, op


# ---------------------------------------------------------------------------------------- behaviour

@pytest.fixture
def own_completed_job(db, unverified_user):
    return make_job(db, unverified_user.id, status="completed",
                    artifact_path=f"artifacts/{unverified_user.id}/bundle.json")


def _request_for(op, job_id):
    method, path = op
    path = (path.replace("{job_id}", str(job_id)).replace("{slice_job_id}", str(uuid.uuid4()))
                .replace("{user_id}", str(uuid.uuid4())).replace("{key}", "submissions_enabled"))
    body = {
        "/jobs/github": job_payload(),
        "/api/slices": {"bundleJobId": str(job_id), "mode": "nodes", "slices": ["node-summary"]},
        "/admin/users/{user_id}/suspend": {"reason": "x"},
        "/admin/users/{user_id}/usage-override": {"max_sloc": 1},
        "/admin/flags/{key}": {"value": False},
    }.get(op[1])
    return method, path, body


@pytest.mark.parametrize("op", sorted(VERIFIED_ROUTES), ids=lambda o: f"{o[0]} {o[1]}")
def test_unverified_user_gets_403_on_every_gated_route(client, db, redis_conn, unverified_user,
                                                       own_completed_job, op):
    from s0.models import Job, SliceJob, SystemFlag
    jobs_before = db.query(Job).count()
    method, path, body = _request_for(op, own_completed_job.id)
    r = client.request(method, path, json=body, headers=unverified_user.headers)
    assert r.status_code == 403, (op, r.text)
    assert r.json() == {"detail": UNVERIFIED_DETAIL, "error": "email_unverified"}
    assert r.headers["X-PViz-Error"] == "email_unverified"
    # No side effects: no rows, no flag change, no per-user limiter consumption.
    db.expire_all()
    assert db.query(Job).count() == jobs_before
    assert db.query(SliceJob).filter(SliceJob.user_id == own_completed_job.user_id).count() == 0
    assert db.get(SystemFlag, "submissions_enabled").value is True
    assert redis_conn.keys(f"*user:*:{unverified_user.id}*") == []


@pytest.mark.parametrize("method,path", [("GET", "/auth/me"), ("POST", "/auth/verify/resend"), ("POST", "/auth/logout")])
def test_unverified_user_keeps_account_surface(client, unverified_user, method, path):
    assert client.request(method, path, headers=unverified_user.headers).status_code == 200


def test_unauthenticated_is_still_401_not_403(client):
    for method, path in [("POST", "/jobs/github"), ("GET", "/jobs"), ("POST", "/api/slices")]:
        assert client.request(method, path, json={}).status_code == 401


def test_verified_user_retains_access(client, db, verified_user):
    r = client.post("/jobs/github", json=job_payload(), headers=verified_user.headers)
    assert r.status_code == 201
    jid = r.json()["id"]
    assert client.get(f"/jobs/{jid}", headers=verified_user.headers).status_code == 200
    assert client.get("/jobs", headers=verified_user.headers).status_code == 200
    assert client.get("/usage", headers=verified_user.headers).status_code == 200
    assert client.get("/api/slices/capabilities", headers=verified_user.headers).status_code == 200
    assert client.post("/auth/mcp-token", headers=verified_user.headers).status_code == 404     # MCP retired


def test_database_is_the_authority_not_the_token_claim(client, db, verified_user):
    """A token that claims is_verified=true is refused once the row says otherwise (and vice versa below)."""
    from s0.models import User
    assert unverified_claims(verified_user.token)["is_verified"] is True
    u = db.get(User, uuid.UUID(verified_user.id))
    u.is_verified, u.verified_at = False, None
    db.commit()
    r = client.post("/jobs/github", json=job_payload(), headers=verified_user.headers)
    assert r.status_code == 403


def test_mcp_tokens_are_refused(client, verified_user):
    """AP-A07-01: the MCP integration is retired; a token with typ=mcp is never a session."""
    from security import SECRET_KEY
    mcp = jwt.encode({**unverified_claims(verified_user.token), "typ": "mcp"}, SECRET_KEY, algorithm="HS256")
    assert client.get("/jobs", headers=bearer(mcp)).status_code == 401


# ---------------------------------------------------------------------------------------- verify flow

def _set_cookie_token(resp) -> str | None:
    for v in resp.headers.get_list("set-cookie"):
        if v.startswith("pviz_auth=") and not v.startswith("pviz_auth=;") and 'pviz_auth=""' not in v:
            return v.split(";", 1)[0].split("=", 1)[1]
    return None


def test_verification_then_resource_request_without_second_login(client, unverified_user):
    stale = unverified_user.token
    assert unverified_claims(stale)["is_verified"] is False
    assert client.post("/jobs/github", json=job_payload(), headers=bearer(stale)).status_code == 403
    v = api_verify(client, unverified_user.email)
    assert v.status_code == 200
    # Verifying sets the password, which ends every earlier session; the response carries the new one, whose claim is
    # current and which works at once, with no second login.
    assert client.post("/jobs/github", json=job_payload(), headers=bearer(stale)).status_code == 401
    fresh = _set_cookie_token(v)
    assert fresh is not None and unverified_claims(fresh)["is_verified"] is True
    r = client.post("/jobs/github", json=job_payload(), headers=bearer(fresh))
    assert r.status_code == 201, r.text


def test_verify_signs_the_verifying_browser_in(client, unverified_user):
    v = api_verify(client, unverified_user.email)
    assert v.status_code == 200
    new = _set_cookie_token(v)
    assert new is not None
    claims = unverified_claims(new)
    assert claims["sub"] == unverified_user.id and claims["is_verified"] is True


def test_verify_signs_in_the_verified_account_never_another(client, unverified_user, other_user):
    """The link plus the chosen password prove the mailbox, so the verifying browser is signed in as the account that
    was verified, whatever session it already held (another user's cookie is replaced, never extended to it)."""
    v = client.post("/auth/verify", json={"token": verification_token(unverified_user.email), "password": "chosen-pass-1"},
                    headers={"Cookie": f"pviz_auth={other_user.token}"})
    assert v.status_code == 200
    assert unverified_claims(_set_cookie_token(v))["sub"] == unverified_user.id != other_user.id


def test_verify_without_a_valid_password_or_link_sets_no_cookie(client, unverified_user):
    assert _set_cookie_token(client.post("/auth/verify", json={"token": verification_token(unverified_user.email)})) is None
    assert _set_cookie_token(api_verify(client, unverified_user.email, token="A" * 43)) is None


def test_me_refreshes_a_stale_cookie_claim(client, unverified_user):
    """Verified in another browser: this browser's cookie still claims is_verified=false. /auth/me
    returns the database value and re-issues the cookie, so the frontend gate stops redirecting."""
    from datetime import datetime, timezone
    from db import SessionLocal
    from s0.models import User
    with SessionLocal() as s:        # as if verified elsewhere without ending sessions (e.g. through GitHub or Google)
        u = s.get(User, uuid.UUID(unverified_user.id))
        u.is_verified, u.verified_at = True, datetime.now(timezone.utc)
        s.commit()
    r = client.get("/auth/me", headers={"Cookie": f"pviz_auth={unverified_user.token}"})
    assert r.status_code == 200 and r.json()["is_verified"] is True
    new = _set_cookie_token(r)
    assert new is not None and unverified_claims(new)["is_verified"] is True
    # Current cookie or bearer auth: no re-issue.
    assert _set_cookie_token(client.get("/auth/me", headers={"Cookie": f"pviz_auth={new}"})) is None
    assert _set_cookie_token(client.get("/auth/me", headers=bearer(unverified_user.token))) is None
