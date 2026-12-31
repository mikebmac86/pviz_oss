# SPDX-License-Identifier: AGPL-3.0-only
"""A signature pack that fails to load is a degradation, not silence (diagnostics.logging.load_pack -> core.stage_failures ->
meta.pipeline_degradations / meta.analysis_health), and the trace file records it. A healthy run records none."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/pviz_engine/saas_analyzer")

PHP = ("<?php\nnamespace App;\n\nclass Svc {\n    public function go($x) {\n        $x->frobnicate();\n    }\n}\n")


def _run(tmp_path_factory, job, trace_dir=None, monkeypatch=None):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "phpapp"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Svc.php").write_text(PHP, encoding="utf-8")
    (repo / "composer.json").write_text('{"require": {"monolog/monolog": "^3"}}', encoding="utf-8")
    if trace_dir:
        monkeypatch.setenv("PVIZ_TRACE_DIR", str(trace_dir))
    from services.analyzer import run_pviz_analyzer
    res = run_pviz_analyzer(repo_path=repo, job_id=job)
    return json.loads(Path(res.standard_json).read_text(encoding="utf-8")), Path(res.standard_json).parent


def _break_pack(monkeypatch):
    from diagnostics import logging as tr
    from analyzer.structural import model
    path = str(Path(model.__file__).parent / "packs" / "phpunit_api.json")
    monkeypatch.setitem(tr._PACK_CACHE, path, None)
    model._test_pack_names.cache_clear()
    model._test_library_names.cache_clear()
    return model


def test_a_pack_that_fails_to_load_reaches_the_bundle_and_the_trace(tmp_path_factory, tmp_path, monkeypatch):
    model = _break_pack(monkeypatch)
    try:
        bundle, job_dir = _run(tmp_path_factory, "cg109-broken", trace_dir=tmp_path / "traces", monkeypatch=monkeypatch)
    finally:
        model._test_pack_names.cache_clear()
        model._test_library_names.cache_clear()   # nothing broken stays cached for the next test
    meta = bundle["meta"]
    comps = [d["component"] for d in meta["pipeline_degradations"]]
    assert "pack_load:phpunit_api" in comps, meta["pipeline_degradations"]
    assert meta["analysis_health"] == "degraded"
    trace = (tmp_path / "traces" / "cg109-broken.trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert any(json.loads(line)["kind"] == "DEGRADED:pack_load:phpunit_api" for line in trace)
    summary = json.loads((job_dir / "trace_summary.json").read_text(encoding="utf-8"))
    assert "DEGRADED:pack_load:phpunit_api" in summary["kinds"]


def test_a_healthy_run_records_no_pack_degradation(tmp_path_factory, monkeypatch):
    from analyzer.structural import model
    model._test_pack_names.cache_clear()
    bundle, _ = _run(tmp_path_factory, "cg109-healthy", monkeypatch=monkeypatch)
    comps = [d["component"] for d in bundle["meta"]["pipeline_degradations"]]
    assert not [c for c in comps if c.startswith("pack_load:")], comps


def test_a_run_traces_the_duration_of_its_language_buckets_and_framework_stage(tmp_path_factory, tmp_path, monkeypatch):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp"
    repo.mkdir()
    (repo / "app.rb").write_text("class A\n  def go\n    puts 1\n  end\nend\n", encoding="utf-8")
    monkeypatch.setenv("PVIZ_TRACE_DIR", str(tmp_path))
    from services.analyzer import run_pviz_analyzer
    run_pviz_analyzer(repo_path=repo, job_id="cg109-stages")
    rows = [json.loads(line) for line in (tmp_path / "cg109-stages.trace.jsonl").read_text(encoding="utf-8").splitlines()]
    done = {r["kind"]: r["fields"] for r in rows if r["kind"].endswith("_done") and r["kind"].startswith("STAGE:")}
    assert "STAGE:bucket_ruby_done" in done and isinstance(done["STAGE:bucket_ruby_done"]["ms"], int), sorted(done)
    assert "STAGE:framework_stage_done" in done and done["STAGE:framework_stage_done"].get("language"), sorted(done)
