# SPDX-License-Identifier: AGPL-3.0-only
"""The analysis and slice workers on the single engine and S0, end to end, in-process.

Jobs are admitted through the real API (S0 admission: slot, daily count, usage reservation,
enqueue) and run by the workers' own functions (workers.analysis_task.run_full_analysis_job,
workers.slice_task.run_slice_job) against the isolated Postgres / Valkey / S3 of
tests/compose.test.yml. The only stub is the network clone: clone_repo_to_temp copies the local
engine fixture (tests/engine/fixtures/polyglot-mini) to where the real helper puts a clone.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path

import pytest

from helpers import job_payload, rq_queue_ids

pytestmark = pytest.mark.current

FIXTURE = Path("/tests/engine/fixtures/polyglot-mini")
BUCKET = os.environ["PVIZ_ARTIFACTS_BUCKET"]   # one per xdist worker (conftest.py)


@pytest.fixture
def local_clone(monkeypatch):
    """clone_repo_to_temp -> a copy of the fixture at <tmp>/pviz-repo-* (where the real clone lands)."""
    import workers.analysis_task as at
    clones = []

    def fake_clone(repo_url, branch=None, **kw):
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        shutil.copytree(FIXTURE, d, dirs_exist_ok=True)
        clones.append(d)
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", fake_clone)
    return clones


def _submit(client, user, repo="octo-org/hello-world"):
    r = client.post("/jobs/github", json=job_payload(repo), headers=user.headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _s3_head(key):
    from services.artifacts import s3_internal
    return s3_internal.head_object(Bucket=BUCKET, Key=key)


def _s3_json(key):
    from services.artifacts import s3_internal
    return json.loads(s3_internal.get_object(Bucket=BUCKET, Key=key)["Body"].read())


def _usage(db, *, job_id=None, slice_job_id=None):
    from s0.models import UsageEvent
    db.expire_all()
    q = db.query(UsageEvent)
    q = q.filter(UsageEvent.job_id == uuid.UUID(str(job_id))) if job_id else \
        q.filter(UsageEvent.slice_job_id == uuid.UUID(str(slice_job_id)))
    return q.one()


def _slot_free(db, pool, target_id):
    from s0.models import AdmissionSlot
    db.expire_all()
    col = AdmissionSlot.job_id if pool == "analysis" else AdmissionSlot.slice_job_id
    return db.query(AdmissionSlot).filter(col == uuid.UUID(str(target_id))).count() == 0


def _completed(client, db, user, clones):
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    jid = _submit(client, user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    return db.get(Job, uuid.UUID(jid)), clones


@pytest.fixture
def completed_analysis(client, db, verified_user, local_clone, replayed_engine):
    """A finished job for tests about what follows an analysis (slices, links, reuse). The whole worker path
    runs; the analyzer child is the session's replayed run of the fixture (conftest.replayed_engine)."""
    return _completed(client, db, verified_user, local_clone)


@pytest.fixture
def real_analysis(client, db, verified_user, local_clone):
    """A finished job whose analysis ran in a real analyzer child, for the test of the analysis itself."""
    return _completed(client, db, verified_user, local_clone)


# ------------------------------------------------------------------------------ analysis worker

