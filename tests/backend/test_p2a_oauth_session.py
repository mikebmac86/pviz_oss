# SPDX-License-Identifier: AGPL-3.0-only
"""P2a / AP-A02-05 (OAuth account linking, minimal) and AP-A02-10 (session cookie, Origin/Referer check).

OAuth providers are replaced by in-process fakes (no network). Origin values are examples; the
allowed frontend origin in the test environment is PVIZ_APP_FRONT_URL=http://frontend.test.
"""
from __future__ import annotations

import logging
import uuid

import pytest
import jwt

from helpers import PASSWORD, api_login, api_signup, api_verify, give_password_in_db, bearer, unique_email, user_id_for, verification_token, unverified_claims

pytestmark = pytest.mark.current

FRONT = "http://frontend.test"
EVIL = "https://evil.example"


class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def _fake_provider(*, github_emails=None, google_userinfo=None):
    """GitHub: /user gives the stable id (derived here from the account's first e-mail);
    Google: userinfo carries its own "id"."""
    first = github_emails[0].get("email") if isinstance(github_emails, list) and github_emails else None

    class Fake:
        calls = []

        @staticmethod
        def post(url, **kw):
            Fake.calls.append(("post", url))
            return _Resp({"access_token": "provider_token_test_only"})

        @staticmethod
        def get(url, **kw):
            Fake.calls.append(("get", url))
            if url == "https://api.github.com/user":
                return _Resp({"id": abs(hash(first)) % 10**9 if first else None})
            if url == "https://api.github.com/user/emails":
                return _Resp(github_emails)
            assert url == "https://www.googleapis.com/oauth2/v2/userinfo"
            return _Resp(google_userinfo)
    return Fake


def _callback(client, monkeypatch, provider, **fake):
    import api.auth
    monkeypatch.setattr(api.auth, "httpx", _fake_provider(**fake))
    return client.get(f"/auth/{provider}/callback", params={"code": "c0de", "state": "st4te"},
                      headers={"Cookie": "oauth_state=st4te"})


def _gh(email, *, primary=True, verified=True):
    return {"github_emails": [{"email": email, "primary": primary, "verified": verified}]}


def _google(email, verified=True):
    return {"google_userinfo": {"id": f"g-{email}", "email": email, "verified_email": verified}}


def _sub(resp):
    return unverified_claims(resp.json()["access_token"])["sub"]


# ------------------------------------------------------------------------------------------- OAuth

@pytest.mark.parametrize("provider", ["github", "google"])
def test_preregistered_unverified_account_is_taken_over_safely(client, db, monkeypatch, caplog, provider):
    from s0.models import User
    victim = unique_email("victim")
    pre = api_signup(client, victim)
    give_password_in_db(victim, "attacker-Passw0rd")   # an account made before the password moved to verification
    pre_id = user_id_for(victim)
    assert pre.status_code == 202
    attacker_token = api_login(client, victim, "attacker-Passw0rd").json()["access_token"]
    pending_link = verification_token(victim)
    client.post("/auth/forgot-password", json={"email": victim})

    with caplog.at_level(logging.WARNING, logger="api.auth"):
        r = _callback(client, monkeypatch, provider, **(_gh(victim) if provider == "github" else _google(victim)))
    assert r.status_code == 200, r.text
    assert _sub(r) == pre_id                                 # the e-mail's owner gets the account

    db.expire_all()
    u = db.get(User, uuid.UUID(pre_id))
    assert u.is_verified is True and u.token_version == 2
    assert u.verification_token_hash is None and u.reset_token_hash is None and u.reset_expires_at is None
    assert u.password_hash is None
    # Whoever pre-registered keeps nothing: old session, password and pending links are dead.
    assert client.get("/auth/me", headers=bearer(attacker_token)).status_code == 401
    assert api_login(client, victim, "attacker-Passw0rd").status_code == 401
    v = api_verify(client, victim, token=pending_link)
    assert v.status_code == 400 and v.json()["error"] == "verification_token_invalid"
    # The owner's new session works and is verified.
    me = client.get("/auth/me", headers=bearer(r.json()["access_token"]))
    assert me.status_code == 200 and me.json()["is_verified"] is True
    assert any("oauth_takeover_of_unverified_account" in m and provider in m for m in caplog.messages)


