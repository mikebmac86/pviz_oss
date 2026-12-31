# SPDX-License-Identifier: AGPL-3.0-only
"""P9 (PVIZ-RELAUNCH-013) Gate B/E: an analysis the engine reports as materially incomplete is
never a completed job; a minor gap completes with a warning that names it.

services.validation.assess_completeness reads the engine's own account (meta.analysis_health,
meta.pipeline_degradations, and from engine patch 0009 the run-time fidelity and file coverage in
meta.language_analysis). The worker fails an "incomplete" analysis as ANALYSIS_INCOMPLETE
(usage released, slot released, nothing published) and completes a "partial" one with
ANALYSIS_PARTIAL. The engine side (Ruby text safety, the scaled extractor timeout, discovery of
non-UTF-8 file names) runs here through the real worker on generated Ruby sources."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

from test_p3_worker_paths import _s3_json, _slot_free, _submit, _usage, local_clone  # noqa: F401
from test_p7o_worker_lifecycle import fast_supervisor, stand_in  # noqa: F401

pytestmark = pytest.mark.current


def _scope(**langs):
    from services.analysis_scope import AnalysisScope
    s = AnalysisScope(prescan_files=0, prescan_sloc=0, files=0, sloc=0)
    for lang, sloc in langs.items():
        s.sloc_by_language["typescript/javascript" if lang == "ts" else lang] = sloc
        s.sloc += sloc
    return s


def _lang(language, fidelity="full", **coverage):
    e = {"language": language, "fidelity": fidelity, "degraded": fidelity != "full"}
    if coverage:
        e["coverage"] = coverage
    return e


# ------------------------------------------------------------------------- the rule itself

def test_complete_when_the_engine_reports_nothing_missing():
    from services.validation import assess_completeness
    meta = {"analysis_health": "complete", "pipeline_degradations": [], "language_analysis": [_lang("ruby")]}
    assert assess_completeness(meta, _scope(ruby=50_000))["verdict"] == "complete"


def test_a_failed_language_with_material_code_is_incomplete():
    from services.validation import assess_completeness
    meta = {"analysis_health": "degraded",
            "pipeline_degradations": [{"component": "ruby_bucket", "severity": "high", "reason": "x"}],
            "language_analysis": [_lang("python"), _lang("ruby", "unavailable")]}
    r = assess_completeness(meta, _scope(python=40_000, ruby=5_000))
    assert r["verdict"] == "incomplete" and r["problems"] == ["ruby: not analyzed"]


def test_a_failed_language_below_the_language_minimum_is_only_partial():
    from services.validation import assess_completeness
    meta = {"analysis_health": "degraded", "language_analysis": [_lang("python"), _lang("ruby", "unavailable")]}
    assert assess_completeness(meta, _scope(python=40_000, ruby=300))["verdict"] == "partial"


@pytest.mark.parametrize("failed,verdict", [(0, "complete"), (1, "partial"), (20, "partial"), (21, "incomplete")])
def test_file_coverage_threshold(failed, verdict):
    """2 % of a language's files (PVIZ_ANALYSIS_MAX_FAILED_FILE_RATIO) is the materiality bound."""
    from services.validation import assess_completeness
    fid = "reduced" if failed else "full"
    meta = {"analysis_health": "degraded" if failed else "complete",
            "language_analysis": [_lang("ruby", fid, files_requested=1000, files_failed=failed)]}
    assert assess_completeness(meta, _scope(ruby=120_000))["verdict"] == verdict


def test_typescript_and_javascript_are_judged_against_their_shared_scope_bucket():
    from services.validation import assess_completeness
    meta = {"analysis_health": "degraded", "language_analysis": [_lang("typescript", "unavailable")]}
    assert assess_completeness(meta, _scope(ts=80_000))["verdict"] == "incomplete"


def test_other_degradations_partial_or_incomplete_by_severity():
    from services.validation import assess_completeness
    medium = {"analysis_health": "degraded",
              "pipeline_degradations": [{"component": "discovery_paths", "severity": "medium", "reason": "1 name"}]}
    high = {"analysis_health": "degraded",
            "pipeline_degradations": [{"component": "build_zones", "severity": "high", "reason": "boom"}]}
    assert assess_completeness(medium, _scope(python=1_000))["verdict"] == "partial"
    assert assess_completeness(high, _scope(python=1_000))["verdict"] == "incomplete"


# ------------------------------------------------------------------- the worker's outcome

def _force_verdict(monkeypatch, verdict, problems):
    import workers.analysis_task as at
    real = at.validate_artifact

    def wrapped(**kw):
        r = real(**kw)
        r.details["completeness"] = {"verdict": verdict, "analysis_health": "degraded", "problems": problems}
        return r
    monkeypatch.setattr(at, "validate_artifact", wrapped)


