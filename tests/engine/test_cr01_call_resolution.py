# SPDX-License-Identifier: AGPL-3.0-only
"""CALL-RESOLUTION-01: call-graph fidelity patches (0058+). Each test pins a recovered call AND the
conservative behaviour next to it (ambiguity kept, no edge without structural evidence), so a later change
cannot trade precision for recall silently."""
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


def _analyze(tmp_path, files, name):
    from services.analyzer import run_pviz_analyzer

    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp_path / f"work-{name}"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    res = run_pviz_analyzer(repo_path=str(root), job_id=f"cr01-{name}")
    return json.loads(Path(res.standard_json).read_text()), work


def _rows(work, rel):
    p = next(work.rglob(rel))
    return json.loads(p.read_text())["calls"]


def _ruby_bundle(work):
    return json.loads(next(work.rglob("bundle.json")).read_text())


def _at(rows, file, line):
    hits = [r for r in rows if r.get("caller_file") == file and r.get("line") == line]
    assert hits, f"no call row at {file}:{line}"
    return hits[0]


def _line(files, file, marker):
    return next(i for i, ln in enumerate(files[file].splitlines(), 1) if marker in ln)


# ------------------------------------------------------------------------------ 0058 (TS/JS arity)

TS_ARITY = {
    "src/a.ts": "export function opt(a: string, b?: number): void {}\n"
                "export function dflt(a: string, b: string = ''): void {}\n"
                "export function rest(...xs: number[]): void {}\n"
                "export function withThis(this: void, a: number): void {}\n"
                "function run(): void {\n"
                "  opt('x') // C-opt\n"
                "  dflt('x') // C-dflt\n"
                "  rest() // C-rest0\n"
                "  rest(1, 2, 3) // C-rest3\n"
                "  withThis(1) // C-this\n"
                "}\n"
                "class K {\n"
                "  m(a: number, b = 2): number { return a + b }\n"
                "  static m(): number { return 0 }\n"
                "  go(): number { return this.m(1) } // C-member\n"
                "}\n",
    "src/b.ts": "import { opt } from './a'\nexport function use(): void { opt('y') } // C-import\n",
    "lib/c.js": "function three(a, b, c) { return a }\n"
                "function none() { return 1 }\n"
                "function redecl(a) { return 1 }\n"
                "function redecl(a, b) { return 2 }\n"
                "function main() {\n"
                "  three(1) // C-fewer\n"
                "  none(1) // C-more\n"
                "  redecl(1, 2, 3) // C-redecl\n"
                "}\n"
                "module.exports = { main }\n",
}


def test_ts_js_calls_bind_by_name_not_arity(tmp_path):
    """0058: optional / defaulted / rest parameters accept fewer arguments; a JS call with fewer or more
    arguments than declared still binds the one declaration in scope; a redeclared JS function is one
    symbol. Before 0058 each of these was AMBIGUOUS `ts_js_overload_ambiguous_*` with no candidates."""
    _, work = _analyze(tmp_path, TS_ARITY, "tsarity")
    rows = _rows(work, "call_graph_ts_js.json")
    expect = {
        ("src/a.ts", "C-opt"): "src/a.ts#opt",
        ("src/a.ts", "C-dflt"): "src/a.ts#dflt",
        ("src/a.ts", "C-rest0"): "src/a.ts#rest",
        ("src/a.ts", "C-rest3"): "src/a.ts#rest",
        ("src/a.ts", "C-this"): "src/a.ts#withThis",
        ("src/b.ts", "C-import"): "src/a.ts#opt",
        ("lib/c.js", "C-fewer"): "lib/c.js#three",
        ("lib/c.js", "C-more"): "lib/c.js#none",
        ("lib/c.js", "C-redecl"): "lib/c.js#redecl",
    }
    for (f, marker), target in expect.items():
        r = _at(rows, f, _line(TS_ARITY, f, marker))
        assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", target), (marker, r)
    # instance call: the instance member (defaulted second parameter), never the static one of the same name
    r = _at(rows, "src/a.ts", _line(TS_ARITY, "src/a.ts", "C-member"))
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == "src/a.ts#K.m", r



