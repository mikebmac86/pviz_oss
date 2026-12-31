# SPDX-License-Identifier: AGPL-3.0-only
"""Authentication on S0 (s0.identity, s0.account_tokens) through the real API: signup and its
uniqueness, verification (hashed, single use, resend), login (cookie + bearer), /auth/token,
/auth/me, logout (revokes every session), password reset and change, session expiry and
revocation, suspension, and OAuth identities (provider, subject). All against a freshly
migrated PostgreSQL 16."""
from __future__ import annotations

import hashlib
import base64
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import jwt
from sqlalchemy import text

from helpers import (unverified_claims, PASSWORD, api_login, api_signup, api_verify, give_password_in_db, bearer, emails_to, make_db_user, reset_token, unique_email,
                     verification_token)

pytestmark = pytest.mark.current


def _user_row(db, email):
    from s0.models import User
    from s0.normalization import normalize_email
    db.expire_all()
    return db.query(User).filter(User.email_normalized == normalize_email(email)).one()


def _concurrently(fn, n):
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        barrier.wait()
        out[i] = fn(i)
    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    return out


# --------------------------------------------------------------------------- signup

def test_signup_creates_unverified_user_and_mails_a_hashed_single_use_link(client, db):
    email = unique_email("signup")
    r = api_signup(client, email)
    assert r.status_code == 202, r.text
    # P6b: the answer carries no account details (the same answer as for a registered address).
    assert r.json() == {"status": "ok", "message": "Check your email to finish creating your account."}
    u = _user_row(db, email)
    assert u.is_verified is False and u.is_admin is False
    token = verification_token(email)
    raw = base64.urlsafe_b64decode(token + "=")
    assert bytes(u.verification_token_hash) == hashlib.sha256(raw).digest()   # only the digest is stored
    assert u.verification_expires_at - datetime.now(timezone.utc) > timedelta(hours=23, minutes=59)
    assert u.password_hash is None                          # the password is chosen when the link is redeemed
    assert u.signup_ip_prefix is None                       # TestClient peer "testclient" is not an IP


def test_signup_ignores_a_password_sent_with_it(client, db):
    """A client built before the change still sends one: it must not become the account's password."""
    email = unique_email("oldclient")
    r = client.post("/auth/signup", json={"email": email, "password": "typed-by-someone-else-1"})
    assert r.status_code == 202
    assert _user_row(db, email).password_hash is None
    assert api_login(client, email, "typed-by-someone-else-1").status_code == 401


def test_signup_stores_only_the_ip_prefix(client, db):
    email = unique_email("ip")
    r = client.post("/auth/signup", json={"email": email},
                    headers={"X-Test-Peer": "203.0.113.77"})
    assert r.status_code == 202
    assert str(_user_row(db, email).signup_ip_prefix) == "203.0.113.0/24"


@pytest.mark.parametrize("second", ["{local}@{domain}", "{LOCAL}@{DOMAIN}"])
def test_duplicate_signup_creates_nothing_and_reveals_nothing(client, db, second):
    """P6b (was 409 email_taken, which told anyone whether an address is registered): the same
    202 answer, no second account, and the address's owner is told by e-mail instead."""
    email = unique_email("dup")
    local, domain = email.split("@")
    first = api_signup(client, email)
    assert first.status_code == 202
    assert api_verify(client, email).status_code == 200      # a verified account: the owner is told it exists
    r = api_signup(client, second.format(local=local, domain=domain, LOCAL=local.upper(), DOMAIN=domain.upper()))
    assert (r.status_code, r.json()) == (first.status_code, first.json())
    assert db.execute(text("SELECT count(*) FROM users WHERE email_normalized = :e"), {"e": email.lower()}).scalar() == 1
    assert any("already exists" in m for m in emails_to(email))


def test_duplicate_gmail_spellings_are_one_account(client, db):
    assert api_signup(client, "first.last+one@gmail.com").status_code == 202
    r = api_signup(client, "FirstLast+two@googlemail.com")
    assert r.status_code == 202
    assert db.execute(text("SELECT count(*) FROM users WHERE email_normalized = 'firstlast@gmail.com'")).scalar() == 1


@pytest.mark.parametrize("body", [{}, {"email": "not-an-email"}])
def test_signup_validation_422(client, body):
    assert client.post("/auth/signup", json=body).status_code == 422


