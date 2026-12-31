# SPDX-License-Identifier: AGPL-3.0-only
"""The Java helper's absorbed exceptions (Diag.java) reach the engine: counted by site and exception class, summed over batches,
traced as JAVA:helper_swallowed*, and a java.lang.Error among them is a degradation (the helper ran out of stack / memory: call
resolution of the affected files is partial). A repository with unresolvable code shows its absorbed UnsolvedSymbolExceptions."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/pviz_engine/saas_analyzer")

from analyzer.java.java_parse import javaparser_engine as eng  # noqa: E402
from analyzer.java import java_type_solver_report as rep  # noqa: E402
from core import stage_failures  # noqa: E402
from diagnostics import logging as tr  # noqa: E402


def _row(site, exc, count, is_error=False, sample="m", file="A.java"):
    return {"site": site, "exception": exc, "count": count, "is_error": is_error, "sample": sample, "file": file}


@pytest.fixture(autouse=True)
def clean():
    eng.reset_type_solver_report()
    stage_failures.drain()
    tr.set_trace_mode("full")
    tr.reset_counts()
    yield
    eng.reset_type_solver_report()
    stage_failures.drain()
    tr.set_trace_mode(None)


def test_counts_are_summed_over_batches_not_replaced():
    base = {"schema_version": "java_type_solver@v1", "files_parsed": 25}
    eng._record_solver_report({**base, "swallowed": {"total": 3, "errors": 0, "overflow": 0, "by_site": [_row("FileVisitor.visit#1", "X", 3)]}}, invocation="batch")
    eng._record_solver_report({**base, "swallowed": {"total": 5, "errors": 0, "overflow": 1,
                                                       "by_site": [_row("FileVisitor.visit#1", "X", 2), _row("FileVisitor.visit#2", "Y", 3)]}}, invocation="batch")
    sw = eng.last_type_solver_report()["swallowed"]
    assert sw["total"] == 8 and sw["overflow"] == 1
    assert {(r["site"], r["exception"]): r["count"] for r in sw["by_site"]} == {("FileVisitor.visit#1", "X"): 5, ("FileVisitor.visit#2", "Y"): 3}


def test_the_missing_package_roots_are_summed_and_shown_in_the_summary(capsys):
    base = {"schema_version": "java_type_solver@v1", "files_parsed": 3}
    eng._record_solver_report({**base, "swallowed": {"total": 5, "errors": 0, "overflow": 0, "by_site": [_row("FileVisitor.visit#1", "X", 5)],
                                                       "unsolved_roots": [{"root": "org.junit", "count": 4}, {"root": "com.google.common", "count": 1}]}},
                              invocation="batch")
    eng._record_solver_report({**base, "swallowed": {"total": 2, "errors": 0, "overflow": 0, "by_site": [_row("FileVisitor.visit#1", "X", 2)],
                                                       "unsolved_roots": [{"root": "org.junit", "count": 2}]}}, invocation="batch")
    sw = eng.last_type_solver_report()["swallowed"]
    assert sw["unsolved_roots"] == [{"root": "org.junit", "count": 6}, {"root": "com.google.common", "count": 1}]
    rep._trace_swallowed(eng.last_type_solver_report())
    assert "'org.junit': 6" in capsys.readouterr().err


def test_an_error_in_the_helper_is_a_degradation_and_ordinary_exceptions_are_not(capsys):
    quiet = {"swallowed": {"total": 4, "errors": 0, "overflow": 0, "by_site": [_row("FileVisitor.visit#1", "com.github.javaparser.resolution.UnsolvedSymbolException", 4)]}}
    rep._trace_swallowed(quiet)
    assert stage_failures.drain() == []
    loud = {"swallowed": {"total": 6, "errors": 2, "overflow": 0, "by_site": [
        _row("FileVisitor.visit#7", "java.lang.StackOverflowError", 2, is_error=True, file="Deep.java"), _row("FileVisitor.visit#1", "X", 4)]}}
    rep._trace_swallowed(loud)
    got = stage_failures.drain()
    assert len(got) == 1 and got[0]["component"] == "java_helper_errors" and got[0]["language"] == "java"
    err = capsys.readouterr().err
    assert "JAVA:helper_swallowed_summary" in err and "StackOverflowError" in err and "Deep.java" in err


def test_a_report_without_the_section_is_fine():
    rep._trace_swallowed({"enabled": True})
    rep._trace_swallowed(None)
    assert stage_failures.drain() == []


def test_the_real_helper_reports_what_it_absorbed(tmp_path_factory, tmp_path, monkeypatch):
    """Unresolvable library calls make the symbol solver throw and the visitor absorb it; the trace says how many, where, and which class."""
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "japp"
    src = repo / "src" / "main" / "java" / "com" / "example"
    src.mkdir(parents=True)
    (src / "App.java").write_text(
        "package com.example;\n\nimport org.unknown.lib.Thing;\n\npublic class App {\n"
        "    public String run(Thing t) {\n        return t.make().build().toString();\n    }\n}\n", encoding="utf-8")
    monkeypatch.setenv("PVIZ_TRACE_DIR", str(tmp_path))
    from services.analyzer import run_pviz_analyzer
    run_pviz_analyzer(repo_path=repo, job_id="cg113-java")
    rows = [json.loads(line) for line in (tmp_path / "cg113-java.trace.jsonl").read_text(encoding="utf-8").splitlines()]
    summ = [r for r in rows if r["kind"] == "JAVA:helper_swallowed_summary"]
    assert summ, sorted({r["kind"] for r in rows if r["kind"].startswith("JAVA")})
    assert summ[-1]["fields"]["total"] >= 1
    roots = summ[-1]["fields"]["top_unsolved_roots"]
    assert roots and all(isinstance(v, int) and v > 0 for v in roots.values()), summ[-1]["fields"]
    assert "org.unknown.lib" in roots, roots          # `Thing` is attributed to the library its import names
    sites = [r for r in rows if r["kind"] == "JAVA:helper_swallowed"]
    assert sites and all(re.fullmatch(r"[A-Za-z]+\.[\w<>]+#\d+", r["fields"]["site"]) for r in sites), [r["fields"]["site"] for r in sites]
    assert all(r["fields"]["exception"] for r in sites)
