# SPDX-License-Identifier: AGPL-3.0-only
"""ENGINE-LANGUAGE-02: engine patches 0023 (Gate A) and 0024 (Gate B), inside the backend image.

0023 (Gate A)  TS/JS call evidence, receiver binds, call-site args and decorator templates are walked without
               Python recursion: deeply nested files keep their call evidence; the order of call sites is the
               one the recursive walk produced (reference captured from pviz-ee01/backend:44d5cea)
0024 (Gate B)  analysis health tells the five TS/JS states apart, in the existing representation:
                 fully analyzed           health complete, fidelity full, no coverage
                 syntax recovered         health complete, fidelity full, coverage.files_with_warnings
                 partial extraction       health degraded, fidelity reduced, runtime reason PartialExtraction
                 whole-file failure       health degraded, fidelity reduced, coverage.files_failed (PartialCoverage)
                 intentionally excluded   unchanged (analysis scope / discovery)
               and the worker's completeness verdict agrees with it.
0025/0026 (Gate C)  Ruby: the helper's raw records are released after their last reader; its result file becomes
               ruby_analysis.json (moved, not encoded again)
0027 (Gate D)  Kotlin: KotlinParsedFile.raw keeps only the keys its readers use
0028 (Gate E)  Go: one _GoIndex per analysis
0031-0034 (Gate F)  Python: names-only symbol tables, no trees in the edge-pass resolver, record bodies released
               after pass 1.6, scope-facts cache per stage; calls still resolve
"""
from __future__ import annotations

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


def _call_evidence(name, data):
    from analyzer.ts.parser_runtime import TSRuntime
    from analyzer.ts import run as tsrun
    tree = TSRuntime().parse(rel_path=name, source_bytes=data)
    cs = []
    ev = tsrun.extract_call_evidence(tree=tree, source=data, class_records_out=[], field_decorators_out=[],
                                     lexical_bindings_out=[], call_sites_out=cs, const_literals_out=[],
                                     jsx_elements_out=[], templates_out=[], default_export_out={})
    return ev, cs


# ------------------------------------------------------------------------------ 0023 (Gate A)

ORDER_SRC = b'''import { svc } from "./svc";
class A { m(x) { return svc.load(x).then((r) => this.save(r)); } save(r) { console.log(r); } }
function f(a, b) { const g = (y) => h(y, k(a)); return g(b) ? obj.p.q(z(1)) : new Thing(w()); }
export default function main() { f(1, f(2, 3)); [1, 2].map((n) => n + 1).filter(Boolean); }
'''
# pviz-ee01/backend:44d5cea (the recursive walk), for ORDER_SRC
ORDER_REF = [["then", 2, 36, "m"], ["load", 2, 28, "m"], ["save", 2, 53, "m"], ["log", 2, 83, "save"],
             ["h", 3, 36, "f.g"], ["k", 3, 41, "f.g"], ["g", 3, 55, "f"], ["q", 3, 68, "f"], ["z", 3, 70, "f"],
             ["Thing", 3, 82, "f"], ["w", 3, 88, "f"], ["f", 4, 33, "main"], ["f", 4, 38, "main"],
             ["filter", 4, 73, "main"], ["map", 4, 55, "main"]]


def test_call_sites_keep_the_recursive_walk_order():
    ev, cs = _call_evidence("order.ts", ORDER_SRC)
    assert [[c["callee"]["name"], c["line"], c["col"], c["caller"]] for c in cs] == ORDER_REF
    assert [len(x) for x in ev] == [14, 5, 1, 1, 0]


def _deep_call_sources():
    return {
        "nested_calls.js": "f(" * 1500 + "0" + ")" * 1500 + ";\n",
        "long_chain.js": "const m = require('./dep');\nm" + ".a()" * 3000 + ";\n",
        "nested_callbacks.js": "".join("g(function () {\n" for _ in range(600)) + "h();\n" + "});\n" * 600,
        "deep_ternary.js": "const v = " + " ".join(f"c{i}() ? a{i}() :" for i in range(1000)) + " z();\n",
        "deep_object_arg.js": "f(" + "{a: " * 1500 + "g()" + "}" * 1500 + ");\n",
        "deep_jsx.tsx": "export const C = () => (" + "<div>" * 800 + "{x()}" + "</div>" * 800 + ");\n",
    }