def test_signup_again_for_an_unverified_address_sends_a_fresh_link(client, db):
    """An unverified account has no password, so signing up again is how its owner asks for a new link: the same 202
    answer, a new mail, the old link dead; once a minute at most (the cooldown also bounds link replacement)."""
    email = unique_email("again")
    first = api_signup(client, email)
    old = verification_token(email)
    r = api_signup(client, email)                                  # within the cooldown: nothing new is sent
    assert (r.status_code, r.json()) == (first.status_code, first.json())
    assert verification_token(email) == old
    u = _user_row(db, email)
    u.verification_expires_at -= timedelta(seconds=61)
    db.commit()
    r = api_signup(client, email)
    assert (r.status_code, r.json()) == (first.status_code, first.json())
    new = verification_token(email)             # the newest mail carries the new link (the mailbox keys files by second)
    assert new != old
    assert not any("already exists" in m for m in emails_to(email))
    assert api_verify(client, email, token=old).status_code == 400
    assert api_verify(client, email, token=new).status_code == 200


def test_signup_again_for_a_suspended_unverified_address_sends_nothing(client, db, admin_user):
    from s0 import identity
    email = unique_email("againsusp")
    api_signup(client, email)
    old = verification_token(email)
    u = _user_row(db, email)
    identity.suspend_user(db, u, actor_user_id=uuid.UUID(admin_user.id), reason="abuse")
    u.verification_expires_at -= timedelta(seconds=61)
    db.commit()
    assert api_signup(client, email).status_code == 202
    assert verification_token(email) == old and _user_row(db, email).verification_expires_at is not None


# --------------------------------------------------------------------------- verification

def test_verify_with_emailed_token(client, db):
    email = unique_email("verify")
    api_signup(client, email)
    r = api_verify(client, email, "chosen-at-verify-1")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    u = _user_row(db, email)
    assert u.is_verified and u.verified_at is not None and u.verification_token_hash is None
    assert u.password_hash.startswith("$pbkdf2-sha256$") and "chosen-at-verify-1" not in u.password_hash
    # the link plus the new password signs this browser in, as a password reset's proof would
    auth = [c for c in r.headers.get_list("set-cookie") if c.startswith("pviz_auth=")]
    assert len(auth) == 1
    assert unverified_claims(auth[0].split(";")[0].split("=", 1)[1])["is_verified"] is True
    assert api_login(client, email, "chosen-at-verify-1").status_code == 200
    assert api_login(client, email, PASSWORD).status_code == 401


def test_verify_needs_a_valid_password_and_keeps_the_link_alive(client, db):
    email = unique_email("needpw")
    api_signup(client, email)
    token = verification_token(email)
    assert client.post("/auth/verify", json={"token": token}).status_code == 422                  # no password
    assert client.post("/auth/verify", json={"token": token, "password": "short"}).status_code == 422
    assert not _user_row(db, email).is_verified
    assert api_verify(client, email, token=token).status_code == 200                              # link still good


def test_verify_replaces_a_password_an_account_already_has(client, db):
    """An account made before the change may carry a password someone typed for another person's address."""
    email = unique_email("legacy")
    api_signup(client, email)
    give_password_in_db(email, "planted-by-attacker-1")
    assert api_verify(client, email, "owner-chose-this-1").status_code == 200
    assert api_login(client, email, "planted-by-attacker-1").status_code == 401
    assert api_login(client, email, "owner-chose-this-1").status_code == 200


def test_verify_does_not_sign_a_suspended_account_in(client, db, admin_user):
    from s0 import identity
    email = unique_email("suspverify")
    api_signup(client, email)
    identity.suspend_user(db, _user_row(db, email), actor_user_id=uuid.UUID(admin_user.id), reason="abuse")
    db.commit()
    r = api_verify(client, email)
    assert r.status_code == 200 and not [c for c in r.headers.get_list("set-cookie") if c.startswith("pviz_auth=")]


def test_verify_replay_and_unknown_token_are_400(client):
    email = unique_email("replay")
    api_signup(client, email)
    token = verification_token(email)
    assert api_verify(client, email, token=token).status_code == 200
    r = api_verify(client, email, token=token)
    assert r.status_code == 400 and r.json()["error"] == "verification_token_invalid"
    r = api_verify(client, email, token="A" * 43)
    assert r.status_code == 400 and r.json()["error"] == "verification_token_invalid"


