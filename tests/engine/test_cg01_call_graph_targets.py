# SPDX-License-Identifier: AGPL-3.0-only
"""CALLGRAPH-01: classification and resolution patches (0099+) driven by the CALLGRAPH-TARGETS-01 corpus. Each test pins the
change AND the conservative behaviour next to it (a name the repository defines is never reclassified)."""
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
    res = run_pviz_analyzer(repo_path=str(root), job_id=f"cg01-{name}")
    return json.loads(Path(res.standard_json).read_text()), work


def _rows(work, rel):
    p = next(work.rglob(rel))
    return json.loads(p.read_text())["calls"]


def _at(rows, file, line, name):
    hits = [r for r in rows if r.get("caller_file") == file and r.get("line") == line
            and (r.get("callee_name") == name or str(r.get("callee_text") or "").split("(")[0].endswith(name))]
    assert hits, f"no call row {name} at {file}:{line}: {[r for r in rows if r.get('line') == line]}"
    return hits[0]


def _line(files, file, marker):
    return next(i for i, ln in enumerate(files[file].splitlines(), 1) if marker in ln)


# ------------------------------------------------------------------------------ 0099 (Rust prelude names)

RS = {
    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub fn helper() -> u32 { 1 }\n\n"
                  "pub fn wrap(x: u32) -> Option<u32> {\n    Some(x)\n}\n\n"
                  "pub fn check(x: u32) -> Result<u32, String> {\n    if x > 0 { Ok(x) } else { Err(String::new()) }\n}\n\n"
                  "pub fn release(v: Vec<u32>) {\n    drop(v);\n}\n\n"
                  "pub fn own() -> u32 {\n    helper()\n}\n",
}


def test_rust_prelude_names_are_external_and_repository_functions_are_not(tmp_path):
    _, work = _analyze(tmp_path, RS, "rs-prelude")
    rows = _rows(work, "call_graph_rust.json")
    for marker, name in (("Some(x)", "Some"), ("Ok(x)", "Ok"), ("Err(String", "Err"), ("drop(v)", "drop")):
        r = _at(rows, "src/lib.rs", _line(RS, "src/lib.rs", marker), name)
        assert (r["status"], r["reason"]) == ("EXTERNAL", "rust_std_prelude_item"), (marker, r)
    r = _at(rows, "src/lib.rs", _line(RS, "src/lib.rs", "    helper()"), "helper")
    assert r["status"] == "RESOLVED_INTERNAL", r


def test_rust_repository_function_named_like_a_prelude_item_still_resolves(tmp_path):
    files = {
        "Cargo.toml": RS["Cargo.toml"],
        "src/lib.rs": "pub fn drop(x: u32) -> u32 { x }\n\npub fn run() -> u32 {\n    drop(3)\n}\n",
    }
    _, work = _analyze(tmp_path, files, "rs-shadow")
    r = _at(_rows(work, "call_graph_rust.json"), "src/lib.rs", _line(files, "src/lib.rs", "    drop(3)"), "drop")
    assert r["status"] == "RESOLVED_INTERNAL", r


# ------------------------------------------------------------------------------ 0100 (Go predeclared type conversions)

GO = {
    "go.mod": "module example.com/demo\n\ngo 1.21\n",
    "main.go": "package main\n\nfunc helper(x int) int { return x }\n\n"
               "func run(b []byte, n int) (string, int64) {\n"
               "\ts := string(b)\n"
               "\tv := int64(n)\n"
               "\t_ = helper(n)\n"
               "\treturn s, v\n}\n\nfunc main() { run(nil, 1) }\n",
}


def test_go_predeclared_type_conversions_are_external_and_package_functions_resolve(tmp_path):
    _, work = _analyze(tmp_path, GO, "go-conv")
    rows = _rows(work, "call_graph_go.json")
    for marker, name in (("string(b)", "string"), ("int64(n)", "int64")):
        r = _at(rows, "main.go", _line(GO, "main.go", marker), name)
        assert (r["status"], r["reason"]) == ("EXTERNAL", "go_builtin_type_conversion"), (marker, r)
    r = _at(rows, "main.go", _line(GO, "main.go", "helper(n)"), "helper")
    assert r["status"] == "RESOLVED_INTERNAL", r


