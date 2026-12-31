# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 0 (silent loss): engine patch 0117.

A Python file that does not parse (Python 2 source, syntax newer than the image's interpreter, a plain syntax
error) was a node with status "warn" and no imports, symbols or calls, in a run that stayed analysis_health
"complete" with Python at fidelity "full". parse_file reports such a file as (None, [reason]) and nothing
inspected that. It is now an "error" node, counted as Python coverage (`python_coverage`, the form the bucket
languages use since patch 0009), and the worker judges it by the same rule as every other language.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, "/app")

GOOD = {
    "pkg/__init__.py": "",
    "pkg/good.py": "from pkg import legacy\n\ndef run(x):\n    return x.frobnicate()\n",
    "pkg/other.py": "import pkg.good\n\ndef main():\n    return pkg.good.run(1)\n",
}
# valid Python 2, a syntax error for every Python 3; it declares the name good.py calls
LEGACY = 'print "python 2 only"\n\ndef frobnicate(self):\n    return 1\n'


def _analyze(tmp_path_factory, name, tree):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / name
    for rel, text in tree.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=f"p0-{name}")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8")), result


@pytest.fixture(scope="module")
def with_legacy(tmp_path_factory):
    return _analyze(tmp_path_factory, "py-legacy", {**GOOD, "pkg/legacy.py": LEGACY})


@pytest.fixture(scope="module")
def all_parse(tmp_path_factory):
    return _analyze(tmp_path_factory, "py-clean", {**GOOD, "pkg/legacy.py": "def frobnicate(self):\n    return 1\n"})


def _python(bundle):
    return next(la for la in bundle["meta"]["language_analysis"] if la["language"] == "python")


def _statuses(bundle):
    nodes = bundle["nodes"]
    rows = nodes.values() if isinstance(nodes, dict) else nodes
    return {n["file"]: n.get("parse_status") for n in rows if isinstance(n, dict) and n.get("file")}


def test_unparsed_python_file_is_an_error_node(with_legacy):
    bundle, _ = with_legacy
    assert _statuses(bundle) == {"pkg/__init__.py": "ok", "pkg/good.py": "ok", "pkg/legacy.py": "error",
                                 "pkg/other.py": "ok"}
    # one count per file: the node and the folder index agree (they used to say "warn" and "ok")
    assert bundle["summary"]["parse_status"] == {"ok": 3, "error": 1}


def test_unparsed_python_file_is_partial_coverage(with_legacy):
    bundle, _ = with_legacy
    meta = bundle["meta"]
    assert meta["analysis_health"] == "degraded"
    py = _python(bundle)
    assert py["fidelity"] == "reduced" and py["degraded"] is True
    assert py["coverage"] == {"files_requested": 4, "files_failed": 1, "examples": ["pkg/legacy.py"]}
    assert py["runtime"]["status"] == "partial" and "1 of 4 python file(s)" in py["runtime"]["reason"]
    recs = [r for r in meta["pipeline_degradations"] if r.get("component") == "python_coverage"]
    assert len(recs) == 1 and recs[0]["severity"] == "medium"


def test_a_repository_that_parses_is_reported_as_before(all_parse):
    bundle, _ = all_parse
    meta = bundle["meta"]
    assert meta["analysis_health"] == "complete" and not meta.get("pipeline_degradations")
    py = _python(bundle)
    assert py["fidelity"] == "full" and py["degraded"] is False and "coverage" not in py and "runtime" not in py
    assert set(_statuses(bundle).values()) == {"ok"}


def test_a_py_file_that_is_another_languages_script_is_not_missing_python(tmp_path_factory):
    """2026-12-11: lobsters' bin/stackprof-gprof2dot.py is `#!/usr/bin/env ruby`. Its parse failure is no missing Python
    coverage: the run stays complete. A Python 2 file without such a shebang still counts (above)."""
    bundle, _ = _analyze(tmp_path_factory, "py-foreign", {
        **GOOD, "pkg/legacy.py": "def frobnicate(self):\n    return 1\n",
        "bin/tool.py": "#!/usr/bin/env ruby\nputs 'not python'\nARGV.each { |a| puts a }\n"})
    meta = bundle["meta"]
    assert meta["analysis_health"] == "complete", meta.get("pipeline_degradations")
    assert "coverage" not in _python(bundle)


def test_the_worker_judges_python_like_the_other_languages(with_legacy, all_parse):
    """services.validation.assess_completeness: above the failed-file ratio in a material language the job is
    incomplete; a small language, or a share within the ratio, completes as partial with the count named."""
    from services.validation import assess_completeness
    meta = with_legacy[0]["meta"]
    big = SimpleNamespace(sloc_by_language={"python": 50_000})
    small = SimpleNamespace(sloc_by_language={"python": 10})
    incomplete = assess_completeness(meta, big, language_min_sloc=1_000, max_failed_ratio=0.02)
    assert incomplete["verdict"] == "incomplete"
    assert "python: 1 of 4 files not analyzed" in incomplete["problems"]
    assert assess_completeness(meta, small, language_min_sloc=1_000, max_failed_ratio=0.02)["verdict"] == "partial"
    assert assess_completeness(meta, big, language_min_sloc=1_000, max_failed_ratio=0.5)["verdict"] == "partial"
    assert assess_completeness(all_parse[0]["meta"], big, language_min_sloc=1_000)["verdict"] == "complete"


def _call_graph(tmp_path, tree):
    """The Python call graph of a tree, through the engine's own entry point."""
    analyzer = "/app/pviz_engine/saas_analyzer"
    sys.path.insert(0, analyzer)
    try:
        from analyzer_store.call_graph_python import build_python_call_graph
        for rel, text in tree.items():
            p = tmp_path / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        nodefacts = SimpleNamespace(nodes={rel: {"id": rel, "file": rel, "lang": "python"} for rel in tree})
        return build_python_call_graph(scan_root=tmp_path, nodefacts=nodefacts, out_path=tmp_path / "cg.json")
    finally:
        sys.path.remove(analyzer)


def _frobnicate(payload):
    return [(c["status"], c["reason"]) for c in payload["calls"] if c.get("callee_name") == "frobnicate"]


def test_call_graph_counts_the_files_it_could_not_parse(tmp_path):
    payload = _call_graph(tmp_path, {**GOOD, "pkg/legacy.py": LEGACY})
    meta = payload["meta"]
    assert meta["files_analyzed"] == 3
    assert meta["files_failed"] == 1 and meta["files_failed_examples"] == ["pkg/legacy.py"]


def test_no_declared_nowhere_verdict_while_a_file_failed(tmp_path):
    """`x.frobnicate()`: the only declaration is in the file that did not parse, so patch 0106's rule
    ("no file of the repository declares this name" -> EXTERNAL) must not fire."""
    calls = _frobnicate(_call_graph(tmp_path, {**GOOD, "pkg/legacy.py": LEGACY}))
    assert calls and all(reason != "python_attribute_not_declared_in_repository" and status != "EXTERNAL"
                         for status, reason in calls)


def test_call_graph_meta_is_unchanged_when_every_file_parses(tmp_path):
    payload = _call_graph(tmp_path, {**GOOD, "pkg/legacy.py": "def unrelated():\n    return 1\n"})
    meta = payload["meta"]
    assert meta["files_analyzed"] == 4 and "files_failed" not in meta and "files_failed_examples" not in meta
    # the 0106 rule still applies to a repository that parses completely and declares the name nowhere
    assert _frobnicate(payload) == [("EXTERNAL", "python_attribute_not_declared_in_repository")]