# ------------------------------------------------------------------------------ 0059 (Ruby constant receivers)

RUBY_CONST = {
    "config/initializers/console.rb": "module Rails\n  module ConsoleMethods\n    def admin\n      1\n    end\n  end\nend\n",
    "lib/tool.rb": "module Tool\n  def self.run\n    2\n  end\nend\n",
    "app/models/base.rb": "class Base\nend\n",
    "app/models/item.rb": "class Item < Base\n  LIMIT = 5\n  def label\n    'x'\n  end\nend\n",
    "app/jobs/job.rb": "class Job\n"
                       "  def perform\n"
                       "    Rails.cache\n"
                       "    Item::LIMIT.times\n"
                       "    Tool.run\n"
                       "    Item.where\n"
                       "  end\n"
                       "end\n",
}


def test_ruby_constant_receiver_edges_need_a_declaration_that_can_supply_behaviour(tmp_path):
    """0059: `Rails.cache` (Rails reopened in the repository only as a namespace wrapper) and `Item::LIMIT.times`
    (a value constant) got a class-constant edge to the wrapper / declaring file; they are UNRESOLVED with an
    explicit reason now. A module that owns the singleton method (`Tool.run`) and a class (`Item.where`,
    inherited behaviour) keep their edges."""
    _, work = _analyze(tmp_path, RUBY_CONST, "rbconst")
    rows = [r for r in _rows(work, "call_graph_ruby.json") if r.get("caller_file") == "app/jobs/job.rb"]
    by_recv = {}
    for r in rows:
        recv = r.get("receiver") or (r.get("reason", "").split(":", 1)[1].rpartition(".")[0]
                                     if "constant_receiver_exact:" in r.get("reason", "") else None)
        by_recv.setdefault(recv, []).append(r)
    rails = by_recv["Rails"]
    assert [(r["status"], r["reason"]) for r in rails] == [("UNRESOLVED", "ruby_constant_receiver_namespace_only_module")]
    assert rails[0]["callee_name"] == "cache" and not rails[0].get("callee_symbol")
    limit = by_recv["Item::LIMIT"]
    assert [(r["status"], r["reason"]) for r in limit] == [("UNRESOLVED", "ruby_call_on_constant_value")]
    resolved = {r["callee_symbol"] for r in rows if r["status"] == "RESOLVED_INTERNAL"}
    assert resolved == {"lib/tool.rb#Tool.run", "app/models/item.rb#Item"}, resolved
    assert not any(r.get("callee_file") == "config/initializers/console.rb" for r in rows)
    # 0071: the file graph follows the same rule (no dependency on the wrapper file)
    edges = [e for e in _ruby_bundle(work)["edges"] if e.get("src") == "app/jobs/job.rb" and e.get("kind") == "call"]
    assert {e["dst"] for e in edges} == {"lib/tool.rb", "app/models/item.rb"}, edges


RUBY_TOPLEVEL = {
    "Rakefile": "def source_version\n  '1.0'\nend\n\n"
                "def prev_version\n  source_version.to_s # T-from-def\nend\n\n"
                "task :release do\n  prev_version # T-from-script\nend\n",
    "lib/tool.rb": "class Tool\n  def run\n    source_version # N-from-class\n  end\nend\n",
}


def test_ruby_a_top_level_def_calls_a_top_level_def_of_its_file(tmp_path):
    """2026-12-11: a receiverless call from a top-level def resolves to the same file's top-level def, as from script scope
    (PVIZ-180); from inside a class the class's own chain comes first, so it is not taken."""
    _, work = _analyze(tmp_path, RUBY_TOPLEVEL, "rbtop")
    rows = _rows(work, "call_graph_ruby.json")

    def at(rel, marker, callee):
        line = next(i for i, ln in enumerate(RUBY_TOPLEVEL[rel].splitlines(), 1) if marker in ln)
        return [r for r in rows if r.get("caller_file") == rel and r.get("line") == line
                and str(r.get("callee_name") or "").rsplit("#", 1)[-1] == callee]

    for marker, callee in (("T-from-def", "source_version"), ("T-from-script", "prev_version")):
        assert [(r["status"], r["callee_symbol"]) for r in at("Rakefile", marker, callee)] == [
            ("RESOLVED_INTERNAL", f"Rakefile#{callee}")], (marker, rows)
    assert all(r["status"] != "RESOLVED_INTERNAL" for r in at("lib/tool.rb", "N-from-class", "source_version"))


