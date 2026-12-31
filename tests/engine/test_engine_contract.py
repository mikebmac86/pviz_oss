# SPDX-License-Identifier: AGPL-3.0-only
"""Contract tests: analyzer preflight, analysis invariants, artifacts, START_HERE, all public slices."""
from __future__ import annotations

import json
import os
import typing
from pathlib import Path

import jsonschema
import pytest

from conftest import HERE, INVARIANTS, OUT

GOLDEN = json.loads((HERE / "golden" / "invariants.json").read_text()) if (HERE / "golden" / "invariants.json").exists() else None
ENVELOPE = json.loads((HERE / "schemas" / "slice_envelope.schema.json").read_text())
EXPECTED_LANGUAGES = {
    "polyglot-mini": {"python", "typescript", "go", "java", "kotlin", "ruby", "rust"},
    "framework-mini": {"python", "javascript", "java"},
    "structural-mini": {"csharp", "php"},   # REMEDIATION Phase 1 item 4
}
# Slice params per fixture for the ids that require a seed (values are fixture symbols/paths).
SEEDS = {
    "polyglot-mini": {"node": "py/app/service.py", "symbol": "normalize", "file": "py/app/core.py", "fw_target": "main"},
    "framework-mini": {"node": "api/app/store.py", "symbol": "add", "file": "api/app/store.py", "fw_target": "read_item"},
    "structural-mini": {"node": "php/src/Formatter.php", "symbol": "money", "file": "php/src/Formatter.php",
                        "fw_target": "run"},
}


def _record(fixture: str, key: str, value):
    INVARIANTS.setdefault(fixture, {})[key] = value


def _golden(fixture: str, key: str):
    if os.environ.get("PVIZ_ENGINE_GOLDEN_WRITE") == "1":
        pytest.skip("golden write mode (candidate recorded)")
    # 2026-12-03 (review): a missing golden is a failure, never a skip (as in test_edge_goldens.py): a skipped
    # comparison protects nothing
    assert GOLDEN is not None, "golden/invariants.json is missing"
    return GOLDEN[fixture][key]


# ---------------------------------------------------------------- preflight

def test_analyzer_preflight_passes():
    from services.analyzer_engine import preflight
    report = preflight()
    (OUT / "analyzer_preflight.json").parent.mkdir(parents=True, exist_ok=True)
    (OUT / "analyzer_preflight.json").write_text(json.dumps(report, indent=2, default=str))
    failed = [c for c in report["checks"] if not c["ok"]]
    assert report["ok"], failed
    assert {c["check"] for c in report["checks"]} >= {
        "engine_import", "helpers_resolve_analyzer_relative", "helper_build_identity_fresh",
        "language_engines_full", "ruby_prism_version", "go_stdlib_source", "tree_sitter_grammars"}


def test_slicer_preflight_passes():
    from services.slicer_engine import preflight
    report = preflight()
    assert report["ok"], report
    from schemas.slices import SliceId
    assert len(typing.get_args(SliceId)) == 29


# ---------------------------------------------------------------- analysis

def test_analysis_health_complete(analyzed):
    meta = analyzed["bundle"].get("meta") or {}
    _record(analyzed["name"], "analysis_health", meta.get("analysis_health"))
    assert meta.get("analysis_health") == "complete"
    assert (meta.get("pipeline_degradations") or []) == []


def test_language_coverage_and_fidelity(analyzed):
    """Every language the engine reports for the fixture runs at full fidelity, undegraded."""
    meta = analyzed["bundle"]["meta"]
    by_lang = {r["language"]: r for r in meta.get("language_analysis") or []}
    _record(analyzed["name"], "language_rows",
            {k: [v.get("engine_used"), v.get("availability"), v.get("fidelity"), bool(v.get("degraded"))] for k, v in sorted(by_lang.items())})
    assert set(by_lang) >= set(meta.get("languages") or []), "each detected language has an engine-status row"
    bad = {k: v for k, v in by_lang.items()
           if v.get("availability") != "available" or v.get("fidelity") != "full" or v.get("degraded")}
    assert not bad, bad


