# SPDX-License-Identifier: AGPL-3.0-only
# services/challenge.py
"""
Server-side verification of Cloudflare Turnstile challenges (PVIZ-RELAUNCH-009, WP E).

The browser renders the Turnstile widget with the public site key and sends the token it
receives with the protected request (JSON field `turnstile_token`, or the header
X-Turnstile-Token). The API never takes the browser's word that a challenge was solved: it
redeems the token at Cloudflare's Siteverify endpoint with the secret key BEFORE the
protected operation runs. A direct API call without a valid token is refused the same way.

Protected actions (the widget's `action`, checked against Siteverify's answer):
    signup          POST /auth/signup
    password_reset  POST /auth/forgot-password
    feedback        POST /api/contact
    login           POST /auth/login, /auth/token, only after repeated failures (services.auth_guard)

Configuration (environment; read on each call, validated at API startup):
    PVIZ_DEPLOYMENT_ENV         development | test | staging | production. Unset = production.
    PVIZ_TURNSTILE_ENFORCE      1/0: development and test only (default 0). Staging and
                                production always enforce; the variable cannot turn it off.
    PVIZ_TURNSTILE_SECRET_KEY   secret key: server side only, never logged or returned.
    PVIZ_TURNSTILE_SITE_KEY     public site key, given to the browser by GET /auth/challenge.
    PVIZ_TURNSTILE_HOSTNAMES    hostnames a token may have been issued on (comma-separated).
                                Default: the host of PVIZ_APP_FRONT_URL.
    PVIZ_TURNSTILE_VERIFY_URL   Siteverify endpoint. Another URL (a local mock) is accepted
                                only outside production.
    PVIZ_TURNSTILE_TIMEOUT_SECONDS  per Siteverify attempt, 1..10 (default 5).

validate_config (API startup) refuses to start when enforcement is on and the secret or site
key is missing, and in production also: Cloudflare's published test keys, a verify URL other
than Cloudflare's, or no expected hostname. A missing or broken configuration therefore never
silently turns the challenge off.

verify(): outcomes
    no token                                   400 challenge_required
    malformed (empty, > 2048 chars, not printable ASCII)   400 challenge_failed (no Siteverify call)
    token already presented to this API        400 challenge_failed (replay; SHA-256 of the
                                               token kept 10 minutes in Valkey)
    Siteverify success=false, invalid-input-response or timeout-or-duplicate (expired / spent)
                                               400 challenge_failed
    Siteverify success=false for any other reason (secret rejected, bad request)
                                               503 challenge_unavailable (logged as a configuration error)
    success, but hostname or action not the expected one   400 challenge_failed
    Siteverify unreachable, slower than the timeout, 5xx or not JSON, also after one retry with
    the same idempotency_key                   503 challenge_unavailable (fail closed)
Turnstile tokens are single use and valid for 300 s: the browser must fetch a new one (reset
the widget) after every submission and when the widget reports expiry.

Cloudflare's test secret keys answer hostname "example.com" and an empty action, so those two
checks are skipped for them; production refuses test keys at startup.
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from typing import Mapping, Optional
from urllib.parse import urlparse

import httpx

from services.api_errors import ApiError
from services.security_events import net, security_event

CLOUDFLARE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
ENVIRONMENTS = ("development", "test", "staging", "production")
ALWAYS_ENFORCED = ("staging", "production")
ACTIONS = ("signup", "login", "password_reset", "feedback")
MAX_TOKEN_LENGTH = 2048
REPLAY_TTL_SECONDS = 600
# Cloudflare's published dummy keys (always pass / always fail / token already spent, ...).
TEST_SECRET_RE = re.compile(r"[123]x0{31}AA")
TEST_SITE_KEY_RE = re.compile(r"[123]x0{20}[A-Z]{2}")
_TOKEN_RE = re.compile(r"[\x21-\x7e]+")
# Siteverify answers that mean "this token is not good": the user should solve a new challenge.
_TOKEN_REJECTED = {"invalid-input-response", "timeout-or-duplicate", "missing-input-response"}


# Test seam: the backend suite installs an httpx.MockTransport that plays Siteverify.
_TRANSPORT: Optional[httpx.BaseTransport] = None


class ChallengeConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChallengeConfig:
    environment: str
    enforced: bool
    secret_key: str
    site_key: str
    hostnames: tuple[str, ...]
    verify_url: str
    timeout: float

    @property
    def uses_test_secret(self) -> bool:
        return bool(TEST_SECRET_RE.fullmatch(self.secret_key))


def _flag(raw: Optional[str]) -> bool:
    return (raw or "").strip().lower() in ("1", "true", "yes", "on")


def deployment_env(env: Mapping[str, str] = os.environ) -> str:
    value = (env.get("PVIZ_DEPLOYMENT_ENV") or "production").strip().lower()
    if value not in ENVIRONMENTS:
        raise ChallengeConfigError(f"PVIZ_DEPLOYMENT_ENV must be one of {', '.join(ENVIRONMENTS)}, not {value!r}")
    return value


def load_config(env: Mapping[str, str] = os.environ) -> ChallengeConfig:
    environment = deployment_env(env)
    hostnames = tuple(h.strip().lower() for h in (env.get("PVIZ_TURNSTILE_HOSTNAMES") or "").split(",") if h.strip())
    if not hostnames:
        front = urlparse((env.get("PVIZ_APP_FRONT_URL") or "").strip()).hostname
        hostnames = (front.lower(),) if front else ()
    raw_timeout = (env.get("PVIZ_TURNSTILE_TIMEOUT_SECONDS") or "5").strip()
    try:
        timeout = float(raw_timeout)
    except ValueError:
        raise ChallengeConfigError(f"PVIZ_TURNSTILE_TIMEOUT_SECONDS: not a number: {raw_timeout!r}") from None
    if not 1 <= timeout <= 10:
        raise ChallengeConfigError("PVIZ_TURNSTILE_TIMEOUT_SECONDS must be between 1 and 10")
    return ChallengeConfig(
        environment=environment,
        enforced=environment in ALWAYS_ENFORCED or _flag(env.get("PVIZ_TURNSTILE_ENFORCE")),
        secret_key=(env.get("PVIZ_TURNSTILE_SECRET_KEY") or "").strip(),
        site_key=(env.get("PVIZ_TURNSTILE_SITE_KEY") or "").strip(),
        hostnames=hostnames,
        verify_url=(env.get("PVIZ_TURNSTILE_VERIFY_URL") or CLOUDFLARE_VERIFY_URL).strip(),
        timeout=timeout,
    )


def validate_config(env: Mapping[str, str] = os.environ) -> ChallengeConfig:
    """Startup check (see the module docstring). Returns the configuration; raises
    ChallengeConfigError with a message that names variables, never their values."""
    cfg = load_config(env)
    if not cfg.enforced:
        return cfg
    if not cfg.secret_key:
        raise ChallengeConfigError(f"Turnstile is enforced ({cfg.environment}) but PVIZ_TURNSTILE_SECRET_KEY is not set")
    if not cfg.site_key:
        raise ChallengeConfigError(f"Turnstile is enforced ({cfg.environment}) but PVIZ_TURNSTILE_SITE_KEY is not set")
    if cfg.environment == "production":
        if cfg.uses_test_secret or TEST_SITE_KEY_RE.fullmatch(cfg.site_key):
            raise ChallengeConfigError("Cloudflare Turnstile test keys are not accepted in production")
        if cfg.verify_url != CLOUDFLARE_VERIFY_URL:
            raise ChallengeConfigError("PVIZ_TURNSTILE_VERIFY_URL may differ from Cloudflare's endpoint only "
                                       "outside production")
        if not cfg.hostnames:
            raise ChallengeConfigError("no expected Turnstile hostname: set PVIZ_TURNSTILE_HOSTNAMES or "
                                       "PVIZ_APP_FRONT_URL")
    return cfg


def public_config(env: Mapping[str, str] = os.environ) -> dict:
    """What the browser needs (GET /auth/challenge): never the secret."""
    cfg = load_config(env)
    return {
        "provider": "turnstile",
        "enforced": cfg.enforced,
        "site_key": cfg.site_key if cfg.enforced and cfg.site_key else None,
        "actions": {"signup": cfg.enforced, "password_reset": cfg.enforced, "feedback": cfg.enforced,
                    "login": "after_failures" if cfg.enforced else False},
    }


def is_enforced(env: Mapping[str, str] = os.environ) -> bool:
    return load_config(env).enforced


# ------------------------------------------------------------------------------ replay cache

_redis = None


def _replay_store():
    global _redis
    if _redis is None:
        import redis
        _redis = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"),
                                      socket_connect_timeout=2, socket_timeout=2)
    return _redis


def _first_presentation(token: str) -> bool:
    """False if this token was already presented to the API (replay). Valkey unavailable:
    True, and Siteverify (which refuses spent tokens itself) remains the authority."""
    key = "pviz:turnstile:seen:" + hashlib.sha256(token.encode("ascii")).hexdigest()
    try:
        return bool(_replay_store().set(key, b"1", nx=True, ex=REPLAY_TTL_SECONDS))
    except Exception as e:  # noqa: BLE001 (any store failure)
        security_event("challenge_replay_cache_unavailable", error=type(e).__name__)
        return True


# ------------------------------------------------------------------------------ verification

def _fail(action: str, reason: str, client_ip: Optional[str], **extra) -> ApiError:
    security_event("challenge_failed", action=action, reason=reason, net=net(client_ip), **extra)
    return ApiError(400, "challenge_failed",
                    "The verification check did not succeed. Complete it again and resubmit.")


def _unavailable(action: str, reason: str, client_ip: Optional[str], **extra) -> ApiError:
    security_event("challenge_unavailable", action=action, reason=reason, net=net(client_ip), **extra)
    return ApiError(503, "challenge_unavailable",
                    "The verification service is temporarily unavailable. Try again in a minute.", retry_after=30)


def _siteverify(cfg: ChallengeConfig, token: str, client_ip: Optional[str]) -> tuple[Optional[dict], str]:
    """(parsed answer, "") or (None, failure class). One retry with the same idempotency key."""
    form = {"secret": cfg.secret_key, "response": token, "idempotency_key": str(uuid.uuid4())}
    if client_ip:
        form["remoteip"] = client_ip
    reason = "unreachable"
    for _ in range(2):
        try:
            with httpx.Client(timeout=httpx.Timeout(cfg.timeout), follow_redirects=False, transport=_TRANSPORT) as c:
                r = c.post(cfg.verify_url, data=form)
        except httpx.TimeoutException as _exc:
            swallowed("services/challenge:_siteverify", _exc)
            reason = "timeout"
            continue
        except httpx.HTTPError as _exc:
            swallowed("services/challenge:_siteverify", _exc)
            reason = "unreachable"
            continue
        if r.status_code >= 500:
            reason = f"http_{r.status_code}"
            continue
        try:
            body = r.json()
        except ValueError:
            return None, "not_json"
        return (body, "") if isinstance(body, dict) else (None, "not_json")
    return None, reason


def verify(token: Optional[str], *, action: str, client_ip: Optional[str],
           env: Mapping[str, str] = os.environ) -> None:
    """Raise ApiError unless `token` is a fresh, valid Turnstile token for `action`. A no-op
    when the challenge is not enforced (development and test only)."""
    assert action in ACTIONS, action
    cfg = load_config(env)
    if not cfg.enforced:
        return
    if token is None or (isinstance(token, str) and token.strip() == ""):
        security_event("challenge_failed", action=action, reason="missing", net=net(client_ip))
        raise ApiError(400, "challenge_required", "Complete the verification check, then submit again.")
    if not isinstance(token, str) or len(token) > MAX_TOKEN_LENGTH or not _TOKEN_RE.fullmatch(token):
        raise _fail(action, "malformed", client_ip)
    if not cfg.secret_key:                       # validate_config prevents this at startup
        raise _unavailable(action, "not_configured", client_ip)
    if not _first_presentation(token):
        raise _fail(action, "replayed", client_ip)

    body, problem = _siteverify(cfg, token, client_ip)
    if body is None:
        raise _unavailable(action, problem, client_ip)
    codes = [c for c in body.get("error-codes") or [] if isinstance(c, str)]
    if body.get("success") is not True:
        if not codes or set(codes) & _TOKEN_REJECTED:
            raise _fail(action, "rejected", client_ip, codes=codes)
        raise _unavailable(action, "siteverify_error", client_ip, codes=codes)
    if not (cfg.uses_test_secret and cfg.environment != "production"):
        hostname = str(body.get("hostname") or "").lower()
        if hostname not in cfg.hostnames:
            raise _fail(action, "hostname_mismatch", client_ip)
        if body.get("action") != action:
            raise _fail(action, "action_mismatch", client_ip)
