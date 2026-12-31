# SPDX-License-Identifier: AGPL-3.0-only
"""Per-user budget on presigned download links (services/rate_limit.consume_user_budget):
GET /jobs/{id}/artifact-links (PVIZ_ARTIFACT_LINK_RATE_LIMIT) and completed slice manifests
(PVIZ_SLICE_LINK_RATE_LIMIT). Storage egress is the cost, so the budget is per user, never per
client address, and only a request that would mint URLs spends it."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from helpers import make_job

pytestmark = pytest.mark.current


@pytest.fixture
def stored_job(db, verified_user):
    """A COMPLETED job whose artifact exists in the local S3."""
    from services.artifacts import save_text_artifact
    std = f"artifacts/{verified_user.id}/{uuid.uuid4()}.json"
    n_std = save_text_artifact(text='{"bundle": "standard"}', key=std, content_type="application/json")
    return make_job(db, verified_user.id, status="completed", artifact_path=std, artifact_size_bytes=n_std)


def _links(client, user, job_id):
    return client.get(f"/jobs/{job_id}/artifact-links", headers=user.headers)


def test_artifact_links_stop_when_the_user_budget_is_spent(client, monkeypatch, verified_user, stored_job):
    monkeypatch.setenv("PVIZ_ARTIFACT_LINK_RATE_LIMIT", "3/60")
    assert [_links(client, verified_user, stored_job.id).status_code for _ in range(3)] == [200, 200, 200]
    r = _links(client, verified_user, stored_job.id)
    assert r.status_code == 429 and r.json()["error"] == "rate_limited"
    assert 1 <= int(r.headers["Retry-After"]) <= 60


def test_the_budget_is_per_user(client, db, monkeypatch, verified_user, other_user, stored_job):
    from services.artifacts import save_text_artifact
    monkeypatch.setenv("PVIZ_ARTIFACT_LINK_RATE_LIMIT", "1/60")
    key = f"artifacts/{other_user.id}/{uuid.uuid4()}.json"
    save_text_artifact(text="{}", key=key, content_type="application/json")
    theirs = make_job(db, other_user.id, status="completed", artifact_path=key)
    assert _links(client, verified_user, stored_job.id).status_code == 200
    assert _links(client, verified_user, stored_job.id).status_code == 429
    assert _links(client, other_user, theirs.id).status_code == 200          # their own budget is untouched


def test_requests_that_mint_no_urls_spend_nothing(client, db, monkeypatch, verified_user, stored_job):
    monkeypatch.setenv("PVIZ_ARTIFACT_LINK_RATE_LIMIT", "2/60")
    running = make_job(db, verified_user.id, status="running")
    for _ in range(4):
        assert _links(client, verified_user, uuid.uuid4()).status_code == 404          # not found
        assert _links(client, verified_user, running.id).status_code == 409            # not completed
    assert _links(client, verified_user, stored_job.id).status_code == 200


def test_an_empty_setting_disables_the_budget(client, monkeypatch, verified_user, stored_job):
    monkeypatch.setenv("PVIZ_ARTIFACT_LINK_RATE_LIMIT", "")
    assert all(_links(client, verified_user, stored_job.id).status_code == 200 for _ in range(6))


def test_default_budget_is_ten_an_hour(client, verified_user, stored_job):
    codes = [_links(client, verified_user, stored_job.id).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def _completed_slice(db, user_id, job_id):
    from s0.models import SliceJob
    sj = SliceJob(user_id=uuid.UUID(str(user_id)), source_job_id=job_id, mode="nodes", output_format="standard",
                  slices=["node-summary"], params={}, status="completed", completed_at=datetime.now(timezone.utc))
    db.add(sj)
    db.flush()
    sj.manifest = {"sliceJobId": str(sj.id), "status": "complete", "expiresAt": None, "artifacts": [], "error": None}
    db.commit()
    return sj


def test_completed_slice_downloads_spend_the_slice_budget(client, db, monkeypatch, verified_user, stored_job):
    monkeypatch.setenv("PVIZ_SLICE_LINK_RATE_LIMIT", "2/60")
    sj = _completed_slice(db, verified_user.id, stored_job.id)
    get = lambda: client.get(f"/api/slices/{sj.id}", headers=verified_user.headers)  # noqa: E731
    assert [get().status_code for _ in range(2)] == [200, 200]
    r = get()
    assert r.status_code == 429 and r.json()["error"] == "rate_limited"


def test_polling_an_unfinished_slice_is_never_limited(client, db, monkeypatch, verified_user, stored_job):
    from s0.models import SliceJob
    monkeypatch.setenv("PVIZ_SLICE_LINK_RATE_LIMIT", "1/60")
    sj = SliceJob(user_id=uuid.UUID(verified_user.id), source_job_id=stored_job.id, mode="nodes",
                  output_format="standard", slices=["node-summary"], params={}, status="queued")
    db.add(sj)
    db.commit()
    assert all(client.get(f"/api/slices/{sj.id}", headers=verified_user.headers).status_code == 200 for _ in range(8))


def test_a_valkey_outage_fails_open(monkeypatch):
    import jobs_queue
    from redis.exceptions import ConnectionError as RedisConnectionError
    from services.rate_limit import consume_user_budget

    class Down:
        def pipeline(self):
            raise RedisConnectionError("down")
    monkeypatch.setattr(jobs_queue, "redis_conn", Down())
    consume_user_budget("t", "PVIZ_X_UNSET", "1/60", uuid.uuid4())          # must not raise


def test_the_window_has_a_ttl_so_a_crash_cannot_block_a_user_forever(redis_conn):
    from services.rate_limit import consume_user_budget
    uid = uuid.uuid4()
    consume_user_budget("ttl", "PVIZ_X_UNSET", "5/90", uid)
    keys = [k for k in redis_conn.scan_iter(match=f"*budget:ttl:{uid}:*")]
    assert len(keys) == 1 and 0 < redis_conn.ttl(keys[0]) <= 90
