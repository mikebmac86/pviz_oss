# SPDX-License-Identifier: AGPL-3.0-only
# services/auth_guard.py
"""
Account-creation and sign-in guards beyond the per-route rate limits (PVIZ-RELAUNCH-009, WP F).

Login challenge after repeated failures
    Failed sign-ins are counted in Valkey for LOGIN_FAILURE_WINDOW (15 min) per client (the
    rate-limit subject: the address, or its /64 for IPv6) and per account (SHA-256 of the
    normalized e-mail; the address itself is not stored). Once either count reaches
    PVIZ_LOGIN_CHALLENGE_AFTER_FAILURES (default 5), every further sign-in attempt for that
    client or account must carry a Turnstile token (action "login"), even with the correct
    password, until the window passes. A correct sign-in clears the account's count. This is
    a challenge, never a lockout: the owner can always sign in by solving it. Only when the
    challenge is enforced (services.challenge); the store unreachable -> challenge required.

Signup velocity per network
    PVIZ_SIGNUP_PER_NETWORK_PER_DAY (default 50; 0 = off): accounts created in the last 24 h
    from the same signup network (users.signup_ip_prefix: /24 IPv4, /64 IPv6, indexed with
    created_at). Above it -> 429 signup_velocity_limited. Set high enough for shared NAT
    addresses (a school, an office); it bounds address rotation inside one network, which the
    per-address limits cannot see.

Per-account e-mail cooldowns (no extra state: derived from the token expiry columns)
    A verification or reset e-mail is not sent again within EMAIL_COOLDOWN (60 s) of the
    previous one; the answer to the caller is unchanged, so nothing is revealed.
"""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from s0.models import User
from s0.normalization import InvalidEmail, normalize_email, signup_ip_prefix
from services import challenge
from services.api_errors import ApiError
from services.rate_limit import rate_limit_subject
from services.security_events import net, security_event

LOGIN_FAILURE_WINDOW_SECONDS = 900
EMAIL_COOLDOWN = timedelta(seconds=60)


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    value = int(raw) if raw else default
    if value < 0:
        raise ValueError(f"{name} must be >= 0")
    return value


def login_challenge_threshold() -> int:
    return _int_env("PVIZ_LOGIN_CHALLENGE_AFTER_FAILURES", 5)


def signup_network_limit() -> int:
    return _int_env("PVIZ_SIGNUP_PER_NETWORK_PER_DAY", 50)


def _account_key(email: str) -> Optional[str]:
    try:
        norm = normalize_email(email)
    except InvalidEmail:
        return None
    return "pviz:authfail:acct:" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32]


def _keys(client_ip: Optional[str], email: str) -> list[str]:
    keys = [f"pviz:authfail:client:{rate_limit_subject(client_ip or 'unknown')}"]
    acct = _account_key(email)
    if acct:
        keys.append(acct)
    return keys


def check_login(token: Optional[str], *, client_ip: Optional[str], email: str) -> None:
    """Before checking a password: require a challenge if this client or account has failed
    too often recently (and the challenge is enforced)."""
    if not challenge.is_enforced():
        return
    threshold = login_challenge_threshold()
    if threshold == 0:
        return
    try:
        counts = challenge._replay_store().mget(_keys(client_ip, email))
        required = any(int(c or 0) >= threshold for c in counts)
    except Exception as e:  # noqa: BLE001
        security_event("login_guard_store_unavailable", error=type(e).__name__)
        required = True
    if required:
        if token is None or (isinstance(token, str) and not token.strip()):
            security_event("login_challenge_required", net=net(client_ip))
        challenge.verify(token, action="login", client_ip=client_ip)


def record_login_failure(*, client_ip: Optional[str], email: str) -> None:
    try:
        pipe = challenge._replay_store().pipeline()
        for key in _keys(client_ip, email):
            pipe.incr(key)
            pipe.expire(key, LOGIN_FAILURE_WINDOW_SECONDS, nx=True)
        pipe.execute()
    except Exception as e:  # noqa: BLE001
        security_event("login_guard_store_unavailable", error=type(e).__name__)


def clear_account_failures(email: str) -> None:
    acct = _account_key(email)
    if acct:
        try:
            challenge._replay_store().delete(acct)
        except Exception:  # noqa: BLE001
            pass


def check_signup_velocity(db: Session, client_ip: Optional[str], *, now: Optional[datetime] = None) -> None:
    limit = signup_network_limit()
    prefix = signup_ip_prefix(client_ip)
    if limit == 0 or prefix is None:
        return
    since = (now or datetime.now(timezone.utc)) - timedelta(hours=24)
    created = db.execute(select(func.count()).select_from(User).where(
        User.signup_ip_prefix == prefix, User.created_at >= since)).scalar_one()
    if created >= limit:
        security_event("signup_velocity_limited", net=prefix, created_24h=created, limit=limit)
        raise ApiError(429, "signup_velocity_limited",
                       "Too many accounts were created from your network today. Try again later.",
                       retry_after=3600)


def email_recently_sent(expires_at: Optional[datetime], ttl: timedelta, *, now: Optional[datetime] = None) -> bool:
    """Whether the token expiring at `expires_at` (issued ttl before it) was issued within
    the cooldown."""
    if expires_at is None:
        return False
    return (now or datetime.now(timezone.utc)) - (expires_at - ttl) < EMAIL_COOLDOWN