@pytest.mark.parametrize("name", sorted(_deep_call_sources()))
def test_deeply_nested_call_evidence_is_complete(name):
    """Raised RecursionError (whole call evidence lost for the file) before 0023."""
    text = _deep_call_sources()[name]
    _, cs = _call_evidence(name, text.encode())
    want = {"nested_calls.js": 1500, "long_chain.js": 3001, "nested_callbacks.js": 601,
            "deep_ternary.js": 2001, "deep_object_arg.js": 2, "deep_jsx.tsx": 1}[name]
    assert len(cs) >= want


# ------------------------------------------------------------------------------ 0024 (Gate B)

TREE = {
    "src/svc.ts": "export function load(x: number) { return x + 1; }\n",
    "src/app.ts": 'import { load } from "./svc";\nexport function run() { return load(2); }\n',
    "src/util.js": 'const s = require("./svc");\nfunction go() { return s.load(3); }\nmodule.exports = { go };\n',
}
BROKEN = 'import { load } from "./svc";\nexport const v = load(1) +;\nexport function ok() { return load(4); }\n'


def _analyze(tmp_path, files, name):
    from services.analyzer import run_pviz_analyzer
    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / f"work-{name}")
    return json.loads(Path(run_pviz_analyzer(repo_path=str(root), job_id=f"el02-{name}").standard_json).read_text())


def _ts_entries(b):
    return [e for e in b["meta"]["language_analysis"] if e["language"] in ("typescript", "javascript")]


def _verdict(b, sloc=50_000):
    from services.validation import AnalysisScope, assess_completeness
    scope = AnalysisScope(prescan_files=4, prescan_sloc=sloc, files=4, sloc=sloc,
                          sloc_by_language={"typescript/javascript": sloc})
    return assess_completeness(b["meta"], scope)


def test_fully_analyzed_tree_is_complete_without_coverage(tmp_path):
    b = _analyze(tmp_path, TREE, "clean")
    assert b["meta"]["analysis_health"] == "complete" and b["meta"].get("pipeline_degradations", []) == []
    for e in _ts_entries(b):
        assert e["fidelity"] == "full" and "coverage" not in e and "runtime" not in e
    assert _verdict(b)["verdict"] == "complete"


def test_syntax_recovered_file_is_disclosed_but_complete(tmp_path):
    b = _analyze(tmp_path, {**TREE, "src/broken.ts": BROKEN}, "recovered")
    assert b["meta"]["analysis_health"] == "complete"
    for e in _ts_entries(b):
        assert e["fidelity"] == "full" and "runtime" not in e
        assert e["coverage"]["files_failed"] == 0 and e["coverage"]["files_with_warnings"] == 1
        assert e["coverage"]["files_requested"] == 4
    assert _verdict(b)["verdict"] == "complete"


def test_call_evidence_failure_is_a_partial_extraction(tmp_path, monkeypatch):
    """Before 0024 a file whose call evidence failed was silently a fully analyzed file."""
    from analyzer.ts import run as tsrun
    real = tsrun.extract_call_evidence

    def failing(*, tree, source, **kw):
        if b"s.load(3)" in source:
            raise RecursionError("injected")
        return real(tree=tree, source=source, **kw)
    monkeypatch.setattr(tsrun, "extract_call_evidence", failing)
    b = _analyze(tmp_path, TREE, "partial")
    assert b["meta"]["analysis_health"] == "degraded"
    deg = [d for d in b["meta"]["pipeline_degradations"] if d["component"] == "ts_coverage"]
    assert len(deg) == 1 and "PartialExtraction: 1 of 3" in deg[0]["reason"] and "call_evidence: 1" in deg[0]["reason"]
    for e in _ts_entries(b):
        assert e["fidelity"] == "reduced" and e["runtime"]["status"] == "partial"
        assert e["coverage"]["files_failed"] == 0 and e["coverage"]["files_with_warnings"] == 1
    # the file is still in the bundle with its import
    assert "src/util.js" in json.dumps(b["nodes"])
    v = _verdict(b)
    assert v["verdict"] == "partial" and any("1 of 3 files analyzed partially" in p for p in v["problems"])