def test_go_package_function_named_like_a_predeclared_type_still_resolves(tmp_path):
    files = {"go.mod": GO["go.mod"],
             "main.go": "package main\n\nfunc string(x int) int { return x }\n\nfunc main() {\n\t_ = string(2)\n}\n"}
    _, work = _analyze(tmp_path, files, "go-shadow")
    r = _at(_rows(work, "call_graph_go.json"), "main.go", _line(files, "main.go", "string(2)"), "string")
    assert r["status"] == "RESOLVED_INTERNAL", r


# ------------------------------------------------------------------------------ 0101 (Python builtin container methods)

PY = {
    "app.py": "class Bag:\n    def append(self, x):\n        return x\n\n\n"
              "def collect(parts, **opts):\n"
              "    out = []\n"
              "    out.append(1)\n"
              "    label = \", \".join(parts)\n"
              "    opts.get('k')\n"
              "    return out, label\n\n\n"
              "def rebound():\n"
              "    box = []\n"
              "    box = Bag()\n"
              "    box.append(2)\n\n\n"
              "def param_named(items):\n"
              "    items.append(3)\n\n\n"
              "def user_class():\n"
              "    bag = Bag()\n"
              "    bag.append(4)\n\n\n"
              "def looped(rows):\n"
              "    acc = []\n"
              "    for acc in rows:\n"
              "        acc.append(5)\n",
}


def test_python_builtin_container_and_literal_methods_are_external(tmp_path):
    _, work = _analyze(tmp_path, PY, "py-builtin")
    rows = _rows(work, "call_graph_python.json")
    for marker, name, reason in (("out.append(1)", "append", "python_builtin_container_method_call"),
                                 ("opts.get('k')", "get", "python_builtin_container_method_call"),
                                 ('", ".join(parts)', "join", "python_builtin_literal_method_call")):
        r = _at(rows, "app.py", _line(PY, "app.py", marker), name)
        assert (r["status"], r["reason"]) == ("EXTERNAL", reason), (marker, r)


def test_python_names_not_provably_builtin_are_left_alone(tmp_path):
    _, work = _analyze(tmp_path, PY, "py-builtin-neg")
    rows = _rows(work, "call_graph_python.json")
    for marker in ("box.append(2)", "items.append(3)", "acc.append(5)"):
        r = _at(rows, "app.py", _line(PY, "app.py", marker), "append")
        assert r["reason"] not in ("python_builtin_container_method_call", "python_builtin_literal_method_call"), (marker, r)
    r = _at(rows, "app.py", _line(PY, "app.py", "bag.append(4)"), "append")
    assert r["status"] == "RESOLVED_INTERNAL", r


# ------------------------------------------------------------------------------ 0102 (Java external static wildcard imports)

JV = "src/main/java/com/acme/"
JAVA = {
    JV + "Util.java": "package com.acme;\n\npublic class Util {\n    public static int helper() { return 1; }\n}\n",
    JV + "Checks.java": "package com.acme;\n\nimport static org.junit.Assert.*;\n\n"
                        "public class Checks {\n    int own() { return 1; }\n"
                        "    void run() {\n        assertEquals(1, 1);\n        own();\n    }\n}\n",
    JV + "Mixed.java": "package com.acme;\n\nimport static com.acme.Util.*;\nimport static org.junit.Assert.*;\n\n"
                       "public class Mixed {\n    void run() {\n        helper();\n        assertTrue(true);\n    }\n}\n",
}


