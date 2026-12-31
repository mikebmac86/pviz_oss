# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gap: calls between Java and Kotlin.

The two languages compile to the same class files and call each other freely, but each analyzer knew only its
own: every Java call of a Kotlin declaration was UNRESOLVED, and a Kotlin call of a Java method stopped at
"possible" because the Kotlin side cannot see Java overriders or overloads.

Java -> Kotlin. The Kotlin run (now before the Java run) writes what Java code can see of its declarations:
classes and their methods, constructors, `object` instances (`O.INSTANCE`), companions (`C.Companion`,
`@JvmStatic` members as statics of C), top-level functions as statics of the `<File>Kt` facade. The Java
resolver treats them as types of its own, and the edge lands on the Kotlin symbol.

Kotlin -> Java. With the Java index, a Java method named by the Kotlin compiler is the target when it is the
only declaration of its name in its class and no subclass declares it again.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
KT = "src/main/kotlin/demo/"
JV = "src/main/java/demo/"
JAVA = JV + "JavaService.java"
KOTLIN = KT + "KotlinCaller.kt"

FILES = {
    KT + "Greeter.kt":
        "package demo\n\n"
        "class Greeter(val prefix: String) {\n"
        "    fun greet(name: String): String = prefix + name\n\n"
        "    fun twoArities(a: Int): Int = a\n\n"
        "    fun twoArities(a: Int, b: Int): Int = a + b\n\n"
        "    private fun hidden(): Int = 0\n\n"
        "    companion object {\n"
        "        @JvmStatic\n"
        "        fun create(): Greeter = Greeter(\"hi \")\n\n"
        "        fun plain(): Int = 1\n"
        "    }\n"
        "}\n\n"
        "object Registry {\n"
        "    fun lookup(key: String): Int = key.length\n\n"
        "    @JvmStatic\n"
        "    fun count(): Int = 0\n"
        "}\n\n"
        "fun topLevel(x: Int): Int = x + 1\n",
    KOTLIN:
        "package demo\n\n"
        "class KotlinCaller {\n"
        "    fun run(j: JavaService, o: OpenJava): Int {\n"
        "        val s = JavaService()                 // K-NEW-JAVA-IMPLICIT\n"
        "        val w = WithCtor(1)                   // K-NEW-JAVA-DECLARED\n"
        "        val a = j.compute(2)                  // K-CALL-JAVA-INSTANCE\n"
        "        val b = JavaService.twice(3)          // K-CALL-JAVA-STATIC\n"
        "        val c = o.overridden()                // K-CALL-JAVA-OVERRIDDEN\n"
        "        return a + b + c + s.compute(1) + w.value()\n"
        "    }\n"
        "}\n",
    JAVA:
        "package demo;\n\n"
        "public class JavaService {\n"
        "    public int compute(int x) {\n        return x;\n    }\n\n"
        "    public static int twice(int x) {\n        return x * 2;\n    }\n\n"
        "    String run(Greeter g) {\n"
        "        Greeter made = new Greeter(\"yo \"); // J-NEW-KOTLIN\n"
        "        String a = g.greet(\"a\"); // J-CALL-KOTLIN-INSTANCE\n"
        "        Greeter c = Greeter.create(); // J-JVMSTATIC-COMPANION\n"
        "        int p = Greeter.Companion.plain(); // J-COMPANION\n"
        "        int l = Registry.INSTANCE.lookup(\"k\"); // J-OBJECT-INSTANCE\n"
        "        int n = Registry.count(); // J-OBJECT-JVMSTATIC\n"
        "        int t = GreeterKt.topLevel(1); // J-TOP-LEVEL\n"
        "        String chained = Greeter.create().greet(\"b\"); // J-CHAIN\n"
        "        int o1 = g.twoArities(1); // J-OVERLOAD-BY-ARITY\n"
        "        int h = g.hidden(); // J-PRIVATE\n"
        "        int m = g.missing(); // J-NO-SUCH-MEMBER\n"
        "        return a + c + p + l + n + t + made + chained + o1 + h + m;\n"
        "    }\n"
        "}\n",
    JV + "WithCtor.java":
        "package demo;\n\npublic class WithCtor {\n"
        "    private final int v;\n\n"
        "    public WithCtor(int v) {\n        this.v = v;\n    }\n\n"
        "    public int value() {\n        return v;\n    }\n}\n",
    JV + "OpenJava.java":
        "package demo;\n\npublic class OpenJava {\n    public int overridden() {\n        return 1;\n    }\n}\n",
    JV + "SubJava.java":
        "package demo;\n\npublic class SubJava extends OpenJava {\n"
        "    @Override\n    public int overridden() {\n        return 2;\n    }\n}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("java-kotlin")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg45-java-kotlin")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = []
    for p in sorted(work.rglob("call_graph_*.json")):
        out.extend(json.loads(p.read_text()).get("calls") or [])

    def at(file, marker, name):
        line = next(i for i, ln in enumerate(FILES[file].splitlines(), 1) if marker in ln)
        hits = [r for r in out if r.get("caller_file") == file and r.get("line") == line and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, [r for r in out if r.get("caller_file") == file and r.get("line") == line])
        return hits[0]

    return at, bundle


