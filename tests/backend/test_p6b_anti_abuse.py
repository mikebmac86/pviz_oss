# SPDX-License-Identifier: AGPL-3.0-only
"""PVIZ-RELAUNCH-009 (P6b) anti-abuse: server-verified Turnstile, sign-in challenge after
failures, signup velocity per network, IPv6 /64 limiter keys, no account enumeration, e-mail
cooldowns, the hardened feedback endpoint, security event logging, and the configuration
safety of the challenge.

Siteverify is played by FakeSiteverify (an httpx.MockTransport installed through
services.challenge._TRANSPORT) with Cloudflare's documented semantics: a token is valid once
and for a limited time; spent or expired -> timeout-or-duplicate; unknown ->
invalid-input-response; wrong secret -> invalid-input-secret.
"""
from __future__ import annotations

import json
import logging
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

from helpers import PASSWORD, api_login, api_signup, api_verify, bearer, emails_to, make_db_user, unique_email, verification_token

pytestmark = pytest.mark.current

SECRET = "p6b-test-secret-not-a-credential"
SITE_KEY = "p6b-test-site-key"
HOST = "frontend.test"           # PVIZ_APP_FRONT_URL=http://frontend.test in the suite


class FakeSiteverify:
    def __init__(self):
        self.calls: list[dict] = []
        self.tokens: dict[str, tuple[str, str, bool]] = {}
        self.spent: set[str] = set()
        self.mode = "ok"            # ok | timeout | timeout_once | outage | garbage

    def issue(self, action: str, *, hostname: str = HOST, expired: bool = False) -> str:
        token = "0.fake-" + uuid.uuid4().hex
        self.tokens[token] = (action, hostname, expired)
        return token

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = dict(urllib.parse.parse_qsl(request.content.decode()))
        self.calls.append({"response": form.get("response"), "remoteip": form.get("remoteip"),
                           "idempotency_key": form.get("idempotency_key"), "secret_ok": form.get("secret") == SECRET})
        if self.mode == "timeout" or (self.mode == "timeout_once" and len(self.calls) == 1):
            raise httpx.ReadTimeout("siteverify slow", request=request)
        if self.mode == "outage":
            return httpx.Response(503, text="service unavailable")
        if self.mode == "garbage":
            return httpx.Response(200, text="<html>not json</html>")
        if form.get("secret") != SECRET:
            return httpx.Response(200, json={"success": False, "error-codes": ["invalid-input-secret"]})
        token = form.get("response")
        if token not in self.tokens:
            return httpx.Response(200, json={"success": False, "error-codes": ["invalid-input-response"]})
        action, hostname, expired = self.tokens[token]
        if expired or token in self.spent:
            return httpx.Response(200, json={"success": False, "error-codes": ["timeout-or-duplicate"]})
        self.spent.add(token)
        return httpx.Response(200, json={"success": True, "challenge_ts": datetime.now(timezone.utc).isoformat(),
                                         "hostname": hostname, "action": action, "cdata": "", "error-codes": []})


@pytest.fixture
def siteverify(monkeypatch):
    from services import challenge
    fake = FakeSiteverify()
    monkeypatch.setattr(challenge, "_TRANSPORT", httpx.MockTransport(fake))
    return fake


@pytest.fixture
def turnstile(monkeypatch, siteverify):
    """Turnstile enforced (test environment, explicit switch), with the fake Siteverify."""
    monkeypatch.setenv("PVIZ_TURNSTILE_ENFORCE", "1")
    monkeypatch.setenv("PVIZ_TURNSTILE_SECRET_KEY", SECRET)
    monkeypatch.setenv("PVIZ_TURNSTILE_SITE_KEY", SITE_KEY)
    monkeypatch.delenv("PVIZ_TURNSTILE_HOSTNAMES", raising=False)
    return siteverify


