# SPDX-License-Identifier: AGPL-3.0-only
"""S0 identity (AP-A02-05, AP-A02-09 data parts): normalized e-mail, registration and its
race, sign-in, OAuth identities, safe takeover, suspension, sessions, signup IP prefixes."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from conftest import make_user, run_concurrently


def _audit(db, action=None):
    from s0.models import AdminAudit
    q = select(AdminAudit).order_by(AdminAudit.id)
    if action:
        q = q.where(AdminAudit.action == action)
    return db.execute(q).scalars().all()


# ------------------------------------------------------------------------------ normalization

@pytest.mark.parametrize("raw, norm", [
    ("  Alice@Example.COM ", "alice@example.com"),
    ("A.L.I.C.E+news@gmail.com", "alice@gmail.com"),
    ("alice@GoogleMail.com", "alice@gmail.com"),
    ("first.last+tag@example.com", "first.last+tag@example.com"),   # not Gmail: kept
    ("bob@bücher.example", "bob@xn--bcher-kva.example"),
    ("ＡＢＣ@example.com", "abc@example.com"),                      # NFKC
    ("x@example.com.", "x@example.com"),
])
def test_normalize_email(raw, norm):
    from s0.normalization import normalize_email
    assert normalize_email(raw) == norm


@pytest.mark.parametrize("bad", ["", "no-at-sign", "@example.com", "a@", "a b@example.com", "a@localhost",
                                 "+tag@gmail.com", None])
def test_normalize_email_rejects(bad):
    from s0.normalization import InvalidEmail, normalize_email
    with pytest.raises(InvalidEmail):
        normalize_email(bad)


@pytest.mark.parametrize("ip, prefix", [
    ("203.0.113.77", "203.0.113.0/24"), ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
    ("::ffff:198.51.100.9", "198.51.100.0/24"), ("not-an-ip", None), (None, None)])
def test_signup_ip_prefix_keeps_only_the_network(ip, prefix):
    from s0.normalization import signup_ip_prefix
    assert signup_ip_prefix(ip) == prefix


def test_database_refuses_unnormalized_or_full_address_values(db):
    from s0.models import User
    for kw in ({"email_normalized": "Alice@Example.com"}, {"email_normalized": "a lice@example.com"},
               {"email_normalized": "alice@example.com", "signup_ip_prefix": "203.0.113.77/32"},
               {"email_normalized": "alice@example.com", "signup_ip_prefix": "2001:db8::/48"}):
        with pytest.raises(IntegrityError, match="ck_users_"):
            with db.begin_nested():
                db.add(User(email="alice@example.com", **kw))
                db.flush()


# ------------------------------------------------------------------------------ registration

def test_register_stores_normalized_identity_and_prefix_and_no_password(db):
    from s0 import identity
    user = identity.register_user(db, " Jo.Doe+x@Gmail.com ", client_ip="203.0.113.9")
    db.commit()
    row = db.execute(text("SELECT email, email_normalized, password_hash, signup_ip_prefix::text, is_verified "
                          "FROM users WHERE id = :i"), {"i": user.id}).one()
    assert row[0] == "Jo.Doe+x@Gmail.com" and row[1] == "jodoe@gmail.com"
    assert row[2] is None                                      # the password is chosen when the address is verified
    assert row[3] == "203.0.113.0/24" and row[4] is False


@pytest.mark.parametrize("second", ["jodoe@gmail.com", "J.O.D.O.E@googlemail.com", "JoDoe+other@gmail.com"])
def test_register_refuses_an_address_with_the_same_normalized_identity(db, second):
    from s0 import identity
    identity.register_user(db, "jo.doe@gmail.com")
    db.commit()
    with pytest.raises(identity.AccountError) as e:
        identity.register_user(db, second)
    assert e.value.code == "email_taken"
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM users")).scalar() == 1


def test_simultaneous_registrations_cannot_both_commit(new_session):
    """20 threads register spellings of one mailbox at the same instant: exactly one commits."""
    from s0 import identity
    spellings = [f"{'R.a.c.e' if i % 2 else 'race'}.user+{i}@{'googlemail' if i % 3 == 0 else 'gmail'}.com"
                 for i in range(20)]                           # all normalize to raceuser@gmail.com

    def attempt(i):
        s = new_session()
        try:
            identity.register_user(s, spellings[i])
            s.commit()
            return "ok"
        except identity.AccountError as e:
            s.rollback()
            return e.code
    results = [r for _, r in run_concurrently(attempt, 20)]
    assert results.count("ok") == 1 and results.count("email_taken") == 19, results
    s = new_session()
    assert s.execute(text("SELECT count(*) FROM users WHERE email_normalized = 'raceuser@gmail.com'")).scalar() == 1


def test_login_lookup_is_normalized_and_null_passwords_never_verify(db):
    from s0 import identity
    make_user(db, "Mixed.Case@Example.com", password="pw-1")
    oauth_only = make_user(db, "oauth@example.com", password=None)
    db.commit()
    assert identity.authenticate_password(db, "mixed.case@EXAMPLE.com", "pw-1") is not None
    assert identity.authenticate_password(db, "mixed.case@example.com", "wrong") is None
    assert identity.authenticate_password(db, "nobody@example.com", "pw-1") is None
    assert oauth_only.password_hash is None and identity.authenticate_password(db, "oauth@example.com", "") is None


# ------------------------------------------------------------------------------ OAuth identities

def _oauth(db, **kw):
    from s0 import identity
    args = dict(provider="github", subject="1001", email="dev@example.com", email_verified=True)
    args.update(kw)
    r = identity.resolve_oauth_login(db, **args)
    db.commit()
    return r


def test_first_oauth_sign_in_creates_a_verified_passwordless_account_and_audits(db):
    r = _oauth(db, client_ip="2001:db8:5:6::1")
    assert r.outcome == "created"
    assert r.user.is_verified and r.user.verified_at and r.user.password_hash is None
    assert str(r.user.signup_ip_prefix) == "2001:db8:5:6::/64"
    assert [a.action for a in _audit(db)] == ["account.created_oauth", "identity.linked"]


def test_returning_user_is_matched_on_provider_subject_even_after_the_provider_email_changes(db):
    from s0.models import UserIdentity, User
    first = _oauth(db)
    again = _oauth(db, email="new-address@example.org", email_verified=True)
    unverified = _oauth(db, email="third@example.net", email_verified=False)   # irrelevant when returning
    assert again.outcome == unverified.outcome == "returning"
    assert again.user.id == unverified.user.id == first.user.id
    assert db.execute(select(User)).scalars().all() == [first.user]          # no second account
    ident = db.execute(select(UserIdentity)).scalar_one()
    assert ident.email == "third@example.net" and ident.email_verified is False
    assert first.user.email == "dev@example.com"                            # account e-mail unchanged


def test_returning_identity_wins_over_an_email_that_now_belongs_to_another_account(db):
    a = _oauth(db, subject="1", email="a@example.com")
    b = make_user(db, "b@example.com")
    db.commit()
    r = _oauth(db, subject="1", email="b@example.com")
    assert r.user.id == a.user.id != b.id


def test_first_sign_in_with_an_unverified_or_missing_provider_email_is_refused(db):
    from s0 import identity
    make_user(db, "victim@example.com", verified=False)
    db.commit()
    for kw in ({"email_verified": False}, {"email": None}, {"email": "victim@example.com", "email_verified": False},
               {"email_verified": "true"}):          # only an explicit boolean True counts
        with pytest.raises(identity.AccountError) as e:
            _oauth(db, subject="77", **{"email": "victim@example.com", **kw})
        assert e.value.code == "provider_email_unverified"
        db.rollback()
    assert db.execute(text("SELECT count(*) FROM user_identities")).scalar() == 0


def test_first_sign_in_links_to_an_existing_verified_account(db):
    u = make_user(db, "Owner@Example.com", password="pw-1")
    db.commit()
    r = _oauth(db, provider="google", subject="g-9", email="owner@example.com")
    assert r.outcome == "linked_existing" and r.user.id == u.id
    assert r.user.password_hash is not None and r.user.token_version == 1     # nothing revoked


def test_pre_hijacked_unverified_account_is_taken_over_safely(db):
    """An attacker pre-registers the victim's address with a password and holds a session; the
    victim then signs in with a provider-verified e-mail."""
    from s0 import identity
    from s0.passwords import hash_password
    attacker_user = identity.register_user(db, "victim@example.com")
    attacker_user.password_hash = hash_password("attacker-pw")      # accounts made before the change could carry one
    attacker_user.verification_token_hash = b"\x01" * 32               # a pending verification link
    attacker_user.verification_expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
    db.commit()
    attacker_claims = {"sub": str(attacker_user.id), "ver": attacker_user.token_version}
    assert identity.session_is_current(attacker_user, attacker_claims)
    r = _oauth(db, email="Victim@Example.com")
    db.refresh(r.user)
    assert r.outcome == "takeover_unverified" and r.user.id == attacker_user.id
    assert r.user.password_hash is None and r.user.is_verified and r.user.verification_token_hash is None
    assert identity.authenticate_password(db, "victim@example.com", "attacker-pw") is None
    assert not identity.session_is_current(r.user, attacker_claims)            # session revoked
    assert r.user.verification_expires_at is None                               # pending link cleared
    take = _audit(db, "account.takeover_unverified")
    assert len(take) == 1 and take[0].target_user_id == r.user.id
    assert take[0].details == {"provider": "github", "password_removed": True, "sessions_revoked": True}


def test_duplicate_identity_associations_are_impossible(db):
    from s0.models import UserIdentity
    u1, u2 = make_user(db), make_user(db)
    db.add(UserIdentity(user_id=u1.id, provider="github", subject="42"))
    db.flush()
    with pytest.raises(IntegrityError, match="uq_user_identities_provider_subject"):
        with db.begin_nested():
            db.add(UserIdentity(user_id=u2.id, provider="github", subject="42"))
            db.flush()
    with pytest.raises(IntegrityError, match="uq_user_identities_user_id_provider"):
        with db.begin_nested():
            db.add(UserIdentity(user_id=u1.id, provider="github", subject="43"))
            db.flush()
    with pytest.raises(IntegrityError, match="ck_user_identities_provider_known"):
        with db.begin_nested():
            db.add(UserIdentity(user_id=u1.id, provider="gitlab", subject="1"))
            db.flush()


def test_an_identity_cannot_be_reassigned_to_another_user(db):
    a = _oauth(db, subject="500", email="a@example.com")
    b = make_user(db, "b@example.com")
    db.commit()
    with pytest.raises(IntegrityError, match="cannot be reassigned"):
        db.execute(text("UPDATE user_identities SET user_id = :b"), {"b": b.id})
    db.rollback()
    with pytest.raises(IntegrityError, match="cannot be reassigned"):
        db.execute(text("UPDATE user_identities SET subject = '501'"))
    db.rollback()
    db.execute(text("UPDATE user_identities SET email = 'x@example.com', last_used_at = now()"))  # allowed
    db.commit()
    assert db.execute(text("SELECT user_id FROM user_identities")).scalar() == a.user.id


def test_conflicting_identity_of_the_same_provider_is_refused(db):
    from s0 import identity
    first = _oauth(db, subject="700", email="me@example.com")
    with pytest.raises(identity.AccountError) as e:
        _oauth(db, subject="701", email="me@example.com")      # a second GitHub account, same e-mail
    assert e.value.code == "identity_conflict"
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM user_identities")).scalar() == 1
    assert _oauth(db, provider="google", subject="g1", email="me@example.com").user.id == first.user.id


def test_simultaneous_first_sign_ins_of_one_identity_create_one_account(new_session):
    from s0 import identity

    def attempt(i):
        s = new_session()
        try:
            r = identity.resolve_oauth_login(s, provider="github", subject="9000", email="same@example.com",
                                             email_verified=True)
            s.commit()
            return r.user.id
        except identity.AccountError as e:
            s.rollback()
            return e.code
    results = [r for _, r in run_concurrently(attempt, 8)]
    ids = {r for r in results if isinstance(r, uuid.UUID)}
    assert len(ids) == 1, results
    s = new_session()
    assert s.execute(text("SELECT count(*) FROM users")).scalar() == 1
    assert s.execute(text("SELECT count(*) FROM user_identities")).scalar() == 1


def test_suspended_accounts_cannot_sign_in(db):
    from s0 import identity
    admin = make_user(db, "admin@example.com", is_admin=True)
    r = _oauth(db, subject="31", email="s@example.com")
    pw_user = make_user(db, "pw@example.com", password="pw-1")
    identity.suspend_user(db, r.user, actor_user_id=admin.id, reason="abuse report #12")
    identity.suspend_user(db, pw_user, actor_user_id=admin.id, reason="abuse")
    db.commit()
    for call in (lambda: _oauth(db, subject="31", email="s@example.com"),
                 lambda: identity.authenticate_password(db, "pw@example.com", "pw-1")):
        with pytest.raises(identity.AccountError) as e:
            call()
        assert e.value.code == "suspended"
        db.rollback()


# ------------------------------------------------------------------------------ suspension, sessions

def test_suspension_data_revokes_sessions_and_is_audited(db):
    from s0 import identity
    admin = make_user(db, "admin@example.com", is_admin=True)
    u = make_user(db)
    db.commit()
    claims = {"sub": str(u.id), "ver": u.token_version}
    identity.suspend_user(db, u, actor_user_id=admin.id, reason="r" * 600)
    db.commit()
    row = db.execute(text("SELECT suspended_at, suspended_reason, token_version FROM users WHERE id = :i"),
                     {"i": u.id}).one()
    assert row[0] is not None and len(row[1]) == 500 and row[2] == 2
    assert not identity.session_is_current(u, claims)
    audit = _audit(db, "account.suspended")[0]
    assert (audit.actor_kind, audit.actor_user_id, audit.target_user_id) == ("admin", admin.id, u.id)
    identity.unsuspend_user(db, u, actor_user_id=admin.id)
    db.commit()
    assert u.suspended_at is None and identity.session_is_current(u, {"sub": str(u.id), "ver": 2})
    with pytest.raises(IntegrityError, match="ck_users_suspension_reason"):
        db.execute(text("UPDATE users SET suspended_reason = 'x', suspended_at = NULL WHERE id = :i"), {"i": u.id})


def test_session_revocation_through_token_version(db):
    from s0 import identity
    u = make_user(db)
    db.commit()
    old = {"sub": str(u.id), "ver": 1}
    assert identity.session_is_current(u, old)
    identity.revoke_sessions(db, u)
    db.commit()
    assert not identity.session_is_current(u, old) and identity.session_is_current(u, {"sub": str(u.id), "ver": 2})
    assert not identity.session_is_current(u, {"sub": str(uuid.uuid4()), "ver": 2})
    with pytest.raises(IntegrityError, match="ck_users_token_version_positive"):
        db.execute(text("UPDATE users SET token_version = 0"))


def test_signup_ip_prefixes_are_purged_after_retention(db):
    from s0 import identity
    old = make_user(db, signup_ip_prefix="203.0.113.0/24")
    new = make_user(db, signup_ip_prefix="198.51.100.0/24")
    db.execute(text("UPDATE users SET created_at = now() - interval '31 days' WHERE id = :i"), {"i": old.id})
    db.commit()
    assert identity.purge_signup_ip_prefixes(db) == 1
    db.commit()
    rows = dict(db.execute(text("SELECT id, signup_ip_prefix::text FROM users")).all())
    assert rows[old.id] is None and rows[new.id] == "198.51.100.0/24"
    assert identity.purge_signup_ip_prefixes(db, retention=timedelta(0), now=datetime.now(timezone.utc)) == 1
