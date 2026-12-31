# SPDX-License-Identifier: AGPL-3.0-only
"""Artifact access: GET /jobs/{id}/artifact-links (ownership, state, expiry, presigned URL shape
against local S3). S2: links are fetched on request and never stored on the job."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from helpers import make_job

pytestmark = pytest.mark.current

BUCKET = os.environ["PVIZ_ARTIFACTS_BUCKET"]   # one per xdist worker (conftest.py)


@pytest.fixture
def stored_job(db, verified_user):
    """A COMPLETED job whose artifact exists in the local S3."""
    from services.artifacts import save_text_artifact
    std = f"artifacts/{verified_user.id}/{uuid.uuid4()}.json"
    n_std = save_text_artifact(text='{"bundle": "standard"}', key=std, content_type="application/json")
    return make_job(db, verified_user.id, status="completed", artifact_path=std, artifact_size_bytes=n_std)


def _check_presigned(url, key):
    u = urlparse(url)
    assert f"{u.scheme}://{u.netloc}" == "http://s3:9000"          # PVIZ_S3_ENDPOINT_PUBLIC
    assert u.path == f"/{BUCKET}/{key}"                              # path-style addressing
    q = parse_qs(u.query)
    assert q["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert q["X-Amz-Expires"] == ["3600"]                            # DOWNLOAD_URL_EXPIRES_SECONDS 1 h
    assert q["X-Amz-Credential"][0].startswith("pviztestminio/")
    assert "X-Amz-Signature" in q and "X-Amz-Date" in q


def test_artifact_links_one_bundle(client, verified_user, stored_job):
    r = client.get(f"/jobs/{stored_job.id}/artifact-links", headers=verified_user.headers)
    assert r.status_code == 200, r.text
    assert r.headers["Cache-Control"] == "no-store, no-cache, must-revalidate, max-age=0"
    body = r.json()
    assert set(body) == {"job_id", "expires_seconds", "artifacts_expire_at", "formats", "start_here"}
    assert body["start_here"] is None                                 # none stored for this test job
    assert body["job_id"] == str(stored_job.id) and body["expires_seconds"] == 3600
    assert set(body["formats"]) == {"standard"}                 # the compressed bundle was retired (2026-12-12)
    std = body["formats"]["standard"]
    assert set(std) == {"url", "artifact_key", "size_bytes", "format", "content_type"}
    assert std["artifact_key"] == stored_job.artifact_path and std["format"] == "pviz-llm-bundle@v1.1"
    assert std["size_bytes"] == 22
    _check_presigned(std["url"], stored_job.artifact_path)

    # The presigned URL actually downloads the object from the local S3 (isolated network).
    got = httpx.get(std["url"], timeout=10)
    assert got.status_code == 200 and got.text == '{"bundle": "standard"}'


@pytest.mark.parametrize("prefer,keys", [("standard", {"standard"}), ("BOTH", {"standard"})])
def test_artifact_links_prefer(client, verified_user, stored_job, prefer, keys):
    r = client.get(f"/jobs/{stored_job.id}/artifact-links", params={"prefer": prefer}, headers=verified_user.headers)
    assert r.status_code == 200 and set(r.json()["formats"]) == keys


def test_artifact_links_bad_prefer_422(client, verified_user, stored_job):
    r = client.get(f"/jobs/{stored_job.id}/artifact-links", params={"prefer": "zip"}, headers=verified_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "invalid_parameter"


def test_the_compressed_format_is_no_longer_offered(client, db, verified_user):
    job = make_job(db, verified_user.id, status="completed", artifact_path="artifacts/u/only-standard.json")
    r = client.get(f"/jobs/{job.id}/artifact-links", params={"prefer": "compressed"}, headers=verified_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "invalid_parameter"
    r = client.get(f"/jobs/{job.id}/artifact-links", headers=verified_user.headers)
    assert r.status_code == 200 and set(r.json()["formats"]) == {"standard"}


@pytest.mark.parametrize("status", ["queued", "running", "failed", "canceled", "cancel_requested"])
def test_not_completed_409(client, db, verified_user, status):
    job = make_job(db, verified_user.id, status=status, artifact_path="artifacts/u/x.json")
    r = client.get(f"/jobs/{job.id}/artifact-links", headers=verified_user.headers)
    assert r.status_code == 409 and r.json()["error"] == "job_not_completed"
    assert r.headers["X-PViz-Error"] == "job_not_completed"


def test_expired_or_deleted_artifacts_410(client, db, verified_user, stored_job):
    deleted = make_job(db, verified_user.id, status="completed")                    # reconciler unlinked them
    r = client.get(f"/jobs/{deleted.id}/artifact-links", headers=verified_user.headers)
    assert r.status_code == 410 and r.json()["error"] == "artifact_expired"
    stored_job.artifacts_expire_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.merge(stored_job)
    db.commit()
    r = client.get(f"/jobs/{stored_job.id}/artifact-links", headers=verified_user.headers)
    assert r.status_code == 410 and r.json()["error"] == "artifact_expired"
    d = client.get(f"/jobs/{stored_job.id}", headers=verified_user.headers).json()
    assert d["artifacts_available"] is False


def test_other_user_404_and_unauthenticated_401(client, other_user, stored_job):
    r = client.get(f"/jobs/{stored_job.id}/artifact-links", headers=other_user.headers)
    assert r.status_code == 404 and r.json() == {"detail": "Job not found.", "error": "not_found"}
    r = client.get(f"/jobs/{stored_job.id}/artifact-links")
    assert r.status_code == 401 and r.json()["error"] == "authentication_required"


def test_start_here_link_when_stored(client, verified_user, stored_job):
    from services.artifacts import save_text_artifact
    from services.start_here import start_here_key
    key = start_here_key(stored_job.artifact_path)
    assert key.endswith(".start_here.txt")
    save_text_artifact(text="START HERE", key=key)
    body = client.get(f"/jobs/{stored_job.id}/artifact-links", headers=verified_user.headers).json()
    sh = body["start_here"]
    assert sh["artifact_key"] == key and sh["size_bytes"] == 10 and sh["format"] == "pviz-start-here"
    assert sh["content_type"] == "text/plain"
    _check_presigned(sh["url"], key)


def test_job_detail_reports_availability_not_urls(client, openapi, verified_user, stored_job):
    """S2: the job detail carries no presigned URL (a bearer credential); it says whether
    artifacts are available until when, and matches its declared schema."""
    from helpers import assert_matches_schema, openapi_response_schema
    d = client.get(f"/jobs/{stored_job.id}", headers=verified_user.headers).json()
    assert d["artifacts_available"] is True and d["artifacts_expire_at"]
    assert "artifact_formats" not in d and "X-Amz" not in str(d)
    assert_matches_schema(openapi, openapi_response_schema(openapi, "/jobs/{job_id}", "get"), d)


def test_artifact_url_ttl_setting_is_bounded(monkeypatch):
    """P2a (AP-A02-08): PVIZ_ARTIFACT_URL_TTL_SECONDS, default 3600, clamped to [60, 86400]."""
    import importlib
    import services.download_links as dl
    try:
        for value, expected in [(None, 3600), ("900", 900), ("5", 60), ("999999", 86400)]:
            if value is None:
                monkeypatch.delenv("PVIZ_ARTIFACT_URL_TTL_SECONDS", raising=False)
            else:
                monkeypatch.setenv("PVIZ_ARTIFACT_URL_TTL_SECONDS", value)
            assert importlib.reload(dl).DOWNLOAD_URL_EXPIRES_SECONDS == expected
    finally:
        monkeypatch.delenv("PVIZ_ARTIFACT_URL_TTL_SECONDS", raising=False)
        importlib.reload(dl)