def _signup(client, email=None, token=None, peer=None, **kw):
    body = {"email": email or unique_email("ts")}
    if token is not None:
        body["turnstile_token"] = token
    headers = {"X-Test-Peer": peer} if peer else {}
    return client.post("/auth/signup", json=body, headers=headers, **kw)


def _user_count(db, email):
    from s0.normalization import normalize_email
    return db.execute(text("SELECT count(*) FROM users WHERE email_normalized = :e"),
                      {"e": normalize_email(email)}).scalar()


# =========================================================================== configuration safety

def _env(**kw):
    base = {"PVIZ_APP_FRONT_URL": "https://pvizgenerator.com"}
    base.update({k: v for k, v in kw.items() if v is not None})
    return base


def test_unset_environment_means_production_and_requires_keys():
    from services import challenge
    assert challenge.load_config(_env()).environment == "production"
    with pytest.raises(challenge.ChallengeConfigError, match="PVIZ_TURNSTILE_SECRET_KEY"):
        challenge.validate_config(_env())


def test_production_cannot_turn_the_challenge_off():
    from services import challenge
    cfg = challenge.load_config(_env(PVIZ_DEPLOYMENT_ENV="production", PVIZ_TURNSTILE_ENFORCE="0"))
    assert cfg.enforced is True
    staging = challenge.load_config(_env(PVIZ_DEPLOYMENT_ENV="staging", PVIZ_TURNSTILE_ENFORCE="0"))
    assert staging.enforced is True


@pytest.mark.parametrize("secret,site", [("1x0000000000000000000000000000000AA", "real-site-key"),
                                         ("real-secret", "1x00000000000000000000AA"),
                                         ("3x0000000000000000000000000000000AA", "3x00000000000000000000FF")])
def test_production_refuses_cloudflare_test_keys(secret, site):
    from services import challenge
    with pytest.raises(challenge.ChallengeConfigError, match="test keys"):
        challenge.validate_config(_env(PVIZ_TURNSTILE_SECRET_KEY=secret, PVIZ_TURNSTILE_SITE_KEY=site))


def test_production_refuses_a_non_cloudflare_verify_url():
    from services import challenge
    with pytest.raises(challenge.ChallengeConfigError, match="VERIFY_URL"):
        challenge.validate_config(_env(PVIZ_TURNSTILE_SECRET_KEY="real-secret", PVIZ_TURNSTILE_SITE_KEY="real-site",
                                       PVIZ_TURNSTILE_VERIFY_URL="http://turnstile-mock:8080/siteverify"))


def test_production_with_real_keys_is_valid_and_hostname_comes_from_front_url():
    from services import challenge
    cfg = challenge.validate_config(_env(PVIZ_TURNSTILE_SECRET_KEY="real-secret", PVIZ_TURNSTILE_SITE_KEY="real-site"))
    assert cfg.enforced and cfg.hostnames == ("pvizgenerator.com",) and cfg.verify_url == challenge.CLOUDFLARE_VERIFY_URL


def test_enforced_development_without_site_key_refuses_to_start():
    from services import challenge
    with pytest.raises(challenge.ChallengeConfigError, match="SITE_KEY"):
        challenge.validate_config(_env(PVIZ_DEPLOYMENT_ENV="development", PVIZ_TURNSTILE_ENFORCE="1",
                                       PVIZ_TURNSTILE_SECRET_KEY="x"))


def test_development_test_keys_and_mock_url_are_allowed():
    from services import challenge
    cfg = challenge.validate_config(_env(PVIZ_DEPLOYMENT_ENV="development", PVIZ_TURNSTILE_ENFORCE="1",
                                         PVIZ_TURNSTILE_SECRET_KEY="1x0000000000000000000000000000000AA",
                                         PVIZ_TURNSTILE_SITE_KEY="1x00000000000000000000AA",
                                         PVIZ_TURNSTILE_VERIFY_URL="http://mock/siteverify"))
    assert cfg.enforced and cfg.uses_test_secret


