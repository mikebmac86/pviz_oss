# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin extension functions: calls of them on a receiver, and calls inside them on their own receiver.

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
K = "src/main/kotlin/com/acme/"
DOC = K + "text/Doc.kt"
EXT = K + "text/Extensions.kt"
USE = K + "text/Use.kt"
UTIL = K + "util/Strings.kt"
FMT = K + "fmt/Numbers.kt"

FILES = {
    DOC: """\
package com.acme.text

open class Doc {
    fun title(): String = "doc"

    fun close(): Int = 1
}

class Memo : Doc()

class Ledger {
    fun title(): String = "ledger"
}
""",
    EXT: """\
package com.acme.text

import java.util.UUID

fun title(): String = "package"

fun stamp(): Int = 9

fun Doc.summary(): String {
    val t = title() // X-RECEIVER-MEMBER
    val w = words() // X-SIBLING-EXTENSION
    val s = stamp() // X-TOP-LEVEL
    return t + w + s
}

fun Doc.header(): String = this.title() // X-THIS-RECEIVER-MEMBER

fun Doc.words(): Int = 3

fun Memo.words(): Int = 1

fun Doc.close(): Int = 0

fun Doc.trim(): Doc = this

fun <T : Doc> T.frozen(): T = this

fun String.shout(): String = uppercase() // X-BUILTIN-RECEIVER-MEMBER

fun Any.label(): String = toString()

fun UUID.short(): String = toString().take(8)
""",
    UTIL: """\
package com.acme.util

fun String.slug(): String = lowercase()
""",
    FMT: """\
package com.acme.fmt

fun Int.pad(): String = toString().padStart(4)
""",
    USE: """\
package com.acme.text

import com.acme.fmt.*
import com.acme.util.slug
import java.util.UUID

class Shelf(val first: Doc) {
    fun describe(doc: Doc, memo: Memo, ledger: Ledger, name: String, id: UUID): String {
        val a = doc.summary() // U-EXACT-RECEIVER
        val b = memo.summary() // U-SUPERTYPE-RECEIVER
        val c = memo.words() // U-MOST-SPECIFIC-RECEIVER
        val d = doc.close() // U-MEMBER-WINS
        val e = name.shout() // U-STRING-PARAMETER
        val f = "plain".shout() // U-STRING-LITERAL
        val g = name.slug() // U-EXPLICIT-IMPORT
        val h = 7.pad() // U-WILDCARD-IMPORT
        val i = Memo().words() // U-CONSTRUCTED-RECEIVER
        val j = first.words() // U-PROPERTY-RECEIVER
        val k = ledger.title() // U-UNRELATED-MEMBER
        val l = name.trim() // U-STDLIB-LOOK-ALIKE
        val m = id.short() // U-LIBRARY-RECEIVER
        val n = doc.frozen() // U-GENERIC-RECEIVER
        val o = doc.label() // U-ANY-RECEIVER
        return a + b + c + d + e + f + g + h + i + j + k + l + m + n + o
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
    tmp = tmp_path_factory.mktemp("kotlin-extension-dispatch")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    try:
        result = run_pviz_analyzer(repo_path=str(root), job_id="cg58-kotlin-extension-dispatch")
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


D = DOC + "#com.acme.text."
E = EXT + "#com.acme.text."


@pytest.mark.parametrize("marker,name,target", [
    ("U-EXACT-RECEIVER", "summary", E + "Doc::summary"),
    ("U-MOST-SPECIFIC-RECEIVER", "words", E + "Memo::words"),
    ("U-CONSTRUCTED-RECEIVER", "words", E + "Memo::words"),
    ("U-PROPERTY-RECEIVER", "words", E + "Doc::words"),
    ("U-STRING-PARAMETER", "shout", E + "String::shout"),
    ("U-STRING-LITERAL", "shout", E + "String::shout"),
    ("U-LIBRARY-RECEIVER", "short", E + "UUID::short"),
    ("U-EXPLICIT-IMPORT", "slug", UTIL + "#com.acme.util.String::slug"),
    ("U-WILDCARD-IMPORT", "pad", FMT + "#com.acme.fmt.Int::pad"),
])
def test_an_extension_is_chosen_by_the_static_type_of_its_receiver(run, marker, name, target):
    at, _ = run
    _edge(at(USE, marker, name), target, "kotlin_extension_call")


def test_a_member_wins_over_an_extension_of_the_same_signature(run):
    at, _ = run
    row = at(USE, "U-MEMBER-WINS", "close")
    _edge(row, D + "Doc.close", "kotlin_typed_receiver_member_call")
    assert row["callee_symbol"] != E + "Doc::close"


def test_a_same_named_member_of_an_unrelated_class_is_its_own_target(run):
    at, _ = run
    _edge(at(USE, "U-UNRELATED-MEMBER", "title"), D + "Ledger.title", "kotlin_typed_receiver_member_call")


def test_a_library_function_named_like_a_repository_extension_of_another_type_is_no_edge(run):
    at, _ = run
    row = at(USE, "U-STDLIB-LOOK-ALIKE", "trim")
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row
    assert not row.get("possible_callee_symbols"), row
    # `name` is a String and the only repository `trim` is `fun Doc.trim()`: the call leaves the repository
    assert (row["status"], row["reason"]) == ("EXTERNAL", "kotlin_extension_of_other_type_external_receiver"), row


@pytest.mark.parametrize("marker,name,target", [
    ("U-SUPERTYPE-RECEIVER", "summary", "Doc::summary"),
    ("U-GENERIC-RECEIVER", "frozen", "T::frozen"),
    ("U-ANY-RECEIVER", "label", "Any::label"),
])
def test_an_extension_the_rules_do_not_settle_is_never_credited_elsewhere(run, marker, name, target):
    at, _ = run
    _names_no_other_function(at(USE, marker, name), E + target)


def test_inside_an_extension_the_receiver_member_wins_over_the_package_function(run):
    at, _ = run
    row = at(EXT, "X-RECEIVER-MEMBER", "title")
    _edge(row, D + "Doc.title", "kotlin_extension_receiver_member_call")
    assert row["callee_symbol"] != E + "title"
    assert row["caller_symbol"] == E + "Doc::summary"
    _edge(at(EXT, "X-THIS-RECEIVER-MEMBER", "title"), D + "Doc.title", "kotlin_typed_receiver_member_call")


def test_inside_an_extension_a_name_the_receiver_lacks_is_the_package_function(run):
    at, _ = run
    _edge(at(EXT, "X-TOP-LEVEL", "stamp"), E + "stamp", "kotlin_same_package_function_call")


def test_inside_an_extension_unsettled_receiver_calls_are_never_repository_edges_to_other_functions(run):
    at, _ = run
    _names_no_other_function(at(EXT, "X-SIBLING-EXTENSION", "words"), E + "Doc::words")
    # inside `fun Doc.summary()` the implicit receiver is a Doc, and `fun Doc.words()` is the only visible
    # `words`: it is the callee (it was UNRESOLVED)
    row = at(EXT, "X-SIBLING-EXTENSION", "words")
    assert (row["status"], row["callee_symbol"], row["reason"]) == (
        "RESOLVED_INTERNAL", E + "Doc::words", "kotlin_extension_receiver_sibling_extension_call"), row
    row = at(EXT, "X-BUILTIN-RECEIVER-MEMBER", "uppercase")
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row


def test_the_bundle_carries_the_extension_edges(run):
    _, bundle = run
    edges = [e for e in bundle["call_graph"]["edges"] if e["reason"] == "kotlin_extension_call"]
    assert {e["callee_symbol"] for e in edges} == {
        E + "Doc::summary", E + "Doc::words", E + "Memo::words", E + "String::shout", E + "UUID::short",
        UTIL + "#com.acme.util.String::slug", FMT + "#com.acme.fmt.Int::pad",
    }, edges
    assert all(e["caller_symbol"] == USE + "#com.acme.text.Shelf.describe" for e in edges), edges


@pytest.mark.parametrize("marker,name,target", [
    ("U-SUPERTYPE-RECEIVER", "summary", "Doc::summary"),   # `fun Doc.summary()` on a `Memo : Doc`
    ("U-ANY-RECEIVER", "label", "Any::label"),             # `fun Any.label()` on a Doc
])
def test_the_only_applicable_extension_has_a_supertype_receiver(run, marker, name, target):
    """One candidate, declared on a supertype of the receiver, no rival: it is the callee. It was AMBIGUOUS
    (kotlin_extension_ambiguous), as if a supertype receiver always had a competitor."""
    at, _ = run
    _edge(at(USE, marker, name), E + target, "kotlin_extension_call_supertype_receiver")