RUBY_CORE = {
    "lib/ext.rb": "class String\n  def shout\n    upcase + '!'\n  end\nend\n",
    "lib/set.rb": "module Mine\n  class Set\n    def add(x)\n      x\n    end\n  end\nend\n",
    "lib/box.rb": (
        "class Box\n"
        "  def strip\n    1\n  end\n\n"
        "  def run(param)\n"
        "    name = 'box'\n"
        "    name.strip # C-literal-local\n"
        "    'x'.upcase # C-literal\n"
        "    name.to_s.downcase # C-chain\n"
        "    opts = Hash.new\n"
        "    opts.merge(a: 1) # C-new\n"
        "    name.shout # R-reopened\n"
        "    name.no_such_core_method # N-not-core\n"
        "    param.strip # N-param\n"
        "    other = param\n"
        "    other.strip # N-untyped-local\n"
        "    mixed = 'a'\n"
        "    mixed = 1\n"
        "    mixed.succ # N-mixed\n"
        "    s = Set.new\n"
        "    s.add(1) # N-repo-set\n"
        "  end\n\n"
        "  def shadow\n"
        "    label = 'box'\n"
        "    [1].each { |label| label.strip } # N-block-shadow\n"
        "  end\n"
        "end\n"
    ),
}


def test_ruby_calls_on_core_values_the_code_shows_are_core_or_a_reopening(tmp_path):
    """2026-12-11 (core pack from rbs 4.2.0): a literal, `Hash.new`, a local every write of which is one, and a chain of core
    calls with one return class each are core values -- Ruby core runs the method (EXTERNAL ruby_core_method_call) unless the
    repository reopens the class (`class String; def shout`: an edge). Parameters, untyped or mixed locals, a block parameter
    shadowing a typed local, a method core does not define, and `Set.new` where the repository declares a `Set` stay open."""
    _, work = _analyze(tmp_path, RUBY_CORE, "rbcore")
    rows = [r for r in _rows(work, "call_graph_ruby.json") if r.get("caller_file") == "lib/box.rb"]

    def at(marker):
        line = next(i for i, ln in enumerate(RUBY_CORE["lib/box.rb"].splitlines(), 1) if marker in ln)
        return [r for r in rows if r.get("line") == line]

    for marker in ("C-literal-local", "C-literal", "C-chain", "C-new"):
        hits = at(marker)  # a chain line has a row per link (`to_s`, `downcase`)
        assert hits and {(r["status"], r["reason"]) for r in hits} == {("EXTERNAL", "ruby_core_method_call")}, (marker, hits)
    assert [(r["status"], r["reason"], r["callee_symbol"]) for r in at("R-reopened")] == [
        ("RESOLVED_INTERNAL", "ruby_core_class_reopened_method_call", "lib/ext.rb#String#shout")], at("R-reopened")
    for marker, callee in (("N-not-core", "no_such_core_method"), ("N-param", "strip"), ("N-untyped-local", "strip"),
                           ("N-mixed", "succ"), ("N-block-shadow", "strip"), ("N-repo-set", "add")):
        hits = [r for r in at(marker) if r.get("callee_name") == callee]
        assert hits and all(r["reason"] not in ("ruby_core_method_call", "ruby_core_class_reopened_method_call") for r in hits), (
            marker, hits)


# ------------------------------------------------------------------------------ 0060 (Kotlin / Rust parameter shadowing)

