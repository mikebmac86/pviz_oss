# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul (owner decision 2026-12-10): calls decided at run time are DYNAMIC.

A call whose function VALUE is chosen at run time -- a callback parameter, a stored callable, a container element, a
call's result, a local holding one of those -- or whose name is computed at run time cannot be named by the source. It
is not an analysis gap (UNRESOLVED) and never an edge: status DYNAMIC, with `dynamic_kind` saying where the value
comes from. Only where that source is SHOWN: a value traced to known code (a function stored on `self`, a class
attribute, a loop over a literal tuple, a decorator factory, a lambda) is not dynamic, and neither is a receiver
whose type is merely unknown.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

PY_FILES = {
    "pkg/__init__.py": "",
    "pkg/dyn.py":
        "import dataclasses\nfrom typing import Callable\n\n\n"
        "def known():\n    return 1\n\n\n"
        "@dataclasses.dataclass\n"
        "class Spec:\n"
        "    hook: Callable[[], int]\n\n"
        "    def fire(self):\n"
        "        Spec(known)(1)  # N-instance-call\n"
        "        return self.hook()  # D-annotated-field\n\n\n"
        "class Number:\n"
        "    _kind: Callable[[str], int]\n\n"
        "    def conv(self, v):\n"
        "        type(self)()  # N-type-of-self\n"
        "        return self._kind(v)  # N-subclass-class-attribute\n\n\n"
        "class Int(Number):\n"
        "    _kind = int\n\n\n"
        "def factory():\n"
        "    def decorator(f):\n        return f\n"
        "    return decorator\n\n\n"
        "class Holder:\n"
        "    response_class = dict\n\n"
        "    def __init__(self, func, table):\n"
        "        self.func = func\n"
        "        self.table = table\n"
        "        self.impl = known\n\n"
        "    def run(self, handlers, key):\n"
        "        self.func()  # D-field\n"
        "        self.impl()  # N-field-known\n"
        "        self.response_class()  # N-class-attribute\n"
        "        handlers[key]()  # D-container-subscript\n"
        "        getattr(self, key)()  # D-computed-name\n"
        "        for h in handlers:\n"
        "            h()  # D-loop\n"
        "        for g in (known, known):\n"
        "            g()  # N-literal-loop\n"
        "        cb = handlers[key]\n"
        "        cb()  # D-local-subscript\n"
        "        factory()(known)  # N-decorator-factory\n"
        "        self.make()(1)  # D-call-result\n"
        "        (lambda: 1)()  # N-lambda-in-place\n"
        "        return [x() for x in handlers]  # D-comprehension\n\n"
        "    def make(self):\n"
        "        return self.func\n\n"
        "    @classmethod\n"
        "    def build(cls):\n"
        "        return cls()  # N-cls\n\n\n"
        "class Sub(Holder):\n"
        "    def again(self):\n"
        "        return self.func()  # D-inherited-field\n\n\n"
        "def use(callback, *args):\n"
        "    callback(*args)  # D-parameter\n\n"
        "    def inner():\n"
        "        return callback()  # D-closure-parameter\n\n"
        "    f = lambda x: x\n"
        "    f(1)  # N-local-lambda\n"
        "    return inner()\n\n\n"
        "def rebound(cb):\n"
        "    cb = cb or known\n"
        "    return cb()  # N-parameter-rebound\n\n\n"
        "def typed(handlers):\n"
        "    h = Holder(known, handlers)\n"
        "    Holder[int](known, handlers)  # N-generic-subscript\n"
        "    return h.func()  # D-typed-instance-field\n",
    "tests/conftest.py":
        "import pytest\n\n\n"
        "@pytest.fixture\n"
        "def invoke():\n"
        "    def run(*args):\n        return args\n"
        "    return run\n",
    "tests/test_dyn.py":
        "import pytest\n\n\n"
        "def test_fixture(invoke):\n"
        "    invoke(1)  # N-fixture-parameter\n\n\n"
        "@pytest.mark.parametrize(\"make\", [int, str])\n"
        "def test_param(make):\n"
        "    make(1)  # D-parametrized\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _analyze(tmp_path_factory, name, files, artifact):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp(name)
    root = tmp / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id=name)
    return json.loads(next(work.rglob(artifact)).read_text())["calls"]


def _rows(calls, files, marker):
    rel = next(f for f, text in files.items() if marker in text)
    line = next(i for i, ln in enumerate(files[rel].splitlines(), 1) if marker in ln)
    return [r for r in calls if r.get("caller_file") == rel and r.get("line") == line]


