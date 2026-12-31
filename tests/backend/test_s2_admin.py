# SPDX-License-Identifier: AGPL-3.0-only
"""Administrative controls (api/admin.py): authorization, effect and the admin_audit record of
every privileged change."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from helpers import job_payload

pytestmark = pytest.mark.current


def _audit(db, action):
    from s0.models import AdminAudit
    db.expire_all()
    return db.query(AdminAudit).filter(AdminAudit.action == action).all()


def test_pause_and_resume_submissions_and_slicing(client, db, admin_user, verified_user):
    r = client.put("/admin/flags/submissions_enabled", json={"value": False}, headers=admin_user.headers)
    assert r.status_code == 200 and r.json()["value"] is False
    assert client.post("/jobs/github", json=job_payload(), headers=verified_user.headers).json()["error"] == \
        "submissions_paused"
    assert client.get("/usage", headers=verified_user.headers).json()["service"]["submissions_enabled"] is False
    client.put("/admin/flags/slicing_enabled", json={"value": False}, headers=admin_user.headers)
    client.put("/admin/flags/submissions_enabled", json={"value": True}, headers=admin_user.headers)
    assert client.post("/jobs/github", json=job_payload(), headers=verified_user.headers).status_code == 201
    a = _audit(db, "flag.set")
    assert len(a) == 3 and str(a[0].actor_user_id) == admin_user.id and a[0].details["after"] is False
    flags = {f["key"]: f["value"] for f in client.get("/admin/flags", headers=admin_user.headers).json()}
    assert flags == {"submissions_enabled": True, "slicing_enabled": False}


def test_flag_values_are_validated(client, db, admin_user):
    r = client.put("/admin/flags/submissions_enabled", json={"value": "off"}, headers=admin_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "invalid_parameter"
    assert _audit(db, "flag.set") == []                                   # rolled back with the change


def test_usage_override_set_inspect_and_delete(client, db, admin_user, verified_user):
    uid = verified_user.id
    r = client.put(f"/admin/users/{uid}/usage-override", json={"analyses_per_day": 10, "max_sloc": 500_000,
                                                               "note": "pilot"}, headers=admin_user.headers)
    assert r.status_code == 200
    body = r.json()
    assert body["override"]["analyses_per_day"] == 10 and body["effective_policy"]["max_sloc"] == 500_000
    assert body["effective_policy"]["overridden"] == ["analyses_per_day", "max_sloc"]
    assert client.put(f"/admin/users/{uid}/usage-override", json={"note": "x"}, headers=admin_user.headers) \
        .status_code == 422                                               # must set a limit
    assert client.put(f"/admin/users/{uid}/usage-override", json={"max_sloc": -1},
                      headers=admin_user.headers).status_code == 422
    assert client.put(f"/admin/users/{uid}/usage-override", json={"plan": "pro"},
                      headers=admin_user.headers).status_code == 422
    detail = client.get(f"/admin/users/{uid}", headers=admin_user.headers).json()
    assert detail["usage"]["analyses"]["active"] == 0 and detail["user"]["email"] == verified_user.email
    assert client.delete(f"/admin/users/{uid}/usage-override", headers=admin_user.headers).status_code == 200
    assert client.delete(f"/admin/users/{uid}/usage-override", headers=admin_user.headers).status_code == 404
    assert len(_audit(db, "usage.override_set")) == 1 and len(_audit(db, "usage.override_deleted")) == 1


def test_suspend_revokes_and_refuses_then_unsuspend(client, db, admin_user, verified_user):
    uid = verified_user.id
    r = client.post(f"/admin/users/{uid}/suspend", json={"reason": "abuse report"}, headers=admin_user.headers)
    assert r.status_code == 200 and r.json()["user"]["suspended_reason"] == "abuse report"
    assert client.get("/jobs", headers=verified_user.headers).json()["error"] == "account_suspended"
    a = _audit(db, "account.suspended")[0]
    assert (str(a.actor_user_id), str(a.target_user_id), a.actor_kind) == (admin_user.id, uid, "admin")
    client.post(f"/admin/users/{uid}/unsuspend", headers=admin_user.headers)
    assert client.get("/jobs", headers=verified_user.headers).status_code == 401     # old sessions stay revoked
    assert len(_audit(db, "account.unsuspended")) == 1


def test_admin_cannot_suspend_self(client, admin_user):
    r = client.post(f"/admin/users/{admin_user.id}/suspend", json={"reason": "x"}, headers=admin_user.headers)
    assert r.status_code == 409 and r.json()["error"] == "cannot_suspend_self"


def test_find_users_by_normalized_email_and_service_usage(client, admin_user, verified_user):
    found = client.get("/admin/users", params={"email": verified_user.email.upper()}, headers=admin_user.headers).json()
    assert [u["id"] for u in found] == [verified_user.id]
    client.post("/jobs/github", json=job_payload(), headers=verified_user.headers)
    u = client.get("/admin/usage", headers=admin_user.headers).json()
    assert u["active_jobs"] == {"queued": 1} and u["admitted_today"] == {"analysis": 1}
    assert sum(1 for s in u["slots"] if s["held_by"]) == 1


def test_admin_requires_a_verified_admin(client, db, admin_user):
    db.execute(text("UPDATE users SET is_verified = false, verified_at = NULL WHERE id = :u"), {"u": admin_user.id})
    db.commit()
    r = client.get("/admin/flags", headers=admin_user.headers)
    assert r.status_code == 403 and r.json()["error"] == "email_unverified"


def test_bootstrap_admin_script_grants_and_audits(db, verified_user):
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-m", "scripts.bootstrap_admin", "--email", verified_user.email.upper(),
                        "--yes"], cwd="/app", capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    from s0.models import User
    db.expire_all()
    assert db.get(User, uuid.UUID(verified_user.id)).is_admin is True
    assert len(_audit(db, "account.admin_granted")) == 1