def test_verified_provider_email_creates_verified_account(client, db, monkeypatch):
    from s0.models import User
    email = unique_email("newoauth")
    r = _callback(client, monkeypatch, "github", **_gh(email))
    assert r.status_code == 200
    u = db.query(User).filter(User.email == email).one()
    assert u.is_verified is True and str(u.id) == _sub(r)


@pytest.mark.parametrize("provider,fake", [
    ("github", {"github_emails": [{"email": "x@example.com", "primary": True, "verified": False}]}),
    ("github", {"github_emails": [{"email": "x@example.com", "primary": False, "verified": True}]}),
    ("github", {"github_emails": [{"email": "x@example.com", "primary": True, "verified": "true"}]}),
    ("github", {"github_emails": {"message": "Bad credentials"}}),
    ("google", {"google_userinfo": {"email": "x@example.com", "verified_email": False}}),
    ("google", {"google_userinfo": {"email": "x@example.com", "verified_email": "true"}}),
    ("google", {"google_userinfo": {"email": "x@example.com"}}),
])
def test_unverified_provider_email_claims_are_refused(client, db, monkeypatch, provider, fake):
    from s0.models import User
    victim_email = "x@example.com"
    r = _callback(client, monkeypatch, provider, **fake)
    assert r.status_code == 400
    assert db.query(User).filter(User.email == victim_email).count() == 0


def test_unverified_claim_never_touches_existing_unverified_account(client, db, monkeypatch):
    from s0.models import User
    email = unique_email("victim")
    pre = api_signup(client, email)
    give_password_in_db(email, "attacker-Passw0rd")
    pre_id = user_id_for(email)
    r = _callback(client, monkeypatch, "github", **_gh(email, verified=False))
    assert r.status_code == 400
    db.expire_all()
    u = db.get(User, uuid.UUID(pre_id))
    assert u.is_verified is False and u.token_version == 1
    assert api_login(client, email, "attacker-Passw0rd").status_code == 200


def test_returning_oauth_user_keeps_sessions(client, db, monkeypatch):
    email = unique_email("returning")
    first = _callback(client, monkeypatch, "google", **_google(email))
    second = _callback(client, monkeypatch, "google", **_google(email))
    assert _sub(first) == _sub(second)
    assert client.get("/auth/me", headers=bearer(first.json()["access_token"])).status_code == 200


def test_existing_verified_password_account_is_linked_unchanged(client, db, monkeypatch, verified_user):
    r = _callback(client, monkeypatch, "github", **_gh(verified_user.email))
    assert r.status_code == 200 and _sub(r) == verified_user.id
    # The owner's password and existing sessions are untouched.
    assert api_login(client, verified_user.email, PASSWORD).status_code == 200
    assert client.get("/auth/me", headers=verified_user.headers).status_code == 200


# ------------------------------------------------------------------------------------- cookies

def _cookie(resp, name):
    found = [c for c in resp.headers.get_list("set-cookie") if c.startswith(f"{name}=")]
    assert len(found) == 1, found
    return [a.strip().lower() for a in found[0].split(";")]


def test_session_cookie_lifetime_equals_jwt_lifetime(client):
    email = unique_email("cookie")
    api_signup(client, email)
    give_password_in_db(email)
    r = api_login(client, email)
    attrs = _cookie(r, "pviz_auth")
    claims = unverified_claims(r.json()["access_token"])
    assert f"max-age={claims['exp'] - claims['iat']}" in attrs and "max-age=3600" in attrs
    assert {"httponly", "secure", "samesite=lax", "path=/", "domain=.pvizgenerator.com"} <= set(attrs)


def test_cookie_domain_is_configurable(client, monkeypatch):
    import api.auth
    from settings import Settings
    monkeypatch.setenv("PVIZ_COOKIE_DOMAIN", "")
    assert Settings().pviz_cookie_domain == ""
    monkeypatch.setenv("PVIZ_COOKIE_DOMAIN", ".staging.example")
    assert Settings().pviz_cookie_domain == ".staging.example"

    monkeypatch.setattr(api.auth, "COOKIE_DOMAIN", None)          # PVIZ_COOKIE_DOMAIN="" (local)
    email = unique_email("cookie")
    api_signup(client, email)
    give_password_in_db(email)
    attrs = _cookie(api_login(client, email), "pviz_auth")
    assert not any(a.startswith("domain=") for a in attrs)
    assert {"httponly", "secure", "samesite=lax", "max-age=3600"} <= set(attrs)
    st = _cookie(client.get("/auth/github"), "oauth_state")
    assert not any(a.startswith("domain=") for a in st) and "max-age=600" in st