KT_SHADOW = {
    "src/main/kotlin/com/acme/Util.kt": "package com.acme\n\nfun helper(): Int = 1\n",
    "src/main/kotlin/com/acme/Main.kt": "package com.acme\n\n"
                                        "typealias Thunk = () -> Int\n\n"
                                        "fun shadow(helper: () -> Int): Int = helper() // K-fn\n\n"
                                        "fun aliased(helper: Thunk): Int = helper() // K-alias\n\n"
                                        "fun plain(helper: String): Int = helper() + helper.length // K-plain\n\n"
                                        "fun own(): Int {\n    val helper = helper() // K-init\n    return helper\n}\n",
}
RS_SHADOW = {
    "Cargo.toml": '[package]\nname = "shadow"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub fn helper() -> i32 { 1 }\n\n"
                  "pub fn shadow(helper: impl Fn() -> i32) -> i32 {\n    helper() // R-param\n}\n\n"
                  "pub fn tuple((helper, _n): (fn() -> i32, i32)) -> i32 {\n    helper() // R-pattern\n}\n\n"
                  "pub fn direct(x: i32) -> i32 {\n    helper() + x // R-direct\n}\n",
}


def test_kotlin_function_typed_parameter_call_is_not_the_package_function(tmp_path):
    """0060: `helper()` inside `fun f(helper: () -> Int)` (or a typealias to a function type) invokes the
    parameter (Kotlin's innermost scope wins) and was RESOLVED to the package function `helper` before. A
    non-function-typed parameter does not take part, and a local's own initializer (`val helper = helper()`)
    still calls the function."""
    _, work = _analyze(tmp_path, KT_SHADOW, "ktshadow")
    rows = _rows(work, "call_graph_kotlin.json")
    f = "src/main/kotlin/com/acme/Main.kt"
    for marker in ("K-fn", "K-alias"):
        r = _at(rows, f, _line(KT_SHADOW, f, marker))
        # accuracy overhaul (owner decision 2026-12-10): a function-typed parameter is invoked -- decided at run time
        assert (r["status"], r["reason"], r.get("dynamic_kind")) == (
            "DYNAMIC", "kotlin_local_callable_value_call", "parameter"), (marker, r)
    for marker in ("K-plain", "K-init"):
        r = _at(rows, f, _line(KT_SHADOW, f, marker))
        assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith("Util.kt#com.acme.helper"), (marker, r)


def test_rust_parameter_binding_call_is_not_the_item(tmp_path):
    """0060: in Rust a parameter binding shadows the item of the same name, so `helper()` in
    `fn shadow(helper: impl Fn() -> i32)` calls the closure (was RESOLVED to the fn `helper`)."""
    _, work = _analyze(tmp_path, RS_SHADOW, "rsshadow")
    rows = _rows(work, "call_graph_rust.json")
    for marker in ("R-param", "R-pattern"):
        r = _at(rows, "src/lib.rs", _line(RS_SHADOW, "src/lib.rs", marker))
        assert (r["status"], r["reason"], r.get("dynamic_kind")) == (
            "DYNAMIC", "rust_call_target_is_local_binding", "parameter"), (marker, r)
    r = _at(rows, "src/lib.rs", _line(RS_SHADOW, "src/lib.rs", "R-direct"))
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == "src/lib.rs#helper", r


# ------------------------------------------------------------------------------ 0061 (Java typed receivers)

JAVA_TYPED = {
    "src/main/java/com/acme/Repo.java": "package com.acme;\npublic class Repo {\n  public void save() {}\n}\n",
    "src/main/java/com/acme/Other.java": "package com.acme;\npublic class Other {\n  public void save() {}\n}\n",
    "src/main/java/com/acme/Store.java": "package com.acme;\npublic interface Store {\n  void put();\n"
                                         "  default void flush() {}\n}\n",
    "src/main/java/com/acme/Shape.java": "package com.acme;\npublic class Shape {\n  public int area() { return 0; }\n}\n",
    "src/main/java/com/acme/Square.java": "package com.acme;\npublic class Square extends Shape {\n"
                                          "  @Override public int area() { return 1; }\n}\n",
    "src/main/java/com/acme/Svc.java": "package com.acme;\n"
        "import java.util.List;\n"
        "public class Svc {\n"
        "  private Repo repo;\n"
        "  private Other other;\n"
        "  void a(Repo r) { r.save(); } // J-param\n"
        "  void b() { this.repo.save(); } // J-field\n"
        "  void c(Store s) {\n"
        "    s.put(); // J-abstract\n"
        "    s.flush(); // J-default\n"
        "  }\n"
        "  void d(List<String> xs) { xs.add(\"x\"); } // J-external\n"
        "  void e(Object o) { if (o instanceof Repo other) { other.save(); } } // J-pattern\n"
        "  void f() { for (Repo it = new Repo(); it != null; it = null) { it.save(); } } // J-for\n"
        "  int h(Shape s) { return s.area(); } // J-virtual\n"
        "  class Inner {\n"
        "    void b() {}\n"
        "    void g() { Svc.this.b(); } // J-qthis\n"
        "  }\n"
        "}\n",
}


