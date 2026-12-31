# SPDX-License-Identifier: AGPL-3.0-only
# s0/account_tokens.py
"""
E-mail verification and password-reset tokens (AP-A02-06).

  * A token is 32 random bytes (secrets), sent to the user as 43 base64url characters.
  * Only SHA-256(token bytes) is stored (users.verification_token_hash / reset_token_hash);
    the plaintext exists only in the e-mail link and is never stored or logged.
  * Verification links expire after 24 h, reset links after 1 h.
  * One live token per purpose and user: issuing a new one replaces the stored digest, so
    every earlier link stops working.
  * Single use: redemption locks the user row (SELECT ... FOR UPDATE) and clears the digest
    in the same transaction. A concurrent redemption of the same token waits for the lock,
    then no longer matches, so exactly one succeeds.
  * A password change (reset or authenticated change, `set_password`) clears any reset token
    and bumps token_version, which revokes every session issued before.

Callers own the transaction: they commit after a successful call and roll back on errors.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from s0.models import TOKEN_DIGEST_BYTES, User
from s0.passwords import hash_password

TOKEN_BYTES = 32
VERIFICATION_TTL = timedelta(hours=24)
RESET_TTL = timedelta(hours=1)
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")


class TokenError(Exception):
    """A presented token was not accepted. code: 'invalid' (unknown, malformed or already
    used) or 'expired'."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class AlreadyVerified(Exception):
    pass


def _now(now: Optional[datetime]) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def new_token() -> tuple[str, bytes]:
    """(token for the link, digest to store)."""
    raw = secrets.token_bytes(TOKEN_BYTES)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii"), hashlib.sha256(raw).digest()


def token_digest(token: object) -> Optional[bytes]:
    """The digest of a presented token, or None if it is not a well-formed token."""
    if not isinstance(token, str) or not _TOKEN_RE.fullmatch(token):
        return None
    raw = base64.urlsafe_b64decode(token + "=")
    if len(raw) != TOKEN_BYTES or base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != token:
        return None
    return hashlib.sha256(raw).digest()


def _redeem(session: Session, column, token: object, expires_attr: str, now: datetime) -> User:
    digest = token_digest(token)
    if digest is None:
        raise TokenError("invalid")
    user = session.execute(select(User).where(column == digest).with_for_update()).scalar_one_or_none()
    stored = getattr(user, column.key, None) if user is not None else None
    if stored is None or len(stored) != TOKEN_DIGEST_BYTES or not hmac.compare_digest(stored, digest):
        raise TokenError("invalid")
    if getattr(user, expires_attr) <= now:
        raise TokenError("expired")
    return user


# ------------------------------------------------------------------------------ verification

def issue_verification_token(session: Session, user: User, *, now: Optional[datetime] = None) -> str:
    """Replace the user's verification token; returns the plaintext for the e-mail link."""
    if user.is_verified:
        raise AlreadyVerified()
    token, digest = new_token()
    user.verification_token_hash = digest
    user.verification_expires_at = _now(now) + VERIFICATION_TTL
    session.add(user)
    return token


def redeem_verification_token(session: Session, token: object, password: str, *,
                              now: Optional[datetime] = None) -> User:
    """Mark the token's user verified, set the password they chose and consume the token. Raises TokenError.
    Verification always sets the password, replacing any earlier one: an account that was created with a password
    before this rule (or by someone who typed another person's address) does not keep it. Sessions issued earlier stop
    working (token_version), the caller signs the verifying browser in afresh."""
    now = _now(now)
    user = _redeem(session, User.verification_token_hash, token, "verification_expires_at", now)
    set_password(session, user, password)
    user.is_verified = True
    user.verified_at = now
    user.verification_token_hash = None
    user.verification_expires_at = None
    session.add(user)
    return user


# ------------------------------------------------------------------------------ password reset

def issue_reset_token(session: Session, user: User, *, now: Optional[datetime] = None) -> Optional[str]:
    """Replace the user's reset token; returns the plaintext for the e-mail link, or None for
    an account that cannot sign in (inactive or suspended). Callers answer the request the
    same way in both cases."""
    if not user.is_active or user.suspended_at is not None:
        return None
    token, digest = new_token()
    user.reset_token_hash = digest
    user.reset_expires_at = _now(now) + RESET_TTL
    session.add(user)
    return token


def set_password(session: Session, user: User, new_password: str) -> None:
    """Set the password, clear any reset token and revoke every existing session."""
    user.password_hash = hash_password(new_password)
    user.reset_token_hash = None
    user.reset_expires_at = None
    user.token_version += 1
    session.add(user)


def redeem_reset_token(session: Session, token: object, new_password: str, *,
                       now: Optional[datetime] = None) -> User:
    """Set a new password with a reset token and consume the token. Raises TokenError."""
    user = _redeem(session, User.reset_token_hash, token, "reset_expires_at", _now(now))
    if not user.is_active or user.suspended_at is not None:
        raise TokenError("invalid")
    set_password(session, user, new_password)
    return user
