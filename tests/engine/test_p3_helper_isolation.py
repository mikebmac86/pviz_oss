# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 3, item 4: engine patch 0148 (failure isolation for the Go, Ruby, C# and PHP helpers).

One helper process gets all the files of its language. Before the patch, a file that crashed the helper or
made it hang cost the whole language (Java already split and retried). Now the file is found by bisection,
set aside and reported, and the other files are analysed as if it were not there.

The helpers are the real ones. A failure is injected at `subprocess.run`: a request that names the poison file
"crashes" (exit 139) or "hangs" (TimeoutExpired) without starting the helper; every other request runs for real.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")
ANALYZER = "/app/pviz_engine/saas_analyzer"
FIXTURES = Path(__file__).parent / "fixtures"

# language -> (fixture directory, poison file, its content, how the bundle names the language)
LANGS = {
    "go": ("polyglot-mini/go", "zzpoison/zz_poison_isolation.go",
           "package zzpoison\n\nfunc ZzPoison() int { return 1 }\n"),
    "ruby": ("polyglot-mini/ruby", "lib/mini/zz_poison_isolation.rb",
             "module Mini\n  class ZzPoison\n    def call\n      1\n    end\n  end\nend\n"),
    "csharp": ("structural-mini/csharp", "src/Mini/ZzPoisonIsolation.cs",
               "namespace Mini\n{\n    public class ZzPoisonIsolation\n    {\n        public int Call() { return 1; }\n    }\n}\n"),
    "php": ("structural-mini/php", "src/ZzPoisonIsolation.php",
            "<?php\n\nnamespace App;\n\nclass ZzPoisonIsolation\n{\n    public function call(): int\n    {\n        return 1;\n    }\n}\n"),
}
POISON = "oison_isolation"          # in zz_poison_isolation.* ; "oisonIsolation" handled by .lower()