def test_java_variable_receivers_are_typed_by_their_declaration(tmp_path):
    """0061: `r.save()` / `this.repo.save()` were UNRESOLVED java_unknown_receiver_or_local_variable /
    java_complex_receiver_expression although javaparser_cli reports the declared type. Now: the statically
    bound declaration; an abstract interface method is dynamic dispatch (AMBIGUOUS, declaration as possible
    callee); an external declared type is EXTERNAL. A pattern variable is not mistaken for the same-named field
    of another type, for-init variables are scoped, and `Svc.this.b()` is Svc.b, not the inner class's b."""
    _, work = _analyze(tmp_path, JAVA_TYPED, "javatyped")
    rows = _rows(work, "call_graph_java.json")
    f = "src/main/java/com/acme/Svc.java"

    def at(marker):
        # constructor calls on the same line are records of their own (Phase 4 audit G1)
        return _at([r for r in rows if r.get("callee_name") != "<init>"], f, _line(JAVA_TYPED, f, marker))

    for marker, target in (("J-param", "Repo.save"), ("J-field", "Repo.save"), ("J-for", "Repo.save"),
                           ("J-default", "Store.flush"), ("J-qthis", "Svc.b")):
        r = at(marker)
        assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].split("#")[1].startswith("com.acme." + target), (marker, r)
    # Fork patch 0124 (owner decision 2026-11-11): the DECLARED target is the edge, marked as virtual dispatch
    # at lower confidence; the overrides that may run instead stay listed. (0061 made these AMBIGUOUS, no edge.)
    declared = "java_typed_receiver_declared_method_virtual_dispatch"
    r = at("J-abstract")
    assert (r["status"], r["reason"], r["confidence"]) == ("RESOLVED_INTERNAL", declared, 0.7), r
    assert r["callee_symbol"].split("#")[1].startswith("com.acme.Store.put"), r
    assert at("J-external")["status"] == "EXTERNAL"
    r = at("J-virtual")      # Square overrides Shape.area: the edge is Shape.area, Square.area a possible callee
    assert (r["status"], r["reason"], r["confidence"]) == ("RESOLVED_INTERNAL", declared, 0.7), r
    assert r["callee_symbol"].split("#")[1].split("(")[0] == "com.acme.Shape.area", r
    assert {c.split("#")[1].split("(")[0] for c in r["possible_callee_symbols"]} == {"com.acme.Square.area"}, r
    r = at("J-pattern")
    assert not (r["status"] == "RESOLVED_INTERNAL" and "Other" in (r.get("callee_symbol") or "")), r


# ------------------------------------------------------------------------------ 0062 (C# / PHP possible callees)

CS_AMBIG = {
    "src/App.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                      '</PropertyGroup></Project>\n',
    "src/Repo.cs": "namespace Acme;\npublic class Repo {\n  public void Save(int a) {}\n  public void Save(string a) {}\n}\n",
    "src/Svc.cs": "namespace Acme;\npublic class Svc {\n  public void Run(Repo r, dynamic d) {\n    r.Save(d); // CS-ambig\n  }\n}\n",
}