@pytest.fixture(scope="module")
def py(tmp_path_factory):
    calls = _analyze(tmp_path_factory, "cg121py", PY_FILES, "call_graph_python.json")
    return lambda marker: _rows(calls, PY_FILES, marker)


@pytest.mark.parametrize("marker,kind", [
    ("D-field", "field"),
    ("D-inherited-field", "field"),
    ("D-typed-instance-field", "field"),
    ("D-container-subscript", "container"),
    ("D-computed-name", "computed_name"),
    ("D-loop", "container"),
    ("D-local-subscript", "container"),
    ("D-call-result", "call_result"),
    ("D-comprehension", "container"),
    ("D-parameter", "parameter"),
    ("D-closure-parameter", "parameter"),
    ("D-parametrized", "parameter"),
    ("D-annotated-field", "field"),
])
def test_python_calls_of_runtime_values_are_dynamic(py, marker, kind):
    dyn = [r for r in py(marker) if r["status"] == "DYNAMIC"]
    assert len(dyn) == 1, py(marker)
    r = dyn[0]
    assert (r["reason"], r["dynamic_kind"]) == (f"python_dynamic_{kind}_call", kind), r
    assert not r.get("callee_symbol"), r


@pytest.mark.parametrize("marker", [
    "N-field-known", "N-class-attribute", "N-literal-loop", "N-decorator-factory", "N-lambda-in-place", "N-cls",
    "N-local-lambda", "N-parameter-rebound", "N-generic-subscript", "N-fixture-parameter",
    "N-instance-call", "N-type-of-self", "N-subclass-class-attribute",
])
def test_python_values_traced_to_known_code_are_not_dynamic(py, marker):
    rows = py(marker)
    assert rows and all(r["status"] != "DYNAMIC" for r in rows), rows


def test_the_bundle_counts_and_lists_dynamic_calls_and_never_makes_them_edges():
    from i_o.export_llm_json.builders_call_graph import build_call_graph
    calls = [
        {"language": "python", "caller_file": "a.py", "caller_symbol": "a.py#f", "status": "DYNAMIC",
         "confidence": 0.8, "reason": "python_dynamic_parameter_call", "line": 3, "callee_name": "cb",
         "dynamic_kind": "parameter"},
        {"language": "python", "caller_file": "a.py", "caller_symbol": "a.py#f", "status": "RESOLVED_INTERNAL",
         "confidence": 0.9, "reason": "python_same_module_call", "line": 4, "callee_file": "a.py",
         "callee_symbol": "a.py#g"},
    ]
    population: dict = {}
    cg = build_call_graph(python_call_graph={"calls": calls}, diagnostic_population=population)
    assert cg["summary"]["by_language"]["python"]["DYNAMIC"] == 1
    assert [e["callee_symbol"] for e in cg["edges"]] == ["a.py#g"]
    (row,) = cg["diagnostics"]["dynamic"]
    assert (row["reason"], row["dynamic_kind"], row["callee_name"]) == ("python_dynamic_parameter_call", "parameter", "cb")
    assert len(population["DYNAMIC"]) == 1 and population["UNRESOLVED"] == []


def test_macro_invocations_count_against_coverage_not_resolution_and_are_named():
    """2026-12-12 (owner decision): MACRO -- a repository macro invocation -- is left out of the resolution rate like DYNAMIC,
    counts against coverage, and the metrics say how many of them are of macros whose body calls functions."""
    from i_o.export_llm_json.builders_call_graph import build_call_graph

    def row(status, conf=0.9, **kw):
        return {"language": "python", "caller_file": "a.py", "caller_symbol": "a.py#f", "status": status, "confidence": conf,
                "reason": "r", "line": 1, **kw}
    calls = [row("RESOLVED_INTERNAL", callee_file="a.py", callee_symbol="a.py#g"),
             row("UNRESOLVED", 0.0), row("EXTERNAL", 0.6),
             row("MACRO", callee_name="PLAIN", macro_kind="plain"),
             row("MACRO", callee_name="HIDING", macro_kind="hides_calls"),
             row("MACRO", callee_name="HIDING", macro_kind="hides_calls")]
    cg = build_call_graph(python_call_graph={"calls": calls}, test_files=set())
    p = cg["metrics"]["by_scope"]["production"]
    assert (p["sites"], p["MACRO"], p["resolution_rate"], p["coverage"]) == (6, 3, 0.5, round(1 / 5, 4)), p
    assert p["decided_share"] == round(2 / 6, 4)                       # R + E over all: the macros are not an answer
    assert cg["summary"]["by_language"]["python"]["MACRO"] == 3 and len(cg["diagnostics"]["macro"]) == 3
    assert [r["macro_kind"] for r in cg["diagnostics"]["macro"]] == ["hides_calls", "hides_calls", "plain"]
    assert cg["metrics"]["macro_invocations"]["python"] == {
        "invocations": 3, "plain": 1, "hides_calls": 2, "hides_calls_share": round(2 / 3, 4),
        "top_hiding_macros": [{"macro": "HIDING", "invocations": 2}]}