@pytest.mark.parametrize("bad", ["qa", "PROD", "prod"])
def test_unknown_environment_name_is_an_error(bad):
    from services import challenge
    with pytest.raises(challenge.ChallengeConfigError):
        challenge.load_config(_env(PVIZ_DEPLOYMENT_ENV=bad))


def test_timeout_is_bounded():
    from services import challenge
    for value in ("0", "11", "abc"):
        with pytest.raises(challenge.ChallengeConfigError):
            challenge.load_config(_env(PVIZ_TURNSTILE_TIMEOUT_SECONDS=value))


def test_challenge_config_endpoint_never_exposes_the_secret(client, turnstile):
    r = client.get("/auth/challenge")
    assert r.status_code == 200
    body = r.json()
    assert body == {"provider": "turnstile", "enforced": True, "site_key": SITE_KEY,
                    "actions": {"signup": True, "password_reset": True, "feedback": True, "login": "after_failures"}}
    assert SECRET not in r.text


def test_challenge_config_endpoint_when_not_enforced(client):
    assert client.get("/auth/challenge").json()["enforced"] is False


# =========================================================================== signup challenge

def test_signup_with_valid_token_then_verification_and_sign_in(client, db, turnstile):
    email = unique_email("ts-ok")
    token = turnstile.issue("signup")
    r = _signup(client, email, token, peer="198.51.100.40")
    assert r.status_code == 202, r.text
    assert _user_count(db, email) == 1
    call = turnstile.calls[-1]
    assert call["response"] == token and call["secret_ok"] and call["remoteip"] == "198.51.100.40"
    assert call["idempotency_key"]
    v = api_verify(client, email)
    assert v.status_code == 200
    login = api_login(client, email)
    assert login.status_code == 200
    me = client.get("/auth/me", headers=bearer(login.json()["access_token"])).json()
    assert me["is_verified"] is True


def test_direct_api_signup_without_token_is_refused(client, db, turnstile):
    email = unique_email("ts-none")
    r = _signup(client, email)
    assert r.status_code == 400 and r.json()["error"] == "challenge_required"
    assert _user_count(db, email) == 0 and emails_to(email) == []
    assert turnstile.calls == []                     # nothing to verify


@pytest.mark.parametrize("token", ["   ", "x" * 2049, "has space", "tab\tchar", "ünïcode"])
def test_malformed_tokens_are_refused_without_calling_siteverify(client, db, turnstile, token):
    email = unique_email("ts-bad")
    r = _signup(client, email, token)
    assert r.status_code == 400 and r.json()["error"] in ("challenge_required", "challenge_failed")
    assert _user_count(db, email) == 0 and turnstile.calls == []


def test_invalid_token_is_refused(client, db, turnstile):
    email = unique_email("ts-inv")
    r = _signup(client, email, "0.forged-token-" + uuid.uuid4().hex)
    assert r.status_code == 400 and r.json()["error"] == "challenge_failed"
    assert _user_count(db, email) == 0


def test_client_reported_success_is_not_accepted(client, db, turnstile):
    """A body claiming success (or the test site key's dummy token) proves nothing."""
    email = unique_email("ts-claim")
    r = client.post("/auth/signup", json={"email": email, "turnstile_token": "XXXX.DUMMY.TOKEN.XXXX",
                                          "challenge_passed": True})
    assert r.status_code == 400 and _user_count(db, email) == 0


def test_expired_token_is_refused(client, db, turnstile):
    email = unique_email("ts-exp")
    r = _signup(client, email, turnstile.issue("signup", expired=True))
    assert r.status_code == 400 and r.json()["error"] == "challenge_failed"
    assert _user_count(db, email) == 0


def test_replayed_token_is_refused_by_the_api_itself(client, db, turnstile):
    token = turnstile.issue("signup")
    assert _signup(client, unique_email("ts-r1"), token).status_code == 202
    second = unique_email("ts-r2")
    r = _signup(client, second, token)
    assert r.status_code == 400 and r.json()["error"] == "challenge_failed"
    assert len(turnstile.calls) == 1                 # refused before Siteverify (replay cache)
    assert _user_count(db, second) == 0


