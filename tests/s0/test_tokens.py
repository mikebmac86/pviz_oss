# SPDX-License-Identifier: AGPL-3.0-only
"""S0 hashed verification and reset tokens (AP-A02-06), against the S0 schema.

These are the S0 counterparts of the P1 known-defect tests
tests/backend/test_known_defects.py::test_{verification,reset}_token_not_stored_in_plaintext,
which since P4b/S2 run (without xfail) against the application on S0."""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from conftest import make_user, run_concurrently

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)


def _row_text(db, user_id) -> str:
    """Every column of the user's row (bytea as hex), as stored."""
    return db.execute(text("SELECT row_to_json(u)::text FROM users u WHERE id = :i"), {"i": user_id}).scalar()


def _register(db, email="t@example.com"):
    from s0 import identity
    from s0.account_tokens import issue_verification_token
    user = identity.register_user(db, email)
    token = issue_verification_token(db, user, now=NOW)
    db.commit()
    return user, token


# ------------------------------------------------------------------------------ format and storage

def test_tokens_are_32_random_bytes_and_only_their_sha256_is_stored(db, caplog):
    import base64
    from s0.account_tokens import issue_reset_token
    caplog.set_level(logging.DEBUG)
    user, vtoken = _register(db)
    rtoken = issue_reset_token(db, user, now=NOW)
    db.commit()
    for token, column in ((vtoken, "verification_token_hash"), (rtoken, "reset_token_hash")):
        raw = base64.urlsafe_b64decode(token + "=")
        assert len(token) == 43 and len(raw) == 32
        stored = db.execute(text(f"SELECT {column} FROM users WHERE id = :i"), {"i": user.id}).scalar()
        assert bytes(stored) == hashlib.sha256(raw).digest()
        assert token not in _row_text(db, user.id) and raw.hex() not in _row_text(db, user.id)
        assert token not in caplog.text
    assert vtoken != rtoken


def test_schema_refuses_anything_but_a_digest_with_an_expiry(db):
    u = make_user(db, verified=False)
    db.commit()
    for sql, ck in (("UPDATE users SET verification_token_hash = 'plain-token'::bytea, "
                     "verification_expires_at = now() WHERE id = :i", "ck_users_verification_token_digest"),
                    ("UPDATE users SET reset_token_hash = sha256('x'::bytea) WHERE id = :i", "ck_users_reset_token_pair")):
        with pytest.raises(IntegrityError, match=ck):
            db.execute(text(sql), {"i": u.id})
        db.rollback()


@pytest.mark.parametrize("bad", ["", "short", "A" * 44, "!" * 43, None, 123, "A" * 42 + "B"])
def test_malformed_tokens_are_invalid(db, bad):
    from s0.account_tokens import TokenError, redeem_verification_token, token_digest
    if bad == "A" * 42 + "B":
        assert token_digest(bad) is None             # non-canonical base64 tail
    with pytest.raises(TokenError) as e:
        redeem_verification_token(db, bad, "new-password-1")
    assert e.value.code == "invalid"


# ------------------------------------------------------------------------------ verification

def test_successful_verification(db):
    from s0.account_tokens import redeem_verification_token
    user, token = _register(db)
    u = redeem_verification_token(db, token, "new-password-1", now=NOW + timedelta(hours=23))
    db.commit()
    assert u.id == user.id and u.is_verified and u.verified_at == NOW + timedelta(hours=23)
    assert u.verification_token_hash is None and u.verification_expires_at is None
    assert u.password_hash is not None and "new-password-1" not in u.password_hash
    assert u.token_version == 2                                  # setting the password ended every earlier session


def test_expired_verification(db):
    from s0.account_tokens import TokenError, redeem_verification_token
    user, token = _register(db)
    with pytest.raises(TokenError) as e:
        redeem_verification_token(db, token, "new-password-1", now=NOW + timedelta(hours=24))
    assert e.value.code == "expired"
    db.rollback()
    assert not db.get(type(user), user.id).is_verified


def test_replayed_verification_token(db):
    from s0.account_tokens import TokenError, redeem_verification_token
    _, token = _register(db)
    redeem_verification_token(db, token, "new-password-1", now=NOW)
    db.commit()
    with pytest.raises(TokenError) as e:
        redeem_verification_token(db, token, "new-password-1", now=NOW)
    assert e.value.code == "invalid"


def test_resend_invalidates_the_previous_verification_token(db):
    from s0.account_tokens import TokenError, issue_verification_token, redeem_verification_token
    user, first = _register(db)
    second = issue_verification_token(db, user, now=NOW + timedelta(minutes=5))
    db.commit()
    with pytest.raises(TokenError):
        redeem_verification_token(db, first, "new-password-1", now=NOW + timedelta(minutes=6))
    db.rollback()
    assert redeem_verification_token(db, second, "new-password-1", now=NOW + timedelta(minutes=6)).is_verified
    db.commit()


def test_verified_accounts_get_no_new_verification_token(db):
    from s0.account_tokens import AlreadyVerified, issue_verification_token
    with pytest.raises(AlreadyVerified):
        issue_verification_token(db, make_user(db, verified=True))


def test_concurrent_verification_redemption_succeeds_once(new_session, db):
    from s0.account_tokens import TokenError, redeem_verification_token
    _, token = _register(db)

    def attempt(i):
        s = new_session()
        try:
            redeem_verification_token(s, token, "new-password-1", now=NOW)
            s.commit()
            return "ok"
        except TokenError as e:
            s.rollback()
            return e.code
    results = [r for _, r in run_concurrently(attempt, 12)]
    assert results.count("ok") == 1 and results.count("invalid") == 11, results


# ------------------------------------------------------------------------------ password reset

