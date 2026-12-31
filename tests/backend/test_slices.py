# SPDX-License-Identifier: AGPL-3.0-only
"""Slicing requests: POST /api/slices, GET /api/slices/capabilities, GET /api/slices/{id}.

P3: one slicer (backend/pviz_engine/slicer) provides all 29 public slice ids; there is no slicer selection."""
from __future__ import annotations

import json
import typing
import uuid

import pytest

from helpers import assert_matches_schema, make_job, openapi_response_schema, rq_fetch, rq_queue_ids

pytestmark = pytest.mark.current

CORE_IDS = ["node-summary", "node-list", "edge-summary", "edge-list", "scc-summary", "scc-list", "scc-graph",
              "directory-tree", "directory-metrics", "test-summary", "test-list", "blast-radius", "hub-summary",
              "entrypoint-candidates", "language-facts", "language-facts-summary", "symbol-list", "symbol-detail"]
FLAG_IDS = ["affected-tests", "call-diagnostics", "framework-detail", "framework-diagnostics",
                 "framework-inventory", "framework-path", "framework-summary"]
# REMEDIATION Phase 5 item 4
QUALITY_IDS = ["dead-code", "duplicates", "shortest-path", "external-deps"]
ALL_IDS = CORE_IDS + FLAG_IDS + QUALITY_IDS


@pytest.fixture
def completed_job(db, verified_user):
    return make_job(db, verified_user.id, status="completed",
                    artifact_path=f"artifacts/{verified_user.id}/bundle.json")


def _req(job_id, slices=("node-summary",), mode="nodes", **kw):
    return {"bundleJobId": str(job_id), "mode": mode, "slices": list(slices), **kw}


def test_capabilities_list_all_public_ids(client, openapi, verified_user):
    r = client.get("/api/slices/capabilities", headers=verified_user.headers)
    assert r.status_code == 200
    body = r.json()
    assert_matches_schema(openapi, openapi_response_schema(openapi, "/api/slices/capabilities", "get"), body)
    assert body == {"availableSliceIds": ALL_IDS, "unavailableSliceIds": []}
    assert len(ALL_IDS) == 29 and "snapshot-diff" not in ALL_IDS


def test_capabilities_ignore_removed_selection_setting(client, monkeypatch, verified_user):
    """The API no longer reads PVIZ_SLICER_ENGINE (the workers refuse to start with it set)."""
    for value in ("legacy", "bogus"):
        monkeypatch.setenv("PVIZ_SLICER_ENGINE", value)
        body = client.get("/api/slices/capabilities", headers=verified_user.headers).json()
        assert body == {"availableSliceIds": ALL_IDS, "unavailableSliceIds": []}


def test_schema_slice_id_list():
    from schemas.slices import SliceId
    assert list(typing.get_args(SliceId)) == ALL_IDS