def test_replay_is_refused_by_siteverify_when_the_local_cache_is_gone(client, db, redis_conn, turnstile):
    token = turnstile.issue("signup")
    assert _signup(client, unique_email("ts-r3"), token).status_code == 202
    for key in redis_conn.keys("pviz:turnstile:seen:*"):
        redis_conn.delete(key)
    second = unique_email("ts-r4")
    r = _signup(client, second, token)
    assert r.status_code == 400 and r.json()["error"] == "challenge_failed"
    assert len(turnstile.calls) == 2 and _user_count(db, second) == 0


def test_token_for_another_hostname_is_refused(client, db, turnstile):
    email = unique_email("ts-host")
    r = _signup(client, email, turnstile.issue("signup", hostname="evil.example"))
    assert r.status_code == 400 and r.json()["error"] == "challenge_failed" and _user_count(db, email) == 0


def test_token_for_another_action_is_refused(client, db, turnstile):
    email = unique_email("ts-act")
    r = _signup(client, email, turnstile.issue("feedback"))
    assert r.status_code == 400 and r.json()["error"] == "challenge_failed" and _user_count(db, email) == 0


def test_siteverify_timeout_fails_closed_after_one_retry(client, db, turnstile):
    turnstile.mode = "timeout"
    email = unique_email("ts-to")
    r = _signup(client, email, turnstile.issue("signup"))
    assert r.status_code == 503 and r.json()["error"] == "challenge_unavailable"
    assert int(r.headers["Retry-After"]) == 30
    assert len(turnstile.calls) == 2 and turnstile.calls[0]["idempotency_key"] == turnstile.calls[1]["idempotency_key"]
    assert _user_count(db, email) == 0


def test_siteverify_retry_with_the_same_idempotency_key_recovers(client, db, turnstile):
    turnstile.mode = "timeout_once"
    email = unique_email("ts-to1")
    assert _signup(client, email, turnstile.issue("signup")).status_code == 202
    assert _user_count(db, email) == 1


@pytest.mark.parametrize("mode", ["outage", "garbage"])
def test_siteverify_outage_or_garbage_fails_closed(client, db, turnstile, mode):
    turnstile.mode = mode
    email = unique_email("ts-out")
    r = _signup(client, email, turnstile.issue("signup"))
    assert r.status_code == 503 and r.json()["error"] == "challenge_unavailable" and _user_count(db, email) == 0


def test_invalid_secret_is_a_service_error_not_a_user_error(client, db, monkeypatch, turnstile, caplog):
    monkeypatch.setenv("PVIZ_TURNSTILE_SECRET_KEY", "wrong-secret-value")
    email = unique_email("ts-sec")
    with caplog.at_level(logging.INFO, logger="pviz.security"):
        r = _signup(client, email, turnstile.issue("signup"))
    assert r.status_code == 503 and r.json()["error"] == "challenge_unavailable" and _user_count(db, email) == 0
    assert "invalid-input-secret" in caplog.text and "wrong-secret-value" not in caplog.text


def test_unreachable_siteverify_fails_closed(client, db, monkeypatch, turnstile):
    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)
    from services import challenge
    monkeypatch.setattr(challenge, "_TRANSPORT", httpx.MockTransport(refuse))
    email = unique_email("ts-down")
    r = _signup(client, email, turnstile.issue("signup"))
    assert r.status_code == 503 and r.json()["error"] == "challenge_unavailable" and _user_count(db, email) == 0


