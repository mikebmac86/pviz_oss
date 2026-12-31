# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, audit gap G1 (measured on google/gson): Java constructor calls and chained receivers.

    new Bar(1)            was in NO count (about 3,700 sites in gson)
    this(1); super(2);    likewise
    foo.bar().go()        UNRESOLVED java_complex_receiver_expression (5,665 sites, gson's largest group)

A constructor call is now a call record named `<init>`; it resolves to the declared constructor of the class
(by argument count, then by argument types). The receiver of a chained call is what the inner call returns:
when the inner call is resolved, the WRITTEN return type of its target types the receiver.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "src/main/java/p/Foo.java":
        "package p;\n"
        "import java.util.ArrayList;\n"
        "import java.util.List;\n"
        "public class Foo {\n"
        "  private final int n;\n"
        "  public Foo() { this(1); }  // C-this\n"
        "  public Foo(int n) { this.n = n; }\n"
        "  public Foo(String s) { this.n = s.length(); }\n"
        "  public Bar bar() { return new Bar(); }  // C-new-no-arg\n"
        "  public <T> T generic(T t) { return t; }\n"
        "  public List<Bar> bars() { return new ArrayList<>(); }  // X-new-jdk\n"
        "  public int run() { return n; }\n"
        "}\n",
    "src/main/java/p/Bar.java":
        "package p;\n"
        "public class Bar extends Foo {\n"
        "  public Bar() { super(2); }  // C-super\n"
        "  public int go() { return 3; }\n"
        "  public Foo foo() { return this; }\n"
        "  public Plain plain() { return new Plain(); }  // I-implicit-default\n"
        "}\n",
    "src/main/java/p/Plain.java":
        "package p;\n"
        "public class Plain {\n"
        "  public int value() { return 4; }\n"
        "}\n",
    "src/main/java/p/Use.java":
        "package p;\n"
        "public class Use {\n"
        "  int all(Foo foo) {\n"
        "    Foo a = new Foo(5);  // C-new-int\n"
        "    Foo b = new Foo(\"x\");  // C-new-string\n"
        "    Object o = new Object();  // X-new-object\n"
        "    Missing m = new Missing();  // U-new-unknown-type\n"
        "    foo.bar().go();  // H-chain-one\n"
        "    foo.bar().foo().run();  // H-chain-two\n"
        "    foo.bar().plain().value();  // H-chain-through-two-types\n"
        "    foo.bars().size();  // H-chain-external-return\n"
        "    foo.generic(a).run();  // H-chain-type-variable\n"
        "    new Bar().go();  // H-new-receiver\n"
        "    return foo.run();\n"
        "  }\n"
        "}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def at(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("java-ctors-chains")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg31-java-ctors-chains")
    calls = json.loads(next(work.rglob("call_graph_java.json")).read_text())["calls"]

    def find(marker, name):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


FOO = "src/main/java/p/Foo.java#p.Foo."
BAR = "src/main/java/p/Bar.java#p.Bar."


@pytest.mark.parametrize("marker,symbol,reason", [
    ("C-new-int", FOO + "<init>(int)", "java_constructor_call_selected_by_argument_types"),
    ("C-new-string", FOO + "<init>(String)", "java_constructor_call_selected_by_argument_types"),
    ("C-new-no-arg", BAR + "<init>", "java_constructor_call"),
    ("C-this", None, None),
    ("C-super", None, None),
])
def test_a_constructor_call_is_recorded_and_reaches_the_declared_constructor(at, marker, symbol, reason):
    r = at(marker, "<init>")
    assert r["status"] == "RESOLVED_INTERNAL", r
    assert r["callee_symbol"].split("#")[1].startswith("p.Foo.<init>" if marker != "C-new-no-arg" else "p.Bar.<init>"), r
    if symbol:
        assert r["callee_symbol"] == symbol and r["reason"] == reason, r
    else:
        # `this(1)` / `super(2)`: one int constructor among three with one parameter is chosen by the argument type
        assert r["callee_symbol"] == FOO + "<init>(int)", r


def test_constructors_of_other_kinds_of_type(at):
    r = at("X-new-jdk", "<init>")
    assert r["status"] == "EXTERNAL" and r["reason"] == "java_external_type_constructor_call", r
    r = at("X-new-object", "<init>")
    assert r["status"] == "EXTERNAL", r
    r = at("I-implicit-default", "<init>")
    # no declared constructor: the implicit default one runs, a call of the class's own `<init>` (no declaration to point at)
    assert r["status"] == "RESOLVED_INTERNAL" and r["reason"] == "java_implicit_default_constructor_call", r
    assert r["callee_symbol"].endswith(".<init>"), r
    r = at("U-new-unknown-type", "<init>")
    assert r["status"] != "RESOLVED_INTERNAL", r


def test_a_chained_call_is_typed_by_the_return_type_of_the_inner_call(at):
    r = at("H-chain-one", "go")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == BAR + "go", r
    assert r["reason"].startswith("java_call_result_receiver"), r
    r = at("H-chain-two", "foo")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == BAR + "foo", r
    r = at("H-chain-two", "run")          # Bar.foo() returns Foo; Bar does not override run()
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == FOO + "run", r
    r = at("H-chain-through-two-types", "value")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == "src/main/java/p/Plain.java#p.Plain.value", r
    r = at("H-new-receiver", "go")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == BAR + "go", r
    assert r["reason"].startswith("java_constructed_receiver"), r


def test_a_return_type_that_decides_nothing_resolves_nothing(at):
    r = at("H-chain-external-return", "size")          # List<Bar>: a JDK type
    assert r["status"] == "EXTERNAL" and r["reason"] == "java_call_result_receiver_external_type", r
    r = at("H-chain-type-variable", "run")             # <T> T generic(T): a type variable
    assert r["status"] == "UNRESOLVED" and r["reason"] == "java_complex_receiver_expression", r