def test_the_vendored_file_classifier(tmp_path):
    """2026-12-11: vendor directories and `.docset` bundles; a leading `/*!` only in JS / CSS (Rust's `/*!` crate docs and
    Doxygen's are documentation); `Code generated .. DO NOT EDIT` / `@generated`; a minified line. Project code is none of them."""
    sys.path.insert(0, ANALYZER)
    from i_o.export_llm_json.export import _vendored_file_classifier
    files = {
        "lib/plain.js": "// our code\nfunction f() {}\n",
        "static/jquery.js": "/*! jQuery v3.7.1 | (c) OpenJS Foundation */\nfunction x() {}\n",
        "lib/own.js": "/*!\n * express\n * Copyright(c) 2009-2013 TJ Holowaychuk\n * MIT Licensed\n */\nfunction y() {}\n",
        "src/lib.rs": "/*! Crate documentation. */\nfn main() {}\n",
        "include/api.h": "/*! \\file api.h Doxygen block */\nint f(void);\n",
        "pb/api.pb.go": "// Code generated by protoc-gen-go. DO NOT EDIT.\npackage pb\n",
        "src/comment.py": "# the id is auto-generated by the database\nx = 1\n",
        "web/bundle.js": "var a=" + "1+" * 600 + "1;\n",
        "vendor/dep/dep.go": "package dep\n",
        "docs/App.docset/Contents/x.js": "var x;\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    is_vendored = _vendored_file_classifier(tmp_path)
    assert {rel: is_vendored(rel) for rel in files} == {
        "lib/plain.js": False, "static/jquery.js": True, "lib/own.js": False, "src/lib.rs": False, "include/api.h": False, "pb/api.pb.go": True,
        "src/comment.py": False, "web/bundle.js": True, "vendor/dep/dep.go": True, "docs/App.docset/Contents/x.js": True}


def test_the_metrics_split_rates_by_production_and_test_code_and_name_what_weakens_them():
    """2026-12-11: call_graph.metrics -- resolution rate R/(R+A+U), coverage R/(R+A+U+D) and decided share (R+E+D)/all for
    production, test and combined, per language; confidence bands per language and candidate-only sites apart."""
    from i_o.export_llm_json.builders_call_graph import build_call_graph

    def row(f, status, conf=0.9, **kw):
        return {"language": "python", "caller_file": f, "caller_symbol": f + "#f", "status": status, "confidence": conf,
                "reason": "r", "line": 1, **kw}
    calls = [
        row("a.py", "RESOLVED_INTERNAL", callee_file="a.py", callee_symbol="a.py#g"),
        row("a.py", "RESOLVED_INTERNAL", 0.7, callee_file="a.py", callee_symbol="a.py#h"),
        row("a.py", "UNRESOLVED", 0.0, candidate_callee_symbol="a.py#g", candidate_basis="unique"),
        row("a.py", "EXTERNAL", 0.6),
        row("tests/test_a.py", "DYNAMIC", 0.8),
        row("tests/test_a.py", "AMBIGUOUS", 0.0),
    ]
    m = build_call_graph(python_call_graph={"calls": calls}, test_files={"tests/test_a.py"})["metrics"]
    prod, test, both = (m["by_scope"][k] for k in ("production", "test", "combined"))
    assert (prod["sites"], prod["resolution_rate"], prod["coverage"], prod["decided_share"]) == (4, round(2 / 3, 4), round(2 / 3, 4), 0.75)
    assert (test["sites"], test["resolution_rate"], test["coverage"], test["decided_share"]) == (2, 0.0, 0.0, 0.5)
    assert (both["sites"], both["resolution_rate"], both["coverage"]) == (6, 0.5, 0.4)
    assert m["by_language"]["python"]["production"] == prod and m["test_share_of_sites"] == round(2 / 6, 4)
    ev = m["evidence"]
    # bands per language (each analyzer has its own confidence scale): R at 0.9 and 0.7, E at 0.6
    assert ev["confidence_bands_by_language"]["python"] == {
        "RESOLVED_INTERNAL": {">=0.85": 1, "0.65-0.85": 1, "<0.65": 0}, "EXTERNAL": {">=0.85": 0, "0.65-0.85": 0, "<0.65": 1}}
    assert ev["candidate_edge_call_sites"] == 1
    # a classifier callable (the exporter's: per caller FILE -- Go nodes are packages, not files) gives the same split
    m3 = build_call_graph(python_call_graph={"calls": calls}, test_files=lambda f: f.startswith("tests/"))["metrics"]
    assert m3["by_scope"] == m["by_scope"]
    # vendored / generated code is its own scope, before test and production (2026-12-11)
    m4 = build_call_graph(python_call_graph={"calls": calls}, test_files={"tests/test_a.py"},
                          vendored_files=lambda f: f == "a.py")["metrics"]
    assert (m4["by_scope"]["vendored"]["sites"], m4["by_scope"]["production"]["sites"], m4["by_scope"]["test"]["sites"]) == (4, 0, 2)
    assert m4["vendored_share_of_sites"] == round(4 / 6, 4)
    # no classification: only the combined scope
    m2 = build_call_graph(python_call_graph={"calls": calls})["metrics"]
    assert m2["by_scope"]["production"] is None and m2["by_scope"]["combined"]["sites"] == 6 and m2["test_share_of_sites"] is None


PHP_USE = (
    "<?php\nnamespace App;\n\n"
    "class Box {\n"
    "    public function own() { return 1; }\n\n"
    "    public function go($f, $m, $cls) {\n"
    "        $this->$m(); // P-computed-method\n"
    "        $f(1); // P-variable-function\n"
    "        new $cls(); // P-computed-class\n"
    "        $this->own(); // P-own\n"
    "    }\n"
    "}\n"
)


@pytest.fixture(scope="module")
def php(tmp_path_factory):
    from pathlib import Path
    sys.path.insert(0, "/app")
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work121php"))
    repo = tmp_path_factory.mktemp("repo121php") / "phpapp"
    for rel, text in {"src/Box.php": PHP_USE, "composer.json": "{}"}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg121-php")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous", "dynamic")
            for r in cg["diagnostics"].get(st, [])]
    rows += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]

    def at(marker):
        line = next(i for i, ln in enumerate(PHP_USE.splitlines(), 1) if marker in ln)
        return [r for r in rows if r.get("line") == line and r.get("caller_file") == "src/Box.php"]
    return at


