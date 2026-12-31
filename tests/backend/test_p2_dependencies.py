# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 2, item 5: dependencies and password hashing.

- starlette / fastapi carry the fixes of the advisories that 0.41.3 had;
- python-jose (and with it ecdsa, rsa, pyasn1), bcrypt and GitPython are not in the image;
- sessions are signed and checked with PyJWT, HS256 only;
- the password work factor is explicit (600,000 PBKDF2 rounds in production), weaker hashes are
  replaced at the next successful login, and an unknown e-mail costs a verification too.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import time

import jwt
import pytest
from sqlalchemy import text

from helpers import PASSWORD, api_login, bearer, unverified_claims

pytestmark = pytest.mark.current


def _v(version: str) -> tuple:
    return tuple(int(x) for x in version.split(".")[:3] if x.isdigit())


def test_starlette_and_fastapi_are_past_the_published_advisories():
    import fastapi
    import starlette
    assert _v(starlette.__version__) >= (1, 3, 1), starlette.__version__
    assert _v(fastapi.__version__) >= (0, 162, 0), fastapi.__version__


@pytest.mark.parametrize("module", ["jose", "ecdsa", "rsa", "pyasn1", "bcrypt", "git"])
def test_dropped_packages_are_not_installed(module):
    assert importlib.util.find_spec(module) is None, f"{module} is importable again"


def test_what_the_service_does_use_is_installed():
    for module in ("jwt", "cryptography.fernet", "passlib.context"):
        assert importlib.util.find_spec(module) is not None, module


# ------------------------------------------------------------------------------ sessions (PyJWT)

def test_a_session_token_is_hs256_and_carries_the_claims(verified_user):
    assert jwt.get_unverified_header(verified_user.token) == {"alg": "HS256", "typ": "JWT"}
    claims = unverified_claims(verified_user.token)
    assert claims["sub"] == str(verified_user.id) and isinstance(claims["ver"], int)
    assert claims["exp"] > claims["iat"]


def _b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()


def test_forged_tokens_are_refused(client, verified_user):
    from security import SECRET_KEY
    claims = unverified_claims(verified_user.token)
    me = lambda tok: client.get("/auth/me", headers=bearer(tok)).status_code  # noqa: E731
    assert me(verified_user.token) == 200
    assert me(jwt.encode(claims, "another-secret-of-sufficient-length-000", algorithm="HS256")) == 401
    assert me(f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(claims)}.") == 401          # unsigned
    assert me(jwt.encode(claims, SECRET_KEY, algorithm="HS512")) == 401                 # another algorithm
    assert me(jwt.encode({**claims, "exp": int(time.time()) - 5}, SECRET_KEY, algorithm="HS256")) == 401
    head, body, sig = verified_user.token.split(".")
    tampered = _b64({**claims, "is_admin": True})
    assert me(f"{head}.{tampered}.{sig}") == 401                                        # payload changed
    assert me("not-a-token") == 401 and me("") == 401


def test_a_session_minted_by_a_clock_ahead_of_the_verifier_is_valid(client, verified_user):
    """PyJWT refuses an `iat` later than its clock. A clock that stepped back after a login (the Docker VM's time
    sync did this mid-run: valid sessions of random backend tests got 401, two workers in the same second), or an
    API replica whose clock is behind the one that signed the session, must not end a valid session. `exp` stays
    exact (test_forged_tokens_are_refused)."""
    from security import SECRET_KEY
    claims = unverified_claims(verified_user.token)
    ahead = int(time.time()) + 120
    token = jwt.encode({**claims, "iat": ahead, "exp": ahead + 3600}, SECRET_KEY, algorithm="HS256")
    assert client.get("/auth/me", headers=bearer(token)).status_code == 200
    # the cookie path (session_cookie_identity, used by /auth/verify) decodes it the same way
    from security import session_cookie_identity
    from starlette.requests import Request
    req = Request({"type": "http", "headers": [(b"cookie", f"pviz_auth={token}".encode())]})
    assert session_cookie_identity(req) == (str(verified_user.id), claims["ver"])


