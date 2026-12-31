# SPDX-License-Identifier: AGPL-3.0-only
"""The mails that answer an address-taking request are sent after the response, never inside it.

Inside the request, an address with an account paid for an SMTP round trip (up to 15 s) that an unknown address did
not, so the response time said which addresses have accounts (2026-12 security review). Signup and forgot-password
now queue their mail as a background task. The tests record the order of events: a mail that arrives is not proof
it was queued (the old code also delivered it), so the test needs "queued" to come before "sent".
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from helpers import api_signup, unique_email

pytestmark = pytest.mark.current


@pytest.fixture
def events(monkeypatch):
    """Every background task queued by the app, and every mail function that actually ran, in order."""
    import api.auth
    import fastapi

    log: list[tuple[str, str]] = []
    real_add = fastapi.BackgroundTasks.add_task

    def add_task(self, func, *args, **kwargs):
        # _send_mail(send, *args): name the mail function it will run
        name = getattr(args[0], "_pviz_name", None) if func is api.auth._send_mail and args else None
        if name:
            log.append(("queued", name))
        return real_add(self, func, *args, **kwargs)

    monkeypatch.setattr(fastapi.BackgroundTasks, "add_task", add_task)

    def recorder(name):
        def send(*a, **k):
            log.append(("sent", name))
        send._pviz_name = name
        return send

    for attr, name in (("send_verification_email", "verification"), ("send_account_exists_email", "exists"),
                       ("send_password_reset_email", "reset")):
        monkeypatch.setattr(api.auth, attr, recorder(name))
    return log


def _row(db, email):
    from s0 import identity
    db.expire_all()
    return identity.find_user_by_email(db, email)


def test_signup_of_a_new_address_queues_its_mail(client, events):
    assert api_signup(client, unique_email("bg-new")).status_code == 202
    assert events == [("queued", "verification"), ("sent", "verification")]


def test_signup_again_for_an_unverified_address_queues_a_fresh_link(client, db, events):
    email = unique_email("bg-again")
    api_signup(client, email)
    u = _row(db, email)
    u.verification_expires_at -= timedelta(seconds=61)          # past the one-a-minute cooldown
    db.commit()
    events.clear()
    assert api_signup(client, email).status_code == 202
    assert events == [("queued", "verification"), ("sent", "verification")]


def test_signup_for_a_verified_address_queues_the_notice(client, events):
    email = unique_email("bg-dup")
    api_signup(client, email)
    # the recorder replaced the mailer, so there is no mailbox token: verify through the database instead
    from db import SessionLocal
    from s0.models import User
    from datetime import datetime, timezone
    from s0.normalization import normalize_email
    with SessionLocal() as s:
        u = s.query(User).filter(User.email_normalized == normalize_email(email)).one()
        u.is_verified, u.verified_at = True, datetime.now(timezone.utc)
        s.commit()
    events.clear()
    assert api_signup(client, email).status_code == 202
    assert events == [("queued", "exists"), ("sent", "exists")]


def test_forgot_password_for_an_account_queues_the_reset_mail(client, verified_user, events):
    r = client.post("/auth/forgot-password", json={"email": verified_user.email})
    assert r.status_code == 200
    assert events == [("queued", "reset"), ("sent", "reset")]


def test_forgot_password_for_an_unknown_address_answers_the_same_and_sends_nothing(client, verified_user, events):
    known = client.post("/auth/forgot-password", json={"email": verified_user.email})
    unknown = client.post("/auth/forgot-password", json={"email": unique_email("nobody")})
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    assert events == [("queued", "reset"), ("sent", "reset")]    # only the account's own mail, nothing for the stranger


@pytest.mark.parametrize("path", ["forgot", "signup"])
def test_a_failing_mailer_never_changes_the_answer(client, verified_user, monkeypatch, path):
    """SMTP down: the caller gets the same answer for a known and an unknown address (before, only the known one
    reached the mailer and failed with a 500, which was itself an answer)."""
    import api.auth

    def boom(*a, **k):
        raise RuntimeError("smtp is down")

    for attr in ("send_verification_email", "send_account_exists_email", "send_password_reset_email"):
        monkeypatch.setattr(api.auth, attr, boom)
    if path == "forgot":
        a = client.post("/auth/forgot-password", json={"email": verified_user.email})
        b = client.post("/auth/forgot-password", json={"email": unique_email("nobody")})
    else:
        a = api_signup(client, verified_user.email)           # an existing address
        b = api_signup(client, unique_email("fresh"))         # a new address
    assert (a.status_code, a.json()) == (b.status_code, b.json())
    assert a.status_code in (200, 202)
