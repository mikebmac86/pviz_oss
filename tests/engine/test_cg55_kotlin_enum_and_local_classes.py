# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin calls whose implicit receiver is an enum entry, a local class or an object literal.

Resolution path: the syntactic resolver (`kotlin_call_graph.py`), with the compiler-assisted layer switched
off (`PVIZ_KOTLIN_SEMANTIC=off`), so every row is the PSI rules' own answer.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
K = "src/main/kotlin/com/acme/shapes/"
SHAPE = K + "Shape.kt"
WORKSHOP = K + "Workshop.kt"

FILES = {
    SHAPE: """\
package com.acme.shapes

fun describe(sides: Int): String = "shape-" + sides

fun unit(): Int = 1

enum class Shape(val sides: Int) {
    TRIANGLE(defaultSides()) { // E-ENTRY-ARGUMENT
        override fun area(): Int {
            val b = base() // E-OWN-MEMBER
            val h = half(b) // E-INHERITED-MEMBER
            val d = defaultSides() // E-COMPANION-FROM-BODY
            val u = unit() // E-TOP-LEVEL-FROM-BODY
            val t = this.base() // E-THIS-OWN-MEMBER
            return b * h + d + u + t
        }

        fun base(): Int = 3
    },
    SQUARE(4) {
        override fun area(): Int = sides * sides
    };

    abstract fun area(): Int

    fun half(v: Int): Int = v / 2

    fun label(): String = describe(sides) // E-CLASS-TO-TOP-LEVEL

    fun doubled(): Int = half(4) // E-CLASS-OWN-MEMBER

    companion object {
        fun defaultSides(): Int = 3

        fun largest(): Shape = SQUARE
    }
}

class Canvas(
    val width: Int = defaultWidth(), // C-CTOR-DEFAULT
    val height: Int = unit(), // C-CTOR-DEFAULT-TOP-LEVEL
) {
    fun draw(shape: Shape): Int {
        val h = shape.half(width) // C-TYPED-ENUM-PARAMETER
        val s = Shape.SQUARE.half(2) // C-ENTRY-QUALIFIED
        val l = Shape.largest() // C-ENUM-COMPANION
        val v = Shape.valueOf("SQUARE") // C-ENUM-SYNTHETIC
        return h + s + l.sides + v.sides
    }

    companion object {
        fun defaultWidth(): Int = 80
    }
}
""",
    WORKSHOP: """\
package com.acme.shapes

interface Scaled {
    fun scale(): Int
}

open class Part {
    fun ping(): Int = 1
}

class Meter {
    fun read(): Int = 0
}

fun helper(): Int = 7

class Workshop {
    fun tool(): Int = 2

    fun build(): Int {
        class Counter : Part() {
            fun bump(): Int = 1

            fun total(): Int {
                val a = bump() // L-OWN-MEMBER
                val b = ping() // L-INHERITED-MEMBER
                val c = helper() // L-TOP-LEVEL
                val d = tool() // L-ENCLOSING-CLASS-MEMBER
                val e = this.bump() // L-THIS-OWN-MEMBER
                return a + b + c + d + e
            }
        }
        val counter = Counter()
        val x = counter.total() // L-BOUND-LOCAL-RECEIVER
        val y = Counter().bump() // L-CONSTRUCTED-RECEIVER
        val z = Counter().ping() // L-CONSTRUCTED-INHERITED
        return x + y + z
    }

    fun measure(): Int {
        class Meter {
            fun read(): Int = 5
        }
        val meter = Meter()
        return meter.read() // L-SHADOWS-TOP-LEVEL-CLASS
    }

    fun listener(): Scaled = object : Scaled {
        override fun scale(): Int {
            val f = factor() // A-OWN-MEMBER
            val t = tool() // A-ENCLOSING-CLASS-MEMBER
            return f + t
        }

        fun factor(): Int = 3
    }

    fun spare(): Part = object : Part() {
        fun check(): Int {
            val p = ping() // A-INHERITED-MEMBER
            val h = helper() // A-TOP-LEVEL
            return p + h
        }
    }

    fun task(): Runnable = object : Runnable {
        override fun run() {
            helper() // A-EXTERNAL-SUPERTYPE
        }
    }
}

fun plan(): Int {
    open class Step {
        open fun cost(): Int = 2

        fun twice(): Int = cost() * 2 // F-OPEN-LOCAL-VIRTUAL

        fun padded(): Int = helper() // F-LOCAL-TO-TOP-LEVEL
    }

    class Rush : Step() {
        override fun cost(): Int = 1
    }
    val exact = Step().cost() // F-CONSTRUCTED-OPEN-EXACT
    val rushed = Rush().twice() // F-LOCAL-SUPERTYPE
    return exact + rushed + Step().padded()
}
""",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("kotlin-enum-local")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    try:
        result = run_pviz_analyzer(repo_path=str(root), job_id="cg55-kotlin-enum-local")
    finally:
        if old is None:
            os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
        else:
            os.environ["PVIZ_KOTLIN_SEMANTIC"] = old
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    calls = json.loads(next(Path(work).rglob("call_graph_kotlin.json")).read_text())["calls"]

    def at(file, marker, name):
        line = next(i for i, ln in enumerate(FILES[file].splitlines(), 1) if ln.endswith("// " + marker))
        here = [r for r in calls if r.get("caller_file") == file and r.get("line") == line]
        hits = [r for r in here if r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, here)
        return hits[0]

    return at, bundle


def _edge(row, target, reason):
    assert (row["status"], row["callee_symbol"], row["reason"]) == ("RESOLVED_INTERNAL", target, reason), row


def _names_no_other_function(row, target):
    """The call is not an edge to anything else, and nothing else is offered as a possible callee."""
    assert row.get("callee_symbol") in (None, target), row
    assert set(row.get("possible_callee_symbols") or ()) <= {target}, row


S = SHAPE + "#com.acme.shapes."
W = WORKSHOP + "#com.acme.shapes."


@pytest.mark.parametrize("marker,name,target,reason", [
    ("E-OWN-MEMBER", "base", "Shape.TRIANGLE.base", "kotlin_enum_entry_own_member_call"),
    ("E-THIS-OWN-MEMBER", "base", "Shape.TRIANGLE.base", "kotlin_enum_entry_own_member_call"),
    ("E-INHERITED-MEMBER", "half", "Shape.half", "kotlin_enum_entry_inherited_member_call"),
])
def test_an_enum_entry_body_calls_its_own_and_its_enum_members(run, marker, name, target, reason):
    at, _ = run
    _edge(at(SHAPE, marker, name), S + target, reason)


@pytest.mark.parametrize("marker,name,target", [
    ("E-ENTRY-ARGUMENT", "defaultSides", "Shape.Companion.defaultSides"),
    ("E-COMPANION-FROM-BODY", "defaultSides", "Shape.Companion.defaultSides"),
    ("C-CTOR-DEFAULT", "defaultWidth", "Canvas.Companion.defaultWidth"),
])
def test_the_companion_is_in_scope_where_there_is_no_instance(run, marker, name, target):
    at, _ = run
    _edge(at(SHAPE, marker, name), S + target, "kotlin_static_scope_companion_member_call")


def test_a_constructor_default_no_companion_declares_is_the_package_function(run):
    at, _ = run
    row = at(SHAPE, "C-CTOR-DEFAULT-TOP-LEVEL", "unit")
    _edge(row, S + "unit", "kotlin_same_package_function_call")
    assert row["caller_symbol"] == S + "Canvas.<init>"


def test_enum_entry_arguments_and_constructor_defaults_have_initializer_callers(run):
    at, _ = run
    assert at(SHAPE, "E-ENTRY-ARGUMENT", "defaultSides")["caller_symbol"] == S + "Shape.<clinit>"
    assert at(SHAPE, "C-CTOR-DEFAULT", "defaultWidth")["caller_symbol"] == S + "Canvas.<init>"


@pytest.mark.parametrize("marker,name,target", [
    ("E-TOP-LEVEL-FROM-BODY", "unit", "unit"),
    ("E-CLASS-TO-TOP-LEVEL", "describe", "describe"),
])
def test_a_name_no_enum_scope_declares_is_the_package_function(run, marker, name, target):
    at, _ = run
    _edge(at(SHAPE, marker, name), S + target, "kotlin_same_package_function_call")


def test_enum_members_called_on_the_enum_type(run):
    at, _ = run
    _edge(at(SHAPE, "E-CLASS-OWN-MEMBER", "half"), S + "Shape.half", "kotlin_self_class_method_call")
    _edge(at(SHAPE, "C-TYPED-ENUM-PARAMETER", "half"), S + "Shape.half", "kotlin_typed_receiver_member_call")
    _edge(at(SHAPE, "C-ENUM-COMPANION", "largest"), S + "Shape.Companion.largest", "kotlin_companion_member_call")


def test_a_compiler_generated_enum_function_is_never_an_edge(run):
    at, _ = run
    row = at(SHAPE, "C-ENUM-SYNTHETIC", "valueOf")
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row
    assert not row.get("possible_callee_symbols"), row
    # `Shape.valueOf(..)` has no declaration: it leaves the repository (it was AMBIGUOUS "method not found")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "kotlin_enum_synthetic_function"), row


def test_an_entry_qualified_call_is_the_member_the_entry_inherits(run):
    """`Shape.SQUARE.half(2)`: the receiver is an enum entry, a value of Shape (it was AMBIGUOUS, as if
    `Shape.SQUARE` were a class without a companion)."""
    at, _ = run
    _names_no_other_function(at(SHAPE, "C-ENTRY-QUALIFIED", "half"), S + "Shape.half")
    _edge(at(SHAPE, "C-ENTRY-QUALIFIED", "half"), S + "Shape.half", "kotlin_enum_entry_inherited_member_call")


@pytest.mark.parametrize("marker,name,target,reason", [
    ("L-OWN-MEMBER", "bump", "Workshop.build.Counter.bump", "kotlin_local_classifier_own_member_call"),
    ("L-THIS-OWN-MEMBER", "bump", "Workshop.build.Counter.bump", "kotlin_local_classifier_own_member_call"),
    ("L-INHERITED-MEMBER", "ping", "Part.ping", "kotlin_local_class_inherited_member_call"),
    ("L-ENCLOSING-CLASS-MEMBER", "tool", "Workshop.tool", "kotlin_self_class_method_call"),
    ("L-TOP-LEVEL", "helper", "helper", "kotlin_same_package_function_call"),
    ("F-LOCAL-TO-TOP-LEVEL", "helper", "helper", "kotlin_same_package_function_call"),
])
def test_a_local_class_body_looks_up_own_inherited_enclosing_then_package(run, marker, name, target, reason):
    at, _ = run
    _edge(at(WORKSHOP, marker, name), W + target, reason)


@pytest.mark.parametrize("marker,name,target,reason", [
    ("L-BOUND-LOCAL-RECEIVER", "total", "Workshop.build.Counter.total", "kotlin_constructed_local_binding_member_call"),
    ("L-CONSTRUCTED-RECEIVER", "bump", "Workshop.build.Counter.bump", "kotlin_constructed_local_class_member_call"),
    ("L-CONSTRUCTED-INHERITED", "ping", "Part.ping", "kotlin_constructed_local_class_member_call"),
    ("F-CONSTRUCTED-OPEN-EXACT", "cost", "plan.Step.cost", "kotlin_constructed_local_class_member_call"),
])
def test_a_constructed_local_class_is_the_exact_receiver(run, marker, name, target, reason):
    at, _ = run
    _edge(at(WORKSHOP, marker, name), W + target, reason)


def test_a_local_class_shadows_the_package_class_of_its_name(run):
    at, _ = run
    row = at(WORKSHOP, "L-SHADOWS-TOP-LEVEL-CLASS", "read")
    _edge(row, W + "Workshop.measure.Meter.read", "kotlin_constructed_local_binding_member_call")
    assert row["callee_symbol"] != W + "Meter.read"


def test_an_open_local_class_member_may_be_overridden(run):
    at, _ = run
    row = at(WORKSHOP, "F-OPEN-LOCAL-VIRTUAL", "cost")
    assert (row["status"], row["reason"]) == ("AMBIGUOUS", "kotlin_local_class_virtual_dispatch"), row
    assert W + "plan.Step.cost" in row["possible_callee_symbols"], row
    assert set(row["possible_callee_symbols"]) <= {W + "plan.Step.cost", W + "plan.Rush.cost"}, row


def test_a_member_inherited_from_a_local_class_is_not_credited_elsewhere(run):
    at, _ = run
    _names_no_other_function(at(WORKSHOP, "F-LOCAL-SUPERTYPE", "twice"), W + "plan.Step.twice")


def test_an_object_literal_calls_its_own_member(run):
    at, _ = run
    row = at(WORKSHOP, "A-OWN-MEMBER", "factor")
    assert (row["status"], row["reason"]) == ("RESOLVED_INTERNAL", "kotlin_local_classifier_own_member_call"), row
    assert row["callee_file"] == WORKSHOP and row["callee_symbol"].endswith(".factor"), row
    assert row["callee_symbol"].rsplit(".", 1)[0] == row["caller_symbol"].rsplit(".", 1)[0], row


@pytest.mark.parametrize("marker,name,target,reason", [
    ("A-INHERITED-MEMBER", "ping", "Part.ping", "kotlin_anonymous_object_inherited_member_call"),
    ("A-ENCLOSING-CLASS-MEMBER", "tool", "Workshop.tool", "kotlin_self_class_method_call"),
    ("A-TOP-LEVEL", "helper", "helper", "kotlin_same_package_function_call"),
])
def test_an_object_literal_looks_up_inherited_enclosing_then_package(run, marker, name, target, reason):
    at, _ = run
    _edge(at(WORKSHOP, marker, name), W + target, reason)


def test_an_external_supertype_never_turns_the_call_into_another_edge(run):
    at, _ = run
    _names_no_other_function(at(WORKSHOP, "A-EXTERNAL-SUPERTYPE", "helper"), W + "helper")


def test_the_bundle_carries_the_same_edges_and_totals(run):
    at, bundle = run
    row = at(SHAPE, "E-INHERITED-MEMBER", "half")
    edges = [e for e in bundle["call_graph"]["edges"]
             if e["caller_symbol"] == row["caller_symbol"] and e["callee_symbol"] == row["callee_symbol"]]
    assert len(edges) == 1 and edges[0]["reason"] == "kotlin_enum_entry_inherited_member_call", edges
    by = bundle["call_graph"]["summary"]["by_language"]["kotlin"]
    assert by["call_sites_total"] == sum(by[k] for k in ("RESOLVED_INTERNAL", "UNRESOLVED", "AMBIGUOUS", "EXTERNAL")), by
    assert by["RESOLVED_INTERNAL"] >= 25, by

