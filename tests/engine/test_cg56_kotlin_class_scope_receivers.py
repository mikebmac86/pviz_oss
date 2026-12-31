# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin unqualified and `this` / `super` calls decided by the class scope around them.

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
K = "src/main/kotlin/com/acme/plant/"
PLANT = K + "Plant.kt"
WORKER = K + "Worker.kt"

FILES = {
    PLANT: """\
package com.acme.plant

fun log(message: String): Int = message.length

fun weight(): Int = -1

fun spares(): Int = -2

open class Machine {
    fun start(): Int = 1

    open fun status(): String = "idle"

    fun show(): String = status() // M-OWN-OPEN-MEMBER
}

open class Press : Machine() {
    fun weight(): Int = 5

    fun stamp(): Int = start() // P-INHERITED-MEMBER

    fun tell(): String = status() // P-INHERITED-OVERRIDDEN-BELOW

    fun report(): Int = log("press") // P-TOP-LEVEL

    fun viaThis(): Int = this.start() // P-THIS-INHERITED

    fun viaCompanion(): Int = defaults() // P-OWN-COMPANION

    fun viaCompanionLookAlike(): Int = spares() // P-COMPANION-OVER-TOP-LEVEL

    inner class Gauge {
        fun read(): Int = weight() // G-OUTER-MEMBER

        fun boot(): Int = start() // G-OUTER-INHERITED

        fun labelled(): Int = this@Press.weight() // G-LABELLED-THIS

        fun note(): Int = log("gauge") // G-TOP-LEVEL

        fun twice(): Int = read() * 2 // G-OWN-MEMBER

        inner class Needle {
            fun twitch(): Int = weight() // N-OUTERMOST-MEMBER
        }
    }

    inner class Dial {
        fun weight(): Int = 0

        fun outer(): Int = this@Press.weight() // D-LABELLED-THIS-LOOK-ALIKE

        fun own(): Int = this.weight() // D-THIS-OWN-MEMBER
    }

    class Plate {
        fun mass(): Int = weight() // S-NESTED-HAS-NO-OUTER-INSTANCE

        fun spare(): Int = defaults() // S-NESTED-OUTER-COMPANION
    }

    companion object {
        fun create(): Press = Press()

        fun defaults(): Int = 3

        fun spares(): Int = 2

        fun twin(): Press = create() // O-COMPANION-OWN-MEMBER
    }
}

class HeavyPress : Press() {
    override fun status(): String = "heavy"

    fun parent(): String = super.status() // H-SUPER
}

object Registry {
    fun lookup(): Int = 4

    fun all(): Int = lookup() // R-OBJECT-OWN-MEMBER
}

fun useAll(): Int {
    val a = Press.create() // U-COMPANION-BY-CLASS
    val b = Press.Companion.defaults() // U-COMPANION-BY-NAME
    val c = Registry.lookup() // U-OBJECT
    val d = com.acme.plant.Registry.all() // U-OBJECT-FULLY-QUALIFIED
    val e = Press().weight() // U-CONSTRUCTED-RECEIVER
    val f = weight() // U-TOP-LEVEL-LOOK-ALIKE
    return a.weight() + b + c + d + e + f
}
""",
    WORKER: """\
package com.acme.plant

interface Audited {
    fun audit(): Int = 0
}

fun interrupt(): Int = 0

class Worker : Thread(), Audited {
    fun work(units: Int): Int = units

    fun idle(): Int = 0

    fun shift(): Int = work(8) // W-OWN-MEMBER-WITH-ARGUMENTS

    fun rest(): Int = idle() // W-OWN-MEMBER-NO-ARGUMENTS

    fun review(): Int = audit() // W-INTERNAL-PARENT-MEMBER

    fun record(): Int = log("worker") // W-TOP-LEVEL

    fun halt(): Int {
        interrupt() // W-EXTERNAL-PARENT-MEMBER
        return 0
    }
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
    tmp = tmp_path_factory.mktemp("kotlin-class-scope")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    try:
        result = run_pviz_analyzer(repo_path=str(root), job_id="cg56-kotlin-class-scope")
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


P = PLANT + "#com.acme.plant."
WK = WORKER + "#com.acme.plant."


@pytest.mark.parametrize("marker,name,target,reason", [
    ("M-OWN-OPEN-MEMBER", "status", "Machine.status", "kotlin_self_class_method_call"),
    ("P-INHERITED-MEMBER", "start", "Machine.start", "kotlin_implicit_receiver_member_call"),
    ("P-INHERITED-OVERRIDDEN-BELOW", "status", "Machine.status",
     "kotlin_implicit_receiver_declared_member_virtual_dispatch"),
    ("P-THIS-INHERITED", "start", "Machine.start", "kotlin_typed_receiver_member_call"),
    ("P-TOP-LEVEL", "log", "log", "kotlin_same_package_function_call"),
])
def test_an_unqualified_call_in_a_class_is_own_then_inherited_then_package(run, marker, name, target, reason):
    at, _ = run
    _edge(at(PLANT, marker, name), P + target, reason)


@pytest.mark.parametrize("marker,name,target,reason", [
    ("G-OUTER-MEMBER", "weight", "Press.weight", "kotlin_outer_receiver_member_call"),
    ("G-OUTER-INHERITED", "start", "Machine.start", "kotlin_outer_receiver_member_call"),
    ("N-OUTERMOST-MEMBER", "weight", "Press.weight", "kotlin_outer_receiver_member_call"),
    ("G-OWN-MEMBER", "read", "Press.Gauge.read", "kotlin_self_class_method_call"),
    ("G-TOP-LEVEL", "log", "log", "kotlin_same_package_function_call"),
    ("D-THIS-OWN-MEMBER", "weight", "Press.Dial.weight", "kotlin_this_qualified_method_call"),
])
def test_an_inner_class_reaches_the_members_of_its_outer_instances(run, marker, name, target, reason):
    at, _ = run
    _edge(at(PLANT, marker, name), P + target, reason)


def test_a_nested_class_has_no_outer_instance_so_the_package_function_is_called(run):
    at, _ = run
    row = at(PLANT, "S-NESTED-HAS-NO-OUTER-INSTANCE", "weight")
    _edge(row, P + "weight", "kotlin_same_package_function_call")
    assert row["callee_symbol"] != P + "Press.weight"


@pytest.mark.parametrize("marker,name,target,reason", [
    ("O-COMPANION-OWN-MEMBER", "create", "Press.Companion.create", "kotlin_self_class_method_call"),
    ("R-OBJECT-OWN-MEMBER", "lookup", "Registry.lookup", "kotlin_self_class_method_call"),
    ("U-COMPANION-BY-CLASS", "create", "Press.Companion.create", "kotlin_companion_member_call"),
    ("U-COMPANION-BY-NAME", "defaults", "Press.Companion.defaults", "kotlin_companion_member_call"),
    ("U-OBJECT", "lookup", "Registry.lookup", "kotlin_object_or_class_qualified_call"),
    ("U-OBJECT-FULLY-QUALIFIED", "all", "Registry.all", "kotlin_object_or_class_qualified_call"),
])
def test_companion_and_object_members(run, marker, name, target, reason):
    at, _ = run
    _edge(at(PLANT, marker, name), P + target, reason)


def test_a_member_and_a_package_function_of_one_name_are_told_apart_by_the_receiver(run):
    at, _ = run
    _edge(at(PLANT, "U-CONSTRUCTED-RECEIVER", "weight"), P + "Press.weight", "kotlin_typed_receiver_member_call")
    _edge(at(PLANT, "U-TOP-LEVEL-LOOK-ALIKE", "weight"), P + "weight", "kotlin_same_package_function_call")


@pytest.mark.parametrize("marker,name,target", [
    ("P-OWN-COMPANION", "defaults", "Press.Companion.defaults"),
    ("S-NESTED-OUTER-COMPANION", "defaults", "Press.Companion.defaults"),
    ("G-LABELLED-THIS", "weight", "Press.weight"),
    ("H-SUPER", "status", "Machine.status"),
])
def test_calls_the_rules_do_not_settle_are_never_credited_to_another_function(run, marker, name, target):
    at, _ = run
    _names_no_other_function(at(PLANT, marker, name), P + target)


def test_an_own_member_without_arguments_cannot_be_outranked_by_an_external_parent(run):
    at, _ = run
    _edge(at(WORKER, "W-OWN-MEMBER-NO-ARGUMENTS", "idle"), WK + "Worker.idle", "kotlin_self_class_method_call")


@pytest.mark.parametrize("marker,name,target", [
    ("W-OWN-MEMBER-WITH-ARGUMENTS", "work", WK + "Worker.work"),
    ("W-INTERNAL-PARENT-MEMBER", "audit", WK + "Audited.audit"),
    ("W-TOP-LEVEL", "log", P + "log"),
])
def test_with_an_external_parent_the_only_function_named_is_the_real_target(run, marker, name, target):
    at, _ = run
    _names_no_other_function(at(WORKER, marker, name), target)


def test_an_own_member_with_arguments_and_an_external_parent_keeps_its_candidate(run):
    at, _ = run
    row = at(WORKER, "W-OWN-MEMBER-WITH-ARGUMENTS", "work")
    named = [row["callee_symbol"]] if row.get("callee_symbol") else row.get("possible_callee_symbols")
    assert named == [WK + "Worker.work"], row


def test_the_bundle_carries_the_outer_receiver_edge(run):
    at, bundle = run
    row = at(PLANT, "G-OUTER-MEMBER", "weight")
    edges = [e for e in bundle["call_graph"]["edges"]
             if e["caller_symbol"] == P + "Press.Gauge.read" and e["callee_symbol"] == row["callee_symbol"]]
    assert len(edges) == 1 and edges[0]["reason"] == "kotlin_outer_receiver_member_call", edges
    by = bundle["call_graph"]["summary"]["by_language"]["kotlin"]
    assert by["call_sites_total"] == sum(by[k] for k in ("RESOLVED_INTERNAL", "UNRESOLVED", "AMBIGUOUS", "EXTERNAL")), by


@pytest.mark.parametrize("marker", ["G-LABELLED-THIS", "D-LABELLED-THIS-LOOK-ALIKE"])
def test_a_labelled_this_is_the_outer_instance(run, marker):
    """`this@Press.weight()` in an inner class is Press.weight, also when the inner class declares a `weight`
    of its own (it was resolved as `this.weight()`, the inner member)."""
    at, _ = run
    _edge(at(PLANT, marker, "weight"), P + "Press.weight", "kotlin_labelled_this_outer_member_call")


@pytest.mark.parametrize("marker,name,target", [
    ("P-COMPANION-OVER-TOP-LEVEL", "spares", "Press.Companion.spares"),   # a package `spares()` exists too
    ("P-OWN-COMPANION", "defaults", "Press.Companion.defaults"),
    ("S-NESTED-OUTER-COMPANION", "defaults", "Press.Companion.defaults"),
])
def test_a_companion_member_is_in_scope_before_any_package_function(run, marker, name, target):
    """Called without a qualifier from a member of the class, or of a class nested in it. The companion was not
    looked at: with a package function of the same name the call went there, without one it was unresolved."""
    at, _ = run
    _edge(at(PLANT, marker, name), P + target, "kotlin_static_scope_companion_member_call")


def test_a_package_function_does_not_take_a_call_an_external_supertype_may_answer(run):
    """`interrupt()` in a `Thread` subclass, with a package `interrupt()`: Thread's members are not known here,
    and a member wins over a top-level function, so the package function is a possible callee, not the callee."""
    at, _ = run
    row = at(WORKER, "W-EXTERNAL-PARENT-MEMBER", "interrupt")
    assert row["status"] == "AMBIGUOUS" and not row.get("callee_symbol"), row


def test_a_super_call_with_one_internal_supplier_is_that_declaration(run):
    """`super.status()` in a class whose only supertype is the repository class Machine, which declares
    `status`. Every super call used to be AMBIGUOUS (kotlin_super_call_ambiguous_base)."""
    at, _ = run
    _edge(at(PLANT, "H-SUPER", "status"), P + "Machine.status", "kotlin_super_member_call")