@pytest.mark.parametrize("marker,kind", [
    ("P-computed-method", "computed_name"), ("P-variable-function", "value"), ("P-computed-class", "computed_name"),
])
def test_php_calls_through_values_and_computed_names_are_dynamic(php, marker, kind):
    hits = php(marker)
    assert [(r["status"], r["reason"], r.get("dynamic_kind")) for r in hits] == [("DYNAMIC", "php_dynamic_call", kind)], hits


def test_php_a_named_method_stays_resolved(php):
    assert [r["status"] for r in php("P-own")] == ["RESOLVED_INTERNAL"]


TS_FILES = {
    "package.json": '{"name": "tsdemo", "version": "1.0.0"}',
    "src/dyn.ts": (
        "export interface Ctx {\n"
        "  rand: () => number;\n"
        "  label(): string;\n"
        "}\n\n"
        "export interface Runner {\n"
        "  run: (x: number) => number;\n"
        "}\n\n"
        "export class Fast implements Runner {\n"
        "  run(x: number): number { return x; }\n"
        "}\n\n"
        "function helper(): number { return 1; }\n\n"
        "export function middleware(req: unknown, res: unknown, next: () => void): void {\n"
        "  next(); // T-parameter\n"
        "}\n\n"
        "export function retry(cb: () => number): number {\n"
        "  cb = cb || helper;\n"
        "  return cb(); // N-reassigned\n"
        "}\n\n"
        "export function use(c: Ctx, r: Runner): number {\n"
        "  c.rand(); // T-field\n"
        "  r.run(1); // N-implemented-field\n"
        "  return helper(); // N-local-function\n"
        "}\n"
    ),
    "src/loop.ts": (
        "interface Entry {\n"
        "  name: string;\n"
        "  run: (input: unknown) => unknown;\n"
        "  describe(): string;\n"
        "}\n\n"
        "class Plain {\n"
        "  go(): number { return 1; }\n"
        "}\n\n"
        "const entries: Entry[] = [];\n"
        "const plains: Array<Plain> = [];\n"
        "const loose = [] as any[];\n\n"
        "export function check(): void {\n"
        "  for (const e of entries) {\n"
        "    e.run(1); // T-loop-field\n"
        "  }\n"
        "  for (const p of plains) {\n"
        "    p.go(); // R-loop-method\n"
        "  }\n"
        "  for (const x of loose) {\n"
        "    x.run(2); // N-loop-untyped\n"
        "  }\n"
        "}\n"
    ),
}


