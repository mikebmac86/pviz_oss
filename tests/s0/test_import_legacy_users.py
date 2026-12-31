# SPDX-License-Identifier: AGPL-3.0-only
"""deploy/ops/import_legacy_users.py: carrying legacy accounts into S0 (real PostgreSQL 16).

The legacy database is simulated by a `users` table with the legacy columns. The target is the
migrated S0 evidence database (cleaned after each test by the `db` fixture)."""
from __future__ import annotations

import importlib.util
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

SCRIPT = "/deploy/ops/import_legacy_users.py"
LEGACY_DDL = """
CREATE TABLE users (
  id uuid PRIMARY KEY, email text UNIQUE NOT NULL, password_hash text NOT NULL,
  plan text NOT NULL DEFAULT 'FREE', is_active boolean NOT NULL DEFAULT true,
  is_admin boolean NOT NULL DEFAULT false, is_verified boolean NOT NULL DEFAULT false,
  verification_token text, verification_expires_at timestamptz, reset_token text,
  reset_expires_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
  token_version integer NOT NULL DEFAULT 1)
"""
T0 = datetime(2025, 3, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def imp():
    spec = importlib.util.spec_from_file_location("import_legacy_users", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def legacy(empty_db):
    eng = create_engine(empty_db)
    with eng.begin() as c:
        c.execute(text(LEGACY_DDL))

    def add(email, password="pw-one", **kw):
        from s0.passwords import hash_password
        row = {"id": uuid.uuid4(), "email": email, "password_hash": hash_password(password) if password else "x",
               "is_active": True, "is_admin": False, "is_verified": True, "created_at": T0,
               "token_version": 3, "verification_token": "PLAINTEXT-V", "reset_token": "PLAINTEXT-R"}
        row.update(kw)
        with eng.begin() as c:
            c.execute(text(
                "INSERT INTO users (id, email, password_hash, is_active, is_admin, is_verified, created_at, "
                "token_version, verification_token, verification_expires_at, reset_token, reset_expires_at) "
                "VALUES (:id, :email, :password_hash, :is_active, :is_admin, :is_verified, :created_at, "
                ":token_version, :verification_token, now(), :reset_token, now())"), row)
        return row["id"]

    yield empty_db, add, eng
    eng.dispose()


def _run(imp, monkeypatch, capsys, legacy_url, s0_url, *args):
    monkeypatch.setenv("LEGACY_DATABASE_URL", legacy_url)
    monkeypatch.setenv("DATABASE_URL", s0_url)
    rc = imp.main(list(args))
    cap = capsys.readouterr()
    return rc, (json.loads(cap.out) if cap.out.strip() else None), cap.err


def _users(db):
    return {r.email: r for r in db.execute(text("SELECT * FROM users")).mappings()}


def test_dry_run_writes_nothing_and_counts(imp, monkeypatch, capsys, legacy, s0_url, db):
    url, add, _ = legacy
    add("a@example.com"); add("b@example.com", is_verified=False)
    rc, out, _ = _run(imp, monkeypatch, capsys, url, s0_url)
    assert rc == 0 and out["mode"] == "dry-run" and out["to_insert"] == 1
    assert out["skipped"] == {"unverified": 1}
    assert db.execute(text("SELECT count(*) FROM users")).scalar_one() == 0


def test_apply_carries_what_it_should_and_nothing_else(imp, monkeypatch, capsys, legacy, s0_url, db):
    url, add, _ = legacy
    uid = add("Alice@Example.com", password="s3cret-pw", is_admin=True, created_at=T0, token_version=3)
    add("v@example.com", is_verified=False)
    add("gone@example.com", is_active=False)
    add("not an email")
    add("A.L.I.C.E+x@gmail.com", created_at=T0 + timedelta(days=1))
    add("alice@gmail.com", created_at=T0)                      # same identity key: the older one wins
    add("old-hash@example.com", password=None)                 # not a pbkdf2 hash: dropped
    rc, out, err = _run(imp, monkeypatch, capsys, url, s0_url, "--apply")
    assert rc == 0, err
    assert out["inserted"] == out["to_insert"] == 3
    assert out["skipped"] == {"duplicate_normalized": 1, "inactive": 1, "invalid_email": 1, "unverified": 1}
    assert out["hash_dropped_unrecognized"] == 1 and out["admin_rights_withheld"] == 1
    users = _users(db)
    a = users["Alice@Example.com"]
    assert a["id"] == uid and a["email_normalized"] == "alice@example.com"
    assert a["is_verified"] and a["verified_at"] == T0 and a["created_at"] == T0
    assert a["token_version"] == 4                      # legacy 3 + 1: old sessions stop working
    assert a["is_admin"] is False                       # withheld by default
    assert a["verification_token_hash"] is None and a["reset_token_hash"] is None
    assert a["signup_ip_prefix"] is None and a["suspended_at"] is None
    assert users["old-hash@example.com"]["password_hash"] is None
    assert "gone@example.com" not in users and "v@example.com" not in users
    # of the two Gmail spellings only the older account (alice@gmail.com) was carried
    assert "alice@gmail.com" in users and "A.L.I.C.E+x@gmail.com" not in users


def test_imported_password_signs_in_through_s0(imp, monkeypatch, capsys, legacy, s0_url, db):
    from s0.identity import authenticate_password
    url, add, _ = legacy
    add("carol@example.com", password="legacy password 1")
    assert _run(imp, monkeypatch, capsys, url, s0_url, "--apply")[0] == 0
    assert authenticate_password(db, "Carol@Example.com", "legacy password 1").email == "carol@example.com"
    assert authenticate_password(db, "carol@example.com", "wrong") is None


def test_rerun_is_a_noop(imp, monkeypatch, capsys, legacy, s0_url, db):
    url, add, _ = legacy
    add("a@example.com"); add("b@example.com")
    assert _run(imp, monkeypatch, capsys, url, s0_url, "--apply")[1]["inserted"] == 2
    rc, out, _ = _run(imp, monkeypatch, capsys, url, s0_url, "--apply")
    assert rc == 0 and out["inserted"] == 0 and out["skipped"] == {"already_present": 2}


def test_does_not_overwrite_an_account_created_in_s0_since(imp, monkeypatch, capsys, legacy, s0_url, db):
    from conftest import make_user
    url, add, _ = legacy
    add("dup@example.com", password="legacy-pw")
    make_user(db, "dup@example.com", password="new-pw")
    db.commit()
    rc, out, _ = _run(imp, monkeypatch, capsys, url, s0_url, "--apply")
    assert rc == 0 and out["inserted"] == 0 and out["skipped"] == {"already_present": 1}
    from s0.passwords import verify_password
    assert verify_password("new-pw", _users(db)["dup@example.com"]["password_hash"])


def test_options_keep_admins_include_unverified_suspend_inactive(imp, monkeypatch, capsys, legacy, s0_url, db):
    from s0.identity import AccountError, authenticate_password
    url, add, _ = legacy
    add("root@example.com", is_admin=True)
    add("new@example.com", is_verified=False)
    add("banned@example.com", is_active=False, password="pw-banned")
    rc, out, err = _run(imp, monkeypatch, capsys, url, s0_url, "--apply", "--keep-admins",
                        "--include-unverified", "--inactive", "suspend")
    assert rc == 0, err
    assert out["inserted"] == 3 and out["admin_rights_withheld"] == 0
    users = _users(db)
    assert users["root@example.com"]["is_admin"] is True
    n = users["new@example.com"]
    assert n["is_verified"] is False and n["verified_at"] is None      # must still verify
    b = users["banned@example.com"]
    assert b["suspended_at"] is not None and b["suspended_reason"]
    with pytest.raises(AccountError):
        authenticate_password(db, "banned@example.com", "pw-banned")  # the block is preserved


def test_legacy_database_is_never_written(imp, legacy):
    url, add, eng = legacy
    add("a@example.com")
    ro = imp._engine(url, read_only=True)
    try:
        with ro.connect() as c:
            with pytest.raises(DBAPIError):
                c.execute(text("DELETE FROM users"))
    finally:
        ro.dispose()
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM users")).scalar_one() == 1


def test_refusals(imp, monkeypatch, capsys, legacy, s0_url, db):
    url, add, _ = legacy
    add("a@example.com")
    # same database on both sides
    assert _run(imp, monkeypatch, capsys, s0_url, s0_url, "--apply")[0] == 1
    # the "legacy" side is actually an S0 database
    assert _run(imp, monkeypatch, capsys, s0_url, url, "--apply")[0] == 1
    assert db.execute(text("SELECT count(*) FROM users")).scalar_one() == 0


def test_not_migrated_target_is_refused(imp, monkeypatch, capsys, legacy):
    from conftest import create_database, drop_database
    url, add, _ = legacy
    add("a@example.com")
    name = f"s0_t_{uuid.uuid4().hex[:10]}"
    bare = create_database(name)                      # empty: not at the migration head
    try:
        rc, _, err = _run(imp, monkeypatch, capsys, url, bare, "--apply")
        assert rc == 1 and "migration head" in err
    finally:
        drop_database(name)


def test_output_never_contains_addresses_hashes_or_urls(imp, monkeypatch, capsys, legacy, s0_url, db):
    url, add, _ = legacy
    add("secret.person@example.com")
    rc, out, err = _run(imp, monkeypatch, capsys, url, s0_url, "--apply")
    blob = json.dumps(out) + err
    assert "secret.person" not in blob and "pbkdf2" not in blob and "postgresql" not in blob


def test_missing_environment_is_a_usage_error(imp, monkeypatch, capsys):
    monkeypatch.delenv("LEGACY_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert imp.main([]) == 2