def test_java_call_under_external_static_wildcard_is_external_and_own_methods_resolve(tmp_path):
    _, work = _analyze(tmp_path, JAVA, "java-wild")
    rows = _rows(work, "call_graph_java.json")
    r = _at(rows, JV + "Checks.java", _line(JAVA, JV + "Checks.java", "assertEquals(1, 1)"), "assertEquals")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "java_external_static_wildcard_import_call"), r
    r = _at(rows, JV + "Checks.java", _line(JAVA, JV + "Checks.java", "own();"), "own")
    assert r["status"] == "RESOLVED_INTERNAL", r


def test_java_internal_static_wildcard_keeps_the_call_unresolved(tmp_path):
    _, work = _analyze(tmp_path, JAVA, "java-wild-mixed")
    rows = _rows(work, "call_graph_java.json")
    for marker, name in (("helper();", "helper"), ("assertTrue(true)", "assertTrue")):
        r = _at(rows, JV + "Mixed.java", _line(JAVA, JV + "Mixed.java", marker), name)
        assert r["reason"] != "java_external_static_wildcard_import_call", (marker, r)


# ------------------------------------------------------------------------------ 0103 (PHP/C# methods of an external base)

PHP = {
    "src/Unit.php": "<?php\nnamespace App;\n\nuse PHPUnit\\Framework\\TestCase;\n\n"
                    "class UnitTest extends TestCase\n{\n"
                    "    public function ownHelper(): int\n    {\n        return 1;\n    }\n\n"
                    "    public function testIt(): void\n    {\n        $this->assertSame(1, 1);\n"
                    "        $this->ownHelper();\n        $this->notAnywhere();\n    }\n}\n",
    "src/Magic.php": "<?php\nnamespace App;\n\nuse Vendor\\Base;\n\n"
                     "class Magic extends Base\n{\n    public function __call($name, $args)\n    {\n        return null;\n    }\n\n"
                     "    public function run(): void\n    {\n        $this->dynamicThing();\n    }\n}\n",
}


def test_php_method_only_an_external_base_can_declare_is_external(tmp_path):
    _, work = _analyze(tmp_path, PHP, "php-ext-base")
    rows = _rows(work, "call_graph_php.json")
    r = _at(rows, "src/Unit.php", _line(PHP, "src/Unit.php", "assertSame(1, 1)"), "assertSame")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "php_method_of_external_base"), r
    r = _at(rows, "src/Unit.php", _line(PHP, "src/Unit.php", "ownHelper();"), "ownHelper")
    assert r["status"] == "RESOLVED_INTERNAL", r


def test_php_class_with_magic_call_keeps_unknown_methods_unresolved(tmp_path):
    _, work = _analyze(tmp_path, PHP, "php-magic")
    rows = _rows(work, "call_graph_php.json")
    r = _at(rows, "src/Magic.php", _line(PHP, "src/Magic.php", "dynamicThing()"), "dynamicThing")
    assert r["status"] == "UNRESOLVED", r


# ------------------------------------------------------------------------------ 0104 (Rust: method name declared nowhere)

RS2 = {
    "Cargo.toml": RS["Cargo.toml"],
    "src/lib.rs": "pub struct Foo;\n\nimpl Foo {\n    pub fn frobnicate(&self) -> u32 { 1 }\n}\n\n"
                  "pub fn make() -> Option<Foo> { Some(Foo) }\n\n"
                  "pub fn run(items: Vec<u32>) -> u32 {\n"
                  "    let first = make().unwrap();\n"
                  "    first.frobnicate();\n"
                  "    make().frobnicate();\n"
                  "    items.len() as u32\n}\n",
}


def test_rust_method_named_nowhere_in_the_repository_is_external_but_declared_names_are_not(tmp_path):
    _, work = _analyze(tmp_path, RS2, "rs-undeclared")
    rows = _rows(work, "call_graph_rust.json")
    r = _at(rows, "src/lib.rs", _line(RS2, "src/lib.rs", "make().unwrap()"), "unwrap")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "rust_method_not_declared_in_repository"), r
    r = _at(rows, "src/lib.rs", _line(RS2, "src/lib.rs", "make().frobnicate()"), "frobnicate")
    assert r["reason"] != "rust_method_not_declared_in_repository", r


