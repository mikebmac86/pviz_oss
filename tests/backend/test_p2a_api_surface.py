# SPDX-License-Identifier: AGPL-3.0-only
"""P2a / AP-A02-08 (cross-user authorization) and AP-A02-11 (API documentation exposure).

Owner scoping was already correct in P1; these tests pin it for every {job_id} / {slice_job_id}
route so later phases cannot regress it.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid

import pytest

from helpers import make_job, api_routes

pytestmark = pytest.mark.current

JOB_ROUTES = [
    ("GET", "/jobs/{job_id}"),
    ("POST", "/jobs/{job_id}/cancel"),
    ("GET", "/jobs/{job_id}/artifact-links"),
    ("GET", "/jobs/{job_id}/slices"),
]


@pytest.fixture
def theirs(db, other_user):
    return make_job(db, other_user.id, status="completed", artifact_path=f"artifacts/{other_user.id}/b.json")


def test_every_job_id_route_is_covered(app):
    ops = {(m, r.path) for r in api_routes(app) for m in r.methods if "{job_id}" in r.path}
    assert ops == set(JOB_ROUTES)


@pytest.mark.parametrize("method,path", JOB_ROUTES)
def test_other_users_job_is_404_on_every_route(client, db, verified_user, theirs, method, path):
    from s0.models import Job
    r = client.request(method, path.replace("{job_id}", str(theirs.id)), headers=verified_user.headers)
    assert r.status_code == 404, (path, r.text)
    assert r.json() == {"detail": "Job not found.", "error": "not_found"}
    db.expire_all()
    assert db.get(Job, theirs.id).status == "completed"                  # cancel did nothing


def test_other_users_job_never_listed(client, db, verified_user, theirs):
    body = client.get("/jobs", headers=verified_user.headers).json()
    assert body["total"] == 0 and body["items"] == []


def test_other_users_slice_job_and_source_job(client, db, verified_user, other_user, theirs):
    from s0.models import SliceJob
    sj = SliceJob(user_id=uuid.UUID(other_user.id), source_job_id=theirs.id, mode="nodes", output_format="standard",
                  slices=["node-summary"], params={}, status="queued")
    db.add(sj)
    db.commit()
    r = client.get(f"/api/slices/{sj.id}", headers=verified_user.headers)
    assert r.status_code == 404 and r.json()["detail"] == "Slice job not found."
    r = client.post("/api/slices", json={"bundleJobId": str(theirs.id), "mode": "nodes", "slices": ["node-summary"]},
                    headers=verified_user.headers)
    assert r.status_code == 404 and r.json()["detail"] == "Source job not found."
    # The owner still sees both.
    assert client.get(f"/api/slices/{sj.id}", headers=other_user.headers).status_code == 200


def test_owner_access_is_preserved(client, db, other_user, theirs):
    assert client.get(f"/jobs/{theirs.id}", headers=other_user.headers).status_code == 200
    assert client.get(f"/jobs/{theirs.id}/slices", headers=other_user.headers).status_code == 200


ADMIN_ROUTES = [
    ("GET", "/admin/users"), ("GET", "/admin/users/{uid}"), ("POST", "/admin/users/{uid}/suspend"),
    ("POST", "/admin/users/{uid}/unsuspend"), ("PUT", "/admin/users/{uid}/usage-override"),
    ("DELETE", "/admin/users/{uid}/usage-override"), ("GET", "/admin/flags"), ("PUT", "/admin/flags/{key}"),
    ("GET", "/admin/usage"),
]


def test_every_admin_route_is_covered(app):
    ops = {(m, r.path.replace("{user_id}", "{uid}")) for r in api_routes(app)
           for m in r.methods if r.path.startswith("/admin")}
    assert ops == set(ADMIN_ROUTES)


@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
def test_admin_routes_refuse_verified_non_admin(client, db, verified_user, method, path):
    from s0.models import AdminAudit
    body = {"reason": "x", "max_sloc": 1, "value": False}
    r = client.request(method, path.replace("{uid}", str(uuid.uuid4())).replace("{key}", "submissions_enabled"),
                       json=body, headers=verified_user.headers)
    assert r.status_code == 403 and r.json()["error"] == "admin_required", (path, r.text)
    assert db.query(AdminAudit).count() == 0


# ------------------------------------------------------------------------------- API documentation

@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_docs_off_by_default(client, path):
    assert client.get(path).status_code == 404


def test_openapi_still_available_in_process(app):
    assert "/jobs/github" in app.openapi()["paths"]


def _import_main(env_value: str | None) -> str:
    code = ("import main; from fastapi.testclient import TestClient; c = TestClient(main.app); "
            "print(main.app.docs_url, main.app.redoc_url, main.app.openapi_url, "
            "c.get('/openapi.json').status_code, c.get('/docs').status_code)")
    env = {k: v for k, v in os.environ.items() if k != "PVIZ_API_DOCS_ENABLED"}
    if env_value is not None:
        env["PVIZ_API_DOCS_ENABLED"] = env_value
    return subprocess.run([sys.executable, "-c", code], cwd="/app", env=env, capture_output=True, text=True,
                          check=True, timeout=120).stdout.strip().splitlines()[-1]


def test_docs_enabled_only_by_explicit_development_setting():
    assert _import_main(None) == "None None None 404 404"
    assert _import_main("0") == "None None None 404 404"
    assert _import_main("1") == "/docs /redoc /openapi.json 200 200"