@pytest.fixture(autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


# ------------------------------------------------------------------------------ the isolation module itself

class Boom(RuntimeError):
    pass


def _runner(bad, calls, also=lambda subset: False):
    def run(subset):
        calls.append(list(subset))
        if any(x in bad for x in subset) or also(subset):
            raise Boom(f"failed on {len(subset)}")
        return list(subset)
    return run


def test_bisecting_keeps_every_file_but_the_failing_ones():
    from analyzer import helper_isolation as hi
    items = [f"f{i:02d}" for i in range(37)]
    calls = []
    results, failed, stats = hi.run_bisecting(items, _runner({"f05", "f30"}, calls), (Boom,), label="t")
    assert sorted(x for part in results for x in part) == sorted(set(items) - {"f05", "f30"})
    assert set(failed) == {"f05", "f30"} and all(hi.ISOLATED_MARKER in why for why in failed.values())
    assert stats["helper_runs"] == len(calls) <= 4 * 6 + 2          # two offenders, about log2(37) splits each


def test_bisecting_a_request_that_works_is_one_run_and_a_broken_helper_still_raises():
    from analyzer import helper_isolation as hi
    calls = []
    results, failed, stats = hi.run_bisecting(["a", "b", "c"], _runner(set(), calls), (Boom,), label="t")
    assert results == [["a", "b", "c"]] and failed == {} and len(calls) == 1
    calls = []
    with pytest.raises(Boom):       # nothing ever works: the first failure, as before the patch
        hi.run_bisecting(["a", "b", "c"], _runner({"a", "b", "c"}, calls), (Boom,), label="t")
    assert len(calls) <= 6


def test_excluding_reruns_the_whole_request_without_the_offender():
    from analyzer import helper_isolation as hi
    items = [f"f{i:02d}" for i in range(40)]
    calls = []
    run = _runner({"f17"}, calls)
    with pytest.raises(Boom) as first:
        run(items)
    result, excluded, stats = hi.exclude_offenders(items, run, first.value, (Boom,), label="t")
    assert result == [x for x in items if x != "f17"]              # ONE run over everything else, in order
    assert list(excluded) == ["f17"] and "crashed the helper" in excluded["f17"]
    assert stats["helper_runs"] == len(calls) <= 2 * 6 + 2


def test_excluding_two_offenders_and_the_limit_on_their_number(monkeypatch):
    from analyzer import helper_isolation as hi
    items = [f"f{i:02d}" for i in range(16)]
    first = Boom("first")
    result, excluded, _ = hi.exclude_offenders(items, _runner({"f03", "f12"}, []), first, (Boom,), label="t")
    assert set(excluded) == {"f03", "f12"} and len(result) == 14
    monkeypatch.setenv("PVIZ_HELPER_ISOLATION_MAX_FILES", "1")
    with pytest.raises(Boom) as e:
        hi.exclude_offenders(items, _runner({"f03", "f12"}, []), first, (Boom,), label="t")
    assert e.value is first


def test_a_failure_that_is_not_one_files_is_reported_as_before(monkeypatch):
    from analyzer import helper_isolation as hi
    items = [f"f{i:02d}" for i in range(16)]
    first = Boom("first")
    calls = []
    too_big = _runner(set(), calls, also=lambda subset: len(subset) > 10)       # size-driven: each half works
    with pytest.raises(Boom) as e:
        hi.exclude_offenders(items, too_big, first, (Boom,), label="t")
    assert e.value is first and len(calls) == 3                # one single-file probe, then the two halves
    calls = []
    with pytest.raises(Boom) as e:                                               # a broken helper
        hi.exclude_offenders(items, _runner(set(items), calls), first, (Boom,), label="t")
    assert e.value is first and calls == [["f15"], ["f00"]]                      # two probes, no search
    for name, value in (("PVIZ_HELPER_ISOLATION", "0"), ("PVIZ_HELPER_ISOLATION_MAX_RUNS", "3"),
                        ("PVIZ_HELPER_ISOLATION_BUDGET_S", "0")):
        monkeypatch.setenv(name, value)
        calls = []
        with pytest.raises(Boom) as e:
            hi.exclude_offenders(items, _runner({"f03"}, calls), first, (Boom,), label="t")
        assert e.value is first and len(calls) <= 2, name
        monkeypatch.delenv(name)


def test_no_isolation_run_starts_close_to_the_analysis_deadline(monkeypatch):
    import time
    from analyzer import helper_isolation as hi
    items = [f"f{i:02d}" for i in range(16)]
    first = Boom("first")
    monkeypatch.setenv(hi.DEADLINE_ENV, str(time.time() + hi.DEADLINE_MARGIN_S + 5))
    calls = []
    with pytest.raises(Boom):
        hi.exclude_offenders(items, _runner({"f03"}, calls), first, (Boom,), label="t")
    assert calls == []
    monkeypatch.setenv(hi.DEADLINE_ENV, str(time.time() + 3600))
    _, excluded, _ = hi.exclude_offenders(items, _runner({"f03"}, calls), first, (Boom,), label="t")
    assert list(excluded) == ["f03"]


# ------------------------------------------------------------------------------ the four languages, real helpers

def _request_text(args, kwargs) -> str:
    """The file list a helper invocation was given: a request file (C#, PHP, Ruby) or stdin (Go)."""
    cmd = args[0] if args else kwargs.get("args")
    cmd = [str(c) for c in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)]
    for flag in ("--request", "--files-json"):
        if flag in cmd:
            try:
                return Path(cmd[cmd.index(flag) + 1]).read_text(encoding="utf-8")
            except OSError:
                return ""
    data = kwargs.get("input")
    if isinstance(data, bytes) and b'"include_docs"' in data:
        return data.decode("utf-8", "replace")
    return ""


@pytest.fixture
def poison(monkeypatch):
    """poison(mode): requests naming the poison file fail ('crash' / 'timeout'); 'always' fails every helper
    request. Returns the list of helper requests seen (their sizes are not needed, only the count)."""
    real = subprocess.run
    seen = []

    def arm(mode):
        def run(*args, **kwargs):
            text = _request_text(args, kwargs)
            if not text:
                return real(*args, **kwargs)
            hit = POISON in text.lower().replace("poisonisolation", "poison_isolation")
            seen.append(hit)
            if mode == "always" or hit:
                cmd = args[0] if args else kwargs.get("args")
                if mode == "timeout":
                    raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout") or 1)
                empty = "" if (kwargs.get("text") or kwargs.get("universal_newlines")) else b""
                return subprocess.CompletedProcess(cmd, 139, stdout=empty, stderr=empty)
            return real(*args, **kwargs)
        monkeypatch.setattr(subprocess, "run", run)
        return seen
    return arm