def test_create_slice_job_enqueues(client, db, openapi, verified_user, completed_job):
    from s0.models import SliceJob, UsageEvent
    r = client.post("/api/slices", json=_req(completed_job.id, ["node-summary", "edge-summary"]),
                    headers=verified_user.headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert_matches_schema(openapi, openapi_response_schema(openapi, "/api/slices", "post"), body)
    sid = body["sliceJobId"]
    assert body == {"sliceJobId": sid, "status": "queued", "expiresAt": None, "artifacts": [], "error": None, "errorCode": None}

    sj = db.get(SliceJob, uuid.UUID(sid))
    assert str(sj.user_id) == verified_user.id and sj.source_job_id == completed_job.id
    assert sj.status == "queued" and sj.mode == "nodes" and sj.output_format == "standard"   # 2026-12-12: the default (compressed is retired)
    assert sj.slices == ["edge-summary", "node-summary"]   # canonical (sorted)
    assert sj.params == {}
    assert sj.admission_slot_no is not None                 # admitted: slices-pool slot + reservation
    ev = db.query(UsageEvent).filter(UsageEvent.slice_job_id == sj.id).one()
    assert (ev.kind, ev.state) == ("slice", "reserved")

    rq_id = f"pviz-slice-{sid}"
    assert rq_queue_ids("slices") == [rq_id]
    assert rq_queue_ids("analysis") == []
    job = rq_fetch(rq_id)
    assert job.origin == "slices"
    assert job.func_name == "workers.slice_task.run_slice_job"
    assert job.args == (sid,) and job.timeout == 900

    # Polling
    g = client.get(f"/api/slices/{sid}", headers=verified_user.headers)
    assert g.status_code == 200
    assert g.json() == {"sliceJobId": sid, "status": "queued", "expiresAt": None, "artifacts": [], "error": None, "errorCode": None}

    # Listed under the source job
    lst = client.get(f"/jobs/{completed_job.id}/slices", headers=verified_user.headers).json()
    assert [s["id"] for s in lst["slices"]] == [sid]
    assert lst["slices"][0]["status"] == "queued"


def test_identical_request_reuses_queued_slice_job(client, db, verified_user, completed_job):
    a = client.post("/api/slices", json=_req(completed_job.id, ["node-summary", "edge-summary"]),
                    headers=verified_user.headers).json()
    b = client.post("/api/slices", json=_req(completed_job.id, ["edge-summary", "node-summary"]),
                    headers=verified_user.headers).json()
    assert a["sliceJobId"] == b["sliceJobId"]
    c = client.post("/api/slices", json=_req(completed_job.id, ["node-summary"]),
                    headers=verified_user.headers).json()
    assert c["sliceJobId"] != a["sliceJobId"]
    assert len(rq_queue_ids("slices")) == 2


def test_params_validated_per_slice(client, db, verified_user, completed_job):
    from s0.models import SliceJob
    ok = client.post("/api/slices", headers=verified_user.headers, json=_req(
        completed_job.id, ["blast-radius"], mode="blast-radius",
        paramsBySlice={"blast-radius": {"targetNodeId": "pkg.mod:fn", "depth": 3}}))
    assert ok.status_code == 200, ok.text
    sj = db.get(SliceJob, uuid.UUID(ok.json()["sliceJobId"]))
    assert sj.params == {"blast-radius": {"targetNodeId": "pkg.mod:fn", "direction": "both",
                                          "depth": 3, "maxNodes": 500, "maxEdges": 2000}}

    bad = client.post("/api/slices", headers=verified_user.headers, json=_req(
        completed_job.id, ["hub-summary"], mode="hubs", paramsBySlice={"hub-summary": {"topN": 0}}))
    assert bad.status_code == 422

    missing = client.post("/api/slices", headers=verified_user.headers,
                          json=_req(completed_job.id, ["blast-radius"], mode="blast-radius"))
    assert missing.status_code == 422
    assert missing.json()["error"] == "invalid_parameter" and "targetNodeId" in missing.json()["detail"]


@pytest.mark.parametrize("body_patch", [
    {"slices": ["bogus-slice"]},
    {"slices": []},
    {"mode": "not-a-mode"},
    {"outputFormat": "zip"},
    {"outputFormat": "compressed"},   # retired 2026-12-12
    {"outputFormat": "both"},
    {"bundleJobId": ""},
])
def test_create_slice_validation_422(client, verified_user, completed_job, body_patch):
    r = client.post("/api/slices", json={**_req(completed_job.id), **body_patch}, headers=verified_user.headers)
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], list)
    assert rq_queue_ids("slices") == []


@pytest.mark.parametrize("sid", FLAG_IDS)
def test_framework_call_graph_and_test_ids_are_accepted(client, verified_user, completed_job, sid):
    """Formerly reference-only (422 under the legacy slicer); P3: queued like every other id."""
    params = {"affected-tests": {"symbol": "x"}, "framework-detail": {"target": "x"},
              "framework-path": {"target": "x"}}.get(sid, {})
    mode = {"affected-tests": "affected-tests", "call-diagnostics": "call-diagnostics",
            "framework-detail": "framework-target", "framework-path": "framework-target"}.get(sid, "frameworks")
    r = client.post("/api/slices", headers=verified_user.headers,
                    json=_req(completed_job.id, [sid], mode=mode, paramsBySlice={sid: params} if params else {}))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "queued"
    assert len(rq_queue_ids("slices")) == 1