def test_cloudflare_test_secret_skips_hostname_and_action_outside_production(client, db, monkeypatch, siteverify):
    """Cloudflare's always-pass test secret answers hostname example.com and no action."""
    monkeypatch.setenv("PVIZ_TURNSTILE_ENFORCE", "1")
    monkeypatch.setenv("PVIZ_TURNSTILE_SECRET_KEY", "1x0000000000000000000000000000000AA")
    monkeypatch.setenv("PVIZ_TURNSTILE_SITE_KEY", "1x00000000000000000000AA")

    def always_pass(request):
        return httpx.Response(200, json={"success": True, "hostname": "example.com", "action": "", "error-codes": []})
    from services import challenge
    monkeypatch.setattr(challenge, "_TRANSPORT", httpx.MockTransport(always_pass))
    assert _signup(client, unique_email("ts-dummy"), "XXXX.DUMMY.TOKEN.XXXX").status_code == 202


def test_challenge_logs_never_contain_tokens_or_secrets(client, turnstile, caplog):
    tokens = [turnstile.issue("signup"), turnstile.issue("signup", expired=True), "0.forged-" + uuid.uuid4().hex]
    with caplog.at_level(logging.DEBUG):
        for t in tokens:
            _signup(client, unique_email("ts-log"), t)
    assert "challenge_failed" in caplog.text
    for t in tokens:
        assert t not in caplog.text
    assert SECRET not in caplog.text and PASSWORD not in caplog.text


def test_not_enforced_signup_needs_no_token(client, db):
    email = unique_email("ts-off")
    assert api_signup(client, email).status_code == 202 and _user_count(db, email) == 1


# =========================================================================== enumeration, velocity, IPv6

def test_signup_for_registered_address_answers_the_same_and_notifies_once_per_hour(client, db, turnstile):
    email = unique_email("enum")
    first = _signup(client, email, turnstile.issue("signup"))
    assert api_verify(client, email).status_code == 200            # a verified account gets the "already exists" notice
    again = [_signup(client, email.upper(), turnstile.issue("signup")) for _ in range(2)]
    assert all((r.status_code, r.json()) == (first.status_code, first.json()) for r in again)
    assert _user_count(db, email) == 1
    notices = [m for m in emails_to(email) if "already exists" in m]
    assert len(notices) == 1                              # at most one notice an hour
    assert "/forgot-password" in notices[0] and "verify?token=" not in notices[0]


def test_signup_velocity_per_ipv4_network(client, db, monkeypatch, caplog):
    monkeypatch.setenv("PVIZ_SIGNUP_PER_NETWORK_PER_DAY", "3")
    codes = [_signup(client, peer=f"203.0.113.{i}").status_code for i in (1, 2, 3)]
    with caplog.at_level(logging.INFO, logger="pviz.security"):
        r = _signup(client, peer="203.0.113.4")
    assert codes == [202, 202, 202]
    assert r.status_code == 429 and r.json()["error"] == "signup_velocity_limited" and r.headers["Retry-After"] == "3600"
    assert '"event": "signup_velocity_limited"' in caplog.text and '"net": "203.0.113.0/24"' in caplog.text
    assert "203.0.113.4" not in caplog.text                 # only the prefix is logged
    assert _signup(client, peer="198.51.100.4").status_code == 202      # another network is unaffected


def test_signup_velocity_per_ipv6_64(client, monkeypatch):
    monkeypatch.setenv("PVIZ_SIGNUP_PER_NETWORK_PER_DAY", "2")
    assert [_signup(client, peer=f"2001:db8:aa:1::{i}").status_code for i in (1, 2, 3)] == [202, 202, 429]
    assert _signup(client, peer="2001:db8:aa:2::1").status_code == 202


def test_signup_velocity_zero_disables_it(client, monkeypatch):
    monkeypatch.setenv("PVIZ_SIGNUP_PER_NETWORK_PER_DAY", "0")
    assert [_signup(client, peer=f"203.0.113.{i}").status_code for i in (10, 11, 12)] == [202, 202, 202]