def test_whole_file_failure_is_partial_coverage(tmp_path, monkeypatch):
    # The import extraction is the whole-file step. Since patch 0035 (PSQ01) analyze_files_ts calls
    # extract_imports and the crosstalk extractor separately, so the failure is injected into extract_imports
    # (it was injected into the combined extract_imports_and_crosstalk before; the behaviour tested is unchanged).
    from analyzer.ts import run as tsrun
    real = tsrun.extract_imports

    def failing(*, tree, source, **kw):
        if b"s.load(3)" in source:
            raise RecursionError("injected")
        return real(tree=tree, source=source, **kw)
    monkeypatch.setattr(tsrun, "extract_imports", failing)
    b = _analyze(tmp_path, TREE, "failed")
    assert b["meta"]["analysis_health"] == "degraded"
    deg = [d for d in b["meta"]["pipeline_degradations"] if d["component"] == "ts_coverage"]
    assert len(deg) == 1 and "PartialCoverage: 1 of 3" in deg[0]["reason"]
    for e in _ts_entries(b):
        assert e["fidelity"] == "reduced"
        assert e["coverage"]["files_failed"] == 1 and e["coverage"]["failed_examples"] == ["src/util.js"]
    v = _verdict(b)                                     # 1 of 3 > 2 % at 50k SLOC in scope
    assert v["verdict"] == "incomplete" and any("1 of 3 files not analyzed" in p for p in v["problems"])
    assert _verdict(b, sloc=100)["verdict"] == "partial"


# ------------------------------------------------------------------------------ 0025 / 0026 (Gate C, Ruby)

RUBY_TREE = {
    "lib/app.rb": 'require_relative "svc"\nclass App\n  def run\n    Svc.new.call(1)\n  end\nend\n',
    "lib/svc.rb": "class Svc\n  def call(x)\n    x + 1\n  end\nend\n",
}


def test_ruby_result_file_becomes_ruby_analysis_json_and_raw_is_released(tmp_path, monkeypatch):
    """0026: the helper's result file is moved into place (no second encoding, no second file) with the same
    JSON content; 0025: the raw records are released once read (the metrics are still computed from them)."""
    import analyzer.ruby.ruby_run as rr
    seen = {}
    real_fi = rr.build_folder_index

    def spy(*, analysis, cfg):
        seen["raw"] = analysis.raw
        seen["pf_raw"] = {getattr(pf, "raw", "missing") is None for pf in analysis.files.values()}
        return real_fi(analysis=analysis, cfg=cfg)
    monkeypatch.setattr(rr, "build_folder_index", spy)
    b = _analyze(tmp_path, RUBY_TREE, "ruby")
    assert b["meta"]["analysis_health"] == "complete"
    assert seen == {"raw": None, "pf_raw": {True}}
    art = next((tmp_path / "work-ruby").rglob("analyzers/ruby"))
    assert not (art / ".ruby_parser_work" / "ruby_analysis_result.json").exists()
    data = json.loads((art / "ruby_analysis.json").read_text(encoding="utf-8"))
    assert sorted(data["files"]) == ["lib/app.rb", "lib/svc.rb"] and data["schema_version"] == "ruby_analysis@v1"
    ruby = next(e for e in b["meta"]["language_analysis"] if e["language"] == "ruby")
    assert ruby["fidelity"] == "full"


# ------------------------------------------------------------------------------ 0027 (Gate D, Kotlin)

def test_kotlin_parsed_file_keeps_only_the_raw_keys_that_are_read():
    from analyzer.kotlin.parse_kotlin.models import kotlin_parsed_file_from_json
    rec = {"file_path": "a/A.kt", "ok": True, "parse_status": "ok", "package_name": "a",
           "classes": [{"name": "A", "fq_name": "a.A"}], "functions": [{"name": "f", "fq_name": "a.f"}],
           "annotation_facts": [{"annotation": "Component"}], "call_sites": [{"callee": "g", "line": 3}]}
    pf = kotlin_parsed_file_from_json(rec)
    assert pf.raw == {"annotation_facts": [{"annotation": "Component"}], "call_sites": [{"callee": "g", "line": 3}]}
    assert pf.package_name == "a"
    assert kotlin_parsed_file_from_json({"file_path": "b/B.kt", "ok": True}).raw == {}


