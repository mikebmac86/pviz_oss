# SPDX-License-Identifier: AGPL-3.0-only
"""ENGINE-CORE-03: engine patches 0037 (Ruby folder index saved without deep-copying its record tables) and
0038 (slotted framework Site / Arg). (0039, slotted ResolvedCall, was withdrawn: no measurable effect.)

Both are pure memory optimizations: the outputs must not change. These tests pin the properties each
change relies on, so a later change that breaks the assumption fails here rather than silently changing
artifacts.
"""
from __future__ import annotations

import dataclasses
import json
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


RUBY_TREE = {
    "lib/app.rb": 'require_relative "svc"\nclass App < Base\n  include Helpers\n  def run\n    Svc.new.call(1)\n'
                  '    helper(:x, 2.5, nil)\n  end\nend\n',
    "lib/svc.rb": "class Svc\n  def call(x)\n    x + 1\n  end\nend\n",
    "lib/base.rb": "class Base\nend\nmodule Helpers\n  def helper(*a)\n    a\n  end\nend\n",
}
TABLES = ("references_by_file", "calls_by_file", "declaration_relations_by_file")


def _json_native(v):
    if v is None or isinstance(v, (str, int, float, bool)):
        return True
    if isinstance(v, list):
        return all(_json_native(x) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and _json_native(x) for k, x in v.items())
    return False


# ------------------------------------------------------------------------------ 0037 (R1, Ruby)

def test_ruby_folder_index_tables_are_saved_unchanged_without_a_deep_copy(tmp_path, monkeypatch):
    """0037 skips _json_safe for the three per-file record tables. That is only a no-op if their records are
    already JSON-native (str keys, no tuples / dataclasses / paths), which this test checks on a real run; the
    written tables must equal the in-memory ones, the records must be passed to json.dump as they are (no
    copy), and the caller's tables must not be changed by the save."""
    import analyzer.ruby.ruby_run as rr
    import analyzer.ruby.ruby_folder_index as rfi
    from services.analyzer import run_pviz_analyzer

    seen = {}
    real_save, real_dump = rr.save_folder_index, rfi.json.dump

    def spy_dump(obj, fp, **kw):
        if isinstance(obj, dict) and "ruby_tables" in obj:
            seen["dumped"] = obj
        return real_dump(obj, fp, **kw)

    def spy_save(idx, tables, path):
        seen["tables"] = {t: {k: list(v) for k, v in getattr(tables, t).items()} for t in TABLES}
        seen["before"] = json.dumps(seen["tables"], sort_keys=True)
        real_save(idx, tables, path)
        seen["after"] = json.dumps({t: {k: list(v) for k, v in getattr(tables, t).items()} for t in TABLES},
                                   sort_keys=True)
        seen["path"] = Path(path)

    monkeypatch.setattr(rr, "save_folder_index", spy_save)
    monkeypatch.setattr(rfi.json, "dump", spy_dump)
    root = tmp_path / "rb"
    for rel, text in RUBY_TREE.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / "work")
    res = run_pviz_analyzer(repo_path=str(root), job_id="ec03-ruby")
    bundle = json.loads(Path(res.standard_json).read_text())
    assert bundle["meta"]["analysis_health"] == "complete"

    tables = seen["tables"]
    assert any(tables[t] for t in TABLES), "the fixture must produce records in the tables"
    for t in TABLES:
        for recs in tables[t].values():
            assert all(_json_native(r) for r in recs), t
    assert seen["before"] == seen["after"]                       # the caller's tables are not modified
    written = json.loads(seen["path"].read_text(encoding="utf-8"))["ruby_tables"]
    for t in TABLES:
        assert written[t] == json.loads(json.dumps(tables[t])), t
        for k, recs in tables[t].items():                         # the very same record objects, not copies
            assert all(a is b for a, b in zip(seen["dumped"]["ruby_tables"][t][k], recs)), (t, k)


# ------------------------------------------------------------------------------ 0038 (slots)

@pytest.mark.parametrize("modname,clsname", [
    ("analyzer.framework.imperative", "Site"),
    ("analyzer.framework.imperative", "Arg"),
])
def test_slotted_records_have_no_instance_dict_and_keep_their_fields(modname, clsname):
    cls = getattr(__import__(modname, fromlist=["x"]), clsname)
    names = [f.name for f in dataclasses.fields(cls)]
    assert "__slots__" in cls.__dict__ and set(names) <= set(cls.__slots__)
    kwargs = {}
    for f in dataclasses.fields(cls):
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
            kwargs[f.name] = None
    obj = cls(**kwargs)
    assert not hasattr(obj, "__dict__")
    assert list(dataclasses.asdict(obj)) == names                 # field order (and so to_dict / JSON order)
    with pytest.raises(AttributeError):
        obj.not_a_field = 1                                       # an undeclared attribute now fails loudly


# ------------------------------------------------------------------------------ 0040 (R2, Ruby helper result)