def test_logout_and_oauth_state_cookies_use_the_configured_domain(client, verified_user):
    attrs = _cookie(client.post("/auth/logout", headers=verified_user.headers), "pviz_auth")
    assert "domain=.pvizgenerator.com" in attrs
    assert "domain=.pvizgenerator.com" in _cookie(client.get("/auth/google"), "oauth_state")


# ---------------------------------------------------------------------------- Origin / Referer

def _session(client, user):
    return {"Cookie": f"pviz_auth={user.token}"}


@pytest.mark.parametrize("hdrs", [{"Origin": EVIL}, {"Origin": "null"}, {"Referer": f"{EVIL}/page"},
                                  {"Origin": "http://frontend.test.evil.example"},
                                  {"Origin": "https://frontend.test"}])
def test_cross_site_cookie_post_is_refused(client, db, verified_user, hdrs):
    from s0.models import User
    before = db.get(User, uuid.UUID(verified_user.id)).token_version
    r = client.post("/auth/logout", headers={**_session(client, verified_user), **hdrs})
    assert r.status_code == 403 and r.json() == {"detail": "Cross-site request refused.", "error": "cross_site_request"}
    db.expire_all()
    assert db.get(User, uuid.UUID(verified_user.id)).token_version == before      # nothing happened


@pytest.mark.parametrize("hdrs", [{"Origin": FRONT}, {"Referer": f"{FRONT}/dashboard"},
                                  {"Origin": "https://pvizgenerator.com"}, {}])
def test_same_site_or_non_browser_cookie_post_is_allowed(client, verified_user, hdrs):
    r = client.post("/auth/logout", headers={**_session(client, verified_user), **hdrs})
    assert r.status_code == 200


def test_login_csrf_is_refused(client):
    email = unique_email("lcsrf")
    api_signup(client, email)
    give_password_in_db(email)
    r = api_login(client, email, headers={"Origin": EVIL})
    assert r.status_code == 403
    assert not [c for c in r.headers.get_list("set-cookie") if c.startswith("pviz_auth=")]
    assert api_login(client, email, headers={"Origin": FRONT}).status_code == 200


def test_safe_methods_and_preflight_are_not_affected(client, verified_user):
    assert client.get("/auth/me", headers={**_session(client, verified_user), "Origin": EVIL}).status_code == 200
    r = client.options("/auth/logout", headers={"Origin": FRONT, "Access-Control-Request-Method": "POST"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == FRONT


def test_no_endpoint_is_exempt_from_the_origin_check(client):
    """S2 removed the server-to-server endpoints (Stripe webhook, internal LLM report) and their
    exemption: a cross-site POST to those paths is refused like any other."""
    import services.origin_check as oc
    assert not hasattr(oc, "EXEMPT_PATHS")
    for path in ("/internal/llm-report", "/billing/stripe-webhook"):
        assert client.post(path, json={}, headers={"Origin": EVIL}).status_code == 403
        assert client.post(path, json={}).status_code == 404


def test_legitimate_verify_flow_from_frontend(client, unverified_user):
    v = client.post("/auth/verify", json={"token": verification_token(unverified_user.email), "password": PASSWORD},
                    headers={"Origin": FRONT})
    assert v.status_code == 200
    assert "pviz_auth" in v.headers.get("set-cookie", "")


def test_oauth_callback_is_a_get_and_unaffected(client, monkeypatch):
    import api.auth
    monkeypatch.setattr(api.auth, "httpx", _fake_provider(**_gh(unique_email("cb"))))
    r = client.get("/auth/github/callback", params={"code": "c", "state": "s"},
                   headers={"Cookie": "oauth_state=s", "Origin": EVIL, "Referer": "https://github.com/"})
    assert r.status_code == 200


def test_cors_allowlist_is_the_origin_allowlist():
    from services import origin_check
    assert origin_check.ALLOWED_ORIGINS == ("http://localhost:3000", "http://127.0.0.1:3000",
                                            "https://pvizgenerator.com", "https://api.pvizgenerator.com",
                                            "http://frontend.test")