G = KT + "Greeter.kt#demo."


def _to_kotlin(row, symbol):
    assert (row["status"], row["callee_symbol"], row["reason"]) == \
        ("RESOLVED_INTERNAL", symbol, "java_kotlin_declaration_call"), row
    assert row["callee_file"] == KT + "Greeter.kt"


def test_java_calls_kotlin_members_and_constructors(rows):
    at, _ = rows
    _to_kotlin(at(JAVA, "J-NEW-KOTLIN", "<init>"), G + "Greeter.<init>")
    _to_kotlin(at(JAVA, "J-CALL-KOTLIN-INSTANCE", "greet"), G + "Greeter.greet")


def test_java_calls_companion_object_and_facade(rows):
    at, _ = rows
    _to_kotlin(at(JAVA, "J-JVMSTATIC-COMPANION", "create"), G + "Greeter.Companion.create")
    _to_kotlin(at(JAVA, "J-COMPANION", "plain"), G + "Greeter.Companion.plain")
    _to_kotlin(at(JAVA, "J-OBJECT-INSTANCE", "lookup"), G + "Registry.lookup")
    _to_kotlin(at(JAVA, "J-OBJECT-JVMSTATIC", "count"), G + "Registry.count")
    _to_kotlin(at(JAVA, "J-TOP-LEVEL", "topLevel"), G + "topLevel")


def test_a_kotlin_return_type_carries_a_java_call_chain(rows):
    at, _ = rows
    _to_kotlin(at(JAVA, "J-CHAIN", "create"), G + "Greeter.Companion.create")
    _to_kotlin(at(JAVA, "J-CHAIN", "greet"), G + "Greeter.greet")


def test_kotlin_overloads_are_told_apart_by_arity(rows):
    at, _ = rows
    row = at(JAVA, "J-OVERLOAD-BY-ARITY", "twoArities")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].startswith(G + "Greeter.twoArities("), row


def test_what_java_cannot_see_is_not_resolved(rows):
    at, _ = rows
    for marker, name in (("J-PRIVATE", "hidden"), ("J-NO-SUCH-MEMBER", "missing")):
        row = at(JAVA, marker, name)
        assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row


def test_kotlin_calls_into_java_are_settled_with_the_java_index(rows):
    at, _ = rows
    for marker, name, symbol in (("K-CALL-JAVA-INSTANCE", "compute", JAVA + "#demo.JavaService.compute"),
                                 ("K-CALL-JAVA-STATIC", "twice", JAVA + "#demo.JavaService.twice")):
        row = at(KOTLIN, marker, name)
        assert (row["status"], row["callee_symbol"], row["reason"]) == \
            ("RESOLVED_INTERNAL", symbol, "kotlin_semantic_java_call"), row


def test_a_java_method_a_subclass_overrides_stays_a_dispatch(rows):
    at, _ = rows
    row = at(KOTLIN, "K-CALL-JAVA-OVERRIDDEN", "overridden")
    assert row["status"] == "AMBIGUOUS" and not row.get("callee_symbol"), row
    assert row["possible_callee_symbols"] == [JV + "OpenJava.java#demo.OpenJava.overridden"], row


def test_kotlin_constructs_java_classes(rows):
    at, _ = rows
    declared = at(KOTLIN, "K-NEW-JAVA-DECLARED", "WithCtor")
    assert (declared["status"], declared["callee_symbol"], declared["reason"]) == \
        ("RESOLVED_INTERNAL", JV + "WithCtor.java#demo.WithCtor.<init>", "kotlin_java_constructor_call"), declared
    implicit = at(KOTLIN, "K-NEW-JAVA-IMPLICIT", "JavaService")      # no declared constructor: the class's own `<init>` identity
    assert implicit["status"] == "RESOLVED_INTERNAL" and implicit["reason"] == "kotlin_java_implicit_default_constructor_call", implicit
    assert implicit["callee_symbol"].endswith("JavaService.<init>"), implicit


def test_the_bundle_counts_the_cross_language_edges(rows):
    _, bundle = rows
    by = bundle["call_graph"]["summary"]["by_language"]
    assert by["java"]["RESOLVED_INTERNAL"] >= 9 and by["kotlin"]["RESOLVED_INTERNAL"] >= 4, by
    cross = [e for e in bundle["call_graph"]["edges"]
             if e["caller_file"].rsplit(".", 1)[-1] != e["callee_file"].rsplit(".", 1)[-1]]
    assert len(cross) >= 10, [(e["caller_symbol"], e["callee_symbol"]) for e in cross]