def test_structural_ambiguous_rows_publish_possible_callees(tmp_path):
    """0062: the bucket analyzer (C#, PHP) wrote AMBIGUOUS candidates under a private `candidates` key, which the
    diagnostics sidecar, the slicer's possible_call hops and dead-code liveness never read; they are
    `possible_callee_symbols` now, like every other language's."""
    _, work = _analyze(tmp_path, CS_AMBIG, "csambig")
    rows = _rows(work, "call_graph_csharp.json")
    amb = [r for r in rows if r["status"] == "AMBIGUOUS"]
    for r in amb:
        assert "candidates" not in r
    with_cands = [r for r in amb if r.get("possible_callee_symbols")]
    if not with_cands:
        pytest.skip("Roslyn bound the call without ambiguity here; the key rename is covered by the unit below")
    assert all(s.startswith("src/Repo.cs#") for r in with_cands for s in r["possible_callee_symbols"])


def test_structural_artifact_row_uses_shared_possible_callee_field():
    import inspect
    import analyzer.structural.artifacts as sa

    src = inspect.getsource(sa)
    assert 'row["possible_callee_symbols"]' in src and 'row["candidates"]' not in src


# ------------------------------------------------------------------------------ 0063 (CommonJS)

CJS = {
    "package.json": '{"name": "cjs", "version": "1.0.0"}\n',
    "lib/models.js": "class Repo {\n  save () { return 1 }\n  static create () { return new Repo() }\n}\n"
                     "function unexported () { return 2 }\n"
                     "module.exports = { Repo }\n",
    "lib/index.js": "module.exports = require('./models')\n",
    "lib/util.js": "function helper () { return 1 }\nfunction formatName (n) { return n }\n"
                   "module.exports = { helper, formatName }\n",
    "lib/single.js": "function run () { return 1 }\nmodule.exports = run\n",
    "lib/opaque.js": "function hidden () { return 1 }\nmodule.exports = makeApi({ hidden })\n",
    "lib/main.js": "const path = require('path')\n"
                   "const { helper } = require('./util');\n"
                   "const util = require('./util');\n"
                   "const fmt = require('./util').formatName;\n"
                   "const { Repo: R } = require('./index');\n"
                   "const run = require('./single');\n"
                   "const models = require('./models');\n"
                   "const opaque = require('./opaque');\n"
                   "function main () {\n"
                   "  helper(); // H-named\n"
                   "  util.formatName('x'); // H-ns\n"
                   "  fmt('x'); // H-member\n"
                   "  R.create(); // H-reexport\n"
                   "  run(); // H-default\n"
                   "  path.join('a', 'b'); // H-external\n"
                   "  models.unexported(); // H-notexported\n"
                   "  opaque.hidden(); // H-opaque\n"
                   "}\n"
                   "module.exports = { main }\n",
}


def test_commonjs_require_bindings_resolve_only_through_proven_exports(tmp_path):
    """0063: `require` bound nothing, so every CommonJS call into the repository was UNRESOLVED. Now a module-scope
    `const` require binding follows the target's module.exports / exports evidence (incl. `module.exports =
    require(..)` re-exports); a member the evidence does not name (`unexported`) or a module whose exports cannot
    be proven (`makeApi(..)`) stays unresolved; an external module is EXTERNAL."""
    _, work = _analyze(tmp_path, CJS, "cjs")
    rows = _rows(work, "call_graph_ts_js.json")
    f = "lib/main.js"

    def at(marker):
        return _at(rows, f, _line(CJS, f, marker))

    for marker, target in (("H-named", "lib/util.js#helper"), ("H-ns", "lib/util.js#formatName"),
                           ("H-member", "lib/util.js#formatName"), ("H-reexport", "lib/models.js#Repo.<static>.create"),
                           ("H-default", "lib/single.js#run")):
        r = at(marker)
        assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", target), (marker, r)
    assert at("H-external")["status"] == "EXTERNAL"
    for marker in ("H-notexported", "H-opaque"):
        assert at(marker)["status"] != "RESOLVED_INTERNAL", marker


# ------------------------------------------------------------------------------ 0064 (TS/JS trailing comments)