# ------------------------------------------------------------------------------ 0105 (Kotlin: method name declared nowhere)

KT = "src/main/kotlin/com/acme/"
KOTLIN = {
    KT + "Util.kt": "package com.acme\n\nclass Foo\n\nfun Foo.frob(): Int = 1\n\nfun make(): Foo = Foo()\n",
    KT + "Use.kt": "package com.acme\n\nfun run(): Int {\n    val a = listOf(1, 2).let { it.size }\n"
                    "    val b = listOf(Foo()).frob()\n    return a\n}\n",
}


def test_kotlin_qualified_call_named_nowhere_in_the_repository_is_external(tmp_path, monkeypatch):
    monkeypatch.setenv("PVIZ_KOTLIN_SEMANTIC", "off")
    _, work = _analyze(tmp_path, KOTLIN, "kt-undeclared")
    rows = _rows(work, "call_graph_kotlin.json")
    r = _at(rows, KT + "Use.kt", _line(KOTLIN, KT + "Use.kt", "listOf(1, 2).let"), "let")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "kotlin_method_not_declared_in_repository"), r
    r = _at(rows, KT + "Use.kt", _line(KOTLIN, KT + "Use.kt", "listOf(Foo()).frob()"), "frob")
    assert r["reason"] != "kotlin_method_not_declared_in_repository", r


# ------------------------------------------------------------------------------ 0106 (Python: attribute name declared nowhere)

PY2 = {
    "app.py": "class Widget:\n    def frob(self):\n        return 1\n\n\n"
              "def use(thing, other):\n"
              "    thing.zzz_not_declared()\n"
              "    other.frob()\n",
}
PY2_DYNAMIC = {
    "app.py": PY2["app.py"],
    "dyn.py": "class Proxy:\n    def __getattr__(self, name):\n        return name\n",
}


def test_python_attribute_declared_nowhere_in_the_repository_is_external(tmp_path):
    _, work = _analyze(tmp_path, PY2, "py-undeclared")
    rows = _rows(work, "call_graph_python.json")
    r = _at(rows, "app.py", _line(PY2, "app.py", "thing.zzz_not_declared()"), "zzz_not_declared")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "python_attribute_not_declared_in_repository"), r
    r = _at(rows, "app.py", _line(PY2, "app.py", "other.frob()"), "frob")
    assert r["reason"] != "python_attribute_not_declared_in_repository", r


def test_python_repository_with_dynamic_attributes_keeps_unknown_receivers_unresolved(tmp_path):
    _, work = _analyze(tmp_path, PY2_DYNAMIC, "py-dynamic")
    rows = _rows(work, "call_graph_python.json")
    r = _at(rows, "app.py", _line(PY2_DYNAMIC, "app.py", "thing.zzz_not_declared()"), "zzz_not_declared")
    assert r["reason"] != "python_attribute_not_declared_in_repository", r


# ------------------------------------------------------------------------------ 0107 (Ruby: core/stdlib constant receivers)

RB = {
    "lib/app.rb": "module App\n  class Store\n    def self.build\n      new\n    end\n  end\n\n"
                  "  class Runner\n    def go\n      File.expand_path('x')\n      Store.build\n    end\n  end\nend\n",
}


def test_ruby_core_constant_receiver_is_external_and_repository_constants_are_not(tmp_path):
    _, work = _analyze(tmp_path, RB, "rb-const")
    rows = [r for r in _rows(work, "call_graph_ruby.json") if r.get("caller_file") == "lib/app.rb"]
    ext = [r for r in rows if r.get("callee_name") == "expand_path"]
    assert ext and all((r["status"], r["reason"]) == ("EXTERNAL", "ruby_constant_receiver_not_declared_in_repository")
                       for r in ext), rows
    own = [r for r in rows if r.get("callee_name") == "build"]
    assert all(r["reason"] != "ruby_constant_receiver_not_declared_in_repository" for r in own), own