def test_verify_expired_token(client, db):
    email = unique_email("expired")
    api_signup(client, email)
    u = _user_row(db, email)
    u.verification_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    r = api_verify(client, email)
    assert r.status_code == 400 and r.json()["error"] == "verification_token_expired"
    assert not _user_row(db, email).is_verified


def test_resend_replaces_token(client, db, unverified_user):
    old = verification_token(unverified_user.email)
    # Past the 60 s per-account resend cooldown (P6b): the earlier link was sent a minute ago.
    u = _user_row(db, unverified_user.email)
    u.verification_expires_at -= timedelta(seconds=61)
    db.commit()
    r = client.post("/auth/verify/resend", headers=unverified_user.headers)
    assert r.status_code == 200
    new = verification_token(unverified_user.email)
    assert new != old
    assert api_verify(client, unverified_user.email, token=old).status_code == 400      # earlier link dead
    assert api_verify(client, unverified_user.email, token=new).status_code == 200


def test_resend_when_already_verified_and_requires_auth(client, verified_user):
    r = client.post("/auth/verify/resend", headers=verified_user.headers)
    assert r.status_code == 200 and r.json()["message"] == "Email is already verified."
    assert client.post("/auth/verify/resend").status_code == 401


def test_concurrent_verification_redeems_once(client):
    email = unique_email("cverify")
    api_signup(client, email)
    token = verification_token(email)
    codes = _concurrently(lambda i: api_verify(client, email, token=token).status_code, 8)
    assert sorted(codes) == [200] + [400] * 7


# --------------------------------------------------------------------------- login / sessions

def test_login_returns_jwt_and_sets_auth_cookie(client, db):
    email = unique_email("login")
    api_signup(client, email)
    give_password_in_db(email)                               # an unverified account that can sign in
    r = api_login(client, email.upper())                     # lookup by the normalized identity
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"access_token", "token_type"} and body["token_type"] == "bearer"
    auth = [c for c in r.headers.get_list("set-cookie") if c.startswith("pviz_auth=")]
    assert len(auth) == 1
    attrs = [a.strip().lower() for a in auth[0].split(";")]
    assert auth[0].startswith(f"pviz_auth={body['access_token']};")
    for a in ("httponly", "secure", "samesite=lax", "path=/", "domain=.pvizgenerator.com", "max-age=3600"):
        assert a in attrs
    claims = unverified_claims(body["access_token"])
    u = _user_row(db, email)
    assert claims["sub"] == str(u.id) and claims["ver"] == u.token_version == 1
    assert claims["is_verified"] is False and claims["is_admin"] is False and "plan" not in claims
    assert claims["exp"] - claims["iat"] == 60 * 60
    assert jwt.get_unverified_header(body["access_token"])["alg"] == "HS256"


def test_login_wrong_password_and_unknown_user_are_indistinguishable(client):
    email = unique_email("wrong")
    api_signup(client, email)
    a = api_login(client, email, "wrong-password-1")
    b = api_login(client, unique_email("nobody"))
    assert a.status_code == b.status_code == 401 and a.json() == b.json()
    assert a.json()["error"] == "invalid_credentials"


def test_inactive_user_cannot_log_in_and_token_is_rejected(client, verified_user, db):
    u = _user_row(db, verified_user.email)
    u.is_active = False
    db.commit()
    assert api_login(client, verified_user.email).status_code == 403
    assert client.get("/auth/me", headers=verified_user.headers).status_code == 401


def test_oauth2_token_endpoint(client, verified_user):
    r = client.post("/auth/token", data={"username": verified_user.email, "password": PASSWORD})
    assert r.status_code == 200 and "set-cookie" not in r.headers
    assert client.get("/auth/me", headers=bearer(r.json()["access_token"])).status_code == 200
    assert client.post("/auth/token", data={"username": verified_user.email, "password": "x" * 9}).status_code == 401
    assert client.post("/auth/token", json={"username": "a", "password": "b"}).status_code == 422


def test_me_with_bearer_and_with_cookie(client, verified_user):
    r = client.get("/auth/me", headers=verified_user.headers)
    assert r.status_code == 200 and r.json()["email"] == verified_user.email and r.json()["is_verified"] is True
    client.cookies.set("pviz_auth", verified_user.token)
    assert client.get("/auth/me").status_code == 200


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}])
def test_me_unauthenticated_401(client, headers):
    r = client.get("/auth/me", headers=headers)
    assert r.status_code == 401 and r.json()["error"] == "authentication_required"


