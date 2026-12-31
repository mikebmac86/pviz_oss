# SPDX-License-Identifier: AGPL-3.0-only
"""An account without a password (it signed up through GitHub or Google) must cost the same time to try as any other
address: the answer used to come back at once, which reveals that the address has an account."""
from __future__ import annotations

from types import SimpleNamespace

import s0.identity as ident


def _calls(monkeypatch, user):
    seen = {"burn": 0, "verify": 0}
    monkeypatch.setattr(ident, "find_user_by_email", lambda session, email: user)
    monkeypatch.setattr(ident, "burn_verify", lambda pw: seen.__setitem__("burn", seen["burn"] + 1))
    monkeypatch.setattr(ident, "verify_password", lambda pw, h: seen.__setitem__("verify", seen["verify"] + 1) or False)
    return seen


def test_unknown_address_burns_one_verification(monkeypatch):
    seen = _calls(monkeypatch, None)
    assert ident.authenticate_password(object(), "nobody@example.test", "pw") is None
    assert seen == {"burn": 1, "verify": 0}


def test_account_without_a_password_burns_one_verification(monkeypatch):
    for empty in (None, ""):
        seen = _calls(monkeypatch, SimpleNamespace(password_hash=empty))
        assert ident.authenticate_password(object(), "oauth-only@example.test", "pw") is None
        assert seen == {"burn": 1, "verify": 0}


def test_account_with_a_password_verifies_once_and_does_not_burn(monkeypatch):
    seen = _calls(monkeypatch, SimpleNamespace(password_hash="$pbkdf2-sha256$stub"))
    assert ident.authenticate_password(object(), "someone@example.test", "wrong") is None
    assert seen == {"burn": 0, "verify": 1}
