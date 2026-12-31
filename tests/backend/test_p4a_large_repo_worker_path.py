# SPDX-License-Identifier: AGPL-3.0-only
"""P4a WP-A: one large repository through the real analysis worker (opt-in, not part of the suite).

Runs only when PVIZ_LARGE_REPO_SRC names a pre-cloned tree (read-only mount), for example the
kafka @ 7596c4b checkout of the P3 capacity ladder. The job is submitted through the API, with
the API's own pre-scan as the job metrics, and run by workers.analysis_task.run_full_analysis_job
against the isolated Postgres / Valkey / S3. As in test_p3_worker_paths, the only stub is the
network clone (a copy of the tree lands where the real clone would).

The result (job state, validation reason, the same bundle validated on the old pre-scan basis,
timings, cgroup memory peak) is written to $PVIZ_LARGE_REPO_OUT (default /out/large_repo.json).
Size the container for the repository: kafka needs a sized JVM heap (P3, capacity/diagnostics).
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from helpers import job_payload

SRC = os.environ.get("PVIZ_LARGE_REPO_SRC")
pytestmark = [
    pytest.mark.current,
    pytest.mark.skipif(not SRC, reason="opt-in: set PVIZ_LARGE_REPO_SRC to a pre-cloned repository"),
]
BUCKET = os.environ["PVIZ_ARTIFACTS_BUCKET"]   # one per xdist worker (conftest.py)


def _cg(name):
    try:
        return Path("/sys/fs/cgroup", name).read_text().strip()
    except OSError:
        return None


@pytest.mark.timeout(int(os.environ.get("PVIZ_LARGE_REPO_TIMEOUT_S", "3600")))
def test_large_repository_through_the_analysis_worker(client, db, verified_user, monkeypatch):
    import workers.analysis_task as at
    from s0.models import Job, UsagePolicyOverride
    from services.artifacts import s3_internal
    from services.repo_scan import _count_sloc_parallel_cached, _discover_all_code_files
    from services.validation import validate_artifact

    src = Path(SRC)
    rec = {"src": str(src), "cgroup_limits": {k: _cg(k) for k in ("memory.max", "cpu.max")},
           "java_tool_options": os.environ.get("JAVA_TOOL_OPTIONS")}

    # Whole-repository pre-scan of the tree, for the record.
    t = time.time()
    eligible, _ = _discover_all_code_files(src)
    sloc = _count_sloc_parallel_cached(eligible)
    rec["prescan"] = {"files": len(eligible), "sloc": sum(sloc.values()), "seconds": round(time.time() - t, 1)}

    # Lift this user's repository limits (the defaults are sized for the current droplet).
    db.add(UsagePolicyOverride(user_id=uuid.UUID(str(verified_user.id)), max_sloc=100_000_000,
                               max_files=10_000_000, max_repo_bytes=107_374_182_400, note="large-repo test"))
    db.commit()

    clones = []

    def local_clone(repo_url, branch=None, **kw):
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        shutil.copytree(src, d, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git"))
        clones.append(d)
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", local_clone)

    # Keep the standard bundle's path and the validation results for the record.
    seen = {}
    real_analyze, real_validate = at.run_pviz_analyzer, at.validate_artifact

    def analyze(**kw):
        t0 = time.time()
        res = real_analyze(**kw)
        seen["analyze_s"] = round(time.time() - t0, 1)
        seen["memory_peak_after_analyze"] = _cg("memory.peak")
        return res

    def validate(**kw):
        t0 = time.time()
        v = real_validate(**kw)
        seen["validate_s"] = round(time.time() - t0, 1)
        seen["validation"] = {"ok": v.ok, "reason": v.reason, "details": v.details}
        old = real_validate(**{k: val for k, val in kw.items() if k != "scope"})
        seen["validation_prescan_basis"] = {"ok": old.ok, "reason": old.reason,
                                            "worker_classification_then": list(at._classify_validation_failure(old))
                                            if not old.ok else None}
        return v
    monkeypatch.setattr(at, "run_pviz_analyzer", analyze)
    monkeypatch.setattr(at, "validate_artifact", validate)

    r = client.post("/jobs/github", json=job_payload(), headers=verified_user.headers)
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    t = time.time()
    at.run_full_analysis_job(jid, 0)
    rec["worker_s"] = round(time.time() - t, 1)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    meta = {}
    if job.artifact_path:
        bundle = json.loads(s3_internal.get_object(Bucket=BUCKET, Key=job.artifact_path)["Body"].read())
        meta = {k: bundle.get("meta", {}).get(k) for k in
                ("analysis_health", "pipeline_degradations", "sloc_code", "metrics_code_files", "sloc_by_ext_code",
                 "languages")}
        rec["bundle_engine"] = bundle.get("pviz_engine")
    rec.update(seen)
    rec["job"] = {"status": job.status, "error_code": job.error_code, "error_message": job.error_message,
                  "file_count": job.file_count, "sloc": job.sloc,
                  "artifact_path": job.artifact_path}
    rec["bundle_meta"] = meta
    rec["memory_peak_end"] = _cg("memory.peak")
    rec["memory_events"] = _cg("memory.events")
    rec["clone_removed"] = bool(clones) and not clones[0].exists()
    out = Path(os.environ.get("PVIZ_LARGE_REPO_OUT", "/out/large_repo.json"))
    out.write_text(json.dumps(rec, indent=2, default=str))

    assert job.status == "completed", rec["job"]
    assert meta.get("analysis_health") == "complete", meta
    assert seen["validation"]["ok"], seen["validation"]["reason"]
    assert job.error_code is None and job.error_message is None, rec["job"]