def test_ipv6_clients_share_one_limiter_counter_per_64(client, redis_conn):
    """Rotating addresses inside one /64 does not reset the per-client signup limit (3/h in the suite)."""
    codes = [_signup(client, peer=f"2001:db8:5:0:{i}::1").status_code for i in range(1, 5)]
    assert codes == [202, 202, 202, 429]
    assert _signup(client, peer="2001:db8:6::1").status_code == 202
    keys = {k.decode() for k in redis_conn.keys("fastapi-limiter:route:2001:db8:5::/64:*")}
    assert keys == {"fastapi-limiter:route:2001:db8:5::/64:POST:/auth/signup:3/3600000",
                    "fastapi-limiter:route:2001:db8:5::/64:POST:/auth/signup:10/86400000"}


def test_rate_limit_subject():
    from services.rate_limit import rate_limit_subject
    assert rate_limit_subject("198.51.100.7") == "198.51.100.7"
    assert rate_limit_subject("::ffff:198.51.100.7") == "198.51.100.7"
    assert rate_limit_subject("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::/64"
    assert rate_limit_subject("testclient") == "testclient"


def test_signup_limit_code_default_is_nat_tolerant(monkeypatch):
    """The code default (the suite runs with the stricter 3/3600,10/86400): 10 an hour and 30 a day
    per client address, behind Turnstile and the per-network velocity limit."""
    from services import rate_limit
    monkeypatch.delenv("PVIZ_SIGNUP_RATE_LIMIT", raising=False)
    deps = rate_limit.route_limits("PVIZ_SIGNUP_RATE_LIMIT", "10/3600,30/86400")
    assert [(d.dependency.times, d.dependency.milliseconds) for d in deps] == [(10, 3_600_000), (30, 86_400_000)]


def test_rate_limited_requests_are_logged_with_the_network_only(client, caplog):
    with caplog.at_level(logging.WARNING, logger="pviz.security"):
        for _ in range(4):
            _signup(client, peer="203.0.113.99")
    events = [json.loads(line.split("security_event ", 1)[1]) for line in caplog.text.splitlines()
              if "security_event" in line and '"rate_limited"' in line]
    assert events and events[0]["route"] == "/auth/signup" and events[0]["net"] == "203.0.113.0/24"
    assert "203.0.113.99" not in caplog.text


# =========================================================================== sign-in challenge after failures

def test_login_requires_challenge_after_repeated_failures(client, db, turnstile):
    user = make_db_user(db, verified=True, tag="lg")
    for _ in range(5):
        assert api_login(client, user.email, "wrong-password-1").status_code == 401
    r = api_login(client, user.email)                                  # correct password, no token
    assert r.status_code == 400 and r.json()["error"] == "challenge_required"
    bad = client.post("/auth/login", json={"email": user.email, "password": PASSWORD,
                                           "turnstile_token": turnstile.issue("signup")})
    assert bad.status_code == 400 and bad.json()["error"] == "challenge_failed"     # wrong action
    ok = client.post("/auth/login", json={"email": user.email, "password": PASSWORD,
                                          "turnstile_token": turnstile.issue("login")})
    assert ok.status_code == 200


def test_login_challenge_applies_to_the_token_endpoint_too(client, db, turnstile):
    user = make_db_user(db, verified=True, tag="lgt")
    for _ in range(5):
        client.post("/auth/token", data={"username": user.email, "password": "wrong-password-1"})
    r = client.post("/auth/token", data={"username": user.email, "password": PASSWORD})
    assert r.status_code == 400 and r.json()["error"] == "challenge_required"
    r = client.post("/auth/token", data={"username": user.email, "password": PASSWORD},
                    headers={"X-Turnstile-Token": turnstile.issue("login")})
    assert r.status_code == 200


def test_login_challenge_counts_unknown_accounts_the_same(client, turnstile):
    """No account enumeration: failures for an unknown address lead to the same challenge."""
    ghost = unique_email("ghost")
    answers = [api_login(client, ghost, "wrong-password-1").json()["error"] for _ in range(6)]
    assert answers == ["invalid_credentials"] * 5 + ["challenge_required"]


def test_login_failures_from_one_client_challenge_that_client_only(client, db, turnstile):
    victim = make_db_user(db, verified=True, tag="lgv")
    for i in range(5):
        client.post("/auth/login", json={"email": unique_email("spray"), "password": "wrong-password-1"},
                    headers={"X-Test-Peer": "203.0.113.66"})
    sprayer = client.post("/auth/login", json={"email": victim.email, "password": PASSWORD},
                          headers={"X-Test-Peer": "203.0.113.66"})
    assert sprayer.status_code == 400 and sprayer.json()["error"] == "challenge_required"
    owner = client.post("/auth/login", json={"email": victim.email, "password": PASSWORD},
                        headers={"X-Test-Peer": "198.51.100.66"})
    assert owner.status_code == 200


def test_no_login_challenge_when_not_enforced(client, db):
    user = make_db_user(db, verified=True, tag="lgoff")
    for _ in range(6):
        api_login(client, user.email, "wrong-password-1")
    assert api_login(client, user.email).status_code == 200


# =========================================================================== password reset / resend

def test_forgot_password_requires_a_challenge(client, db, turnstile):
    user = make_db_user(db, verified=True, tag="fp")
    r = client.post("/auth/forgot-password", json={"email": user.email})
    assert r.status_code == 400 and r.json()["error"] == "challenge_required" and emails_to(user.email) == []
    r = client.post("/auth/forgot-password", json={"email": user.email, "turnstile_token": turnstile.issue("password_reset")})
    assert r.status_code == 200 and len(emails_to(user.email)) == 1


def test_forgot_password_cooldown_sends_one_email_and_answers_the_same(client, db):
    user = make_db_user(db, verified=True, tag="fpc")
    a = client.post("/auth/forgot-password", json={"email": user.email})
    b = client.post("/auth/forgot-password", json={"email": user.email})
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert len(emails_to(user.email)) == 1


def test_verification_resend_cooldown(client, unverified_user):
    before = len(emails_to(unverified_user.email))
    r = client.post("/auth/verify/resend", headers=unverified_user.headers)
    assert r.status_code == 200
    assert len(emails_to(unverified_user.email)) == before          # within a minute of the signup e-mail


# =========================================================================== feedback endpoint

def _feedback(client, token=None, peer="198.51.100.50", **fields):
    body = {"name": "Ada", "email": "ada@example.com", "subject": "Bug", "message": "The slicer page shows an error."}
    body.update(fields)
    if token is not None:
        body["turnstile_token"] = token
    return client.post("/api/contact", json=body, headers={"X-Test-Peer": peer})


def _support_mails():
    from api.contact import SUPPORT_EMAIL
    return emails_to(SUPPORT_EMAIL)


def test_feedback_with_challenge_is_delivered(client, turnstile):
    before = len(_support_mails())
    marker = "Bug report " + uuid.uuid4().hex
    r = _feedback(client, turnstile.issue("feedback"), message=marker)
    assert r.status_code == 200 and r.json()["success"] is True
    mails = _support_mails()
    assert len(mails) == before + 1 and marker in mails[0] and "ada@example.com" in mails[0]


def test_feedback_without_or_with_wrong_challenge_is_refused(client, turnstile):
    before = len(_support_mails())
    assert _feedback(client).json()["error"] == "challenge_required"
    assert _feedback(client, turnstile.issue("signup")).json()["error"] == "challenge_failed"
    assert len(_support_mails()) == before


def test_feedback_honeypot_is_dropped_silently(client, caplog):
    before = len(_support_mails())
    with caplog.at_level(logging.INFO, logger="pviz.security"):
        r = _feedback(client, website="http://spam.example")
    assert r.status_code == 200 and len(_support_mails()) == before
    assert '"reason": "honeypot"' in caplog.text


@pytest.mark.parametrize("fields", [{"subject": "Hi\r\nBcc: victim@example.com"}, {"name": "A\nB"},
                                    {"message": "short"}, {"message": "x" * 5001},
                                    {"message": " ".join(f"https://spam{i}.example" for i in range(11))},
                                    {"email": "not-an-email"}])
def test_feedback_input_restrictions(client, fields):
    before = len(_support_mails())
    r = _feedback(client, **fields)
    assert r.status_code == 422 and len(_support_mails()) == before


def test_feedback_daily_cap(client, monkeypatch):
    import api.contact
    sent = []
    monkeypatch.setattr(api.contact, "_dispatch_email", lambda **kw: sent.append(kw["to_email"]))
    monkeypatch.setenv("PVIZ_FEEDBACK_DAILY_LIMIT", "2")
    codes = [_feedback(client, peer=f"198.51.100.{60 + i}").status_code for i in range(3)]
    assert codes == [200, 200, 503] and sent == [api.contact.SUPPORT_EMAIL] * 2


def test_feedback_per_client_limit(client):
    codes = [_feedback(client, peer="198.51.100.70").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_feedback_dispatch_failure_is_a_503_envelope(client, monkeypatch):
    import api.contact

    def broken(**kw):
        raise OSError("smtp down")
    monkeypatch.setattr(api.contact, "_dispatch_email", broken)
    r = _feedback(client)
    assert r.status_code == 503 and r.json()["error"] == "feedback_unavailable"
    assert api.contact.SUPPORT_EMAIL in r.json()["detail"]


# =========================================================================== quota evasion by new accounts

def test_fresh_unverified_account_cannot_submit_and_new_account_allowance_applies(client, db, monkeypatch):
    from helpers import job_payload
    monkeypatch.setenv("PVIZ_QUOTA_ANALYSES_PER_DAY", "3")
    monkeypatch.setenv("PVIZ_QUOTA_NEW_ACCOUNT_ANALYSES_PER_DAY", "1")
    fresh = make_db_user(db, verified=False, tag="farm")
    r = client.post("/jobs/github", json=job_payload(), headers=fresh.headers)
    assert r.status_code == 403 and r.json()["error"] == "email_unverified"
    verified = make_db_user(db, verified=True, tag="farmv")     # verified just now: new-account allowance
    usage = client.get("/usage", headers=verified.headers).json()
    assert usage["analyses"]["last_24h"]["limit"] == 1


def test_suspended_account_cannot_consume_resources(client, db, admin_user):
    from helpers import job_payload
    user = make_db_user(db, verified=True, tag="susp")
    assert client.post(f"/admin/users/{user.id}/suspend", json={"reason": "abuse"}, headers=admin_user.headers).status_code == 200
    r = client.post("/jobs/github", json=job_payload(), headers=user.headers)
    assert r.status_code in (401, 403)
    assert db.execute(text("SELECT count(*) FROM jobs")).scalar() == 0


def test_quota_refusals_are_logged(client, db, monkeypatch, caplog):
    from helpers import job_payload
    monkeypatch.setenv("PVIZ_QUOTA_CONCURRENT_ANALYSES", "1")
    user = make_db_user(db, verified=True, tag="ql")
    assert client.post("/jobs/github", json=job_payload(), headers=user.headers).status_code == 201
    with caplog.at_level(logging.INFO, logger="pviz.security"):
        r = client.post("/jobs/github", json=job_payload(), headers=user.headers)
    assert r.status_code == 409
    assert '"event": "quota_refused"' in caplog.text and '"reason": "concurrency_limit"' in caplog.text


def test_effective_config_log_has_no_secrets(monkeypatch, caplog):
    from services.usage_policy import log_effective_config
    monkeypatch.setenv("PVIZ_QUOTA_MAX_SLOC", "123456")
    with caplog.at_level(logging.INFO, logger="pviz.security"):
        cfg = log_effective_config("test")
    assert cfg["usage_policy"]["max_sloc"] == 123456
    assert '"event": "config_effective"' in caplog.text and '"max_sloc": 123456' in caplog.text
    for secret in ("test-only-jwt-secret", "pviz-test-minio-secret", "pviz-test-db"):
        assert secret not in caplog.text