@pytest.fixture(scope="module")
def ts(tmp_path_factory):
    calls = _analyze(tmp_path_factory, "cg121ts", TS_FILES, "call_graph_ts_js.json")
    return lambda marker: _rows(calls, TS_FILES, marker)


@pytest.mark.parametrize("marker,reason,kind", [
    ("T-parameter", "ts_js_parameter_value_call", "parameter"),
    ("T-field", "ts_js_function_field_call", "field"),
    ("T-loop-field", "ts_js_function_field_call", "field"),
])
def test_ts_calls_of_function_values_are_dynamic(ts, marker, reason, kind):
    hits = ts(marker)
    assert [(r["status"], r["reason"], r.get("dynamic_kind")) for r in hits] == [("DYNAMIC", reason, kind)], hits


@pytest.mark.parametrize("marker", ["N-reassigned", "N-implemented-field", "N-local-function", "N-loop-untyped"])
def test_ts_values_traced_to_known_code_are_not_dynamic(ts, marker):
    hits = ts(marker)
    assert hits and all(r["status"] != "DYNAMIC" for r in hits), hits


def test_ts_a_loop_variable_over_a_typed_array_has_the_element_type(ts):
    hits = ts("R-loop-method")
    assert [(r["status"], r.get("callee_symbol")) for r in hits] == [("RESOLVED_INTERNAL", "src/loop.ts#Plain.go")], hits


JAVA_FILES = {
    "pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>a</groupId><artifactId>b</artifactId>"
               "<version>1</version></project>",
    "src/main/java/com/acme/Fn.java": (
        "package com.acme;\n\n"
        "import java.util.Comparator;\n"
        "import java.util.function.Function;\n"
        "import java.util.function.Supplier;\n\n"
        "public class Fn {\n"
        "  private final Supplier<String> source;\n\n"
        "  public Fn(Supplier<String> source) { this.source = source; }\n\n"
        "  private int len(String s) { return s.length(); }\n\n"
        "  public int use(Function<String, Integer> parse, Comparator<String> order) {\n"
        "    String s = source.get(); // J-field\n"
        "    Function<String, Integer> mine = this::len;\n"
        "    mine.apply(s); // N-local-reference\n"
        "    parse.andThen(x -> x); // N-not-the-sam\n"
        "    order.compare(s, s); // N-comparator\n"
        "    return parse.apply(s); // J-parameter\n"
        "  }\n"
        "}\n"
    ),
}


@pytest.fixture(scope="module")
def java(tmp_path_factory):
    calls = _analyze(tmp_path_factory, "cg121java", JAVA_FILES, "call_graph_java.json")
    return lambda marker: _rows(calls, JAVA_FILES, marker)


@pytest.mark.parametrize("marker,kind", [("J-field", "field"), ("J-parameter", "parameter")])
def test_java_a_call_through_a_functional_interface_value_is_dynamic(java, marker, kind):
    hits = [r for r in java(marker) if r.get("callee_name") in ("get", "apply")]
    assert [(r["status"], r["reason"], r.get("dynamic_kind")) for r in hits] == [
        ("DYNAMIC", "java_functional_value_call", kind)], java(marker)


@pytest.mark.parametrize("marker", ["N-local-reference", "N-not-the-sam", "N-comparator"])
def test_java_locals_other_methods_and_other_interfaces_are_not_dynamic(java, marker):
    hits = java(marker)
    assert hits and all(r["status"] != "DYNAMIC" for r in hits), hits


