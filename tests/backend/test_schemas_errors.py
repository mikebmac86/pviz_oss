# SPDX-License-Identifier: AGPL-3.0-only
"""Request/response schemas and the error envelope (401 / 404 / 422 / 429)."""
from __future__ import annotations

import uuid

import pytest

from helpers import assert_matches_schema, openapi_response_schema

pytestmark = pytest.mark.current


def test_me_matches_openapi_schema(client, openapi, verified_user):
    body = client.get("/auth/me", headers=verified_user.headers).json()
    assert_matches_schema(openapi, openapi_response_schema(openapi, "/auth/me", "get"), body)
    # S2: no plan (A05-03); is_verified from P2a; is_admin and created_at added.
    assert openapi["components"]["schemas"]["CurrentUserResponse"]["required"] == ["id", "email", "is_verified"]
    assert set(openapi["components"]["schemas"]["CurrentUserResponse"]["properties"]) == {
        "id", "email", "is_verified", "is_admin", "created_at"}
    assert "PlanEnum" not in openapi["components"]["schemas"]


def test_request_schemas_declared_fields(openapi):
    s = openapi["components"]["schemas"]
    # S2 submission: {repo, branch?, github_token?}; nothing else accepted (additionalProperties: false).
    # github_token is for a private repository only; it is a write-only secret (format: password).
    assert set(s["CreateJobRequest"]["properties"]) == {"repo", "branch", "github_token"}
    assert s["CreateJobRequest"]["required"] == ["repo"]
    token_schema = s["CreateJobRequest"]["properties"]["github_token"]
    assert "password" in str(token_schema) and "writeOnly" in str(token_schema)
    assert s["CreateJobRequest"]["additionalProperties"] is False
    assert not any(n in s for n in ("CreateGithubJobRequest", "GithubRepoSpec", "InsufficientTokensActions"))
    assert set(s["SliceRequest"]["properties"]) == {"bundleJobId", "mode", "slices", "outputFormat", "paramsBySlice"}
    assert set(s["SliceCapabilities"]["properties"]) == {"availableSliceIds", "unavailableSliceIds"}
    assert set(s["SliceResultManifest"]["properties"]) == {"sliceJobId", "status", "expiresAt", "artifacts", "error", "errorCode"}


def test_401_envelope(client):
    r = client.get("/jobs")
    assert r.status_code == 401
    assert r.json() == {"detail": "Could not validate credentials.", "error": "authentication_required"}
    assert r.headers["X-PViz-Error"] == "authentication_required"
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert r.headers["content-type"] == "application/json"


def test_404_envelopes(client, verified_user):
    r = client.get(f"/jobs/{uuid.uuid4()}", headers=verified_user.headers)
    assert r.status_code == 404 and r.json() == {"detail": "Job not found.", "error": "not_found"}
    r = client.get("/no/such/route")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_405_envelope(client):
    r = client.delete("/jobs")
    assert r.status_code == 405 and r.json() == {"detail": "Method Not Allowed"}


def test_422_envelope_shape(client, openapi, verified_user):
    r = client.post("/jobs/github", json={"repo_spec": {}, "expected_tokens": 1}, headers=verified_user.headers)
    assert r.status_code == 422
    body = r.json()
    assert set(body) == {"detail", "error"} and body["error"] == "validation_failed"
    assert_matches_schema(openapi, {"$ref": "#/components/schemas/HTTPValidationError"},
                          {"detail": body["detail"]})
    locs = sorted(tuple(e["loc"]) for e in body["detail"])
    assert locs == [("body", "expected_tokens"), ("body", "repo"), ("body", "repo_spec")]   # missing + 2 removed fields
    for e in body["detail"]:
        assert {"type", "loc", "msg", "input"} <= set(e)


def test_422_malformed_json(client, verified_user):
    r = client.post("/jobs/github", content=b"{not json", headers={**verified_user.headers,
                                                                   "Content-Type": "application/json"})
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "json_invalid" and r.json()["error"] == "validation_failed"


def test_429_envelope(client):
    for _ in range(3):
        client.post("/auth/signup", json={"email": "x"})
    r = client.post("/auth/signup", json={"email": "x"})
    assert r.status_code == 429
    assert r.json() == {"detail": "Too Many Requests", "error": "rate_limited",
                        "retry_after": int(r.headers["Retry-After"])}
    assert int(r.headers["Retry-After"]) > 0