def test_successful_password_reset_revokes_sessions(db):
    from s0 import identity
    from s0.account_tokens import issue_reset_token, redeem_reset_token
    user, _ = _register(db)
    claims = {"sub": str(user.id), "ver": user.token_version}
    token = issue_reset_token(db, user, now=NOW)
    db.commit()
    u = redeem_reset_token(db, token, "new-password", now=NOW + timedelta(minutes=59))
    db.commit()
    assert u.reset_token_hash is None and u.reset_expires_at is None and u.token_version == 2
    assert identity.authenticate_password(db, "t@example.com", "new-password") is not None
    assert identity.authenticate_password(db, "t@example.com", "old-password") is None
    assert not identity.session_is_current(u, claims)


def test_expired_reset_token(db):
    from s0.account_tokens import TokenError, issue_reset_token, redeem_reset_token
    user, _ = _register(db)
    token = issue_reset_token(db, user, now=NOW)
    db.commit()
    with pytest.raises(TokenError) as e:
        redeem_reset_token(db, token, "new-password", now=NOW + timedelta(hours=1))
    assert e.value.code == "expired"


def test_replayed_reset_token(db):
    from s0.account_tokens import TokenError, issue_reset_token, redeem_reset_token
    user, _ = _register(db)
    token = issue_reset_token(db, user, now=NOW)
    db.commit()
    redeem_reset_token(db, token, "new-password-1", now=NOW)
    db.commit()
    with pytest.raises(TokenError) as e:
        redeem_reset_token(db, token, "new-password-2", now=NOW)
    assert e.value.code == "invalid"


def test_a_new_reset_request_invalidates_the_previous_link(db):
    from s0.account_tokens import TokenError, issue_reset_token, redeem_reset_token
    user, _ = _register(db)
    first = issue_reset_token(db, user, now=NOW)
    second = issue_reset_token(db, user, now=NOW)
    db.commit()
    with pytest.raises(TokenError):
        redeem_reset_token(db, first, "x-password", now=NOW)
    db.rollback()
    redeem_reset_token(db, second, "x-password", now=NOW)


def test_password_change_invalidates_outstanding_reset_tokens_and_sessions(db):
    from s0.account_tokens import TokenError, issue_reset_token, redeem_reset_token, set_password
    user, _ = _register(db)
    token = issue_reset_token(db, user, now=NOW)
    db.commit()
    set_password(db, user, "changed-while-logged-in")
    db.commit()
    assert user.token_version == 2
    with pytest.raises(TokenError):
        redeem_reset_token(db, token, "attacker-choice", now=NOW)


def test_suspended_or_inactive_accounts_cannot_reset(db):
    from s0.account_tokens import TokenError, issue_reset_token, redeem_reset_token
    from datetime import datetime as dt
    suspended = make_user(db, suspended_at=dt.now(timezone.utc))
    inactive = make_user(db, is_active=False)
    assert issue_reset_token(db, suspended) is None and issue_reset_token(db, inactive) is None
    active = make_user(db)
    token = issue_reset_token(db, active, now=NOW)
    active.suspended_at = NOW
    db.commit()
    with pytest.raises(TokenError):
        redeem_reset_token(db, token, "p", now=NOW)


def test_concurrent_reset_redemption_succeeds_once(new_session, db):
    from s0.account_tokens import TokenError, issue_reset_token, redeem_reset_token
    user, _ = _register(db)
    token = issue_reset_token(db, user, now=NOW)
    db.commit()

    def attempt(i):
        s = new_session()
        try:
            redeem_reset_token(s, token, f"password-{i}", now=NOW)
            s.commit()
            return "ok"
        except TokenError as e:
            s.rollback()
            return e.code
    results = [r for _, r in run_concurrently(attempt, 12)]
    assert results.count("ok") == 1 and results.count("invalid") == 11, results
    assert db.execute(text("SELECT token_version FROM users WHERE id = :i"), {"i": user.id}).scalar() == 2


# ------------------------------------------------------------------------------ the P1 defect scenario

def test_p1_defect_scenario_holds_on_s0(db):
    """test_known_defects AP-A02-06, replayed on S0: after signup and a reset request, neither
    plaintext token appears anywhere in the users row."""
    from s0.account_tokens import issue_reset_token
    user, vtoken = _register(db, "p1@example.com")
    rtoken = issue_reset_token(db, user, now=NOW)
    db.commit()
    row = _row_text(db, user.id)
    assert vtoken not in row and rtoken not in row


def test_registration_sets_no_password_and_verification_sets_the_chosen_one(db):
    from s0.account_tokens import redeem_verification_token
    from s0.passwords import verify_password
    user, token = _register(db)
    assert user.password_hash is None
    u = redeem_verification_token(db, token, "chosen-password-1", now=NOW)
    assert verify_password("chosen-password-1", u.password_hash)


def test_verification_replaces_a_password_the_account_already_had(db):
    """An account created before the password moved to verification may carry one typed by another person."""
    from s0.account_tokens import redeem_verification_token
    from s0.passwords import hash_password, verify_password
    user, token = _register(db)
    user.password_hash = hash_password("typed-by-someone-else")
    db.commit()
    u = redeem_verification_token(db, token, "the-owners-choice-1", now=NOW)
    assert verify_password("the-owners-choice-1", u.password_hash)
    assert not verify_password("typed-by-someone-else", u.password_hash)


def test_a_rejected_verification_changes_no_password(db):
    from s0.account_tokens import TokenError, redeem_verification_token
    user, token = _register(db)
    with pytest.raises(TokenError):
        redeem_verification_token(db, token, "never-applied-1", now=NOW + timedelta(hours=25))
    db.rollback()
    assert db.get(type(user), user.id).password_hash is None