RUBY_FILES = {
    "Gemfile": "source 'https://rubygems.org'\n",
    "lib/box.rb": (
        "class Box\n"
        "  def save\n    1\n  end\n\n"
        "  def run(name, klass)\n"
        "    send(name) # R-computed-send\n"
        "    public_send(\"#{name}_x\") # R-interpolated\n"
        "    Object.const_get(klass) # R-computed-const\n"
        "    send(:save) # N-literal-send\n"
        "    \"Box\".constantize # N-literal-constantize\n"
        "  end\n"
        "end\n"
    ),
    "lib/hooks.rb": (
        "class Handler\n"
        "  def call(x)\n    x\n  end\n"
        "end\n\n"
        "class Hooks\n"
        "  def each_hook(&blk)\n"
        "    blk.call(1) # R-block-call\n"
        "  end\n\n"
        "  def each_other(&blk)\n"
        "    blk.(2) # R-block-dot-call\n"
        "  end\n\n"
        "  def shadowed(&blk)\n"
        "    [1].each { |blk| blk.call(3) } # N-block-shadowed\n"
        "  end\n\n"
        "  def rebound(&blk)\n"
        "    blk = Handler.new\n"
        "    blk.call(4) # N-block-rebound\n"
        "  end\n\n"
        "  def plain(app)\n"
        "    app.call(5) # N-plain-parameter\n"
        "  end\n"
        "end\n"
    ),
}


@pytest.fixture(scope="module")
def rb(tmp_path_factory):
    calls = _analyze(tmp_path_factory, "cg121rb", RUBY_FILES, "call_graph_ruby.json")
    return lambda marker: _rows(calls, RUBY_FILES, marker)


@pytest.mark.parametrize("marker", ["R-computed-send", "R-interpolated", "R-computed-const"])
def test_ruby_a_name_computed_at_run_time_is_dynamic(rb, marker):
    hits = rb(marker)
    assert [(r["status"], r["reason"], r.get("dynamic_kind")) for r in hits] == [
        ("DYNAMIC", "ruby_dynamic_call", "computed_name")], hits


@pytest.mark.parametrize("marker", ["N-literal-send", "N-literal-constantize"])
def test_ruby_a_literal_name_is_not_dynamic(rb, marker):
    hits = rb(marker)  # `send(:save)` yields no row of its own; `"Box".constantize` an UNRESOLVED one
    assert all(r["status"] != "DYNAMIC" for r in hits), hits


@pytest.mark.parametrize("marker", ["R-block-call", "R-block-dot-call"])
def test_ruby_a_call_of_the_block_parameter_is_dynamic(rb, marker):
    hits = rb(marker)
    assert [(r["status"], r["reason"], r.get("dynamic_kind")) for r in hits] == [
        ("DYNAMIC", "ruby_block_parameter_call", "parameter")], hits


@pytest.mark.parametrize("marker", ["N-block-shadowed", "N-block-rebound", "N-plain-parameter"])
def test_ruby_a_shadowed_or_rebound_block_or_a_plain_parameter_is_not_dynamic(rb, marker):
    assert all(r["status"] != "DYNAMIC" for r in rb(marker)), rb(marker)


STRUCT_FILES = {
    "Sources/App/Load.swift": (
        "func load(completion: () -> Void) {\n"
        "    completion() // W-param\n"
        "}\n\n"
        "func run() {\n"
        "    let done = { }\n"
        "    done() // N-swift-local\n"
        "}\n"
    ),
    "src/main/scala/A.scala": (
        "object A {\n"
        "  def f(handler: Int => Unit): Unit = {\n"
        "    handler(1) // C-param\n"
        "  }\n"
        "  def g(): Unit = {\n"
        "    val local = (x: Int) => ()\n"
        "    local(2) // N-scala-local\n"
        "  }\n"
        "}\n"
    ),
}


@pytest.fixture(scope="module")
def st(tmp_path_factory):
    calls = (_analyze(tmp_path_factory, "cg121sw", {k: v for k, v in STRUCT_FILES.items() if k.endswith(".swift")},
                      "call_graph_swift.json")
             + _analyze(tmp_path_factory, "cg121sc", {k: v for k, v in STRUCT_FILES.items() if k.endswith(".scala")},
                        "call_graph_scala.json"))
    return lambda marker: _rows(calls, STRUCT_FILES, marker)


