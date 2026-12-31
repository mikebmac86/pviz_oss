# SPDX-License-Identifier: AGPL-3.0-only
# s0/identity.py
"""
Accounts on the S0 schema: password registration and sign-in, OAuth identities, suspension,
session revocation and signup IP retention (AP-A02-05, AP-A02-09 data parts).

Every lookup by e-mail goes through s0.normalization.normalize_email, and uniqueness is the
database's: users.email_normalized is UNIQUE, so two simultaneous registrations of the same
normalized address cannot both commit (the second gets EmailTaken).

OAuth sign-in (`resolve_oauth_login`):
  1. A returning identity is matched on (provider, subject) only. The provider's current
     e-mail is recorded on the identity but never used to choose the account, so a changed
     provider e-mail neither creates a new account nor moves the identity.
  2. A first sign-in may use the e-mail only if the provider explicitly marks it verified:
       - no account with that normalized e-mail: create a verified, password-less account;
       - a verified account: link the identity to it, unless that account already has a
         different identity of the same provider (refused: identity_conflict);
       - an UNVERIFIED account (possibly pre-registered by someone else, the P2a rule):
         take it over safely: password removed, token_version bumped (every session
         revoked), pending verification/reset tokens cleared, account marked verified.
  3. Identities are never reassigned: (provider, subject) is UNIQUE, one identity per
     provider per user, and a trigger refuses any change of user_id, provider or subject.
  Links, creations and takeovers are written to admin_audit in the same transaction.

Callers own the transaction: they commit after a successful call and roll back on errors.
"""
from __future__ import annotations

from services.trace import swallowed, warn_swallowed  # trace component (docs/DEBUGGING.md)

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from s0 import audit
from s0.models import OAUTH_PROVIDERS, User, UserIdentity
from s0.normalization import InvalidEmail, normalize_email, signup_ip_prefix
from s0.passwords import burn_verify, hash_password, needs_rehash, verify_password

# Signup IP prefixes are kept this long, then cleared (purge_signup_ip_prefixes).
SIGNUP_IP_RETENTION = timedelta(days=30)