# ------------------------------------------------------------------------------ 0108 (TS/JS: property name declared nowhere)

JS_NAMES = {
    "lib/a.js": "const cfg = { run () { return 1 }, stop: function () { return 2 } }\n"
                "function go (items, svc, other) {\n"
                "  items.push(1) // T-ext\n"
                "  svc.run() // T-method\n"
                "  other.stop() // T-pair\n"
                "  return cfg\n}\n"
                "module.exports = { go }\n",
}


def test_js_property_name_declared_nowhere_is_external_but_object_literal_names_are_not(tmp_path):
    _, work = _analyze(tmp_path, JS_NAMES, "js-names")
    rows = _rows(work, "call_graph_ts_js.json")
    f = "lib/a.js"
    r = _at(rows, f, _line(JS_NAMES, f, "T-ext"), "push")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_method_not_declared_in_repository"), r
    for marker, callee in (("T-method", "run"), ("T-pair", "stop")):
        r = _at(rows, f, _line(JS_NAMES, f, marker), callee)
        assert r["status"] != "EXTERNAL", (marker, r)


def test_js_repository_creating_properties_under_computed_names_keeps_unknown_receivers_unresolved(tmp_path):
    files = dict(JS_NAMES)
    files["lib/b.js"] = "const t = {}\nconst k = process.env.K\nt[k] = function () { return 1 }\nmodule.exports = t\n"
    _, work = _analyze(tmp_path, files, "js-names-dyn")
    rows = _rows(work, "call_graph_ts_js.json")
    f = "lib/a.js"
    r = _at(rows, f, _line(files, f, "T-ext"), "push")
    assert r["reason"] != "ts_js_method_not_declared_in_repository", r


def test_js_data_writes_under_computed_names_do_not_disable_the_rule(tmp_path):
    files = dict(JS_NAMES)
    files["lib/b.js"] = ("function fill (list, table, k) {\n  list[0] = 1\n  list[list.length - 1] = 2\n"
                         "  table[k] = { n: 1 }\n  return { [k]: 1 }\n}\nmodule.exports = { fill }\n")
    _, work = _analyze(tmp_path, files, "js-names-data")
    rows = _rows(work, "call_graph_ts_js.json")
    f = "lib/a.js"
    r = _at(rows, f, _line(files, f, "T-ext"), "push")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_method_not_declared_in_repository"), r


def test_ts_interface_and_parameter_property_names_are_declared(tmp_path):
    files = {
        "src/a.ts": "interface Sink { flush (): void }\n"
                    "class Box { constructor (private readonly emit: () => void) {} }\n"
                    "export function go (items: any, sink: any, box: any): void {\n"
                    "  items.push(1) // T-ext\n"
                    "  sink.flush() // T-iface\n"
                    "  box.emit() // T-param\n}\n",
    }
    _, work = _analyze(tmp_path, files, "ts-names")
    rows = _rows(work, "call_graph_ts_js.json")
    f = "src/a.ts"
    assert _at(rows, f, _line(files, f, "T-ext"), "push")["reason"] == "ts_js_method_not_declared_in_repository"
    for marker, callee in (("T-iface", "flush"), ("T-param", "emit")):
        assert _at(rows, f, _line(files, f, marker), callee)["status"] != "EXTERNAL", marker


def test_js_computed_method_keys_symbol_literal_and_constant(tmp_path):
    files = {
        "lib/c.js": "const GET = 'get'\nconst HIDDEN = Symbol('hidden')\n"
                    "class Box {\n  [GET] () { return 1 }\n  [HIDDEN] () { return 2 }\n  [Symbol.iterator] () { return [] }\n"
                    "  ['put'] () { return 3 }\n}\n"
                    "function go (items, box, other) {\n"
                    "  items.push(1) // T-ext\n"
                    "  box.get() // T-const\n"
                    "  other.put() // T-lit\n}\n"
                    "module.exports = { Box, go }\n",
    }
    _, work = _analyze(tmp_path, files, "js-names-computed")
    rows = _rows(work, "call_graph_ts_js.json")
    f = "lib/c.js"
    assert _at(rows, f, _line(files, f, "T-ext"), "push")["reason"] == "ts_js_method_not_declared_in_repository"
    for marker, callee in (("T-const", "get"), ("T-lit", "put")):
        assert _at(rows, f, _line(files, f, marker), callee)["status"] != "EXTERNAL", marker