@pytest.mark.parametrize("marker,lang", [("W-param", "swift"), ("C-param", "scala")])
def test_swift_and_scala_a_call_of_a_parameter_is_dynamic(st, marker, lang):
    """2026-12-11 (Alamofire's `completion()`): it was "function not in the repository"."""
    assert [(r["status"], r["reason"], r.get("dynamic_kind")) for r in st(marker)] == [
        ("DYNAMIC", f"{lang}_dynamic_call", "parameter")], st(marker)


@pytest.mark.parametrize("marker", ["N-swift-local", "N-scala-local"])
def test_swift_and_scala_a_local_closure_is_not_claimed(st, marker):
    assert all(r["status"] != "DYNAMIC" for r in st(marker)), st(marker)


RUST_FILES = {
    "Cargo.toml": "[package]\nname = \"demo\"\nversion = \"0.1.0\"\nedition = \"2021\"\n",
    "src/lib.rs": (
        "pub fn double(x: i32) -> i32 {\n    x * 2\n}\n\n"
        "fn make() -> fn(i32) -> i32 {\n    double\n}\n\n"
        "pub struct Hook {\n    pub f: fn(i32) -> i32,\n    pub fs: Vec<fn(i32) -> i32>,\n}\n\n"
        "impl Hook {\n"
        "    pub fn run(&self, x: i32) -> i32 {\n"
        "        let a = (self.f)(x); // R-field\n"
        "        let b = self.fs[0](x); // R-element\n"
        "        let c = make()(x); // R-call-result\n"
        "        let d = (|y: i32| y + 1)(x); // N-closure-literal\n"
        "        a + b + c + d + double(x) // N-path\n"
        "    }\n"
        "}\n"
    ),
}


@pytest.fixture(scope="module")
def rs(tmp_path_factory):
    calls = _analyze(tmp_path_factory, "cg121rs", RUST_FILES, "call_graph_rust.json")
    return lambda marker: _rows(calls, RUST_FILES, marker)


@pytest.mark.parametrize("marker,kind", [("R-field", "field"), ("R-element", "container"), ("R-call-result", "call_result")])
def test_rust_a_call_of_a_value_is_dynamic(rs, marker, kind):
    hits = [r for r in rs(marker) if r["status"] == "DYNAMIC"]
    assert [(r["reason"], r.get("dynamic_kind")) for r in hits] == [(f"rust_{kind}_value_call", kind)], rs(marker)


def test_rust_a_closure_literal_or_a_path_is_not_dynamic(rs):
    assert all(r["status"] != "DYNAMIC" for r in rs("N-closure-literal") + rs("N-path")), rs("N-path")


CS_FILES = {
    "Demo.csproj":
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
        "</PropertyGroup></Project>\n",
    "Switch.cs": (
        "using System;\n\n"
        "namespace Demo;\n\n"
        "public class Switch\n{\n"
        "    public event EventHandler? Changed;\n"
        "    private readonly Func<int, int> _map;\n\n"
        "    public Switch(Func<int, int> map) { _map = map; }\n\n"
        "    static int Twice(int x) { return x * 2; }\n\n"
        "    public int Run(Action act, Func<int> make)\n    {\n"
        "        act(); // C-parameter\n"
        "        make.Invoke(); // C-parameter-invoke\n"
        "        Changed?.Invoke(this, EventArgs.Empty); // C-event\n"
        "        Func<int, int> mine = Twice;\n"
        "        mine(1); // N-local-delegate\n"
        "        return _map(1); // C-field\n"
        "    }\n"
        "}\n"
    ),
}


@pytest.fixture(scope="module")
def cs(tmp_path_factory):
    calls = _analyze(tmp_path_factory, "cg121cs", CS_FILES, "call_graph_csharp.json")
    return lambda marker: _rows(calls, CS_FILES, marker)


@pytest.mark.parametrize("marker,kind", [
    ("C-parameter", "parameter"), ("C-parameter-invoke", "parameter"), ("C-event", "field"), ("C-field", "field"),
])
def test_csharp_a_delegate_held_by_a_parameter_field_or_event_is_dynamic(cs, marker, kind):
    hits = [r for r in cs(marker) if r["status"] == "DYNAMIC"]
    assert [(r["reason"], r.get("dynamic_kind")) for r in hits] == [("csharp_dynamic_call", kind)], cs(marker)


def test_csharp_a_local_delegate_is_not_dynamic(cs):
    hits = cs("N-local-delegate")
    assert hits and all(r["status"] != "DYNAMIC" for r in hits), hits