def test_code_quality_path_and_dependency_ids(client, db, verified_user, completed_job):
    """REMEDIATION Phase 5 item 4: the four ids are queued with their own validated params, and those
    params reach the slicer as its options."""
    from pathlib import Path
    from s0.models import SliceJob
    from services.slice_runner import build_slice_argv
    r = client.post("/api/slices", headers=verified_user.headers, json=_req(
        completed_job.id, QUALITY_IDS, mode="full", paramsBySlice={
            "dead-code": {"findingType": ["unused_function", "dead_module"], "minConfidence": 0.7, "includeTests": True},
            "duplicates": {"match": ["near_miss"], "minLines": 8, "crossZoneOnly": True},
            "shortest-path": {"fromNode": "a.py", "toNode": "-b.py", "direction": "undirected"},
            "external-deps": {"kind": "all", "language": ["python"], "package": "requests"}}))
    assert r.status_code == 200, r.text
    sj = db.get(SliceJob, uuid.UUID(r.json()["sliceJobId"]))
    assert sj.params["dead-code"] == {"findingType": ["unused_function", "dead_module"], "minConfidence": 0.7,
                                      "pathPrefix": None, "includeTests": True, "maxRows": 200}
    assert sj.params["shortest-path"] == {"fromNode": "a.py", "toNode": "-b.py", "direction": "undirected", "maxPaths": 5}

    def options(sid):
        argv = build_slice_argv(python_executable="python", cli_path=Path("pviz_slice.py"), bundle_path=Path("b.json"),
                                output_dir=Path("out"), source_job_id="j", mode="full", slice_id=sid,
                                params=sj.params[sid])
        assert argv[3] == sid
        return argv[argv.index("--quiet") + 1:]

    assert options("dead-code") == ["--finding-type=unused_function,dead_module", "--min-confidence=0.7",
                                    "--include-tests", "--max-rows=200"]
    assert options("duplicates") == ["--match=near_miss", "--min-lines=8", "--min-similarity=0.0",
                                     "--cross-zone-only", "--max-rows=100"]
    # a value that starts with "-" is an option value, never an option
    assert options("shortest-path") == ["--from=a.py", "--to=-b.py", "--direction=undirected", "--max-paths=5"]
    assert options("external-deps") == ["--kind=all", "--language=python", "--package=requests", "--top-n=100",
                                        "--sample-files=5"]

    for sid, params in [("shortest-path", {}), ("shortest-path", {"fromNode": "a.py", "toNode": " "}),
                        ("dead-code", {"findingType": ["nope"]}), ("dead-code", {"minConfidence": 2}),
                        ("duplicates", {"match": ["fuzzy"]}), ("external-deps", {"kind": "dev"}),
                        ("external-deps", {"language": ["py thon"]}), ("dead-code", {"source": "sidecar"})]:
        bad = client.post("/api/slices", headers=verified_user.headers,
                          json=_req(completed_job.id, [sid], mode="full", paramsBySlice={sid: params}))
        assert bad.status_code == 422, (sid, params, bad.text)


@pytest.mark.parametrize("mode,slices,params", [
    ("symbol", ["symbol-detail"], {"symbol-detail": {"symbol": "run", "match": "suffix"}}),
    ("code-quality", ["dead-code", "duplicates"], {}),
    ("dependency-path", ["shortest-path"], {"shortest-path": {"fromNode": "a.py", "toNode": "b.py"}}),
    ("external-deps", ["external-deps"], {}),
])
def test_slice_form_modes_are_stored(client, db, verified_user, completed_job, mode, slices, params):
    """Every mode the slice form submits is a mode the API and the database accept (0003: "symbol"
    was refused before; the three Phase 5 modes are new)."""
    from s0.models import SLICE_MODES, SliceJob
    from schemas.slices import SliceMode
    assert set(typing.get_args(SliceMode)) == set(SLICE_MODES)
    r = client.post("/api/slices", headers=verified_user.headers,
                    json=_req(completed_job.id, slices, mode=mode, paramsBySlice=params))
    assert r.status_code == 200, r.text
    assert db.get(SliceJob, uuid.UUID(r.json()["sliceJobId"])).mode == mode


@pytest.mark.parametrize("bad", ["snapshot-diff", "no-such-slice", "NODE-SUMMARY"])
def test_unknown_or_internal_slice_ids_are_422(client, verified_user, completed_job, bad):
    r = client.post("/api/slices", headers=verified_user.headers, json=_req(completed_job.id, [bad]))
    assert r.status_code == 422 and isinstance(r.json()["detail"], list)
    assert rq_queue_ids("slices") == []


@pytest.mark.parametrize("status", ["queued", "running", "failed", "completed"])   # completed: no artifact_path
def test_source_job_must_be_completed_with_artifact(client, db, verified_user, status):
    job = make_job(db, verified_user.id, status=status)
    r = client.post("/api/slices", json=_req(job.id), headers=verified_user.headers)
    assert r.status_code == 409 and r.json()["error"] == "job_not_completed"