NOSEMI = {
    "lib/a.js": "class Repo {\n  save () { return 1 }\n}\n"
                "function main () {\n"
                "  const r = new Repo() // build it\n"
                "  r.save() // N-comment\n"
                "  const s = new Repo()\n"
                "  s.save() /* inline */\n"
                "}\n"
                "module.exports = { main }\n",
}


def test_receiver_binds_survive_trailing_comments_without_semicolons(tmp_path):
    """0064: in semicolon-free code a trailing comment is a child of the expression statement, and the receiver
    binder (which wanted exactly one non-`;` child) skipped the statement: `r.save() // x` after
    `const r = new Repo()` stayed UNRESOLVED."""
    _, work = _analyze(tmp_path, NOSEMI, "nosemi")
    rows = _rows(work, "call_graph_ts_js.json")
    for marker in ("N-comment", "/* inline */"):
        r = _at(rows, "lib/a.js", _line(NOSEMI, "lib/a.js", marker))
        assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "lib/a.js#Repo.save"), (marker, r)


# ------------------------------------------------------------------------------ 0065 (Rust Cargo-target module identity)

RS_BIN = {
    "Cargo.toml": '[package]\nname = "toolkit"\nversion = "0.1.0"\nedition = "2021"\n\n'
                  '[[bin]]\nname = "tool"\npath = "app/main.rs"\n',
    "app/main.rs": "mod util;\nuse crate::util::helper;\n\nfn main() {\n    helper(); // G-crate\n    crate::util::other(); // G-path\n}\n",
    "app/util.rs": "pub fn helper() {}\npub fn other() {}\n",
}


def test_rust_crate_paths_use_the_cargo_target_root(tmp_path):
    """0065: with a `[[bin]] path` target root the parser's directory heuristic named the module
    `toolkit::app::util`, so `crate::util::helper` was not found and was reported EXTERNAL
    (rust_external_crate_import). The call graph uses FolderIndex's Cargo-target module identity now."""
    _, work = _analyze(tmp_path, RS_BIN, "rsbin")
    rows = _rows(work, "call_graph_rust.json")
    for marker, target in (("G-crate", "app/util.rs#helper"), ("G-path", "app/util.rs#other")):
        r = _at(rows, "app/main.rs", _line(RS_BIN, "app/main.rs", marker))
        assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", target), (marker, r)


# ------------------------------------------------------------------------------ 0066 (default / global externals)

JS_GLOBALS = {
    "lib/g.js": "function main (xs) {\n"
                "  Array.isArray(xs) // J-obj\n"
                "  setImmediate(() => 1) // J-fn\n"
                "  const JSON = { parse () { return 1 } }\n"
                "  JSON.parse('1') // J-shadow\n"
                "}\nmodule.exports = { main }\n",
}
KT_STDLIB = {
    "src/main/kotlin/com/acme/A.kt": "package com.acme\n\nimport kotlin.test.*\n\n"
                                     "fun a(): Int {\n    val xs = listOf(1, 2) // K-std\n"
                                     "    assertTrue(xs.isNotEmpty()) // K-test\n    return mine() // K-own\n}\n\n"
                                     "fun mine(): Int = 1\n",
    "src/main/kotlin/com/acme/B.kt": "package com.acme\n\nfun emptyList(): List<Int> = listOf()\n\n"
                                     "fun b(): List<Int> = emptyList() // K-internal\n",
}


