# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin qualified calls: repository objects and classes against library types of the same shape.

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
FILES_KT = K + "io/Files.kt"
STORE = K + "io/Store.kt"
CODEC = K + "codec/Codec.kt"

FILES = {
    CODEC: """\
package com.acme.codec

object Codec {
    fun encode(text: String): String = text.reversed()
}

class Loader {
    fun load(): Int = 1
}

class Settings {
    val loader = Loader()
}
""",
    FILES_KT: """\
package com.acme.io

object Files {
    fun exists(path: String): Boolean = path.isNotEmpty()
}

class Token(val text: String) {
    companion object {
        fun randomUUID(): Token = Token("local")
    }
}
""",
    STORE: """\
package com.acme.io

import com.acme.codec.Codec
import com.acme.codec.Loader
import com.acme.codec.Settings
import java.time.Duration as Span
import java.util.UUID

val defaults = Settings()

class Store(val settings: Settings) {
    fun open(path: String, other: Settings): Int {
        val a = java.util.Collections.emptyList<String>() // Q-EXTERNAL-PACKAGE
        val b = java.nio.file.Files.exists(java.nio.file.Paths.get(path)) // Q-EXTERNAL-PACKAGE-LOOK-ALIKE
        val c = Files.exists(path) // Q-INTERNAL-OBJECT
        val d = UUID.randomUUID() // Q-EXTERNAL-IMPORT
        val e = Token.randomUUID() // Q-INTERNAL-COMPANION-LOOK-ALIKE
        val f = Span.ofSeconds(1) // Q-EXTERNAL-IMPORT-ALIAS
        val g = Codec.encode(path) // Q-INTERNAL-IMPORT
        val h = com.acme.codec.Codec.encode(path) // Q-INTERNAL-FULLY-QUALIFIED
        val i = kotlin.math.abs(-1) // Q-EXTERNAL-PACKAGE-FUNCTION
        val j = settings.loader.load() // Q-MEMBER-PROPERTY-CHAIN
        val k = other.loader.load() // Q-PARAMETER-CHAIN
        val l = defaults.loader.load() // Q-TOP-LEVEL-PROPERTY-CHAIN
        val m = Loader().load() // Q-CONSTRUCTED
        val n = UUID(1L, 2L) // Q-EXTERNAL-CONSTRUCTOR
        val o = Token("t") // Q-INTERNAL-CONSTRUCTOR
        val p = listOf(a, b, c) // Q-STDLIB-TOP-LEVEL
        val q = path.let { java.util.Objects.hash(it) } // Q-EXTERNAL-PACKAGE-IN-LAMBDA
        return d.hashCode() + e.text.length + f.nano + g.length + h.length + i + j + k + l + m + n.hashCode() +
            o.text.length + p.size + q
    }
}

fun Settings.snapshot(): List<String> {
    return java.util.Collections.unmodifiableList(listOf("a")) // Q-EXTERNAL-PACKAGE-IN-EXTENSION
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
    tmp = tmp_path_factory.mktemp("kotlin-qualified-external")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    try:
        result = run_pviz_analyzer(repo_path=str(root), job_id="cg59-kotlin-qualified-external")
    finally:
        if old is None:
            os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
        else:
            os.environ["PVIZ_KOTLIN_SEMANTIC"] = old
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    calls = json.loads(next(Path(work).rglob("call_graph_kotlin.json")).read_text())["calls"]

    def at(marker, name):
        line = next(i for i, ln in enumerate(FILES[STORE].splitlines(), 1) if ln.endswith("// " + marker))
        here = [r for r in calls if r.get("caller_file") == STORE and r.get("line") == line]
        hits = [r for r in here if r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, here)
        return hits[0]

    return at, bundle


def _edge(row, target, reason):
    assert (row["status"], row["callee_symbol"], row["reason"]) == ("RESOLVED_INTERNAL", target, reason), row


def _external(row, reason):
    assert (row["status"], row["reason"]) == ("EXTERNAL", reason), row
    assert not row.get("callee_symbol") and not row.get("possible_callee_symbols"), row


IO = FILES_KT + "#com.acme.io."
CD = CODEC + "#com.acme.codec."


@pytest.mark.parametrize("marker,name", [
    ("Q-EXTERNAL-PACKAGE", "emptyList"),
    ("Q-EXTERNAL-PACKAGE-LOOK-ALIKE", "exists"),
    ("Q-EXTERNAL-PACKAGE-FUNCTION", "abs"),
    ("Q-EXTERNAL-PACKAGE-IN-LAMBDA", "hash"),
])
def test_a_call_through_a_library_package_path_is_external(run, marker, name):
    at, _ = run
    _external(at(marker, name), "kotlin_external_package_qualified_call")


@pytest.mark.parametrize("marker,name", [
    ("Q-EXTERNAL-IMPORT", "randomUUID"),
    ("Q-EXTERNAL-IMPORT-ALIAS", "ofSeconds"),
])
def test_a_call_on_an_imported_library_class_is_external(run, marker, name):
    at, _ = run
    _external(at(marker, name), "kotlin_external_import_qualified_call")


def test_a_library_package_path_inside_an_extension_function_is_external(run):
    at, _ = run
    row = at("Q-EXTERNAL-PACKAGE-IN-EXTENSION", "unmodifiableList")
    assert row["status"] == "EXTERNAL" and not row.get("callee_symbol"), row


@pytest.mark.parametrize("marker,name,target,reason", [
    ("Q-INTERNAL-OBJECT", "exists", IO + "Files.exists", "kotlin_object_or_class_qualified_call"),
    ("Q-INTERNAL-COMPANION-LOOK-ALIKE", "randomUUID", IO + "Token.Companion.randomUUID",
     "kotlin_companion_member_call"),
    ("Q-INTERNAL-IMPORT", "encode", CD + "Codec.encode", "kotlin_object_or_class_qualified_call"),
    ("Q-INTERNAL-FULLY-QUALIFIED", "encode", CD + "Codec.encode", "kotlin_object_or_class_qualified_call"),
    ("Q-CONSTRUCTED", "load", CD + "Loader.load", "kotlin_typed_receiver_member_call"),
])
def test_the_repository_declaration_of_the_same_shape_is_an_edge(run, marker, name, target, reason):
    at, _ = run
    _edge(at(marker, name), target, reason)


@pytest.mark.parametrize("marker", ["Q-MEMBER-PROPERTY-CHAIN", "Q-PARAMETER-CHAIN", "Q-TOP-LEVEL-PROPERTY-CHAIN"])
def test_a_dotted_value_chain_is_not_mistaken_for_a_library_package(run, marker):
    at, _ = run
    row = at(marker, "load")
    assert row["status"] != "EXTERNAL", row
    assert row.get("callee_symbol") in (None, CD + "Loader.load"), row
    assert set(row.get("possible_callee_symbols") or ()) <= {CD + "Loader.load"}, row


def test_constructions_of_repository_and_library_classes(run):
    at, _ = run
    _edge(at("Q-INTERNAL-CONSTRUCTOR", "Token"), IO + "Token.<init>", "kotlin_constructor_call")
    _edge(at("Q-CONSTRUCTED", "Loader"), CD + "Loader.<init>", "kotlin_constructor_call")
    _external(at("Q-EXTERNAL-CONSTRUCTOR", "UUID"), "kotlin_external_type_constructor_call")


def test_a_default_import_function_is_external(run):
    at, _ = run
    _external(at("Q-STDLIB-TOP-LEVEL", "listOf"), "kotlin_stdlib_top_level_function_call")


def test_the_bundle_lists_the_library_calls_as_external(run):
    at, bundle = run
    external = [d for d in bundle["call_graph"]["diagnostics"]["external"]
                if d["caller_symbol"] == STORE + "#com.acme.io.Store.open"]
    by_name = {d["callee_name"]: d["reason"] for d in external}
    for name in ("emptyList", "abs", "hash"):
        assert by_name.get(name) == "kotlin_external_package_qualified_call", by_name
    for name in ("randomUUID", "ofSeconds"):
        assert by_name.get(name) == "kotlin_external_import_qualified_call", by_name
    assert "encode" not in by_name and "load" not in by_name, by_name
    line = at("Q-EXTERNAL-PACKAGE", "emptyList")["line"]
    assert [d["line"] for d in external if d["callee_name"] == "emptyList"] == [line], external
    by = bundle["call_graph"]["summary"]["by_language"]["kotlin"]
    assert by["call_sites_total"] == sum(by[k] for k in ("RESOLVED_INTERNAL", "UNRESOLVED", "AMBIGUOUS", "EXTERNAL")), by

