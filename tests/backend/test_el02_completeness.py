# SPDX-License-Identifier: AGPL-3.0-only
"""ENGINE-LANGUAGE-02 Gate B: the worker's completeness verdict for the TS/JS analysis-health states of engine
patch 0024. Partial extraction (every file analyzed, some without part of their structure) completes with a
warning that says so; a syntax-recovered file at full fidelity is complete; whole-file failures keep the
Phase 013 rule (incomplete above the failed-file ratio)."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.current


def _scope(sloc):
    from services.analysis_scope import AnalysisScope
    return AnalysisScope(prescan_files=0, prescan_sloc=sloc, files=0, sloc=sloc,
                         sloc_by_language={"typescript/javascript": sloc})


def _meta(health, *entries, degradations=()):
    return {"analysis_health": health, "language_analysis": list(entries), "pipeline_degradations": list(degradations)}


def _ts(fidelity="full", reason=None, **cov):
    e = {"language": "typescript", "fidelity": fidelity, "degraded": fidelity != "full"}
    if reason:
        e["runtime"] = {"status": "partial", "reason": reason}
    if cov:
        e["coverage"] = {"files_requested": 0, "files_failed": 0, "files_not_returned": 0, "files_with_warnings": 0,
                         "failed_examples": [], **cov}
    return e


def test_partial_extraction_completes_with_a_partial_warning():
    from services.validation import assess_completeness
    ts_cov = {"component": "ts_coverage", "severity": "medium", "reason": "PartialExtraction: 3 of 900 ts file(s)"}
    meta = _meta("degraded", _ts("reduced", ts_cov["reason"], files_requested=900, files_with_warnings=3),
                 degradations=[ts_cov])
    v = assess_completeness(meta, _scope(400_000))
    assert v["verdict"] == "partial"
    assert v["problems"] == ["typescript: 3 of 900 files analyzed partially"]


def test_syntax_recovered_files_alone_are_complete():
    from services.validation import assess_completeness
    meta = _meta("complete", _ts("full", files_requested=900, files_with_warnings=4))
    v = assess_completeness(meta, _scope(400_000))
    assert v["verdict"] == "complete" and v["problems"] == []


def test_whole_file_failures_keep_the_failed_file_rule():
    from services.validation import assess_completeness
    cov = {"component": "ts_coverage", "severity": "medium", "reason": "PartialCoverage: 30 of 900 ts file(s)"}
    meta = _meta("degraded", _ts("reduced", cov["reason"], files_requested=900, files_failed=30, files_with_warnings=5),
                 degradations=[cov])
    v = assess_completeness(meta, _scope(400_000))
    assert v["verdict"] == "incomplete" and v["problems"] == ["typescript: 30 of 900 files not analyzed"]


# ------------------------------------------------- PSQ01: syntax recovery is disclosed, never "partial"

def test_syntax_recovered_files_are_noted_once_per_scope_language():
    from services.validation import assess_completeness
    cov = {"files_requested": 900, "files_failed": 0, "files_not_returned": 0, "files_with_warnings": 4,
           "failed_examples": []}
    meta = _meta("complete", {"language": "typescript", "fidelity": "full", "coverage": cov},
                 {"language": "javascript", "fidelity": "full", "coverage": cov},
                 {"language": "python", "fidelity": "full"})
    v = assess_completeness(meta, _scope(400_000))
    assert v["verdict"] == "complete" and v["problems"] == []
    assert v["notes"] == ["typescript/javascript: 4 of 900 files read with syntax recovery"]


def test_a_clean_or_partial_run_has_no_syntax_note():
    from services.validation import assess_completeness
    assert assess_completeness(_meta("complete", _ts("full")), _scope(400_000))["notes"] == []
    reason = "PartialExtraction: 3 of 900 ts file(s)"
    part = _meta("degraded", _ts("reduced", reason, files_requested=900, files_with_warnings=3),
                 degradations=[{"component": "ts_coverage", "severity": "medium", "reason": reason}])
    v = assess_completeness(part, _scope(400_000))
    assert v["verdict"] == "partial" and v["notes"] == []