def test_unbound_language_default_calls_are_external(tmp_path):
    """0066: calls of JavaScript / Node.js globals and of Kotlin default-import (and wildcard-imported
    kotlin.test) top-level functions were UNRESOLVED; with no binding / internal callable of that name they
    cannot reach repository code and are EXTERNAL. A local / internal declaration of the name wins."""
    _, work = _analyze(tmp_path, JS_GLOBALS, "jsglobals")
    rows = _rows(work, "call_graph_ts_js.json")
    f = "lib/g.js"
    assert _at(rows, f, _line(JS_GLOBALS, f, "J-obj"))["reason"] == "ts_js_global_object_member_call"
    assert _at(rows, f, _line(JS_GLOBALS, f, "J-fn"))["reason"] == "ts_js_global_builtin_call"
    assert _at(rows, f, _line(JS_GLOBALS, f, "J-shadow"))["status"] != "EXTERNAL"

    _, work = _analyze(tmp_path, KT_STDLIB, "ktstdlib")
    rows = _rows(work, "call_graph_kotlin.json")
    a, b = "src/main/kotlin/com/acme/A.kt", "src/main/kotlin/com/acme/B.kt"
    for marker in ("K-std", "K-test"):
        r = _at(rows, a, _line(KT_STDLIB, a, marker))
        assert (r["status"], r["reason"]) == ("EXTERNAL", "kotlin_stdlib_top_level_function_call"), (marker, r)
    assert _at(rows, a, _line(KT_STDLIB, a, "K-own"))["status"] == "RESOLVED_INTERNAL"
    assert _at(rows, b, _line(KT_STDLIB, b, "K-internal"))["status"] == "RESOLVED_INTERNAL"


# ------------------------------------------------------------------------------ 0068 (slicer: bundle-sample fallback key)

def test_slicer_possible_call_hops_from_bundle_samples_without_sidecar(tmp_path):
    """0068: without the diagnostics sidecar, the slicer's AppIndex falls back to the bundle's
    `call_graph.diagnostics.<status>_sample` rows but read `<status>_samples`, so every possible_call hop was
    lost. The AMBIGUOUS C# row (possible callees since 0062) must give a possible_out hop from the sample."""
    bundle, work = _analyze(tmp_path, CS_AMBIG, "slicerfallback")
    std = next(work.rglob("bundle.json"))
    sample = bundle["call_graph"].get("diagnostics", {}).get("ambiguous") or []
    if not any(r.get("possible_callee_symbols") for r in sample):
        pytest.skip("no ambiguous sample row with possible callees in this bundle")
    for side in std.parent.glob("*.call_diagnostics.json"):
        side.unlink()
    sys.path.insert(0, "/app/pviz_engine/slicer")
    try:
        from pviz_slicer.loader import load_bundle
        from pviz_slicer.tools.framework_app import AppIndex
        app = AppIndex(load_bundle(std))
    finally:
        sys.path.remove("/app/pviz_engine/slicer")
    assert app.call_diag_source["rows_source"] == "bundle_sample"
    assert any(c.startswith("src/Repo.cs#") for hops in app.possible_out.values() for c, _ln in hops), app.possible_out


# ------------------------------------------------------------------------------ 0072 (Rust function-local `use` aliases)

RS_ALIAS = {
    "Cargo.toml": '[package]\nname = "aliases"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod seps;\n\n"
                  "pub fn context() -> seps::ContextSep {\n    use crate::seps::ContextSep as Sep;\n    Sep::new() // A-ctx\n}\n\n"
                  "pub fn field() -> seps::FieldSep {\n    use crate::seps::FieldSep as Sep;\n    Sep::new() // A-field\n}\n",
    "src/seps.rs": "pub struct ContextSep;\nimpl ContextSep {\n    pub fn new() -> Self { ContextSep }\n}\n"
                   "pub struct FieldSep;\nimpl FieldSep {\n    pub fn new() -> Self { FieldSep }\n}\n",
}


def test_rust_function_local_use_aliases_stay_in_their_function(tmp_path):
    """0072: `use crate::x::A as Sep;` inside one function and `use crate::x::B as Sep;` inside another went into
    one flat per-file alias table (last one wins), so `Sep::new()` in the first function resolved to B::new (found
    by the CR01 blind delta audit in ripgrep's flags/defs.rs). Function-local aliases are visible only in their
    function now."""
    _, work = _analyze(tmp_path, RS_ALIAS, "rsalias")
    rows = _rows(work, "call_graph_rust.json")
    for marker, target in (("A-ctx", "src/seps.rs#ContextSep.new"), ("A-field", "src/seps.rs#FieldSep.new")):
        r = _at(rows, "src/lib.rs", _line(RS_ALIAS, "src/lib.rs", marker))
        assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", target), (marker, r)
