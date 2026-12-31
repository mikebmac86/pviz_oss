# SPDX-License-Identifier: AGPL-3.0-only
"""ENGINE-EFFICIENCY-01: engine patches 0014-0018, 0020-0022 and the worker's single-parse post-processing (A4),
unit level, inside the backend image.

0014 (A1)   streamed JSON writers: identical bytes; the target is untouched if encoding fails
0015 (A3)   Ruby _write_json(json_safe=True): identical bytes without the extra deep copy
0016 (B-RB2) the Ruby extractor's streamed writer: identical bytes (real helper library)
0017 (A6)   effective_cpu_count: affinity, quota, PVIZ_ENGINE_MAX_WORKERS
0018 (A2)   the headless build keeps a graph summary, not norm / art
0021/0022 (B-TS4) deeply nested TS/JS no longer fails the whole file; import order unchanged
A4          validate + inject + recompress from one parse: identical files and verdicts
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
RUBY_LIB = "/app/pviz_engine/tools/rubyextract/lib"

SAMPLE = {
    "z": [1, 2.5, -0.0, 1e-7, 10**20, None, True, False],
    "a": {"é": "naïve ☃ \u0001 \"q\" \\ /", "nested": {"empty_list": [], "empty_obj": {}}},
    "m": [{"k": i, "v": [i] * 3} for i in range(5)],
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


# ------------------------------------------------------------------------------ 0014 (A1)

def test_streamed_writers_write_the_same_bytes_as_before(tmp_path):
    from core.artifact_sets_merge.io import write_json
    from analyzer.go.go_run import _write_json as go_w
    from analyzer.java.java_run import _write_json as java_w
    from analyzer.kotlin.kotlin_run import _write_json as kotlin_w
    from analyzer.rust.rust_run import _write_json as rust_w
    write_json(tmp_path / "merge.json", SAMPLE)
    assert (tmp_path / "merge.json").read_text(encoding="utf-8") == json.dumps(SAMPLE, indent=2)
    for name, w in (("go", go_w), ("java", java_w), ("kotlin", kotlin_w), ("rust", rust_w)):
        w(tmp_path / f"{name}.json", SAMPLE)
        assert (tmp_path / f"{name}.json").read_text(encoding="utf-8") == json.dumps(SAMPLE, indent=2, sort_keys=True)
    assert not list(tmp_path.glob("*.tmp"))


def test_atomic_write_json_stdlib_path_is_unchanged(tmp_path, monkeypatch):
    import analyzer_store.io_utils as io_utils
    monkeypatch.setattr(io_utils, "orjson", None)
    io_utils.atomic_write_json(SAMPLE, tmp_path / "fi.json")
    assert (tmp_path / "fi.json").read_bytes() == io_utils._dumps_bytes(SAMPLE, pretty=True)
    assert (tmp_path / "fi.json").read_bytes().endswith(b"\n")


def test_a_failed_encoding_leaves_the_target_untouched(tmp_path, monkeypatch):
    import analyzer_store.io_utils as io_utils
    from core.artifact_sets_merge.io import write_json
    from analyzer.go.go_run import _write_json as go_w
    monkeypatch.setattr(io_utils, "orjson", None)
    bad = {"ok": 1, "bad": object()}
    for name, w in (("merge", write_json), ("go", go_w), ("fi", lambda p, o: io_utils.atomic_write_json(o, p))):
        target = tmp_path / f"{name}.json"
        target.write_text("previous", encoding="utf-8")
        with pytest.raises(TypeError):
            w(target, bad)
        assert target.read_text(encoding="utf-8") == "previous"
    assert not list(tmp_path.glob("*.tmp"))


# ------------------------------------------------------------------------------ 0015 (A3)

def test_ruby_json_safe_objects_are_written_identically_without_the_copy(tmp_path):
    from analyzer.ruby.ruby_run import _json_safe, _write_json
    loaded = json.loads(json.dumps(SAMPLE))          # what json.loads gives the Ruby analyzer
    _write_json(tmp_path / "copy.json", loaded)
    _write_json(tmp_path / "direct.json", loaded, json_safe=True)
    _write_json(tmp_path / "safe.json", _json_safe(loaded), json_safe=True)
    ref = (tmp_path / "copy.json").read_bytes()
    assert (tmp_path / "direct.json").read_bytes() == ref
    assert (tmp_path / "safe.json").read_bytes() == ref


# ------------------------------------------------------------------------------ 0016 (B-RB2)

RUBY_EQUIV = r'''
$LOAD_PATH.unshift ARGV[0]
require "pviz_ruby_extract"
require "json"
out = ARGV[1]
bad = "caf\xE9 \xFF".dup.force_encoding("UTF-8")
latin = "caf\xE9".dup.force_encoding("ISO-8859-1")
cases = {
  "nested" => {"files" => {"a.rb" => {"calls" => [], "m" => {}, "x" => [[], [{}], [1, [2, [3, [4, [5]]]]]]}},
               "indexes" => {"calls" => {"by" => {"k" => [bad, latin, nil, 1.5, true]}}}, "e" => {}},
  "colliding" => {"caf\\xE9 \\xFF" => 1, bad => 2},
  "array" => [1, "a", [], {}, [[], [{}]]], "scalar" => "s", "empty" => {},
}
res = cases.map do |k, v|
  a = File.join(out, "#{k}.old"); b = File.join(out, "#{k}.new")
  File.write(a, JSON.pretty_generate(PVizRubyExtract::TextSafety.utf8_deep(v).first))
  PVizRubyExtract::JsonWriter.write_json(b, v)
  [k, File.binread(a) == File.binread(b)]
end
puts JSON.generate(res.to_h)
'''


def test_ruby_extractor_stream_writer_is_byte_identical(tmp_path):
    script = tmp_path / "equiv.rb"
    script.write_text(RUBY_EQUIV, encoding="utf-8")
    r = subprocess.run(["ruby", str(script), RUBY_LIB, str(tmp_path)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    result = json.loads(r.stdout.strip().splitlines()[-1])
    assert result and all(result.values()), result


# ------------------------------------------------------------------------------ 0017 (A6)

def test_effective_cpu_count_follows_affinity_quota_and_setting(monkeypatch):
    import analyzer_store.io_utils as io_utils
    monkeypatch.setattr(io_utils.os, "sched_getaffinity", lambda _pid: {0, 1, 2, 3})
    monkeypatch.setattr(io_utils, "_cgroup_cpu_quota", lambda: 0)
    monkeypatch.delenv("PVIZ_ENGINE_MAX_WORKERS", raising=False)
    assert io_utils.effective_cpu_count() == 4                 # no quota: the CPUs we may run on
    monkeypatch.setattr(io_utils, "_cgroup_cpu_quota", lambda: 2)
    assert io_utils.effective_cpu_count() == 2                 # --cpus 2 on a 4-CPU host
    monkeypatch.setenv("PVIZ_ENGINE_MAX_WORKERS", "1")
    assert io_utils.effective_cpu_count() == 1                 # the setting lowers it
    monkeypatch.setenv("PVIZ_ENGINE_MAX_WORKERS", "64")
    assert io_utils.effective_cpu_count() == 2                 # ... never raises it
    for bad in ("abc", "-3", "0", ""):
        monkeypatch.setenv("PVIZ_ENGINE_MAX_WORKERS", bad)
        assert io_utils.effective_cpu_count() == 2             # malformed: ignored
    monkeypatch.setattr(io_utils.os, "sched_getaffinity", lambda _pid: {3})
    monkeypatch.delenv("PVIZ_ENGINE_MAX_WORKERS", raising=False)
    assert io_utils.effective_cpu_count() == 1                 # a one-CPU cpuset


def test_cgroup_quota_is_read_from_cpu_max(monkeypatch, tmp_path):
    import analyzer_store.io_utils as io_utils
    real_path = io_utils.Path
    for text, want in (("max 100000\n", 0), ("200000 100000\n", 2), ("150000 100000\n", 2), ("garbage", 0)):
        f = tmp_path / "cpu.max"
        f.write_text(text)
        monkeypatch.setattr(io_utils, "Path", lambda p, f=f: f if p == "/sys/fs/cgroup/cpu.max" else real_path(p))
        assert io_utils._cgroup_cpu_quota() == want


# ------------------------------------------------------------------------------ 0021/0022 (B-TS4)

def _deep_sources():
    return {
        "binary.js": 'const d = require("./dep");\nconst x = ' + " + ".join(["1"] * 5000) + ";\n",
        "parens.js": 'const d = require("./dep2");\nconst z = ' + "(" * 3000 + "1" + ")" * 3000 + ";\n",
        "array.ts": 'import { a } from "./a";\nexport const arr = ' + "[" * 2000 + "a" + "]" * 2000 + ";\n",
        "chain.js": 'const m = require("./dep");\nconst r = m' + ".a()" * 3000 + ";\n",
        "inner.js": "const k = " + "[" * 1200 + 'require("./dep")' + "]" * 1200 + ";\n",
    }


def test_deeply_nested_ts_js_is_not_a_whole_file_failure():
    from analyzer.ts.parser_runtime import TSRuntime
    from analyzer.ts.extract_imports import extract_imports_and_crosstalk
    from analyzer.ts.symbols_js import extract_js_symbols
    rt = TSRuntime()
    for name, text in _deep_sources().items():
        data = text.encode()
        tree = rt.parse(rel_path=name, source_bytes=data)
        imports, _ = extract_imports_and_crosstalk(tree=tree, source=data)   # raised RecursionError before 0021
        extract_js_symbols(tree=tree, source=data)                            # raised RecursionError before 0022
        assert [ri.spec for ri in imports] == [{"array.ts": "./a", "parens.js": "./dep2"}.get(name, "./dep")]


def test_import_order_is_unchanged():
    """The explicit-stack walk finds imports in source (pre-)order, as the recursive walk did."""
    from analyzer.ts.parser_runtime import TSRuntime
    from analyzer.ts.extract_imports import extract_imports
    src = (b'import a from "./a";\nexport * from "./b";\nconst c = require("./c");\n'
           b'function f() { const d = require("./d"); return import("./e"); }\n'
           b'export { g } from "./g";\nconst h = [require("./h1"), [require("./h2")]];\n')
    tree = TSRuntime().parse(rel_path="order.js", source_bytes=src)
    got = [(ri.spec, ri.kind) for ri in extract_imports(tree=tree, source=src)]
    assert got == [("./a", "import"), ("./b", "reexport"), ("./c", "require"), ("./d", "require"),
                   ("./e", "dynamic_import"), ("./g", "reexport"), ("./h1", "require"), ("./h2", "require")]


# ------------------------------------------------------------------------------ A4 + 0018 (A2), real bundles

def test_single_parse_post_processing_is_byte_identical(analyzed, tmp_path):
    from services.validation import validate_artifact
    from workers.analysis_task import _inject_job_id_into_bundle, _load_standard_bundle, _publish_ready_bundles
    res = analyzed["result"]
    old_std, new_std = tmp_path / "old.json", tmp_path / "new.json"
    shutil.copy2(res.standard_json, old_std)
    shutil.copy2(res.standard_json, new_std)
    v_old = validate_artifact(json_path=str(old_std), artifacts_root=res.artifacts_root, expected_file_count=0,
                              expected_sloc=0)
    data = _load_standard_bundle(str(new_std))
    v_new = validate_artifact(json_path=str(new_std), artifacts_root=res.artifacts_root, expected_file_count=0,
                              expected_sloc=0, bundle_data=data)
    assert (v_old.ok, v_old.reason, v_old.details) == (v_new.ok, v_new.reason, v_new.details)
    _inject_job_id_into_bundle(bundle_path=str(old_std), job_id="job-ee01")
    _publish_ready_bundles(data=data, bundle_path=str(new_std), job_id="job-ee01")
    assert new_std.read_bytes() == old_std.read_bytes()


def test_unreadable_bundle_falls_back_to_the_old_validation(tmp_path):
    from services.validation import validate_artifact
    from workers.analysis_task import _load_standard_bundle
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert _load_standard_bundle(str(bad)) is None
    (tmp_path / "list.json").write_text("[1, 2]", encoding="utf-8")
    assert _load_standard_bundle(str(tmp_path / "list.json")) is None
    assert _load_standard_bundle(str(tmp_path / "missing.json")) is None
    v = validate_artifact(json_path=str(bad), expected_file_count=0, expected_sloc=0, bundle_data=None)
    assert not v.ok


def test_headless_result_keeps_a_graph_summary_not_the_graphs(analyzed, tmp_path):
    """0018: build_llm_bundle_headless returns graph_summary; norm / art are released before the export."""
    from services.analyzer_engine import load_engine
    from services.analyzer import analyzer_cfg
    engine = load_engine()
    store = tmp_path / "store"
    out = tmp_path / "out" / "bundle.json"
    out.parent.mkdir(parents=True)
    with engine.runtime():
        bundle_path, result = engine.build_llm_bundle_headless(
            scan_root=analyzed["repo"], store_root=store, cfg=analyzer_cfg(engine), clean=True, files=[],
            home_id=analyzed["repo"].name, bundle_output=out, mode="zones", use_bucket_analyzers=True)
    assert result.norm is None and result.art is None
    canon = Path(result.artifacts_for_mode or store)
    nf = json.loads((canon / "nodefacts.json").read_text(encoding="utf-8"))
    ed = json.loads((canon / "edges.json").read_text(encoding="utf-8"))
    ed = ed if isinstance(ed, list) else ed.get("edges")
    assert result.graph_summary["nodes"] == len(nf["nodes"]) > 0
    assert result.graph_summary["edges"] == len(ed)
    assert Path(bundle_path).exists()