def test_analysis_job_completes_on_the_engine_with_all_artifacts(db, verified_user, real_analysis):
    from services.analyzer import job_work_root
    from services.engine_identity import engine_identity, engine_version
    from services.side_files import SIDE_FILE_SUFFIXES, side_file_key
    from services.start_here import start_here_key
    job, clones = real_analysis
    assert job.status == "completed", (job.error_code, job.error_message)
    assert job.error_code is None, job.error_message
    # 2026-12-12: no compressed bundle is produced: the job has the one artifact
    assert job.artifact_path.endswith(f"{job.id}.json")
    assert not hasattr(job, "artifact_compressed_path")
    assert job.file_count > 0 and job.sloc > 0 and job.artifacts_expire_at is not None
    bundle = _s3_json(job.artifact_path)
    assert bundle["job_id"] == str(job.id) and bundle["pviz_engine"] == engine_identity()
    assert (bundle.get("meta") or {}).get("analysis_health") == "complete"
    assert _s3_head(job.artifact_path)["Metadata"]["pviz-engine"] == engine_version()
    # Self-contained bundle (owner decision 2026-11-12): the bundle lists every diagnostic row itself and
    # nothing is stored beside it (earlier engine versions stored three population files there).
    assert bundle["call_graph"]["diagnostics"]["rows_complete"] is True
    assert "diagnostics_population" not in bundle["call_graph"] and "population" not in bundle["code_quality"]
    import botocore.exceptions
    for suffix in SIDE_FILE_SUFFIXES:
        with pytest.raises(botocore.exceptions.ClientError):
            _s3_head(side_file_key(job.artifact_path, suffix))
    from services.artifacts import s3_internal
    # START_HERE is sidelined (owner decision 2026-11-12): not rendered unless PVIZ_START_HERE=1
    with pytest.raises(botocore.exceptions.ClientError):
        s3_internal.head_object(Bucket=BUCKET, Key=start_here_key(job.artifact_path))
    # Usage consumed with the measurements; the slot is free again.
    u = _usage(db, job_id=job.id)
    assert u.state == "consumed" and u.measured_files == job.file_count and u.measured_sloc == job.sloc
    assert u.measured_bytes > 0 and u.runtime_ms >= 0
    assert _slot_free(db, "analysis", job.id)
    # Local scratch removed: the clone and $PVIZ_WORK_DIR/<job_id>.
    assert clones and not clones[0].exists()
    assert not job_work_root(str(job.id)).exists()


def test_a_replayed_analysis_goes_through_the_whole_worker_path(db, verified_user, completed_analysis, replayed_engine):
    """The replay replaces only the analyzer child: the job is validated, published, settled and cleaned up as
    after a real run, and its bundle carries this job's id."""
    from services.analyzer import job_work_root
    job, clones = completed_analysis
    assert [j for j, _ in replayed_engine] == [str(job.id)]
    assert job.status == "completed" and job.error_code is None, job.error_message
    bundle = _s3_json(job.artifact_path)
    assert bundle["job_id"] == str(job.id) and bundle["call_graph"]["diagnostics"]["rows_complete"] is True
    assert _usage(db, job_id=job.id).state == "consumed" and _slot_free(db, "analysis", job.id)
    assert clones and not clones[0].exists() and not job_work_root(str(job.id)).exists()


def test_successful_job_is_not_requeued(db, verified_user, completed_analysis):
    job, _ = completed_analysis
    assert job.retry_count == 0
    assert rq_queue_ids("analysis") == [f"pviz-analysis-{job.id}-0"]     # only the original submission


def test_artifact_links_have_no_start_here_by_default(client, verified_user, completed_analysis):
    job, _ = completed_analysis
    body = client.get(f"/jobs/{job.id}/artifact-links", headers=verified_user.headers).json()
    assert body["start_here"] is None
    assert set(body["formats"]) == {"standard"}          # 2026-12-12: no compressed artifact exists any more


