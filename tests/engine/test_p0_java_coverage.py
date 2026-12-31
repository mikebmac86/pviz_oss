# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 0 (silent loss): engine patch 0120.

A Java file the JavaParser reads only with syntax-error recovery (status "warn") and a file the auto mode hands
to the regex engine (declarations and imports only) both counted as parsed, in a run reported complete with
nothing said about them. The first is now disclosed like a syntax-recovered TS/JS file (`files_with_warnings`,
full fidelity, no degradation); the second is a partial extraction (`java_coverage`, fidelity reduced).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, "/app")
ANALYZER = "/app/pviz_engine/saas_analyzer"

GOOD = {
    "src/main/java/com/acme/Good.java":
        "package com.acme;\n\npublic class Good {\n    public int run() { return new Helper().help(); }\n}\n",
    "src/main/java/com/acme/Helper.java":
        "package com.acme;\n\npublic class Helper {\n    public int help() { return 1; }\n}\n",
}
BROKEN = ("package com.acme;\n\npublic class Broken {\n"
          "    public int go() { return new Helper().help( ; }\n"
          "    public int other() { return 2; }\n")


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


def _java(bundle):
    return next(la for la in bundle["meta"]["language_analysis"] if la["language"] == "java")


def _assess(bundle):
    from services.validation import assess_completeness
    return assess_completeness(bundle["meta"], SimpleNamespace(sloc_by_language={"java": 50_000}),
                               language_min_sloc=1_000)


def test_a_clean_java_repository_is_reported_as_before(tmp_path):
    bundle = _analyze(tmp_path, "java-clean", GOOD)
    java = _java(bundle)
    assert bundle["meta"]["analysis_health"] == "complete" and not bundle["meta"].get("pipeline_degradations")
    assert java["fidelity"] == "full" and not java["degraded"] and "coverage" not in java
    assert _assess(bundle)["verdict"] == "complete" and not _assess(bundle)["notes"]


def test_a_syntax_recovered_java_file_is_disclosed_at_full_fidelity(tmp_path):
    bundle = _analyze(tmp_path, "java-warn", {**GOOD, "src/main/java/com/acme/Broken.java": BROKEN})
    java = _java(bundle)
    assert bundle["meta"]["analysis_health"] == "complete"            # analyzed, as for TS/JS (patch 0024)
    assert java["fidelity"] == "full" and not java["degraded"]
    assert java["coverage"]["files_requested"] == 3 and java["coverage"]["files_failed"] == 0
    assert java["coverage"]["files_with_warnings"] == 1
    verdict = _assess(bundle)
    assert verdict["verdict"] == "complete" and verdict["notes"] == ["java: 1 of 3 files read with syntax recovery"]


def test_regex_fallback_files_are_a_partial_extraction(tmp_path, monkeypatch):
    """The JavaParser returns no row for any file (as after a helper failure): auto mode analyzes them with the
    regex engine. They used to be three parsed files in a complete run."""
    from analyzer.java.java_parse import javaparser_engine
    monkeypatch.setattr(javaparser_engine, "parse_java_files", lambda *a, **k: {})
    bundle = _analyze(tmp_path, "java-regex", GOOD)
    java = _java(bundle)
    assert bundle["meta"]["analysis_health"] == "degraded"
    assert java["fidelity"] == "reduced" and java["degraded"] is True
    assert java["runtime"]["status"] == "partial" and "PartialExtraction: 2 of 2 java file(s)" in java["runtime"]["reason"]
    assert "regex_fallback: 2" in java["runtime"]["reason"]
    assert java["coverage"]["files_with_warnings"] == 2 and java["coverage"]["files_failed"] == 0
    recs = [r for r in bundle["meta"]["pipeline_degradations"] if r.get("component") == "java_coverage"]
    assert len(recs) == 1 and recs[0]["severity"] == "medium"
    verdict = _assess(bundle)
    assert verdict["verdict"] == "partial" and "java: 2 of 2 files analyzed partially" in verdict["problems"]


def test_the_fallback_list_does_not_leak_into_the_next_run(tmp_path, monkeypatch):
    from analyzer.java.java_parse import javaparser_engine
    with monkeypatch.context() as m:
        m.setattr(javaparser_engine, "parse_java_files", lambda *a, **k: {})
        assert _java(_analyze(tmp_path, "java-leak-a", GOOD))["fidelity"] == "reduced"
    clean = _analyze(tmp_path, "java-leak-b", GOOD)
    assert _java(clean)["fidelity"] == "full" and clean["meta"]["analysis_health"] == "complete"
