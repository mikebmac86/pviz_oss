# SPDX-License-Identifier: AGPL-3.0-only
"""P9 (PVIZ-RELAUNCH-013) engine patches 0007-0010, unit level, inside the backend image.

0007  the Ruby extractor survives sources and names that are not valid UTF-8 (whole bucket, real helper)
0008  the Ruby extractor timeout scales with the files and stays inside the analysis deadline
0009  meta.language_analysis reports a bucket's run-time failure / partial coverage
0010  discovery leaves out (and counts) a file name that is not valid UTF-8
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


# ------------------------------------------------------------------------------ 0008

def test_ruby_timeout_scales_with_files_and_is_capped(monkeypatch):
    from analyzer.ruby.parse_ruby.engine import _timeout_for_files
    from analyzer.ruby.ruby_config import RubyAnalyzerCfg
    for env in ("PVIZ_ANALYSIS_DEADLINE_EPOCH", "PVIZ_RUBYPARSER_TIMEOUT_S", "PVIZ_RUBYPARSER_PER_FILE_TIMEOUT_MS",
                "PVIZ_RUBYPARSER_TIMEOUT_MAX_S"):
        monkeypatch.delenv(env, raising=False)
    cfg = RubyAnalyzerCfg()
    assert _timeout_for_files(cfg, 0) == 120
    assert _timeout_for_files(cfg, 2_410) == 120 + 241           # Homebrew
    assert _timeout_for_files(cfg, 13_082) == 900                # discourse: capped
    monkeypatch.setenv("PVIZ_RUBYPARSER_PER_FILE_TIMEOUT_MS", "0")
    assert _timeout_for_files(cfg, 13_082) == 120                # the old fixed timeout, by setting
    monkeypatch.setenv("PVIZ_RUBYPARSER_TIMEOUT_MAX_S", "300")
    monkeypatch.setenv("PVIZ_RUBYPARSER_PER_FILE_TIMEOUT_MS", "100")
    assert _timeout_for_files(cfg, 13_082) == 300


def test_ruby_timeout_never_passes_the_analysis_deadline(monkeypatch):
    from analyzer.ruby.parse_ruby.engine import _timeout_for_files
    from analyzer.ruby.ruby_config import RubyAnalyzerCfg
    monkeypatch.setenv("PVIZ_ANALYSIS_DEADLINE_EPOCH", "10000")
    cfg = RubyAnalyzerCfg()
    assert _timeout_for_files(cfg, 13_082, now=9_500) == 440      # 500 s left - 60 s margin
    assert _timeout_for_files(cfg, 13_082, now=9_990) == 30       # floor: the group is killed at the deadline anyway
    monkeypatch.setenv("PVIZ_ANALYSIS_DEADLINE_EPOCH", "garbage")
    assert _timeout_for_files(cfg, 2_410, now=0) == 361


# ------------------------------------------------------------------------------ 0009

def _entries(*langs):
    return [{"language": lang, "fidelity": "full", "degraded": False} for lang in langs]


def test_a_failed_bucket_makes_its_languages_unavailable():
    from core.language_engine_status import apply_runtime_status
    la = _entries("python", "ruby", "typescript", "javascript")
    apply_runtime_status(la, [{"component": "ruby_bucket", "reason": "RubyParserError: x"},
                              {"component": "ts_bucket", "reason": "boom"}])
    by = {e["language"]: e for e in la}
    assert by["python"]["fidelity"] == "full" and not by["python"]["degraded"]
    for lang in ("ruby", "typescript", "javascript"):
        assert by[lang]["fidelity"] == "unavailable" and by[lang]["degraded"]
        assert by[lang]["runtime"]["status"] == "failed"


def test_a_partial_bucket_is_reduced_with_its_coverage():
    from core.language_engine_status import apply_runtime_status
    la = _entries("ruby")
    cov = {"files_requested": 900, "files_failed": 3, "failed_examples": [{"file": "a.rb"}]}
    apply_runtime_status(la, [{"component": "ruby_coverage", "reason": "PartialCoverage: 3 of 900"}], {"ruby": cov})
    assert la[0]["fidelity"] == "reduced" and la[0]["runtime"]["status"] == "partial"
    assert la[0]["coverage"]["files_failed"] == 3


def test_unrelated_degradations_leave_fidelity_alone():
    from core.language_engine_status import apply_runtime_status
    la = _entries("go")
    apply_runtime_status(la, [{"component": "build_zones", "reason": "x"}, {"component": "language_engine:go"}])
    assert la[0]["fidelity"] == "full" and "runtime" not in la[0]


def test_degradation_sidecar_round_trips_language_coverage(tmp_path):
    from core.degradation import read_degradations_artifact, read_language_coverage, write_degradations_artifact
    write_degradations_artifact(tmp_path, [{"component": "ruby_coverage"}], language_coverage={"ruby": {"files_failed": 2}})
    assert read_degradations_artifact(tmp_path) == [{"component": "ruby_coverage"}]
    assert read_language_coverage(tmp_path) == {"ruby": {"files_failed": 2}}
    write_degradations_artifact(tmp_path, [])
    assert read_language_coverage(tmp_path) == {}


# ------------------------------------------------------------------------------ 0010

def test_discovery_counts_and_skips_names_that_are_not_utf8(tmp_path):
    from analyzer.discovery_manifest import build_discovery_manifest
    (tmp_path / "ok.py").write_text("x = 1\n")
    (tmp_path / os.fsdecode(b"bad\xffname.py")).write_text("y = 2\n")
    manifest, summary = build_discovery_manifest(scan_root=tmp_path)
    assert [f["path"] for f in manifest["files"]] == ["ok.py"] and summary.total_files == 1
    assert manifest["meta"]["unrepresentable_paths"] == 1
    assert manifest["meta"]["unrepresentable_examples"] == ["bad\\udcffname.py"]


# ------------------------------------------------------------------------------ 0007

SOURCES = {
    "lib/baz.rb": b"class Baz\n  def go; 'ok'; end\nend\n",
    "lib/latin.rb": b"# encoding: iso-8859-1\nclass Latin\n  NAME = \"caf\xe9\"\n  def w; Baz.new.go; end\nend\n",
    "lib/raw.rb": b"class Raw\n  def x\n    s = \"\xff\"\n    Baz.new.go\n  end\nend\n",
    "lib/req.rb": b"require \"foo\\xff\"\nclass Req; end\n",
    "lib/dsl.rb": b"class Dsl < ApplicationRecord\n  has_many :\"items\\xff\"\nend\n",
}


def test_ruby_extraction_survives_text_that_is_not_utf8(tmp_path):
    """Each of lib/req.rb (ArgumentError) and lib/dsl.rb (JSON::GeneratorError) used to abort the
    whole extraction; lib/latin.rb and lib/raw.rb failed one by one."""
    from services.analyzer_engine import engine_runtime_env
    from analyzer.ruby.parse_ruby.engine import run_rubyparser_cli
    from analyzer.ruby.ruby_config import RubyAnalyzerCfg
    for rel, data in SOURCES.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    bad = tmp_path / "lib" / os.fsdecode(b"bad\xffname.rb")
    bad.write_bytes(b"class BadName; end\n")
    with engine_runtime_env():
        a = run_rubyparser_cli(repo_root=tmp_path, files=sorted(tmp_path.rglob("*.rb")), cfg=RubyAnalyzerCfg(),
                               work_dir=tmp_path.parent / "rw")
    status = {rel: pf.parse_status for rel, pf in a.files.items()}
    assert status == {"lib/baz.rb": "ok", "lib/latin.rb": "ok", "lib/raw.rb": "warn", "lib/req.rb": "ok",
                      "lib/dsl.rb": "warn"}
    assert a.meta["files_invalid_path"] == 1 and a.meta["strings_escaped"] >= 1
    assert any(p.startswith("invalid_path_encoding:") for p in a.problems)
    assert any("non_utf8_text_escaped" in p for p in a.files["lib/req.rb"].problems)


# ------------------------------------------------------------------------------ 0011 (Go module root)

GO_TREES = {
    "whole": {
        "go.mod": "module example.com/whole\n\ngo 1.21\n",
        "a/a.go": 'package a\n\nimport (\n\t"fmt"\n\t"example.com/whole/b"\n\t"example.com/whole/internal/c"\n)\n\n'
                  'func A() { fmt.Println(b.B()); c.C() }\n',
        "b/b.go": 'package b\n\nimport "example.com/whole/internal/c"\n\nfunc B() string { c.C(); return "b" }\n',
        "internal/c/c.go": "package c\n\nfunc C() {}\n",
        "cmd/main.go": 'package main\n\nimport (\n\t"example.com/whole/a"\n\t"github.com/external/lib"\n)\n\n'
                       'func main() { a.A(); lib.Do() }\n',
    },
    "nested": {
        "go.mod": "module example.com/root\n\ngo 1.21\n\nrequire example.com/root/sub v0.0.0\n\nreplace example.com/root/sub => ./sub\n",
        "app/app.go": 'package app\n\nimport "example.com/root/sub/lib"\n\nfunc Run() { lib.L() }\n',
        "sub/go.mod": "module example.com/root/sub\n\ngo 1.21\n",
        "sub/lib/lib.go": 'package lib\n\nimport "example.com/root/sub/util"\n\nfunc L() { util.U() }\n',
        "sub/util/util.go": "package util\n\nfunc U() {}\n",
    },
    "work": {
        "go.work": "go 1.21\n\nuse (\n\t./svc\n\t./shared\n)\n",
        "svc/go.mod": "module example.com/svc\n\ngo 1.21\n",
        "svc/main.go": 'package main\n\nimport "example.com/shared/log"\n\nfunc main() { log.Info() }\n',
        "shared/go.mod": "module example.com/shared\n\ngo 1.21\n",
        "shared/log/log.go": "package log\n\nfunc Info() {}\n",
    },
}
GO_EXPECTED = {
    "whole": {("example.com/whole/a", "example.com/whole/b"), ("example.com/whole/a", "example.com/whole/internal/c"),
              ("example.com/whole/b", "example.com/whole/internal/c"), ("example.com/whole/cmd", "example.com/whole/a")},
    "nested": {("example.com/root/app", "example.com/root/sub/lib"), ("example.com/root/sub/lib", "example.com/root/sub/util")},
    "work": {("example.com/svc", "example.com/shared/log")},
}


def _analyze_tree(tmp_path, files, name):
    import json
    from services.analyzer import run_pviz_analyzer
    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / f"work-{name}")
    return json.loads(Path(run_pviz_analyzer(repo_path=str(root), job_id=f"p9-go-{name}").standard_json).read_text())


@pytest.mark.parametrize("layout", ["whole", "nested", "work"])
def test_go_module_layouts_resolve_their_internal_relationships(tmp_path, layout):
    """The exact expected import and call relationships, not only a non-zero count; external and
    standard-library imports are not internal edges."""
    b = _analyze_tree(tmp_path, GO_TREES[layout], layout)
    imports = {(e["src"], e["dst"]) for e in b["edges"] if e.get("kind") == "go:import:internal"}
    calls = {(e["src"], e["dst"]) for e in b["edges"] if e.get("kind") == "go:calls"}
    assert imports == GO_EXPECTED[layout] and calls == GO_EXPECTED[layout]
    assert b["meta"]["analysis_health"] == "complete"


def test_go_tree_without_its_module_root_is_reported_partial(tmp_path):
    """The P8 subtree case: go.mod outside the analyzed tree. No relationship can resolve, and the
    run says so (it used to be complete with zero edges)."""
    files = {k: v for k, v in GO_TREES["whole"].items() if k != "go.mod" and not k.startswith("cmd/")}
    b = _analyze_tree(tmp_path, files, "subtree")
    assert b["edges"] == [] and b["meta"]["analysis_health"] == "degraded"
    go = next(e for e in b["meta"]["language_analysis"] if e["language"] == "go")
    assert go["fidelity"] == "reduced" and go["coverage"]["unresolved_internal_imports"] == 2
    assert set(go["coverage"]["unresolved_examples"]) == {"example.com/whole/b", "example.com/whole/internal/c"}


# ------------------------------------------------------------------------------ 0012 (Java parser time budget)

def test_java_batch_timeout_keeps_finished_rows_and_retries_the_rest_in_halves(tmp_path, monkeypatch):
    """A batch that times out keeps the JSONL rows it finished; the rest is retried in halves in fresh
    JVMs; a single file that still times out, or files left when the deadline is near, become parse
    errors marked as a time-budget failure - never the per-file fallback."""
    import json as _json
    import time as _time
    from analyzer.java.java_parse import javaparser_engine as je
    files = [tmp_path / f"F{i}.java" for i in range(8)]
    for f in files:
        f.write_text("class X {}\n")
    calls = []

    def fake_batch(chunk, *, repo_root, java_bin, timeout_s, invocation):
        calls.append([p.name for p in chunk])
        rows = [{"file": str(p), "ok": True, "package": None} for p in chunk]
        if len(chunk) == 8:                     # the first batch finishes 3 files, then times out
            raise je.JavaParserTimeout("timed out", "\n".join(_json.dumps(r) for r in rows[:3]) + "\n{\"file\": \"cut")
        if "F7.java" in [p.name for p in chunk] and len(chunk) == 1:
            raise je.JavaParserTimeout("timed out", "")
        if "F7.java" in [p.name for p in chunk]:
            raise je.JavaParserTimeout("timed out", _json.dumps(rows[0]) + "\n")
        return rows
    monkeypatch.setattr(je, "_run_javaparser_cli_batch", fake_batch)
    monkeypatch.delenv("PVIZ_ANALYSIS_DEADLINE_EPOCH", raising=False)
    rows, failed, stats = je._run_batches_bounded(files, repo_root=tmp_path, java_bin=None)
    assert calls[0] == [f"F{i}.java" for i in range(8)] and calls[1] == ["F3.java", "F4.java", "F5.java"]
    assert sorted(r["file"].rsplit("/", 1)[-1] for r in rows) == [f"F{i}.java" for i in range(7)]
    assert list(failed) == [str((tmp_path / "F7.java").resolve())]
    assert je.TIME_BUDGET_MARKER in next(iter(failed.values()))
    assert stats["rows_salvaged"] == 4 and stats["files_timed_out"] == 1
    monkeypatch.setenv("PVIZ_ANALYSIS_DEADLINE_EPOCH", str(_time.time() + 60))     # 60 s left: < margin
    rows, failed, stats = je._run_batches_bounded(files, repo_root=tmp_path, java_bin=None)
    assert rows == [] and len(failed) == 8 and stats["files_deadline"] == 8


def test_time_budget_failures_do_not_go_to_the_regex_fallback(tmp_path, monkeypatch):
    from analyzer.java.java_parse import engine as dispatch, javaparser_engine as je
    f = tmp_path / "A.java"
    f.write_text("class A { void m() {} }\n")
    budget = je._error_parsed_file(f, f"{je.TIME_BUDGET_MARKER} not run, the analysis deadline was reached")
    other = je._error_parsed_file(f, "javaparser batch did not return a result for this file")
    monkeypatch.setattr(dispatch, "_engine_choice", lambda: "auto")
    for pf, regex_used in ((budget, False), (other, True)):
        monkeypatch.setattr(je, "parse_java_files", lambda files, **kw: {str(f): pf})
        out = dispatch.parse_java_files([f], repo_root=tmp_path)
        assert (out[str(f)] is not pf) == regex_used