# ------------------------------------------------------------------------------ 0109 / 0110 (C#)

CS_PROPS = {
    "Directory.Build.props": "<Project><PropertyGroup><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>\n",
    "src/App/App.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                          "</PropertyGroup></Project>\n",
    "src/App/Calc.cs": "namespace App;\n\npublic static class Calc\n{\n"
                       "    public static int Max(int a, int b) => a > b ? a : b;\n"
                       "    public static int Go() => Math.Max(1, 2); // C-bcl\n}\n",
}


def test_csharp_implicit_usings_set_in_directory_build_props_apply_to_the_projects_below(tmp_path):
    """0109: `Max` is declared by the repository, so only real binding of `Math` (System) can classify the call."""
    _, work = _analyze(tmp_path, CS_PROPS, "cs-props")
    rows = _rows(work, "call_graph_csharp.json")
    f = "src/App/Calc.cs"
    r = _at(rows, f, _line(CS_PROPS, f, "C-bcl"), "Max")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "csharp_external_symbol"), r


CS_NAMES = {
    "src/Svc.cs": "using Missing.Lib;\n\nnamespace App;\n\npublic class Own { public void Run() { } }\n\n"
                  "public class Caller\n{\n    public void Go(Thing thing, Own own)\n    {\n"
                  "        thing.Frobnicate(); // C-undeclared\n"
                  "        thing.Run(); // C-declared\n"
                  "        var w = new Widget(); // C-new\n"
                  "        own.Run();\n    }\n}\n",
}


def test_csharp_unknown_receiver_with_a_name_declared_nowhere_is_external(tmp_path):
    _, work = _analyze(tmp_path, CS_NAMES, "cs-names")
    rows = _rows(work, "call_graph_csharp.json")
    f = "src/Svc.cs"
    for marker, callee in (("C-undeclared", "Frobnicate"), ("C-new", "Widget")):
        r = _at(rows, f, _line(CS_NAMES, f, marker), callee)
        assert (r["status"], r["reason"]) == ("EXTERNAL", "csharp_name_not_declared_in_repository"), (marker, r)
    r = _at(rows, f, _line(CS_NAMES, f, "C-declared"), "Run")
    assert r["status"] != "EXTERNAL", r


CS_INACTIVE = {
    "src/Ext.cs": "#if NET6_0_OR_GREATER\nnamespace App;\n\npublic static class Ext\n{\n"
                  "    public static void OnlyInNet6(this Missing.Lib.Thing t) { }\n}\n#endif\n",
    "src/Use.cs": "using Missing.Lib;\n\nnamespace App;\n\npublic class Use\n{\n    public void Go(Thing thing)\n    {\n"
                  "        thing.OnlyInNet6(); // C-inactive\n        thing.Nowhere(); // C-nowhere\n    }\n}\n",
}


def test_csharp_name_declared_only_in_preprocessor_disabled_code_is_not_reclassified(tmp_path):
    """0111: the compilation defines no NET6_0_OR_GREATER, so `OnlyInNet6` has no declaration fact; the name still counts."""
    _, work = _analyze(tmp_path, CS_INACTIVE, "cs-inactive")
    rows = _rows(work, "call_graph_csharp.json")
    f = "src/Use.cs"
    r = _at(rows, f, _line(CS_INACTIVE, f, "C-inactive"), "OnlyInNet6")
    assert r["status"] != "EXTERNAL", r
    r = _at(rows, f, _line(CS_INACTIVE, f, "C-nowhere"), "Nowhere")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "csharp_name_not_declared_in_repository"), r