def test_source_job_with_expired_artifacts_410(client, db, verified_user):
    from datetime import datetime, timedelta, timezone
    job = make_job(db, verified_user.id, status="completed", artifact_path="artifacts/u/b.json",
                   artifacts_expire_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    r = client.post("/api/slices", json=_req(job.id), headers=verified_user.headers)
    assert r.status_code == 410 and r.json()["error"] == "artifact_expired"


def test_source_job_of_other_user_404(client, db, verified_user, other_user):
    theirs = make_job(db, other_user.id, status="completed", artifact_path="artifacts/o/b.json")
    r = client.post("/api/slices", json=_req(theirs.id), headers=verified_user.headers)
    assert r.status_code == 404 and r.json() == {"detail": "Source job not found.", "error": "not_found"}
    r = client.post("/api/slices", json=_req(uuid.uuid4()), headers=verified_user.headers)
    assert r.status_code == 404


def test_get_slice_job_ownership(client, db, verified_user, other_user, completed_job):
    sid = client.post("/api/slices", json=_req(completed_job.id), headers=verified_user.headers).json()["sliceJobId"]
    r = client.get(f"/api/slices/{sid}", headers=other_user.headers)
    assert r.status_code == 404 and r.json() == {"detail": "Slice job not found.", "error": "not_found"}
    assert client.get(f"/api/slices/{uuid.uuid4()}", headers=verified_user.headers).status_code == 404
    assert client.get("/api/slices/not-a-uuid", headers=verified_user.headers).status_code == 422
    # The owner's source-job slice list is not visible to the other user either.
    assert client.get(f"/jobs/{completed_job.id}/slices", headers=other_user.headers).status_code == 404


def test_slice_enqueue_failure_keeps_the_admitted_job_for_the_reconciler(client, db, monkeypatch, verified_user,
                                                                         completed_job):
    """S2: an unconfirmed enqueue does not fail the admitted slice job (the broker may have it);
    it stays queued with its slot and reservation, and the reconciler dispatches it."""
    import api.slices
    from s0.models import SliceJob, UsageEvent

    def down(*a, **kw):
        raise ConnectionError("valkey down")
    monkeypatch.setattr(api.slices, "enqueue_slice_job", down)
    r = client.post("/api/slices", json=_req(completed_job.id), headers=verified_user.headers)
    assert r.status_code == 200 and r.json()["status"] == "queued"
    sj = db.query(SliceJob).filter(SliceJob.source_job_id == completed_job.id).one()
    assert sj.status == "queued" and sj.admission_slot_no is not None
    assert db.query(UsageEvent).filter(UsageEvent.slice_job_id == sj.id).one().state == "reserved"


def test_completed_slice_job_returns_stored_manifest_status_complete(client, db, verified_user, completed_job):
    from s0.models import SliceJob
    from datetime import datetime, timezone
    sj = SliceJob(user_id=uuid.UUID(verified_user.id), source_job_id=completed_job.id, mode="nodes",
                  output_format="standard", slices=["node-summary"], params={},
                  status="completed", completed_at=datetime.now(timezone.utc),
                  manifest={"sliceJobId": "x", "status": "completed", "expiresAt": None,
                            "artifacts": [], "error": None, "errorCode": None})
    db.add(sj)
    db.commit()
    r = client.get(f"/api/slices/{sj.id}", headers=verified_user.headers)
    assert r.status_code == 200 and r.json()["status"] == "complete"
    lst = client.get(f"/jobs/{completed_job.id}/slices", headers=verified_user.headers).json()
    assert lst["slices"][0]["status"] == "complete"


def _completed_slice(db, user_id, job_id, manifest):
    from datetime import datetime, timezone
    from s0.models import SliceJob
    sj = SliceJob(user_id=uuid.UUID(str(user_id)), source_job_id=job_id, mode="nodes", output_format="standard",
                  slices=["node-summary"], params={}, status="completed", completed_at=datetime.now(timezone.utc))
    db.add(sj)
    db.flush()
    sj.manifest = {**manifest, "sliceJobId": str(sj.id)}
    db.commit()
    return sj


def test_completed_result_is_reused_only_for_the_same_engine_version(client, db, verified_user, completed_job):
    """P3 cache key: a stored result is reused only if the running engine version produced it."""
    from services.engine_identity import engine_version
    base = {"status": "complete", "expiresAt": None, "artifacts": [], "error": None}
    old_engine = _completed_slice(db, verified_user.id, completed_job.id,
                                  {**base, "sliceJobId": "a", "engineVersion": "pviz_engine@0000000000000000"})
    pre_p3 = _completed_slice(db, verified_user.id, completed_job.id, {**base, "sliceJobId": "b", "slicerEngine": "legacy"})
    r = client.post("/api/slices", json=_req(completed_job.id), headers=verified_user.headers).json()
    assert r["sliceJobId"] not in (str(old_engine.id), str(pre_p3.id)) and r["status"] == "queued"
    current = _completed_slice(db, verified_user.id, completed_job.id,
                               {**base, "sliceJobId": "c", "engineVersion": engine_version()})
    # The newest identical candidate is the queued one just created: still reused (it will run on this engine).
    again = client.post("/api/slices", json=_req(completed_job.id), headers=verified_user.headers).json()
    assert again["sliceJobId"] in (r["sliceJobId"], str(current.id))
    assert len(rq_queue_ids("slices")) == 1


def test_completed_current_engine_result_is_reused(client, db, verified_user, completed_job):
    from services.engine_identity import engine_version
    sj = _completed_slice(db, verified_user.id, completed_job.id,
                          {"sliceJobId": "x", "status": "complete", "expiresAt": None, "artifacts": [], "error": None,
                           "engineVersion": engine_version()})
    r = client.post("/api/slices", json=_req(completed_job.id), headers=verified_user.headers)
    assert r.status_code == 200 and r.json()["sliceJobId"] == str(sj.id) and r.json()["status"] == "complete"
    assert rq_queue_ids("slices") == []
    assert "engineVersion" not in r.json()                     # stored, not part of the response model


def test_slice_rate_limit_from_setting_with_a_default(monkeypatch):
    """Short-window per-user throttle (Valkey): PVIZ_SLICE_RATE_LIMIT, else 30 per minute."""
    import api.slices
    from services.rate_limit import user_rate_limit
    assert api.slices.slice_creation_rate_limit.limits == [(1000, 60)]       # the suite's envfile
    monkeypatch.delenv("PVIZ_SLICE_RATE_LIMIT")
    assert user_rate_limit("slices", "PVIZ_SLICE_RATE_LIMIT", default="30/60").limits == [(30, 60)]


@pytest.mark.parametrize("bad", ["not-a-uuid", "1", "' OR 1=1 --", "00000000-0000-0000-0000-00000000000g"])
def test_malformed_bundle_job_id_is_422(client, db, verified_user, bad):
    """P1-F01 fixed in P2a: a malformed bundleJobId is a client error (was an unhandled DataError, 500)."""
    from s0.models import SliceJob
    r = client.post("/api/slices", json=_req(bad), headers=verified_user.headers)
    assert r.status_code == 422
    assert r.json() == {"detail": "bundleJobId must be a job id (UUID).", "error": "invalid_parameter"}
    assert rq_queue_ids("slices") == []
    assert db.query(SliceJob).filter(SliceJob.user_id == uuid.UUID(verified_user.id)).count() == 0


def test_bundle_job_id_errors_stay_distinct(client, db, verified_user, other_user, unverified_user):
    """malformed -> 422, unknown or another user's -> 404, unauthenticated -> 401, unverified -> 403."""
    theirs = make_job(db, other_user.id, status="completed", artifact_path="artifacts/o/b.json")
    assert client.post("/api/slices", json=_req("nope"), headers=verified_user.headers).status_code == 422
    assert client.post("/api/slices", json=_req(uuid.uuid4()), headers=verified_user.headers).status_code == 404
    assert client.post("/api/slices", json=_req(theirs.id), headers=verified_user.headers).status_code == 404
    assert client.post("/api/slices", json=_req("nope")).status_code == 401
    assert client.post("/api/slices", json=_req("nope"), headers=unverified_user.headers).status_code == 403


def test_affected_tests_include_candidates_reaches_the_slicer():
    """2026-12-02 (M18): `includeCandidates` is an opt-in switch of affected-tests; off by default."""
    from pathlib import Path
    from services.slice_runner import build_slice_argv

    def options(params):
        argv = build_slice_argv(python_executable="python", cli_path=Path("pviz_slice.py"), bundle_path=Path("b.json"),
                                output_dir=Path("out"), source_job_id="j", mode="affected-tests",
                                slice_id="affected-tests", params=params)
        return argv[argv.index("--quiet") + 1:]

    assert "--include-candidates" in options({"symbol": "x", "includeCandidates": True})
    assert "--include-candidates" not in options({"symbol": "x"})
