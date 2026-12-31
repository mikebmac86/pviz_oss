# SPDX-License-Identifier: AGPL-3.0-only
# s0/passwords.py
"""Password hashing for S0 accounts: the scheme of security.py (pbkdf2_sha256), so a hash
written by either verifies in the other. A NULL hash never verifies."""
from __future__ import annotations

import os
from typing import Optional

from passlib.context import CryptContext

# REMEDIATION Phase 2 item 5: the work factor is explicit. passlib's default for pbkdf2_sha256 is
# 29,000 iterations (2013); the current OWASP figure for PBKDF2-HMAC-SHA256 is 600,000. Hashes with
# fewer rounds still verify and are replaced at the next successful login (needs_rehash).
# PVIZ_PASSWORD_PBKDF2_ROUNDS may lower it OUTSIDE production only (test suites hash hundreds of
# passwords); in production the setting is ignored unless it raises the count.
DEFAULT_ROUNDS = 600_000


def _rounds(environ=os.environ) -> int:
    raw = (environ.get("PVIZ_PASSWORD_PBKDF2_ROUNDS") or "").strip()
    if not raw:
        return DEFAULT_ROUNDS
    try:
        n = int(raw)
    except ValueError:
        raise RuntimeError("PVIZ_PASSWORD_PBKDF2_ROUNDS is not a number") from None
    production = (environ.get("PVIZ_DEPLOYMENT_ENV") or "production").strip().lower() == "production"
    if n < 1000 or (production and n < DEFAULT_ROUNDS):
        raise RuntimeError(f"PVIZ_PASSWORD_PBKDF2_ROUNDS={n} is too low"
                           + (f" for production (minimum {DEFAULT_ROUNDS})" if production else " (minimum 1000)"))
    return n


ROUNDS = _rounds()
pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto", pbkdf2_sha256__rounds=ROUNDS)
# Verified when the e-mail is unknown, so "no such account" costs the same time as "wrong password".
_DUMMY_HASH = pwd_context.hash("pviz-no-such-account")


def hash_password(plain_password: str) -> str:
    return pwd_context.hash(plain_password)


def needs_rehash(password_hash: Optional[str]) -> bool:
    """True for a hash made with fewer rounds than configured (or another, deprecated scheme)."""
    if not password_hash:
        return False
    try:
        return bool(pwd_context.needs_update(password_hash))
    except (ValueError, TypeError):
        return False


def burn_verify(plain_password: str) -> None:
    """Spend one verification's time on a password that can match nothing."""
    try:
        pwd_context.verify(plain_password, _DUMMY_HASH)
    except (ValueError, TypeError):
        pass


def verify_password(plain_password: str, password_hash: Optional[str]) -> bool:
    if not password_hash:
        return False
    try:
        return pwd_context.verify(plain_password, password_hash)
    except (ValueError, TypeError):
        return False
