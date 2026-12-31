# SPDX-License-Identifier: AGPL-3.0-only
"""Incremental analysis by language bucket (2026-12-02, core/build_pipeline/bucket_cache.py; opt-in with
PVIZ_INCREMENTAL_CACHE). The bar: a run that reuses cached buckets gives the result of a full analysis.

  A  cold run with the cache                       -> every bucket computed and stored
  B  the same sources (another directory and work dir) -> every bucket reused; same digest and call graph as A
  C  one TS file edited                            -> only the TS bucket recomputed; same digest as a full
                                                      analysis of the edited sources without the cache
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ENV = "PVIZ_INCREMENTAL_CACHE"
FILES = {
    "web/package.json": '{"name": "web", "version": "1.0.0"}\n',
    "web/src/util.ts": "export function twice(n: number) {\n  return n * 2;\n}\n",
    "web/src/main.ts": "import { twice } from './util';\n\nexport function run() {\n  return twice(2);\n}\n",
    "svc/go.mod": "module example.com/svc\n\ngo 1.22\n",
    "svc/main.go": "package main\n\nfunc helper() int { return 1 }\n\nfunc main() { _ = helper() }\n",
    "rb/lib/tool.rb": "class Tool\n  def go\n    helper\n  end\n\n  def helper\n    1\n  end\nend\n",
    "py/app.py": "def a():\n    return b()\n\n\ndef b():\n    return 1\n",
}
EDIT = ("web/src/main.ts", "import { twice } from './util';\n\nexport function run() {\n  return twice(3) + extra();\n}\n\n"
                           "function extra() {\n  return twice(1);\n}\n")


def _digest(bundle):
    spec = importlib.util.spec_from_file_location("bundle_digest", "/tests/accuracy/bundle_digest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.digest(bundle)


def _run(tmp, name, files, cache):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    root = tmp / name / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / name / "work")
    if cache:
        os.environ[ENV] = str(tmp / "cache")
    else:
        os.environ.pop(ENV, None)
    try:
        result = run_pviz_analyzer(repo_path=str(root), job_id=f"in01-{name}")
    finally:
        os.environ.pop(ENV, None)
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _cache_event(capfd_text):
    return [ln for ln in capfd_text.splitlines() if "BUCKETS:incremental_cache" in ln]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("in01")
    out = {}
    import io
    import contextlib
    for name, files, cache in (("a", FILES, True), ("b", FILES, True), ("c", {**FILES, EDIT[0]: EDIT[1]}, True),
                               ("d", {**FILES, EDIT[0]: EDIT[1]}, False)):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            bundle = _run(tmp, name, files, cache)
        out[name] = (bundle, _cache_event(buf.getvalue()))
    return out


def test_the_cold_run_computes_every_bucket(runs):
    ev = runs["a"][1]
    assert ev and "computed=['go', 'ruby', 'ts']" in ev[-1] and "reused=[]" in ev[-1], ev


def test_an_unchanged_repository_reuses_every_bucket_and_gives_the_same_result(runs):
    (a, _), (b, ev) = runs["a"], runs["b"]
    assert ev and "reused=['go', 'ruby', 'ts']" in ev[-1] and "computed=[]" in ev[-1], ev
    assert _digest(a) == _digest(b)
    assert a["call_graph"]["edges"] == b["call_graph"]["edges"]
    assert a["call_graph"]["summary"]["by_language"] == b["call_graph"]["summary"]["by_language"]


def test_an_edit_recomputes_its_bucket_only_and_equals_a_full_analysis(runs):
    (c, ev), (d, _) = runs["c"], runs["d"]
    assert ev and "reused=['go', 'ruby']" in ev[-1] and "computed=['ts']" in ev[-1], ev
    assert _digest(c) == _digest(d)
    assert any(e["callee_symbol"].endswith("#extra") for e in c["call_graph"]["edges"])


def test_without_the_variable_nothing_is_cached(runs):
    assert runs["d"][1] and "enabled=False" in runs["d"][1][-1]


# --- 2026-12-03 (review): what an entry is, what its key covers, and what is trusted ---------------------------

def _cached_run(tmp, name, files, cache_dir, env=None):
    import contextlib
    import io
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    root = tmp / name / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / name / "work")
    os.environ[ENV] = str(cache_dir)
    for k, v in (env or {}).items():
        os.environ[k] = v
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            result = run_pviz_analyzer(repo_path=str(root), job_id=f"in01-{name}")
    finally:
        os.environ.pop(ENV, None)
        for k in env or {}:
            os.environ.pop(k, None)
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8")), _cache_event(buf.getvalue())[-1]


def test_an_entry_is_json_and_an_altered_entry_is_not_used(tmp_path):
    cache = tmp_path / "cache"
    _cached_run(tmp_path, "a", FILES, cache)
    entries = [p for p in cache.glob("*/*") if p.is_dir()]
    assert entries and all((e / "state.json").is_file() for e in entries)
    assert not list(cache.rglob("*.pkl")) and not list(cache.rglob("*.tmp"))
    state = json.loads((next(e for e in entries if e.parent.name == "ts") / "state.json").read_text())
    assert state["files"] and isinstance(state["result"], (dict, list, bool))
    # one output file of the ts entry is changed behind the cache's back: the bucket runs again
    ts_entry = next(e for e in entries if e.parent.name == "ts")
    victim = next(p for p in sorted((ts_entry / "out").rglob("*")) if p.is_file())
    victim.write_text(victim.read_text() + " ")
    bundle, event = _cached_run(tmp_path, "b", FILES, cache)
    assert "computed=['ts']" in event and "reused=['go', 'ruby']" in event, event
    assert _digest(bundle) == _digest(_run(tmp_path, "full", FILES, False))


def test_a_project_file_outside_discovery_is_part_of_the_key(tmp_path):
    cache = tmp_path / "cache"
    files = {**FILES, ".gitignore": "ignored/\n", "ignored/pkg/package.json": '{"name": "@acme/hidden", "version": "1.0.0"}\n'}
    _cached_run(tmp_path, "a", files, cache)
    _b, same = _cached_run(tmp_path, "b", files, cache)
    assert "computed=[]" in same, same
    # the workspace-package walk of the TS analyzer reads package.json files discovery does not list
    renamed = {**files, "ignored/pkg/package.json": '{"name": "@acme/renamed", "version": "1.0.0"}\n'}
    _c, event = _cached_run(tmp_path, "c", renamed, cache)
    assert "reused=[]" in event, event


def test_a_setting_of_the_process_and_an_unknown_engine_version(tmp_path, monkeypatch):
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    sys.path.insert(0, "/app")
    from core.build_pipeline import bucket_cache as bc
    (tmp_path / "web").mkdir()
    (tmp_path / "web/a.ts").write_text("export const a = 1;\n")

    def cache():
        return bc.Cache(scan_root=tmp_path, store_root=tmp_path / "s", artifacts_dir=tmp_path / "a",
                        manifest_rels=["web/a.ts"], bucket_files={"ts": [tmp_path / "web/a.ts"]}, cfg_like=None)
    monkeypatch.setenv(ENV, str(tmp_path / "cache"))
    plain = cache().key("ts")
    assert cache().key("ts") == plain
    # a PVIZ_* setting changes what a bucket may do (a helper path, a parser engine, a limit)
    monkeypatch.setenv("PVIZ_JAVA_PARSER_ENGINE", "javaparser")
    assert cache().key("ts") != plain
    monkeypatch.delenv("PVIZ_JAVA_PARSER_ENGINE")
    # the work directory of the run is not a setting
    monkeypatch.setenv("PVIZ_WORK_DIR", str(tmp_path / "elsewhere"))
    assert cache().key("ts") == plain
    # without a known engine version nothing is shared
    monkeypatch.setattr(bc, "_engine_version", lambda: None)
    assert cache().root is None and cache().summary()["enabled"] is False


def test_key_fields_are_length_prefixed_and_state_values_round_trip():
    import hashlib
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from core.build_pipeline import bucket_cache as bc

    def digest(*fields):
        h = hashlib.sha256()
        for f in fields:
            bc._field(h, *f)
        return h.hexdigest()
    # one file whose name holds another file's line, against two files
    assert digest(("own", "a.ts\tX\nb.ts", "Y")) != digest(("own", "a.ts", "X"), ("own", "b.ts", "Y"))
    assert digest(("own", "ab", "c")) != digest(("own", "a", "bc"))
    value = (True, {"partial": [1, 2.5, None, "x"], "nested": ("a", ["b"])})
    assert bc._unplain(json.loads(json.dumps(bc._plain(value)))) == value
    with pytest.raises(TypeError):
        bc._plain({"p": Path("x")})