RUBY_LIB = "/app/pviz_engine/tools/rubyextract/lib"
RUBY_COMPACT = r'''
$LOAD_PATH.unshift ARGV[0]
require "pviz_ruby_extract"
require "json"
out = ARGV[1]
bad = "caf\xE9 \xFF".dup.force_encoding("UTF-8")
latin = "caf\xE9".dup.force_encoding("ISO-8859-1")
cases = {
  "nested" => {"files" => {"a.rb" => {"calls" => [], "m" => {}, "x" => [[], [{}], [1, [2, [3, [4, [5]]]]]]}},
               "indexes" => {"calls" => {"by" => {"k" => [bad, latin, nil, 1.5, -0.25, 1e20, true]}}}, "e" => {}},
  "colliding" => {"caf\\xE9 \\xFF" => 1, bad => 2},
  "array" => [1, "a", [], {}, [[], [{}]]], "scalar" => "s", "empty" => {}, "nil" => nil,
}
res = cases.map do |k, v|
  safe = PVizRubyExtract::TextSafety.utf8_deep(v).first
  c = File.join(out, "#{k}.compact"); p = File.join(out, "#{k}.pretty")
  PVizRubyExtract::JsonWriter.write_json(c, v, compact: true)
  PVizRubyExtract::JsonWriter.write_json(p, v)
  [k, {"compact_is_generate" => File.binread(c) == JSON.generate(safe).b,
       "pretty_unchanged" => File.binread(p) == JSON.pretty_generate(safe).b,
       "same_content" => JSON.parse(File.binread(c)) == JSON.parse(File.binread(p))}]
end
puts JSON.generate(res.to_h)
'''


def test_a_cycle_of_receiver_sites_has_no_receiver_value_instead_of_recursing():
    """2026-12-11: prometheus's Go imperative stage failed with RecursionError -- `_recv_value` followed receiver sites
    with no cycle guard of its own. Two sites whose receivers are each other now give no receiver value."""
    from analyzer.framework.imperative import Engine, Site
    eng = Engine(language="go", adapter="test", rules={})
    a = Site(language="go", file="a.go", line=1, col=1, caller_symbol="a.go#f", leaf="Use", recv_site=("a.go", 2, 1))
    b = Site(language="go", file="a.go", line=2, col=1, caller_symbol="a.go#f", leaf="Group", recv_site=("a.go", 1, 1))
    eng.add(a)
    eng.add(b)
    assert eng._recv_value(a) is None and eng._recv_value(b) is None
    assert eng._recv_walking == []


def test_ruby_extractor_compact_result_is_json_generate_and_pretty_is_unchanged(tmp_path):
    """0040: compact: true writes exactly JSON.generate of the UTF-8-safe value (same content as the pretty
    form); the default (pretty) form is still exactly JSON.pretty_generate (0016's contract)."""
    import subprocess
    script = tmp_path / "compact.rb"
    script.write_text(RUBY_COMPACT, encoding="utf-8")
    r = subprocess.run(["ruby", str(script), RUBY_LIB, str(tmp_path)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    result = json.loads(r.stdout.strip().splitlines()[-1])
    assert result and all(all(v.values()) for v in result.values()), result


def test_ruby_helper_result_file_is_compact_and_kept_as_ruby_analysis_json(tmp_path):
    """0040 through the real analyzer: ruby_analysis.json (the helper's result moved into place by 0026) is
    compact JSON (one line) with the expected content."""
    from services.analyzer import run_pviz_analyzer
    root = tmp_path / "rb"
    for rel, text in RUBY_TREE.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / "work")
    run_pviz_analyzer(repo_path=str(root), job_id="ec03-ruby-compact")
    art = next((tmp_path / "work").rglob("analyzers/ruby"))
    text = (art / "ruby_analysis.json").read_text(encoding="utf-8")
    assert "\n" not in text.strip()                           # no indentation, no newlines
    data = json.loads(text)
    assert data["schema_version"] == "ruby_analysis@v1"
    assert sorted(data["files"]) == ["lib/app.rb", "lib/base.rb", "lib/svc.rb"]


# ------------------------------------------------------------------------------ 0041 (P1, Python AST cache)

def test_python_ast_cache_is_off_by_default_and_enabled_by_configuration(monkeypatch):
    """0041: no cached trees unless PVIZ_PY_AST_CACHE_CHARS sets a cap; parse() is ast.parse either way."""
    import ast
    from analyzer import python_ast_cache as c
    src = "import os\nfrom a import b\n\ndef f(x):\n    return os.path.join(x, b)\n"
    monkeypatch.delenv(c.CAP_ENV, raising=False)
    c.clear()
    assert c.max_source_chars() == 0
    t1, t2 = c.parse(src), c.parse(src)
    assert t1 is not t2 and ast.dump(t1) == ast.dump(ast.parse(src)) and c.stats()["entries"] == 0
    assert [type(n).__name__ for n in c.import_nodes(t1)] == ["Import", "ImportFrom"]
    monkeypatch.setenv(c.CAP_ENV, "1000")
    c.clear()
    assert c.max_source_chars() == 1000 and c.parse(src) is c.parse(src) and c.stats()["entries"] == 1
    c.clear()
