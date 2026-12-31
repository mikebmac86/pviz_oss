# SPDX-License-Identifier: AGPL-3.0-only
"""Route inventory: the app's OpenAPI operations are exactly the 42 operations of
data/route_inventory_s2.csv (the 40 of S2 plus GET /auth/challenge, PVIZ-RELAUNCH-009, plus POST /jobs/repo, 2026-12); every operation of the P1 baseline that S2 removed
(data/route_inventory_baseline.csv minus S2) is gone from the running app."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

pytestmark = pytest.mark.current

DATA = Path(__file__).parent / "data"
S2 = DATA / "route_inventory_s2.csv"
P1_BASELINE = DATA / "route_inventory_baseline.csv"      # the commercial app (P1), kept for this diff
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def _rows(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _openapi_ops(openapi):
    return {(m.upper(), path) for path, item in openapi["paths"].items() for m in item if m in HTTP_METHODS}


def _handler_module(handler: str) -> tuple[str, str]:
    """'backend/api/auth.py#login' -> ('api.auth', 'login'); 'backend/main.py#root' -> ('main', 'root')."""
    file_part, func = handler.split("#", 1)
    return file_part.removeprefix("backend/").removesuffix(".py").replace("/", "."), func


def test_inventory_has_42_unique_operations():
    rows = _rows(S2)
    assert len(rows) == len({(r["method"], r["full_path"]) for r in rows}) == 42


def test_openapi_operations_equal_inventory(openapi):
    expected = {(r["method"], r["full_path"]) for r in _rows(S2)}
    actual = _openapi_ops(openapi)
    assert actual - expected == set(), "operations not in the S2 inventory"
    assert expected - actual == set(), "inventory operations missing from the app"


def test_handler_functions_match_inventory(app):
    from helpers import api_routes
    by_op = {}
    for route in api_routes(app):
        if route.include_in_schema:
            for m in route.methods:
                by_op[(m, route.path)] = (route.endpoint.__module__, route.endpoint.__name__)
    assert [((r["method"], r["full_path"]), by_op.get((r["method"], r["full_path"])), r["handler"])
            for r in _rows(S2) if by_op.get((r["method"], r["full_path"])) != _handler_module(r["handler"])] == []


REMOVED_PREFIXES = ("/billing", "/stripe", "/tokens", "/estimate", "/api/llm", "/internal", "/admin/products",
                    "/auth/mcp-token")


def test_removed_operations_are_exactly_the_commercial_llm_and_mcp_ones(openapi):
    removed = {(r["method"], r["full_path"]) for r in _rows(P1_BASELINE)} - _openapi_ops(openapi)
    assert removed, "the P1 baseline must differ"
    unexpected = sorted(op for op in removed if not (op[1].startswith(REMOVED_PREFIXES) or "llm" in op[1]
                                                     or "/tokens" in op[1] or op == ("PATCH", "/admin/users/{user_id}")))
    assert unexpected == []


def test_removed_operations_answer_404_or_405(raw_client, verified_user, admin_user):
    """No compatibility stubs: a removed route is not routed at all (404), or its path now
    serves other methods only (405). Never a 2xx."""
    removed = {(r["method"], r["full_path"]) for r in _rows(P1_BASELINE)} - {(r["method"], r["full_path"])
                                                                              for r in _rows(S2)}
    for method, path in sorted(removed):
        url = (path.replace("{job_id}", "00000000-0000-4000-8000-000000000000")
                   .replace("{user_id}", admin_user.id).replace("{product_id}", "00000000-0000-4000-8000-000000000001"))
        r = raw_client.request(method, url, headers=admin_user.headers, json={})
        assert r.status_code in (404, 405), (method, path, r.status_code, r.text[:200])


def test_openapi_operation_ids_are_unique(openapi):
    ids = [op["operationId"] for item in openapi["paths"].values() for m, op in item.items() if m in HTTP_METHODS]
    assert len(ids) == len(set(ids))


def test_job_status_vocabulary(openapi):
    """The S2 job status vocabulary (A05-02): no payment or precheck states."""
    from s0.models import JOB_STATUSES, SLICE_JOB_STATUSES
    expected = {"queued", "running", "completed", "failed", "cancel_requested", "canceled"}
    assert set(JOB_STATUSES) == expected
    assert set(openapi["components"]["schemas"]["JobOut"]["properties"]["status"]["enum"]) == expected
    assert set(SLICE_JOB_STATUSES) == {"queued", "running", "completed", "failed"}


def test_slice_manifest_status_literal(openapi):
    schema = openapi["components"]["schemas"]["SliceResultManifest"]["properties"]["status"]
    assert set(schema["enum"]) == {"idle", "validating", "ready", "submitting", "queued", "running",
                                   "complete", "failed", "expired"}


@pytest.mark.parametrize("path", ["/", "/live", "/ready", "/health/live"])
def test_probe_endpoints(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert r.json()["status"] in {"running", "alive", "ready"}


def test_health_reports_dependencies_without_error_text(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "healthy"
    assert set(body["checks"]) == {"database", "redis", "storage", "filesystem"}
    assert all(set(v) == {"status"} for v in body["checks"].values())


def test_security_headers_on_every_response(client):
    for path in ("/", "/auth/me", "/does-not-exist"):
        r = client.get(path)
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["X-Frame-Options"] == "DENY"
        assert r.headers["Strict-Transport-Security"].startswith("max-age=31536000")
