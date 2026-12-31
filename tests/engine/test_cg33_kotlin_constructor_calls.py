# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, audit gap G3 (measured on square/okio): Kotlin constructor calls and capitalised calls.

    val m = Model(1)          // was dropped: in NO count (about 1,850 capitalised call sites in okio)
    val w = Widget(2)         // `fun Widget(..)`: a function whose name starts with a capital, dropped too

`Name(..)` on an internal class is an edge to the class's constructor (`<fq>.<init>`); a capitalised
top-level function is an ordinary function call.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "build.gradle.kts": 'plugins { kotlin("jvm") version "1.9.0" }\n',
    "src/main/kotlin/k/Model.kt":
        "package k\n\n"
        "class Model(val n: Int) {\n"
        "    fun size(): Int = n\n"
        "    class Inner(val v: Int)\n"
        "}\n\n"
        "interface Shape\n\n"
        "object Registry {\n"
        "    operator fun invoke(n: Int): Int = n\n"
        "}\n\n"
        "fun Widget(n: Int): Model = Model(n)  // C-in-capitalised-function\n",
    "mpp/src/commonMain/kotlin/m/Buf.kt": "package m\n\nexpect class Buf() {\n    fun size(): Int\n}\n",
    "mpp/src/jvmMain/kotlin/m/Buf.kt": "package m\n\nactual class Buf actual constructor() {\n    actual fun size(): Int = 1\n}\n",
    "mpp/src/jsMain/kotlin/m/Buf.kt": "package m\n\nactual class Buf actual constructor() {\n    actual fun size(): Int = 2\n}\n",
    "mpp/src/commonMain/kotlin/m/UseBuf.kt": "package m\n\nfun make(): Int {\n    val b = Buf()  // C-expect-class\n    return b.size()\n}\n",
    "src/main/kotlin/k/Use.kt":
        "package k\n\n"
        "import java.io.File\n\n"
        "fun build(): Int {\n"
        "    val m = Model(1)  // C-constructor\n"
        "    val i = Model.Inner(2)  // C-nested-constructor\n"
        "    val w = Widget(3)  // F-capitalised-function\n"
        "    val f = File(\"x\")  // X-external-constructor\n"
        "    val s = StringBuilder()  // X-builtin-constructor\n"
        "    val r = Registry(4)  // N-object-invoke\n"
        "    val u = Unknown(5)  // N-unknown-name\n"
        "    return m.size() + w.size() + i.v + r\n"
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
    tmp = tmp_path_factory.mktemp("kotlin-ctors")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg33-kotlin-ctors")
    calls = json.loads(next(work.rglob("call_graph_kotlin.json")).read_text())["calls"]

    def find(marker, name):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


MODEL = "src/main/kotlin/k/Model.kt#k."


def test_a_constructor_call_reaches_the_class_constructor(at):
    for marker, name, symbol in (("C-constructor", "Model", MODEL + "Model.<init>"),
                                 ("C-in-capitalised-function", "Model", MODEL + "Model.<init>")):
        r = at(marker, name)
        assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == symbol, r
        assert r["reason"] == "kotlin_constructor_call", r


def test_an_expect_class_is_constructed_through_its_expect_declaration(at):
    r = at("C-expect-class", "Buf")
    assert r["status"] == "RESOLVED_INTERNAL", r
    assert r["callee_symbol"] == "mpp/src/commonMain/kotlin/m/Buf.kt#m.Buf.<init>", r
    assert r["reason"] == "kotlin_constructor_call_expect_declaration", r


def test_a_capitalised_function_is_an_ordinary_call(at):
    r = at("F-capitalised-function", "Widget")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == MODEL + "Widget", r
    assert r["reason"] != "kotlin_constructor_call", r


def test_other_capitalised_calls_are_recorded_and_not_guessed(at):
    r = at("X-external-constructor", "File")
    assert r["status"] == "EXTERNAL" and r["reason"] == "kotlin_external_type_constructor_call", r
    # `StringBuilder` is a Kotlin alias of a JDK class that no import names: recorded, never an internal edge
    assert at("X-builtin-constructor", "StringBuilder")["status"] != "RESOLVED_INTERNAL"
    # `Model.Inner(2)` is reported by the parser as a qualified call and keeps the qualified-call rules
    r = at("C-nested-constructor", "Inner")
    assert r["status"] != "RESOLVED_INTERNAL" or r["callee_symbol"] == MODEL + "Model.Inner.<init>", r
    r = at("N-object-invoke", "Registry")
    assert r["status"] != "RESOLVED_INTERNAL" or r["callee_symbol"].endswith("Registry.invoke"), r
    r = at("N-unknown-name", "Unknown")
    assert r["status"] != "RESOLVED_INTERNAL", r