# ------------------------------------------------------------------------------ password hashing

def test_the_production_work_factor_is_600000_rounds_and_cannot_be_lowered_there():
    from s0 import passwords as pw
    assert pw.DEFAULT_ROUNDS == 600_000
    assert pw._rounds({}) == 600_000                                    # unset deployment env = production
    assert pw._rounds({"PVIZ_DEPLOYMENT_ENV": "production"}) == 600_000
    with pytest.raises(RuntimeError):
        pw._rounds({"PVIZ_DEPLOYMENT_ENV": "production", "PVIZ_PASSWORD_PBKDF2_ROUNDS": "20000"})
    with pytest.raises(RuntimeError):
        pw._rounds({"PVIZ_PASSWORD_PBKDF2_ROUNDS": "20000"})
    assert pw._rounds({"PVIZ_DEPLOYMENT_ENV": "production", "PVIZ_PASSWORD_PBKDF2_ROUNDS": "800000"}) == 800_000
    assert pw._rounds({"PVIZ_DEPLOYMENT_ENV": "test", "PVIZ_PASSWORD_PBKDF2_ROUNDS": "20000"}) == 20_000
    with pytest.raises(RuntimeError):
        pw._rounds({"PVIZ_DEPLOYMENT_ENV": "test", "PVIZ_PASSWORD_PBKDF2_ROUNDS": "10"})
    with pytest.raises(RuntimeError):
        pw._rounds({"PVIZ_DEPLOYMENT_ENV": "test", "PVIZ_PASSWORD_PBKDF2_ROUNDS": "many"})


def test_new_hashes_carry_the_configured_rounds_and_weaker_ones_need_a_rehash():
    from passlib.context import CryptContext
    from s0 import passwords as pw
    h = pw.hash_password("a password")
    assert h.startswith(f"$pbkdf2-sha256${pw.ROUNDS}$") and pw.verify_password("a password", h)
    assert not pw.needs_rehash(h)
    old = CryptContext(schemes=["pbkdf2_sha256"], pbkdf2_sha256__rounds=max(1000, pw.ROUNDS // 4)).hash("a password")
    assert pw.verify_password("a password", old) and pw.needs_rehash(old)       # still verifies, flagged
    assert not pw.needs_rehash(None) and not pw.needs_rehash("") and not pw.needs_rehash("not-a-hash")


def test_a_login_with_a_weaker_hash_succeeds_and_replaces_it(client, db, verified_user):
    from passlib.context import CryptContext
    from s0 import passwords as pw
    weak = CryptContext(schemes=["pbkdf2_sha256"], pbkdf2_sha256__rounds=max(1000, pw.ROUNDS // 4)).hash(PASSWORD)
    db.execute(text("UPDATE users SET password_hash = :h WHERE id = :u"), {"h": weak, "u": verified_user.id})
    db.commit()
    assert api_login(client, verified_user.email, "wrong-password").status_code == 401
    db.expire_all()
    assert db.execute(text("SELECT password_hash FROM users WHERE id = :u"), {"u": verified_user.id}).scalar() == weak
    assert api_login(client, verified_user.email).status_code == 200
    db.expire_all()
    new = db.execute(text("SELECT password_hash FROM users WHERE id = :u"), {"u": verified_user.id}).scalar()
    assert new != weak and new.startswith(f"$pbkdf2-sha256${pw.ROUNDS}$") and pw.verify_password(PASSWORD, new)
    assert api_login(client, verified_user.email).status_code == 200            # and the new hash logs in


def test_an_unknown_email_spends_a_verification_too(client, monkeypatch):
    """No timing answer to "is there an account?": the unknown-e-mail path verifies a dummy hash."""
    from s0 import identity
    calls = []
    real = identity.burn_verify
    monkeypatch.setattr(identity, "burn_verify", lambda p: (calls.append(p), real(p))[1])
    r = api_login(client, "nobody-here@example.com", "some-password")
    assert r.status_code == 401 and calls == ["some-password"]