class AccountError(Exception):
    """An account operation was refused. code is stable and safe to show."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class OAuthResult:
    user: User
    outcome: str  # returning | created | linked_existing | takeover_unverified


def _now(now: Optional[datetime]) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _constraint(e: IntegrityError) -> str:
    return getattr(getattr(getattr(e, "orig", None), "diag", None), "constraint_name", None) or ""


def _require_usable(user: User) -> None:
    if user.suspended_at is not None:
        raise AccountError("suspended")
    if not user.is_active:
        raise AccountError("inactive")


# ------------------------------------------------------------------------------ lookup

def find_user_by_email(session: Session, email: str, *, for_update: bool = False) -> Optional[User]:
    try:
        norm = normalize_email(email)
    except InvalidEmail:
        return None
    q = select(User).where(User.email_normalized == norm)
    if for_update:
        q = q.with_for_update()
    return session.execute(q).scalar_one_or_none()


# ------------------------------------------------------------------------------ passwords

def register_user(session: Session, email: str, *, client_ip: Optional[str] = None) -> User:
    """Create an unverified account with NO password. The caller then issues its verification link
    (s0.account_tokens.issue_verification_token) in the same transaction; the password is set when the link is redeemed
    (redeem_verification_token), so only the owner of the address ever chooses one.
    Raises AccountError('invalid_email') or AccountError('email_taken')."""
    try:
        norm = normalize_email(email)
    except InvalidEmail:
        raise AccountError("invalid_email") from None
    user = User(email=email.strip(), email_normalized=norm, password_hash=None, signup_ip_prefix=signup_ip_prefix(client_ip))
    try:
        with session.begin_nested():
            session.add(user)
            session.flush()
    except IntegrityError as e:
        if _constraint(e) == "uq_users_email_normalized":
            raise AccountError("email_taken") from None
        raise
    return user


def authenticate_password(session: Session, email: str, password: str) -> Optional[User]:
    """The account for these credentials, or None. A correct password on a suspended or
    inactive account raises AccountError instead."""
    user = find_user_by_email(session, email)
    if user is None:
        burn_verify(password)       # same cost as a wrong password: no timing answer to "is there an account?"
        return None
    if not user.password_hash:
        # An account made through GitHub or Google has no password. Without this the answer comes back at once, which
        # tells a caller that the address has an account (2026-12 security review): spend a verification's time.
        burn_verify(password)
        return None
    if not verify_password(password, user.password_hash):
        return None
    _require_usable(user)
    if needs_rehash(user.password_hash):
        # REMEDIATION Phase 2 item 5: a hash below the configured work factor is replaced now, while
        # the plain password is at hand. A failure here must never fail the login.
        try:
            user.password_hash = hash_password(password)
            session.commit()
        except Exception as _exc:
            warn_swallowed("s0/identity:authenticate_password", _exc)
            session.rollback()
    return user


# ------------------------------------------------------------------------------ sessions

def revoke_sessions(session: Session, user: User) -> None:
    user.token_version += 1
    session.add(user)


def session_is_current(user: Optional[User], claims: Mapping[str, Any]) -> bool:
    """Whether a decoded session token (claims 'sub', 'ver') still names a usable session of
    `user`: same account, same token_version, not suspended, active."""
    return (
        user is not None
        and str(claims.get("sub")) == str(user.id)
        and claims.get("ver") == user.token_version
        and user.is_active
        and user.suspended_at is None
    )


# ------------------------------------------------------------------------------ OAuth

def resolve_oauth_login(
    session: Session,
    *,
    provider: str,
    subject: str,
    email: Optional[str],
    email_verified: bool,
    client_ip: Optional[str] = None,
    now: Optional[datetime] = None,
) -> OAuthResult:
    """The account for an OAuth sign-in (see the module docstring). Raises AccountError:
    unknown_provider, missing_subject, provider_email_unverified, invalid_email,
    identity_conflict, suspended, inactive."""
    if provider not in OAUTH_PROVIDERS:
        raise AccountError("unknown_provider")
    subject = str(subject or "").strip()
    if not subject or len(subject) > 255:
        raise AccountError("missing_subject")
    now = _now(now)
    reported = email.strip() if isinstance(email, str) and 0 < len(email.strip()) <= 320 else None

    # 1. Returning identity: (provider, subject) decides; the e-mail does not.
    ident = session.execute(
        select(UserIdentity).where(UserIdentity.provider == provider, UserIdentity.subject == subject)
        .with_for_update()
    ).scalar_one_or_none()
    if ident is not None:
        user = session.get(User, ident.user_id, with_for_update=True)
        _require_usable(user)
        ident.email, ident.email_verified, ident.last_used_at = reported, email_verified is True, now
        session.add(ident)
        return OAuthResult(user, "returning")

    # 2. First sign-in with this identity: only a provider-verified e-mail may be used.
    if reported is None or email_verified is not True:
        raise AccountError("provider_email_unverified")
    try:
        norm = normalize_email(reported)
    except InvalidEmail:
        raise AccountError("invalid_email") from None

    user = session.execute(select(User).where(User.email_normalized == norm).with_for_update()).scalar_one_or_none()
    if user is None:
        user = User(email=reported, email_normalized=norm, password_hash=None, is_verified=True, verified_at=now,
                    signup_ip_prefix=signup_ip_prefix(client_ip))
        try:
            with session.begin_nested():
                session.add(user)
                session.flush()
            outcome = "created"
            audit.record(session, audit.ACCOUNT_CREATED_OAUTH, target_user_id=user.id, details={"provider": provider})
        except IntegrityError as e:
            if _constraint(e) != "uq_users_email_normalized":
                raise
            # Created concurrently by another sign-in: continue with that account.
            user = session.execute(
                select(User).where(User.email_normalized == norm).with_for_update()).scalar_one()
            outcome = None
    else:
        outcome = None

    if outcome is None:
        _require_usable(user)
        existing = session.execute(
            select(UserIdentity).where(UserIdentity.user_id == user.id, UserIdentity.provider == provider)
        ).scalar_one_or_none()
        if existing is not None:
            if existing.subject == subject:   # linked concurrently by the same sign-in
                return OAuthResult(user, "returning")
            raise AccountError("identity_conflict")
        if not user.is_verified:
            had_password = user.password_hash is not None
            user.password_hash = None
            user.token_version += 1
            user.verification_token_hash = user.verification_expires_at = None
            user.reset_token_hash = user.reset_expires_at = None
            user.is_verified, user.verified_at = True, now
            session.add(user)
            outcome = "takeover_unverified"
            audit.record(session, audit.ACCOUNT_TAKEOVER_UNVERIFIED, target_user_id=user.id,
                         details={"provider": provider, "password_removed": had_password, "sessions_revoked": True})
        else:
            outcome = "linked_existing"

    ident = UserIdentity(user_id=user.id, provider=provider, subject=subject, email=reported, email_verified=True,
                         last_used_at=now)
    try:
        with session.begin_nested():
            session.add(ident)
            session.flush()
    except IntegrityError:
        raise AccountError("identity_conflict") from None
    audit.record(session, audit.IDENTITY_LINKED, target_user_id=user.id,
                 details={"provider": provider, "subject": subject, "outcome": outcome})
    return OAuthResult(user, outcome)


# ------------------------------------------------------------------------------ administration

def suspend_user(session: Session, user: User, *, actor_user_id: uuid.UUID, reason: str,
                 now: Optional[datetime] = None) -> None:
    """Suspend the account and revoke its sessions (admin action, audited)."""
    user.suspended_at = _now(now)
    user.suspended_reason = reason[:500]
    user.token_version += 1
    session.add(user)
    audit.record(session, audit.ACCOUNT_SUSPENDED, actor_kind="admin", actor_user_id=actor_user_id,
                 target_user_id=user.id, details={"reason": user.suspended_reason})


def unsuspend_user(session: Session, user: User, *, actor_user_id: uuid.UUID) -> None:
    user.suspended_at = None
    user.suspended_reason = None
    session.add(user)
    audit.record(session, audit.ACCOUNT_UNSUSPENDED, actor_kind="admin", actor_user_id=actor_user_id,
                 target_user_id=user.id)


def purge_signup_ip_prefixes(session: Session, *, retention: timedelta = SIGNUP_IP_RETENTION,
                             now: Optional[datetime] = None) -> int:
    """Clear signup_ip_prefix on accounts older than the retention period; returns the count."""
    cutoff = _now(now) - retention
    result = session.execute(
        update(User).where(User.signup_ip_prefix.is_not(None), User.created_at < cutoff)
        .values(signup_ip_prefix=None).execution_options(synchronize_session=False))
    return result.rowcount or 0