def test_node_edge_counts_match_golden(analyzed):
    b = analyzed["bundle"]
    nodes, edges = b.get("nodes") or {}, b.get("edges") or []
    counts = {"nodes": len(nodes), "edges": len(edges)}
    _record(analyzed["name"], "counts", counts)
    kinds = ((b.get("summary") or {}).get("edges") or {}).get("kinds") or {}
    _record(analyzed["name"], "edge_kinds", kinds)
    assert counts["nodes"] > 0 and sum(kinds.values()) == counts["edges"]
    assert counts == _golden(analyzed["name"], "counts")
    assert kinds == _golden(analyzed["name"], "edge_kinds")


def test_expected_languages_detected(analyzed):
    meta = analyzed["bundle"]["meta"]
    _record(analyzed["name"], "languages", sorted(meta.get("languages") or []))
    _record(analyzed["name"], "bundled_by_lang", meta.get("bundled_by_lang"))
    assert set(meta.get("languages") or []) == EXPECTED_LANGUAGES[analyzed["name"]]


def test_bundle_and_side_files(analyzed):
    r = analyzed["result"]
    from services.engine_identity import engine_version
    assert r.engine_version == engine_version()
    # 2026-12-12 (owner decision): no compressed bundle exists any more, in the result or on disk
    assert not hasattr(r, "compressed_json") and not hasattr(r, "has_compressed")
    assert not list(Path(r.standard_json).parent.glob("*.compressed.json"))
    # Self-contained bundle (owner decision 2026-11-12): nothing beside the bundle; its lists are complete.
    assert r.side_files == {}
    bundle = json.loads(Path(r.standard_json).read_text(encoding="utf-8"))
    cg = bundle["call_graph"]
    assert cg["diagnostics"]["rows_complete"] is True and "diagnostics_population" not in cg
    for key, status in (("unresolved", "UNRESOLVED"), ("ambiguous", "AMBIGUOUS"),
                        ("external", "EXTERNAL")):
        assert len(cg["diagnostics"][key]) == sum(v.get(status, 0) for v in cg["summary"]["by_language"].values())
    cq = bundle["code_quality"]
    assert "population" not in cq and not cq["duplicate_code"]["top_groups_truncated"]
    assert not any(cq["dead_code"][k] for k in ("top_candidates_truncated", "dead_module_candidates_truncated",
                                                "unused_exports_truncated"))
    fw = bundle.get("framework")
    if fw:
        assert fw["population"]["embedded"] is True and "sidecar" not in fw["population"]
        assert not any(v for k, v in fw.items() if k.endswith("_truncated"))
        assert not any(v for k, v in (fw.get("inventories") or {}).items() if k.endswith("_truncated"))
    _record(analyzed["name"], "side_files", sorted(r.side_files))


def test_artifact_validation_passes(analyzed):
    """services.validation.validate_artifact, fed by the API's own pre-scan measurement."""
    from services.repo_scan import _count_sloc_parallel_cached, _discover_all_code_files
    from services.validation import validate_artifact
    eligible, other = _discover_all_code_files(Path(analyzed["repo"]))
    sloc = _count_sloc_parallel_cached(eligible + other)
    res = validate_artifact(json_path=analyzed["result"].standard_json, artifacts_root=analyzed["result"].artifacts_root,
                            expected_file_count=len(eligible), expected_sloc=sum(sloc.get(p, 0) for p in eligible))
    _record(analyzed["name"], "prescan", {"eligible_files": len(eligible), "eligible_sloc": sum(sloc.get(p, 0) for p in eligible)})
    assert res.ok, res.reason


def test_worker_inject_contract(analyzed, tmp_path):
    """The worker's job_id injection (workers/analysis_task.py) round-trips."""
    import shutil
    from workers.analysis_task import _inject_job_id_into_bundle
    std = tmp_path / "b.json"
    shutil.copy2(analyzed["result"].standard_json, std)
    _inject_job_id_into_bundle(bundle_path=str(std), job_id="job-contract-1")
    from services.engine_identity import engine_identity
    patched = json.loads(std.read_text())
    assert patched["job_id"] == "job-contract-1"
    # P3: the producing engine's identity travels with the bundle.
    assert patched["pviz_engine"] == engine_identity()
    assert patched["pviz_engine"]["version"].startswith("pviz_engine@")


def test_start_here_generation(analyzed):
    from services.start_here import render_start_here_text
    text = render_start_here_text(bundle_path=analyzed["result"].standard_json, display_path="job.json")
    (analyzed["raw"] / "START_HERE.txt").write_text(text)
    assert text.startswith("PVIZ_START_HERE_BEGIN")
    assert "pviz_slice.py" in text and "job.json" in text
    _record(analyzed["name"], "start_here_lines", len(text.splitlines()))