def test_forged_versionless_expired_unknown_and_mcp_tokens_rejected(client, verified_user):
    from security import SECRET_KEY
    claims = unverified_claims(verified_user.token)
    enc = lambda c: bearer(jwt.encode(c, SECRET_KEY, algorithm="HS256"))  # noqa: E731
    assert client.get("/auth/me", headers=bearer(jwt.encode(claims, "another-secret", algorithm="HS256"))).status_code == 401
    assert client.get("/auth/me", headers=enc({k: v for k, v in claims.items() if k != "ver"})).status_code == 401
    expired = dict(claims, exp=int((datetime.now(timezone.utc) - timedelta(minutes=1)).timestamp()))
    assert client.get("/auth/me", headers=enc(expired)).status_code == 401              # session expiry
    assert client.get("/auth/me", headers=enc(dict(claims, sub=str(uuid.uuid4())))).status_code == 401
    assert client.get("/auth/me", headers=enc(dict(claims, sub="not-a-uuid"))).status_code == 401
    assert client.get("/auth/me", headers=enc(dict(claims, typ="mcp"))).status_code == 401   # AP-A07-01


def test_logout_revokes_every_session(client, verified_user, db):
    second = api_login(client, verified_user.email).json()["access_token"]
    before = _user_row(db, verified_user.email).token_version
    r = client.post("/auth/logout", headers=verified_user.headers)
    assert r.status_code == 200
    deleted = [c for c in r.headers.get_list("set-cookie") if c.startswith("pviz_auth=")]
    assert deleted and "max-age=0" in deleted[0].lower()
    assert _user_row(db, verified_user.email).token_version == before + 1
    for token in (verified_user.token, second):
        assert client.get("/auth/me", headers=bearer(token)).status_code == 401
    assert api_login(client, verified_user.email).status_code == 200                    # can sign in again
    assert client.post("/auth/logout").status_code == 401


def test_suspended_account_is_refused_everywhere(client, db, verified_user, admin_user):
    from s0 import identity
    u = _user_row(db, verified_user.email)
    identity.suspend_user(db, u, actor_user_id=uuid.UUID(admin_user.id), reason="abuse")
    db.commit()
    r = client.get("/jobs", headers=verified_user.headers)
    assert r.status_code == 403 and r.json()["error"] == "account_suspended"
    r = api_login(client, verified_user.email)
    assert r.status_code == 403 and r.json()["error"] == "account_suspended"
    client.post("/auth/forgot-password", json={"email": verified_user.email})
    assert [m for m in emails_to(verified_user.email) if "reset-password" in m] == []   # no reset link


# --------------------------------------------------------------------------- passwords

def test_forgot_password_unknown_email_same_response_no_mail(client):
    email = unique_email("ghost")
    r = client.post("/auth/forgot-password", json={"email": email})
    assert r.status_code == 200 and "reset link" in r.json()["message"]
    assert emails_to(email) == []


def test_forgot_and_reset_password_flow_revokes_sessions(client, verified_user, db):
    r = client.post("/auth/forgot-password", json={"email": verified_user.email})
    assert r.status_code == 200
    token = reset_token(verified_user.email)
    u = _user_row(db, verified_user.email)
    assert u.reset_token_hash is not None and token.encode() not in bytes(u.reset_token_hash)
    assert u.reset_expires_at - datetime.now(timezone.utc) <= timedelta(hours=1)
    r = client.post("/auth/reset-password", json={"token": token, "new_password": "a-brand-new-pass"})
    assert r.status_code == 200
    assert client.get("/auth/me", headers=verified_user.headers).status_code == 401       # sessions revoked
    assert api_login(client, verified_user.email).status_code == 401
    assert api_login(client, verified_user.email, "a-brand-new-pass").status_code == 200
    r = client.post("/auth/reset-password", json={"token": token, "new_password": "another-pass-1"})
    assert r.status_code == 400 and r.json()["error"] == "reset_token_invalid"            # replay