def test_start_here_is_stored_and_linked_when_switched_on(client, db, verified_user, local_clone, replayed_engine,
                                                          monkeypatch):
    from s0.models import Job
    from services.artifacts import s3_internal
    from services.start_here import start_here_key
    from workers.analysis_task import run_full_analysis_job
    monkeypatch.setenv("PVIZ_START_HERE", "1")
    jid = _submit(client, verified_user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert job.status == "completed", (job.error_code, job.error_message)
    sh = s3_internal.get_object(Bucket=BUCKET, Key=start_here_key(job.artifact_path))["Body"].read().decode()
    assert sh.startswith("PVIZ_START_HERE_BEGIN") and f"{job.id}.json" in sh
    body = client.get(f"/jobs/{job.id}/artifact-links", headers=verified_user.headers).json()
    assert body["start_here"]["format"] == "pviz-start-here"


def test_analyzer_failure_fails_the_job_releases_usage_and_does_not_retry(client, db, verified_user, local_clone,
                                                                         monkeypatch):
    import workers.analysis_task as at
    from s0.models import Job
    from services.analyzer import AnalyzerFailure, job_work_root

    def boom(**kw):
        raise AnalyzerFailure(returncode=1, message="engine exploded")
    monkeypatch.setattr(at, "run_analyzer_isolated", boom)
    jid = _submit(client, verified_user)
    at.run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert job.status == "failed" and job.error_code == "ANALYZER_ERROR"
    assert job.error_message == at.MSG_ANALYZER and "engine exploded" not in job.error_message   # detail is logged, not returned
    assert _usage(db, job_id=jid).state == "released" and _slot_free(db, "analysis", jid)
    at.run_full_analysis_job(jid, 0)                                     # a duplicate delivery changes nothing
    assert _usage(db, job_id=jid).state == "released"
    assert rq_queue_ids("analysis") == [f"pviz-analysis-{jid}-0"]       # ANALYZER_ERROR is not retried
    assert not local_clone[0].exists() and not job_work_root(jid).exists()


def test_clone_failure_is_retried_with_the_next_attempt_id_same_slot_and_reservation(client, db, verified_user,
                                                                                     monkeypatch):
    import workers.analysis_task as at
    from s0.models import AdmissionSlot, Job

    def clone_fails(repo_url, branch=None, **kw):
        raise RuntimeError("Git clone failed: network unreachable")
    monkeypatch.setattr(at, "clone_repo_to_temp", clone_fails)
    jid = _submit(client, verified_user)
    slot_before = db.query(AdmissionSlot).filter(AdmissionSlot.job_id == uuid.UUID(jid)).one()
    at.run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert job.status == "queued" and job.retry_count == 1 and job.error_code == "CLONE_FAILED"
    assert f"pviz-analysis-{jid}-1" in rq_queue_ids("analysis")
    slot = db.query(AdmissionSlot).filter(AdmissionSlot.job_id == uuid.UUID(jid)).one()
    assert (slot.slot_no, slot.generation) == (slot_before.slot_no, slot_before.generation)   # same admission
    assert _usage(db, job_id=jid).state == "reserved"                                         # counted once
    for attempt in (1, 2):                                                # max_retries 2 (suite envfile)
        at.run_full_analysis_job(jid, attempt)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert job.status == "failed" and job.error_code == "CLONE_FAILED" and job.retry_count == 2
    assert _usage(db, job_id=jid).state == "released" and _slot_free(db, "analysis", jid)


def test_worker_refuses_refused_repository_input_at_its_boundary(client, db, verified_user):
    """P2a boundary still holds in the worker: a job row with an unsafe URL never reaches git."""
    from sqlalchemy import text
    from s0.models import Job
    import workers.analysis_task as at
    jid = _submit(client, verified_user)
    db.execute(text("ALTER TABLE jobs DROP CONSTRAINT ck_jobs_repo_url_canonical"))   # simulate a bad row
    try:
        db.execute(text("UPDATE jobs SET repo_url = 'https://evil.example/o/r' WHERE id = :j"), {"j": jid})
        db.commit()
        at.run_full_analysis_job(jid, 0)
        db.expire_all()
        j = db.get(Job, uuid.UUID(jid))
        assert j.status == "failed" and j.error_code == "INVALID_REPOSITORY"
        assert "Refusing to clone" in (j.error_message or "")
        assert _usage(db, job_id=jid).state == "rejected"
    finally:
        db.rollback()
        db.execute(text("DELETE FROM usage_events WHERE job_id = :j"), {"j": jid})
        db.execute(text("DELETE FROM jobs WHERE id = :j"), {"j": jid})
        db.execute(text("ALTER TABLE jobs ADD CONSTRAINT ck_jobs_repo_url_canonical CHECK "
                        "(repo_url LIKE 'https://github.com/%' AND char_length(repo_url) <= 300)"))
        db.commit()


# ------------------------------------------------------------------------------ slice worker

def _slice(client, user, job_id, slices, **kw):
    r = client.post("/api/slices", headers=user.headers,
                    json={"bundleJobId": str(job_id), "mode": kw.pop("mode", "full"), "slices": slices, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_slice_job_runs_on_the_engine_and_stores_versioned_manifest(client, db, verified_user, completed_analysis):
    from s0.models import SliceJob
    from services.engine_identity import engine_version
    from workers.slice_task import run_slice_job
    job, _ = completed_analysis
    q = _slice(client, verified_user, job.id, ["node-summary", "framework-summary", "call-diagnostics"],
               outputFormat="standard")
    run_slice_job(q["sliceJobId"])
    db.expire_all()
    sj = db.get(SliceJob, uuid.UUID(q["sliceJobId"]))
    assert sj.status == "completed", sj.error_message
    stored = sj.manifest
    assert stored["engineVersion"] == engine_version() and "slicerEngine" not in stored
    arts = stored["artifacts"]
    assert {(a["sliceId"], a["format"]) for a in arts} == {(s, f) for s in ["node-summary", "framework-summary",
                                                                            "call-diagnostics"]
                                                           for f in ("standard",)}
    for a in arts:
        assert q["sliceJobId"] in a["artifactKey"]                 # keys are per slice job
        assert _s3_head(a["artifactKey"])["ContentLength"] == a["sizeBytes"]
    std = [a for a in arts if a["format"] == "standard"][0]
    assert _s3_json(std["artifactKey"]).get("schema_version") or _s3_json(std["artifactKey"]).get("tool")
    g = client.get(f"/api/slices/{q['sliceJobId']}", headers=verified_user.headers).json()
    assert g["status"] == "complete" and len(g["artifacts"]) == 3 and "engineVersion" not in g
    assert _usage(db, slice_job_id=sj.id).state == "consumed" and _slot_free(db, "slices", sj.id)


def test_completed_slice_is_reused_until_the_engine_version_changes(client, db, verified_user, completed_analysis,
                                                                    monkeypatch):
    import api.slices
    from s0.models import UsageEvent
    from workers.slice_task import run_slice_job
    job, _ = completed_analysis
    first = _slice(client, verified_user, job.id, ["node-summary"])
    run_slice_job(first["sliceJobId"])
    again = _slice(client, verified_user, job.id, ["node-summary"])
    assert again["sliceJobId"] == first["sliceJobId"] and again["status"] == "complete"
    assert db.query(UsageEvent).filter(UsageEvent.kind == "slice").count() == 1          # reuse costs nothing
    monkeypatch.setattr(api.slices, "engine_version", lambda: "pviz_engine@ffffffffffffffff")
    after_update = _slice(client, verified_user, job.id, ["node-summary"])
    assert after_update["sliceJobId"] != first["sliceJobId"] and after_update["status"] == "queued"


def test_slice_worker_failure_marks_the_slice_job_failed_and_releases(client, db, verified_user, completed_analysis,
                                                                     monkeypatch):
    import workers.slice_task as st
    from s0.models import SliceJob
    from services.slice_runner import SliceRunnerError
    job, _ = completed_analysis

    def fails(**kw):
        raise SliceRunnerError("Slice command failed for node-summary.")
    monkeypatch.setattr(st, "run_slice_request", fails)
    q = _slice(client, verified_user, job.id, ["node-summary"])
    st.run_slice_job(q["sliceJobId"])
    db.expire_all()
    sj = db.get(SliceJob, uuid.UUID(q["sliceJobId"]))
    assert sj.status == "failed" and "Slice command failed" in (sj.error_message or "")
    assert client.get(f"/api/slices/{sj.id}", headers=verified_user.headers).json()["status"] == "failed"
    assert _usage(db, slice_job_id=sj.id).state == "released" and _slot_free(db, "slices", sj.id)


def test_all_public_slices_run_through_the_slice_worker(client, db, verified_user, completed_analysis):
    """Every public id through the real slice worker path (API -> SliceJob -> run_slice_job -> S3)."""
    import typing
    from s0.models import SliceJob
    from schemas.slices import SliceId
    from workers.slice_task import run_slice_job
    job, _ = completed_analysis
    bundle = _s3_json(job.artifact_path)
    node = next(iter(bundle["nodes"].values() if isinstance(bundle["nodes"], dict) else bundle["nodes"]))
    node_id = node.get("id") or node.get("node_id")
    params = {"blast-radius": {"targetNodeId": node_id}, "symbol-detail": {"symbol": "main", "match": "contains"},
              "framework-detail": {"target": "x", "match": "contains"},
              "framework-path": {"target": "x", "match": "contains"}, "affected-tests": {"file": node_id},
              "shortest-path": {"fromNode": node_id, "toNode": node_id}}
    ids = list(typing.get_args(SliceId))
    assert len(ids) == 29
    q = _slice(client, verified_user, job.id, ids, paramsBySlice=params, outputFormat="standard")
    run_slice_job(q["sliceJobId"])
    db.expire_all()
    sj = db.get(SliceJob, uuid.UUID(q["sliceJobId"]))
    assert sj.status == "completed", (sj.error_message or "")[-2000:]
    assert {a["sliceId"] for a in sj.manifest["artifacts"]} == set(ids)


def test_stale_slice_urls_are_resigned_on_get(client, db, openapi, verified_user, completed_analysis):
    """GET /api/slices/{id} re-signs every artifact URL from its stored key; the response keeps exactly
    the SliceResultManifest shape."""
    from urllib.parse import parse_qs, urlparse
    from helpers import assert_matches_schema, openapi_response_schema
    from s0.models import SliceJob
    from workers.slice_task import run_slice_job
    job, _ = completed_analysis
    q = _slice(client, verified_user, job.id, ["node-summary"])
    run_slice_job(q["sliceJobId"])
    db.expire_all()
    sj = db.get(SliceJob, uuid.UUID(q["sliceJobId"]))
    stored = dict(sj.manifest)
    stored["artifacts"] = [dict(a, downloadUrl="http://s3:9000/expired?X-Amz-Date=20000101T000000Z")
                           for a in stored["artifacts"]]
    stored["expiresAt"] = "2000-01-01T00:00:00Z"
    sj.manifest = stored
    db.commit()
    g = client.get(f"/api/slices/{sj.id}", headers=verified_user.headers).json()
    assert_matches_schema(openapi, openapi_response_schema(openapi, "/api/slices/{slice_job_id}", "get"), g)
    for a in g["artifacts"]:
        u = urlparse(a["downloadUrl"])
        assert u.path.endswith(".json") and "expired" not in a["downloadUrl"]
        assert parse_qs(u.query)["X-Amz-Date"][0] != "20000101T000000Z"
    assert g["expiresAt"] > "2026-"


# ------------------------------------------------------------------ P7-optimize Gate F: slice time budgets

def test_a_slice_over_its_budget_fails_explicitly_and_is_settled(client, db, verified_user, completed_analysis,
                                                                monkeypatch):
    """A query that runs past its per-operation budget is stopped; the job fails SLICE_BUDGET_EXCEEDED
    with a message naming the slice and the budget, usage is settled (rejected), the slot is freed,
    nothing is published and the API reports the code."""
    import services.slice_runner as sr
    from s0.models import SliceJob
    from workers.slice_task import run_slice_job
    monkeypatch.setattr(sr, "SLICE_QUERY_TIMEOUT_SECONDS", 0.05)
    job, _ = completed_analysis
    q = _slice(client, verified_user, job.id, ["node-summary", "framework-path"],
               paramsBySlice={"framework-path": {"target": "x", "match": "contains"}})
    run_slice_job(q["sliceJobId"])
    db.expire_all()
    sj = db.get(SliceJob, uuid.UUID(q["sliceJobId"]))
    assert sj.status == "failed" and sj.error_code == "SLICE_BUDGET_EXCEEDED"
    assert "framework-path" in sj.error_message and "Narrow the query" in sj.error_message
    assert _usage(db, slice_job_id=sj.id).state == "rejected" and _slot_free(db, "slices", sj.id)
    body = client.get(f"/api/slices/{sj.id}", headers=verified_user.headers).json()
    assert body["status"] == "failed" and body["errorCode"] == "SLICE_BUDGET_EXCEEDED" and body["artifacts"] == []


def test_the_job_budget_bounds_all_commands_together(client, db, verified_user, completed_analysis, tmp_path):
    import services.slice_runner as sr
    from schemas.slices import SliceRequest
    job, _ = completed_analysis
    bundle = tmp_path / "bundle.json"
    bundle.write_text(json.dumps(_s3_json(job.artifact_path)))
    req = SliceRequest(bundleJobId=str(job.id), mode="full", slices=["node-summary", "edge-summary"],
                       outputFormat="standard")
    with pytest.raises(sr.SliceBudgetExceeded) as e:
        sr.run_slice_request(request=req, bundle_path=bundle, output_dir=tmp_path / "o",
                             backend_root=Path("/app"), budget_seconds=0.05)
    assert e.value.which == "per-job"
    ok = sr.run_slice_request(request=req, bundle_path=bundle, output_dir=tmp_path / "o2", backend_root=Path("/app"))
    assert [x["returncode"] for x in ok] == [0, 0]


def test_slice_command_gets_no_service_credentials(tmp_path, monkeypatch):
    """The slicer subprocess runs with child_env: no database, queue, storage or signing secrets."""
    import json
    import sys
    import services.slice_runner as sr
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret-value")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret-value")
    monkeypatch.setenv("JWT_SECRET_KEY", "secret-value")
    monkeypatch.setenv("PVIZ_SLICE_DIR", "/kept")
    rc, out, _err, _elapsed = sr._run_bounded(
        [sys.executable, "-c", "import json, os; print(json.dumps(dict(os.environ)))"], str(tmp_path), 30.0)
    assert rc == 0
    env = json.loads(out)
    assert "secret-value" not in out
    assert not {"DATABASE_URL", "AWS_SECRET_ACCESS_KEY", "JWT_SECRET_KEY"} & set(env)
    assert env["PVIZ_SLICE_DIR"] == "/kept" and "PATH" in env


def test_a_stopped_slice_command_leaves_no_process(tmp_path):
    """_run_bounded kills the command's whole process group on the deadline and reaps it."""
    import sys
    import time
    import services.slice_runner as sr
    pids = tmp_path / "pids"
    code = ("import os, subprocess, sys, time\n"
            "h = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
            f"open({str(pids)!r}, 'w').write(f'{{os.getpid()}} {{h.pid}}')\n"
            "time.sleep(600)\n")
    t0 = time.monotonic()
    # 2026-12-04: the deadline was 1 s, and on a loaded CI runner (the main run, with coverage) the command had not
    # yet started its child and written the pid file when it was killed. The deadline only has to be longer than
    # that start-up; what is tested is that nothing survives it.
    rc, _out, _err, elapsed = sr._run_bounded([sys.executable, "-c", code], str(tmp_path), 5.0)
    assert rc is None and 5.0 <= elapsed < 15 and time.monotonic() - t0 < 16
    assert pids.exists(), "the command did not start within the deadline: nothing was tested"
    time.sleep(0.2)
    for pid in map(int, pids.read_text().split()):
        st = Path(f"/proc/{pid}/stat")
        assert not st.exists() or st.read_text().rsplit(")", 1)[1].split()[0] in ("Z", "X")


def test_budgets_cover_the_measured_slice_times():
    """The defaults leave room over the measured times (SLICER_BOUNDS.md): <= 7.5 s per slice id,
    28 s for a broad framework-path query, 110 s for a 25-slice job, on bundles above the limit."""
    import services.slice_runner as sr
    from workers.slice_task import RUN_LEASE
    assert sr.SLICE_TIMEOUT_SECONDS >= 10 * 7.5 and sr.SLICE_QUERY_TIMEOUT_SECONDS >= 3 * 28
    assert sr.SLICE_JOB_BUDGET_SECONDS >= 4 * 110
    from jobs_queue import SLICE_JOB_TIMEOUT
    assert sr.SLICE_JOB_BUDGET_SECONDS < SLICE_JOB_TIMEOUT <= RUN_LEASE.total_seconds() + 300
    assert sr.command_budget("framework-path", 1000) == (sr.SLICE_QUERY_TIMEOUT_SECONDS, "per-operation")
    assert sr.command_budget("node-summary", 10) == (10, "per-job")