# ------------------------------------------------------------------------------ 0112 (Rust: local typed by the declared return type)

RS_LOCALS = {
    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "use std::collections::HashMap;\n\n"
                  "pub struct Conf { n: u32 }\n\n"
                  "impl Conf {\n    pub fn new(n: u32) -> Result<Self, String> { Ok(Conf { n }) }\n"
                  "    pub fn get(&self) -> u32 { self.n }\n}\n\n"
                  "fn wrap(c: Conf) -> Conf { c }\n"
                  "pub fn make(n: u32) -> Conf { wrap(Conf { n }) }\n"
                  "pub fn pick<T: Clone>(t: T) -> T { t }\n"
                  "pub fn table() -> HashMap<String, u32> { HashMap::new() }\n\n"
                  "pub fn run() -> Result<u32, String> {\n"
                  "    let a = Conf::new(1)?;\n"
                  "    let b = Conf::new(2).unwrap();\n"
                  "    let c = make(3);\n"
                  "    let g = pick(Conf { n: 4 });\n"
                  "    let m = table();\n"
                  "    let total = a.get() // R-try\n"
                  "        + b.get() // R-unwrap\n"
                  "        + c.get() // R-plain\n"
                  "        + g.get(); // R-generic\n"
                  "    let _ = m.get(\"k\"); // R-ext\n"
                  "    Ok(total)\n}\n",
}


def test_rust_local_bound_to_a_call_is_typed_by_the_declared_return_type(tmp_path):
    _, work = _analyze(tmp_path, RS_LOCALS, "rs-locals")
    rows = [r for r in _rows(work, "call_graph_rust.json") if r.get("caller_file") == "src/lib.rs"]
    f = "src/lib.rs"
    for marker in ("R-try", "R-unwrap"):
        r = _at(rows, f, _line(RS_LOCALS, f, marker), "get")
        assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "rust_declared_return_receiver_call"), (marker, r)
        assert str(r["callee_symbol"]).endswith("Conf.get"), r
    r = _at(rows, f, _line(RS_LOCALS, f, "R-plain"), "get")
    assert r["status"] == "RESOLVED_INTERNAL" and str(r["callee_symbol"]).endswith("Conf.get"), r
    r = _at(rows, f, _line(RS_LOCALS, f, "R-generic"), "get")
    assert r["status"] == "UNRESOLVED", r
    r = _at(rows, f, _line(RS_LOCALS, f, "R-ext"), "get")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "rust_typed_receiver_external_method"), r


# ------------------------------------------------------------------------------ 0113 (Python: parameters annotated with a builtin type)

PY_ANN = {
    "app.py": "from typing import Optional\n\n\nclass Own:\n    def split(self):\n        return 1\n\n\n"
              "def f(s: str, d: dict[str, int], o: Optional[str], z: str, w, u: 'str | None' = None):\n"
              "    a = s.split('.')  # P-str\n"
              "    b = d.items()  # P-dict\n"
              "    c = o.strip()  # P-opt\n"
              "    z = Own()\n"
              "    e = z.split()  # P-rebound\n"
              "    g = w.split()  # P-unann\n"
              "    return a, b, c, e, g\n",
}


def test_python_parameter_annotated_with_a_builtin_type_calls_the_builtin_method(tmp_path):
    _, work = _analyze(tmp_path, PY_ANN, "py-ann")
    rows = _rows(work, "call_graph_python.json")
    f = "app.py"
    for marker, callee in (("P-str", "split"), ("P-dict", "items"), ("P-opt", "strip")):
        r = _at(rows, f, _line(PY_ANN, f, marker), callee)
        assert (r["status"], r["reason"]) == ("EXTERNAL", "python_annotated_builtin_method_call"), (marker, r)
    for marker in ("P-rebound", "P-unann"):
        r = _at(rows, f, _line(PY_ANN, f, marker), "split")
        assert r["status"] != "EXTERNAL", (marker, r)
