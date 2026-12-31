# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 0 (silent loss): engine patch 0119.

Best-effort stages without a BuildContext (the framework stage and its adapters, the Python call graph) only
logged a failure: the bundle then had no framework facts, or no Python call edges, in a run reported complete.
And a failure of the classic (Python) stage ended the whole build, discarding every other language.

Failures are injected with monkeypatch into the engine's own modules (the analyzer runs in this process).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")
ANALYZER = "/app/pviz_engine/saas_analyzer"

PY = {
    "app/__init__.py": "",
    "app/main.py": "from app import util\n\ndef run():\n    return util.helper()\n",
    "app/util.py": "def helper():\n    return 1\n",
}
TS = {
    "web/index.ts": 'import { add } from "./math";\nexport function total() { return add(1, 2); }\n',
    "web/math.ts": "export function add(a: number, b: number) { return a + b; }\n",
}


@pytest.fixture(autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _analyze(tmp_path, name, tree):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / f"work-{name}")
    repo = tmp_path / f"repo-{name}" / name
    for rel, text in tree.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=f"p0-{name}")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _records(bundle, prefix):
    return [r for r in bundle["meta"].get("pipeline_degradations") or [] if str(r.get("component", "")).startswith(prefix)]


def _files(bundle):
    nodes = bundle["nodes"]
    rows = nodes.values() if isinstance(nodes, dict) else nodes
    return sorted(n["file"] for n in rows if isinstance(n, dict) and n.get("file"))


def _lang(bundle, name):
    return next((la for la in bundle["meta"]["language_analysis"] if la["language"] == name), None)


def _boom(*_a, **_k):
    raise RuntimeError("injected failure")


def test_a_clean_run_records_nothing(tmp_path):
    bundle = _analyze(tmp_path, "clean", {**PY, **TS})
    assert bundle["meta"]["analysis_health"] == "complete" and not bundle["meta"].get("pipeline_degradations")


def test_lost_framework_facts_are_a_degradation(tmp_path, monkeypatch):
    import analyzer.framework.stage as stage
    monkeypatch.setattr(stage, "_write", _boom)          # every language's facts write fails
    bundle = _analyze(tmp_path, "fw", {**PY, **TS})
    recs = _records(bundle, "framework_stage:")
    # the TS/JS stage reports itself as "typescript_javascript"
    assert {r["component"] for r in recs} == {"framework_stage:python:facts_failed",
                                              "framework_stage:typescript_javascript:facts_failed"}
    assert recs and all(r["severity"] == "medium" and "injected failure" in r["reason"] for r in recs)
    assert bundle["meta"]["analysis_health"] == "degraded"
    assert _files(bundle) == sorted({**PY, **TS})        # the graph itself is unaffected


def test_a_failed_framework_adapter_is_a_low_degradation(tmp_path, monkeypatch):
    import analyzer.framework.ordering as ordering
    monkeypatch.setattr(ordering, "compose", _boom)      # one part of the stage; the facts are still written
    bundle = _analyze(tmp_path, "fw-part", PY)
    recs = _records(bundle, "framework_stage:python:ordering_failed")
    assert len(recs) == 1 and recs[0]["severity"] == "low"


def test_a_lost_python_call_graph_is_a_degradation(tmp_path, monkeypatch):
    import analyzer_store.call_graph_python as cg
    monkeypatch.setattr(cg, "build_python_call_graph", _boom)
    bundle = _analyze(tmp_path, "cg", PY)
    recs = _records(bundle, "python_call_graph")
    assert len(recs) == 1 and recs[0]["severity"] == "medium" and "injected failure" in recs[0]["reason"]
    assert _files(bundle) == sorted(PY)
    assert ("app/main.py", "app/util.py") in {(e["src"], e["dst"]) for e in bundle["edges"] if e["kind"] == "import"}


def test_a_failed_classic_stage_keeps_the_other_languages(tmp_path, monkeypatch):
    import analyzer.build_classic as bc
    monkeypatch.setattr(bc, "build_classic", _boom)
    bundle = _analyze(tmp_path, "classic", {**PY, **TS})   # used to raise: no bundle at all
    recs = _records(bundle, "python_bucket")
    assert len(recs) == 1 and recs[0]["severity"] == "high" and "injected failure" in recs[0]["reason"]
    assert [f for f in _files(bundle) if f.endswith(".ts")] == sorted(TS)
    py = _lang(bundle, "python")
    assert py["fidelity"] == "unavailable" and py["degraded"] is True and py["runtime"]["status"] == "failed"
    ts = _lang(bundle, "typescript")
    assert ts["fidelity"] == "full" and not ts["degraded"]
    from services.validation import assess_completeness
    from types import SimpleNamespace
    scope = SimpleNamespace(sloc_by_language={"python": 50_000, "typescript/javascript": 50_000})
    assert assess_completeness(bundle["meta"], scope, language_min_sloc=1_000)["verdict"] == "incomplete"


def test_a_python_only_repository_still_fails_without_a_graph(tmp_path, monkeypatch):
    import analyzer.build_classic as bc
    monkeypatch.setattr(bc, "build_classic", _boom)
    with pytest.raises(Exception):
        _analyze(tmp_path, "classic-only", PY)


def test_failures_do_not_leak_into_the_next_run(tmp_path, monkeypatch):
    import analyzer.framework.stage as stage
    with monkeypatch.context() as m:
        m.setattr(stage, "_write", _boom)
        assert _records(_analyze(tmp_path, "leak-a", PY), "framework_stage:")
    clean = _analyze(tmp_path, "leak-b", PY)
    assert clean["meta"]["analysis_health"] == "complete" and not clean["meta"].get("pipeline_degradations")