def test_reset_password_unknown_short_and_expired(client, verified_user, db):
    assert client.post("/auth/reset-password", json={"token": "A" * 43, "new_password": "long-enough-1"}) \
        .json()["error"] == "reset_token_invalid"
    assert client.post("/auth/reset-password", json={"token": "x", "new_password": "short"}).status_code == 422
    client.post("/auth/forgot-password", json={"email": verified_user.email})
    token = reset_token(verified_user.email)
    u = _user_row(db, verified_user.email)
    u.reset_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    r = client.post("/auth/reset-password", json={"token": token, "new_password": "long-enough-1"})
    assert r.status_code == 400 and r.json()["error"] == "reset_token_expired"


def test_concurrent_reset_redeems_once(client, verified_user):
    client.post("/auth/forgot-password", json={"email": verified_user.email})
    token = reset_token(verified_user.email)
    codes = _concurrently(lambda i: client.post("/auth/reset-password",
                                                json={"token": token, "new_password": f"concurrent-{i}-pw"}).status_code, 8)
    assert sorted(codes) == [200] + [400] * 7


def test_change_password_keeps_this_session_and_revokes_the_others(client, verified_user):
    other = api_login(client, verified_user.email).json()["access_token"]
    r = client.post("/auth/change-password", headers=verified_user.headers,
                    json={"current_password": "wrong", "new_password": "changed-pass-1"})
    assert r.status_code == 403
    r = client.post("/auth/change-password", headers=verified_user.headers,
                    json={"current_password": PASSWORD, "new_password": "changed-pass-1"})
    assert r.status_code == 200
    assert client.get("/auth/me", headers=bearer(r.json()["access_token"])).status_code == 200
    for token in (verified_user.token, other):
        assert client.get("/auth/me", headers=bearer(token)).status_code == 401
    assert api_login(client, verified_user.email, "changed-pass-1").status_code == 200


# --------------------------------------------------------------------------- OAuth

class FakeProvider:
    """Stands in for api.auth.httpx: token exchange, profile and e-mails of one provider account."""

    def __init__(self, *, github_id=None, google_sub=None, email=None, verified=True):
        self.github_id, self.google_sub, self.email, self.verified = github_id, google_sub, email, verified

    class _R:
        def __init__(self, data):
            self._data = data

        def json(self):
            return self._data

    def post(self, url, **kw):
        return self._R({"access_token": "provider-token"})

    def get(self, url, **kw):
        if url.endswith("/user"):
            return self._R({"id": self.github_id, "login": "someone"})
        if url.endswith("/user/emails"):
            return self._R([{"email": self.email, "primary": True, "verified": self.verified}] if self.email else [])
        return self._R({"id": self.google_sub, "email": self.email, "verified_email": self.verified})


def _callback(client, monkeypatch, provider, fake):
    import api.auth
    monkeypatch.setattr(api.auth, "httpx", fake)
    return client.get(f"/auth/{provider}/callback", params={"code": "c", "state": "st"},
                      headers={"Cookie": "oauth_state=st"})


def test_oauth_first_sign_in_creates_a_verified_account(client, db, monkeypatch):
    email = unique_email("gh")
    r = _callback(client, monkeypatch, "github", FakeProvider(github_id=4242, email=email))
    assert r.status_code == 200, r.text
    claims = unverified_claims(r.json()["access_token"])
    u = _user_row(db, email)
    assert claims["sub"] == str(u.id) and claims["is_verified"] is True and u.password_hash is None
    me = client.get("/auth/me", headers=bearer(r.json()["access_token"]))
    assert me.status_code == 200 and me.json()["is_verified"] is True


def test_oauth_returning_user_matched_by_subject_after_email_change(client, db, monkeypatch):
    first = _callback(client, monkeypatch, "github", FakeProvider(github_id=777, email=unique_email("a")))
    again = _callback(client, monkeypatch, "github", FakeProvider(github_id=777, email=unique_email("b"),
                                                                    verified=False))
    assert unverified_claims(first.json()["access_token"])["sub"] == \
        unverified_claims(again.json()["access_token"])["sub"]
    from s0.models import User
    assert db.query(User).count() == 1


def test_oauth_first_sign_in_without_a_verified_email_is_refused(client, monkeypatch):
    r = _callback(client, monkeypatch, "google", FakeProvider(google_sub="g-1", email=unique_email("u"), verified=False))
    assert r.status_code == 400 and r.json()["error"] == "provider_email_unverified"


def test_oauth_identity_collision_is_refused(client, monkeypatch):
    email = unique_email("collide")
    assert _callback(client, monkeypatch, "github", FakeProvider(github_id=1, email=email)).status_code == 200
    r = _callback(client, monkeypatch, "github", FakeProvider(github_id=2, email=email))   # another GitHub account
    assert r.status_code == 409 and r.json()["error"] == "identity_conflict"