def _analyze(tmp_path, tag, lang, with_poison):
    src, rel, text = LANGS[lang]
    repo = tmp_path / tag / "repo" / "mini"
    shutil.copytree(FIXTURES / src, repo)
    if with_poison:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / tag / "work")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=f"p3-iso-{lang}")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _edges(bundle):
    return sorted(json.dumps(e, sort_keys=True) for e in bundle.get("edges") or [])


def _files(bundle):
    nodes = bundle["nodes"]
    rows = nodes.values() if isinstance(nodes, dict) else nodes
    return {n["file"] for n in rows if isinstance(n, dict) and n.get("file")}


def _language(bundle, lang):
    la = bundle["meta"].get("language_analysis") or {}
    rows = la.get("languages") if isinstance(la, dict) and "languages" in la else la
    if isinstance(rows, dict):
        return rows.get(lang) or {}
    return next((r for r in rows or [] if isinstance(r, dict) and r.get("language") == lang), {})


@pytest.mark.parametrize("lang", sorted(LANGS))
@pytest.mark.parametrize("mode", ["crash", "timeout"])
def test_one_bad_file_costs_one_file_not_the_language(tmp_path, poison, lang, mode):
    clean = _analyze(tmp_path, "clean", lang, with_poison=False)
    assert _edges(clean), "the fixture has edges"
    seen = poison(mode)
    got = _analyze(tmp_path, "poisoned", lang, with_poison=True)
    assert seen.count(True) >= 2 and seen.count(False) >= 1, seen       # found by more than one run; some worked
    assert _files(got) >= _files(clean)
    assert _edges(got) == _edges(clean)                                 # the other files: exactly as without it
    row = _language(got, lang)
    print(lang, mode, json.dumps(row, sort_keys=True)[:1500])
    cov = row.get("coverage") or {}
    assert cov.get("files_failed") == 1 and cov.get("files_isolated_after_helper_failure") == 1, row
    assert row.get("degraded") is True and (row.get("runtime") or {}).get("status") == "partial", row


@pytest.mark.parametrize("lang", sorted(LANGS))
def test_a_helper_that_always_fails_is_still_a_failed_language(tmp_path, poison, lang):
    seen = poison("always")
    got = _analyze(tmp_path, "broken", lang, with_poison=False)
    assert seen and not any(seen) and len(seen) <= 3                    # the request, then two single-file probes
    assert not [e for e in got.get("edges") or [] if e.get("language") == lang or lang in str(e.get("source_language", ""))]
    row = _language(got, lang)
    print(lang, json.dumps(row, sort_keys=True)[:1500], json.dumps(got["meta"].get("pipeline_degradations"))[:800])
    assert (row.get("runtime") or {}).get("status") == "failed" and row.get("fidelity") == "unavailable", row


def test_a_go_file_the_helper_cannot_read_is_counted(tmp_path):
    """Before the patch the Go bucket reported no failed files at all: a file goextract could not read was
    missing from the graph of a language reported as complete."""
    clean = _analyze(tmp_path, "clean", "go", with_poison=False)
    assert "coverage" not in _language(clean, "go")                     # nothing failed: the row is unchanged
    repo = tmp_path / "bad" / "repo" / "mini"
    shutil.copytree(FIXTURES / "polyglot-mini/go", repo)
    (repo / "zzbad").mkdir()
    (repo / "zzbad" / "bad.go").write_text("package zzbad\n\nfunc Broken( {\n", encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / "bad" / "work")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="p3-iso-go-bad")
    got = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    row = _language(got, "go")
    print(json.dumps(row, sort_keys=True)[:1200])
    assert _edges(got) == _edges(clean)
    cov = row.get("coverage") or {}
    assert cov.get("files_failed") == 1 and cov.get("failed_examples") == ["zzbad/bad.go"], row
    assert "files_isolated_after_helper_failure" not in cov
    assert row.get("degraded") is True and (row.get("runtime") or {}).get("status") == "partial", row