# ---------------------------------------------------------------- slices

def _public_slice_ids():
    from schemas.slices import SliceId
    return list(typing.get_args(SliceId))


def _params(slice_id: str, seed: dict) -> dict:
    return {
        "blast-radius": {"targetNodeId": seed["node"]},
        "symbol-detail": {"symbol": seed["symbol"], "match": "suffix"},
        "framework-detail": {"target": seed["fw_target"], "match": "contains"},
        "framework-path": {"target": seed["fw_target"], "match": "contains"},
        "affected-tests": {"file": seed["file"]},
        "shortest-path": {"fromNode": seed["node"], "toNode": seed["file"], "direction": "undirected"},
    }.get(slice_id, {})


@pytest.mark.parametrize("slice_id", _public_slice_ids() if os.path.exists("/app/schemas/slices.py") else [])
def test_public_slice_contract(analyzed, slice_id, tmp_path, monkeypatch):
    """Every public slice id runs through services.slice_runner (the slice worker's path) and
    emits a schema-valid pviz-slice@v1 envelope."""
    from schemas.slices import SliceRequest
    from services.slice_runner import command_for_slice, run_slice_request
    req = SliceRequest(bundleJobId=f"fixture-{analyzed['name']}", mode="full", slices=[slice_id], outputFormat="standard",
                       paramsBySlice={slice_id: _params(slice_id, SEEDS[analyzed["name"]])} if _params(slice_id, SEEDS[analyzed["name"]]) else {})
    executed = run_slice_request(request=req, bundle_path=Path(analyzed["result"].standard_json), output_dir=tmp_path,
                                 backend_root=Path("/app"))
    from services.engine_identity import engine_version
    assert executed and executed[0]["returncode"] == 0 and executed[0]["engine_version"] == engine_version()
    assert Path(executed[0]["argv"][1]).resolve() == Path("/app/pviz_engine/slicer/pviz_slice.py")
    outs = sorted(tmp_path.glob("*.json"))
    assert outs, "slice produced no output"
    doc = json.loads(outs[0].read_text(encoding="utf-8"))
    jsonschema.validate(doc, ENVELOPE)
    assert doc["tool"] == command_for_slice(slice_id).replace("-", "_")
    raw = analyzed["raw"] / "slices"
    raw.mkdir(exist_ok=True)
    (raw / f"{slice_id}.json").write_text(json.dumps(doc, indent=1))
    INVARIANTS.setdefault(analyzed["name"], {}).setdefault("slices", {})[slice_id] = {
        "tool": doc["tool"], "result_keys": sorted(doc["result"])}
    if GOLDEN is not None and os.environ.get("PVIZ_ENGINE_GOLDEN_WRITE") != "1":
        assert sorted(doc["result"]) == GOLDEN[analyzed["name"]]["slices"][slice_id]["result_keys"]


@pytest.mark.parametrize("slice_id", ["node-summary", "framework-summary", "call-diagnostics"])
def test_slices_and_start_here_on_post_inject_bundle(analyzed, slice_id, tmp_path):
    """P3: the stored bundle carries job_id and the "pviz_engine" identity; slicing and START_HERE
    read it unchanged (the worker slices and renders the post-inject bundle)."""
    import shutil
    from schemas.slices import SliceRequest
    from services.slice_runner import run_slice_request
    from services.start_here import render_start_here_text
    from workers.analysis_task import _inject_job_id_into_bundle
    std = tmp_path / "bundle.json"
    shutil.copy2(analyzed["result"].standard_json, std)
    _inject_job_id_into_bundle(bundle_path=str(std), job_id="job-post-inject")
    req = SliceRequest(bundleJobId="job-post-inject", mode="full", slices=[slice_id], outputFormat="standard")
    out = tmp_path / "out"
    executed = run_slice_request(request=req, bundle_path=std, output_dir=out, backend_root=Path("/app"))
    assert executed[0]["returncode"] == 0
    doc = json.loads(sorted(out.glob("*.json"))[0].read_text(encoding="utf-8"))
    jsonschema.validate(doc, ENVELOPE)
    assert render_start_here_text(bundle_path=std, display_path="job-post-inject.json").startswith("PVIZ_START_HERE_BEGIN")