def test_incomplete_analysis_fails_releases_usage_and_slot_publishes_nothing(client, db, verified_user, local_clone,
                                                                            monkeypatch):
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    import uuid
    _force_verdict(monkeypatch, "incomplete", ["ruby: not analyzed"])
    jid = _submit(client, verified_user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert (job.status, job.error_code) == ("failed", "ANALYSIS_INCOMPLETE")
    assert "ruby: not analyzed" in job.error_message and job.artifact_path is None
    assert _usage(db, job_id=jid).state == "released" and _slot_free(db, "analysis", jid)
    body = client.get(f"/jobs/{jid}", headers=verified_user.headers).json()
    assert body["status"] == "failed" and body["error_code"] == "ANALYSIS_INCOMPLETE"


def test_partial_analysis_completes_with_a_named_warning(client, db, verified_user, local_clone, monkeypatch):
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    import uuid
    _force_verdict(monkeypatch, "partial", ["ruby: 3 of 900 files not analyzed"])
    jid = _submit(client, verified_user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert (job.status, job.error_code) == ("completed", "ANALYSIS_PARTIAL")
    assert "3 of 900 files" in job.error_message and job.artifact_path
    assert _usage(db, job_id=jid).state == "consumed" and _slot_free(db, "analysis", jid)


# ------------------------------------------------- the engine fixes through the real worker

RUBY_SOURCES = {
    "lib/baz.rb": b"class Baz\n  def go\n    'ok'\n  end\nend\n",
    "lib/latin.rb": b"# encoding: iso-8859-1\nclass Latin\n  NAME = \"caf\xe9\"\n  def w\n    Baz.new.go\n  end\nend\n",
    "lib/raw_bytes.rb": b"class RawBytes\n  def x\n    s = \"caf\xe9 \xff\"\n    Baz.new.go\n  end\nend\n",
    "lib/req_esc.rb": b"require \"foo\\xff\"\nclass ReqEsc\n  def y\n    Baz.new.go\n  end\nend\n",
    "lib/dsl.rb": b"class Dsl < ApplicationRecord\n  has_many :\"items\\xff\"\n  def z\n    Baz.new.go\n  end\nend\n",
}


@pytest.fixture
def ruby_clone(monkeypatch):
    """A clone holding Ruby sources that are not valid UTF-8 and one file name that is not."""
    import workers.analysis_task as at
    clones = []

    def fake_clone(repo_url, branch=None, **kw):
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        for rel, data in RUBY_SOURCES.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_bytes(data)
        for i in range(40):                                  # enough Ruby for the per-language check
            (d / f"lib/gen_{i}.rb").write_bytes(b"class Gen%d\n  def run\n    Baz.new.go\n  end\nend\n" % i * 6)
        (d / "lib").joinpath(os.fsdecode(b"bad\xffname.rb")).write_bytes(b"class BadName; end\n")
        clones.append(d)
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", fake_clone)
    return clones


def test_ruby_sources_that_are_not_utf8_are_analyzed_and_the_bad_name_is_disclosed(client, db, verified_user,
                                                                                    ruby_clone):
    """Before engine patches 0007/0010 this repository failed: the file name aborted discovery (no
    bucket ran), and each string below aborted the whole Ruby extraction."""
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    import uuid
    jid = _submit(client, verified_user)
    run_full_analysis_job(jid, 0)
    db.expire_all()
    job = db.get(Job, uuid.UUID(jid))
    assert (job.status, job.error_code) == ("completed", "ANALYSIS_PARTIAL"), job.error_message
    assert "discovery_paths" in job.error_message
    meta = _s3_json(job.artifact_path)["meta"]
    ruby = next(e for e in meta["language_analysis"] if e["language"] == "ruby")
    assert ruby["fidelity"] == "full" and meta["analysis_health"] == "degraded"
    assert [d["component"] for d in meta["pipeline_degradations"]] == ["discovery_paths"]
    text = json.dumps(_s3_json(job.artifact_path)["nodes"])
    for rel in ("lib/latin.rb", "lib/raw_bytes.rb", "lib/req_esc.rb", "lib/dsl.rb"):
        assert rel in text, rel


# ---------------------------------------------------------- the deadline reaches the engine

def test_the_analyzer_child_gets_the_analysis_deadline(tmp_path, stand_in):
    import time
    out = tmp_path / "deadline"
    stand_in(f"open({str(out)!r}, 'w').write(os.environ.get('PVIZ_ANALYSIS_DEADLINE_EPOCH', ''))\n"
             "json.dump({'error': 'stand-in'}, open(RESULT, 'w'))\n")
    import services.analyzer_process as aproc
    t0 = time.time()
    try:
        aproc.run_analyzer_isolated(repo_path=str(tmp_path), job_id="p9-deadline", timeout_s=900)
    except Exception:
        pass                                                  # the stand-in reports a failure; irrelevant here
    deadline = float(out.read_text())
    assert t0 + 890 < deadline < time.time() + 910