def test_oauth_verifies_a_pre_registered_unverified_account(client, db, monkeypatch):
    """Signup now sets no password, so a squatter holds nothing: the real owner's GitHub/Google sign-in verifies the
    account, and the pending e-mail link stops working."""
    email = unique_email("victim")
    api_signup(client, email)
    link = verification_token(email)
    r = _callback(client, monkeypatch, "google", FakeProvider(google_sub="victim-sub", email=email))
    assert r.status_code == 200
    u = _user_row(db, email)
    assert u.is_verified and u.password_hash is None and u.verification_token_hash is None
    assert api_verify(client, email, token=link).status_code == 400


def test_oauth_takeover_of_a_pre_registered_unverified_account(client, db, monkeypatch):
    """An account made before the change can carry a password typed by whoever pre-registered the address (planted
    in the database here): OAuth still removes it and revokes its sessions."""
    email = unique_email("victim")
    api_signup(client, email)
    give_password_in_db(email, "attacker-password-1")
    attacker = api_login(client, email, "attacker-password-1").json()["access_token"]
    r = _callback(client, monkeypatch, "google", FakeProvider(google_sub="victim-sub", email=email))
    assert r.status_code == 200
    assert client.get("/auth/me", headers=bearer(attacker)).status_code == 401              # session revoked
    assert api_login(client, email, "attacker-password-1").status_code == 401              # password removed
    from s0.models import AdminAudit
    assert db.query(AdminAudit).filter(AdminAudit.action == "account.takeover_unverified").count() == 1


def test_oauth_not_configured_is_503(client, monkeypatch):
    import api.auth
    monkeypatch.setattr(api.auth.settings, "github_client_id", "")
    r = client.get("/auth/github")
    assert r.status_code == 503 and r.json()["error"] == "oauth_not_configured"


@pytest.mark.parametrize("provider,host", [("github", "https://github.com/login/oauth/authorize?"),
                                           ("google", "https://accounts.google.com/o/oauth2/v2/auth?")])
def test_oauth_login_returns_authorize_url_and_state_cookie(client, provider, host):
    from urllib.parse import parse_qs, urlparse
    r = client.get(f"/auth/{provider}")
    assert r.status_code == 200
    url = r.json()["url"]
    assert url.startswith(host)
    q = parse_qs(urlparse(url).query)
    assert q["redirect_uri"] == [f"http://frontend.test/auth/{provider}/callback"]
    state_cookie = [c for c in r.headers.get_list("set-cookie") if c.startswith("oauth_state=")]
    assert state_cookie and state_cookie[0].startswith(f"oauth_state={q['state'][0]};")
    assert "httponly" in state_cookie[0].lower()


@pytest.mark.parametrize("provider", ["github", "google"])
def test_oauth_callback_rejects_state_mismatch(client, provider):
    r = client.get(f"/auth/{provider}/callback", params={"code": "c", "state": "s1"},
                   headers={"Cookie": "oauth_state=s2"})
    assert r.status_code == 400 and r.json()["error"] == "oauth_state_invalid"


class _UnreachableProvider(FakeProvider):
    """The provider's token endpoint cannot be reached (DNS, TLS or network failure)."""

    def post(self, url, **kw):
        import httpx
        raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")


class _NotJsonProvider(FakeProvider):
    class _R(FakeProvider._R):
        def json(self):
            raise ValueError("Expecting value: line 1 column 1 (char 0)")

    def post(self, url, **kw):
        return self._R(None)


@pytest.mark.parametrize("fake", [_UnreachableProvider, _NotJsonProvider])
@pytest.mark.parametrize("provider", ["github", "google"])
def test_oauth_provider_failure_is_502_not_500(client, db, monkeypatch, provider, fake):
    """P4b (found by the Gate E integration run): a provider that is unreachable or answers with
    something other than JSON gives 502 oauth_provider_unavailable and creates nothing."""
    from s0.models import User
    before = db.query(User).count()
    r = _callback(client, monkeypatch, provider, fake(github_id=1, google_sub="1", email=unique_email("p")))
    assert r.status_code == 502 and r.json()["error"] == "oauth_provider_unavailable", r.text
    db.expire_all()
    assert db.query(User).count() == before