# ------------------------------------------------------------------------------ 0028 (Gate E, Go)

GO_TREE = {
    "go.mod": "module example.com/whole\n\ngo 1.21\n",
    "a/a.go": 'package a\n\nimport "example.com/whole/b"\n\ntype T struct{}\n\nfunc (T) M() {}\n\n'
              'func New() T { return T{} }\n\nfunc A() { b.B(); New().M() }\n',
    "b/b.go": "package b\n\nfunc B() {}\n",
}


def test_go_index_is_built_once_per_analysis(tmp_path, monkeypatch):
    import analyzer.go.go_call_graph as gcg
    calls = []
    real = gcg._build_go_index

    def counting(**kw):
        calls.append(kw.get("module_path"))
        return real(**kw)
    monkeypatch.setattr(gcg, "_build_go_index", counting)
    b = _analyze(tmp_path, GO_TREE, "go")
    assert len(calls) == 1
    imports = {(e["src"], e["dst"]) for e in b["edges"] if e.get("kind") == "go:import:internal"}
    assert imports == {("example.com/whole/a", "example.com/whole/b")}
    assert b["meta"]["analysis_health"] == "complete"



# ------------------------------------------------------------------------------ 0031-0034 (Gate F, Python retention)

PY_TREE = {
    "pkg/__init__.py": "",
    "pkg/models.py": "class Base:\n    def save(self):\n        return 1\n\n\nclass User(Base):\n"
                     "    @classmethod\n    def create(cls):\n        return cls()\n\n    def name(self):\n        return 'u'\n",
    "pkg/service.py": "from pkg.models import User\n\n\ndef make():\n    u = User.create()\n    u.save()\n    return u.name()\n",
}


def test_python_retention_is_released_and_calls_resolve(tmp_path, monkeypatch):
    """0031: symbol tables keep names; 0033: record bodies released before pass 2; 0032: the edge-pass resolver
    holds no trees but still answers its own-file questions; 0034: the scope-facts cache is empty after the stage."""
    import analyzer_store.call_graph_python as cg
    import analyzer_store.edge_pass as ep
    import analyzer.python_lexical_scopes as pls
    seen = {}
    real_fx, real_res = cg._build_fixture_index, ep._python_base_resolver

    def fx(records, **kw):
        seen["records"] = list(records)
        seen["file_cache"] = kw["file_cache"]
        return real_fx(records, **kw)

    def res(*a, **kw):
        seen["resolver"] = real_res(*a, **kw)
        return seen["resolver"]
    monkeypatch.setattr(cg, "_build_fixture_index", fx)
    monkeypatch.setattr(ep, "_python_base_resolver", res)
    b = _analyze(tmp_path, PY_TREE, "py")
    assert b["meta"]["analysis_health"] == "complete"
    for fs in seen["file_cache"].values():
        assert all(v is None for v in fs.functions.values())
        assert all(v is None for ct in fs.classes.values() for v in ct.methods.values())
    assert any(r.func_name == "create" for r in seen["records"]) and all(r.node is None for r in seen["records"])
    assert len(pls._CACHE) == 0                       # before any further lookup repopulates it
    r = seen["resolver"]
    assert not r._trees and r.class_usage_targets("pkg/service.py") is not None
    cg_json = next((tmp_path / "work-py").rglob("call_graph_python.json"))
    calls = {(c.get("caller_symbol", "").split("#")[-1], c.get("callee_symbol", "").split("#")[-1])
             for c in json.loads(cg_json.read_text())["calls"] if c.get("status") == "RESOLVED_INTERNAL"}
    assert ("make", "User.create") in calls and ("make", "Base.save") in calls and ("make", "User.name") in calls
