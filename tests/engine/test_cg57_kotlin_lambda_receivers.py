# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin calls inside lambdas (with and without a receiver) and calls of function-typed values.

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
K = "src/main/kotlin/com/acme/html/"
TAG = K + "Tag.kt"
PAGE = K + "Page.kt"
DSL = K + "dsl/Panel.kt"

FILES = {
    TAG: """\
package com.acme.html

class Tag(val name: String) {
    fun attr(key: String): Tag = this

    fun text(value: String): Tag = this

    fun child(init: Tag.() -> Unit): Tag {
        val nested = Tag("child")
        nested.init() // T-RECEIVER-PARAMETER-INVOKED
        return nested
    }
}

typealias TagInit = Tag.() -> Unit

fun tag(name: String, init: Tag.() -> Unit): Tag {
    val created = Tag(name)
    created.init()
    return created
}

fun styled(init: TagInit): Tag = tag("span", init) // T-PASSES-PARAMETER-ON

fun optional(init: (Tag.() -> Unit)?): Tag = Tag("optional")

fun both(before: () -> Unit, init: Tag.() -> Unit): Tag {
    before()
    return tag("both", init)
}

fun compose(block: StringBuilder.() -> Unit): String = StringBuilder().apply(block).toString()

fun each(times: Int, action: (Int) -> Unit) {
    for (i in 0 until times) {
        action(i) // T-FUNCTION-PARAMETER-INVOKED
    }
}

fun attr(key: String): Int = key.length

fun footer(): Int = 1

fun validate(input: String): Boolean = input.isNotEmpty()

fun accept(input: String, validate: (String) -> Boolean): Boolean {
    return validate(input) // T-PARAMETER-SHADOWS-FUNCTION
}

fun banner(footer: String): Int {
    return footer() + footer.length // T-STRING-PARAMETER-IS-NOT-CALLABLE
}

fun screen(input: String): Boolean {
    val validate = { text: String -> text.length > 3 }
    return validate(input) // T-LOCAL-LAMBDA-SHADOWS-FUNCTION
}

fun closing(): Int {
    fun footer(): Int = 2
    return footer() // T-LOCAL-FUNCTION-SHADOWS-FUNCTION
}
""",
    DSL: """\
package com.acme.html.dsl

import com.acme.html.Tag

fun panel(init: Tag.() -> Unit): Tag {
    val created = Tag("panel")
    created.init()
    return created
}
""",
    PAGE: """\
package com.acme.html

import com.acme.html.dsl.panel

class Page {
    fun attr(key: String): Int = 0

    fun title(): String = "title"

    fun section(init: Tag.() -> Unit): Tag = tag("section", init)

    fun viaMemberHost(): Tag = section {
        attr("member") // P-MEMBER-HOST-RECEIVER-MEMBER
    }

    fun viaImportedHost(): Tag = panel {
        attr("imported") // P-IMPORTED-HOST-RECEIVER-MEMBER
    }

    fun viaNamedArgument(): Tag = tag(name = "named", init = {
        attr("named") // P-NAMED-ARGUMENT-RECEIVER-MEMBER
    })

    fun viaPositionalArgument(): Tag = tag("positional", {
        attr("positional") // P-POSITIONAL-ARGUMENT-RECEIVER-MEMBER
    })

    fun viaMixedHost(): Tag = both({
        attr("before") // P-MIXED-HOST-PLAIN-LAMBDA
    }) {
        attr("after") // P-MIXED-HOST-RECEIVER-LAMBDA
    }

    fun viaLibraryReceiver(): String = compose {
        append("x") // P-LIBRARY-RECEIVER-MEMBER
    }

    fun render(): Tag = tag("div") {
        attr("id") // P-HOST-RECEIVER-MEMBER
        title() // P-HOST-RECEIVER-LACKS-NAME
        footer() // P-HOST-TOP-LEVEL
    }

    fun viaAlias(): Tag = styled {
        text("alias") // P-ALIAS-RECEIVER-MEMBER
    }

    fun viaNullable(): Tag = optional {
        text("nullable") // P-NULLABLE-RECEIVER-MEMBER
    }

    fun nested(): Tag = tag("ul") {
        child {
            text("item") // P-NESTED-RECEIVER-MEMBER
        }
    }

    fun loop() {
        each(3) {
            title() // P-PLAIN-LAMBDA-CLASS-MEMBER
        }
    }

    fun viaWith(target: Tag) {
        with(target) {
            attr("with") // P-WITH-RECEIVER-MEMBER
        }
    }

    fun viaApply(target: Tag) {
        target.apply {
            attr("apply") // P-APPLY-RECEIVER-MEMBER
        }
    }

    fun viaRun(target: Tag): String = target.run {
        title() // P-RUN-RECEIVER-LACKS-NAME
    }

    fun viaLet(target: Tag): String = target.let {
        title() // P-LET-CLASS-MEMBER
    }

    fun viaSelfApply(): Page = apply {
        title() // P-SELF-APPLY-CLASS-MEMBER
    }

    fun viaBuildString(): String = buildString {
        append("x") // P-BUILDSTRING-APPEND
        title() // P-BUILDSTRING-CLASS-MEMBER
    }

    fun viaForEach(tags: List<Tag>) {
        tags.forEach { item ->
            item.attr("each") // P-LAMBDA-PARAMETER-RECEIVER
            title() // P-FOREACH-CLASS-MEMBER
        }
    }
}

fun standalone(): Tag = tag("p") {
    attr("free") // F-HOST-RECEIVER-MEMBER
    footer() // F-HOST-TOP-LEVEL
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
    tmp = tmp_path_factory.mktemp("kotlin-lambda-receivers")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    try:
        result = run_pviz_analyzer(repo_path=str(root), job_id="cg57-kotlin-lambda-receivers")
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


def _no_edge(row, reason):
    # accuracy overhaul: a function-typed parameter invoked is DYNAMIC (decided at run time); still no edge
    assert row["status"] in ("UNRESOLVED", "DYNAMIC") and row["reason"] == reason, row
    assert not row.get("callee_symbol") and not row.get("possible_callee_symbols"), row


T = TAG + "#com.acme.html."
PG = PAGE + "#com.acme.html."


@pytest.mark.parametrize("marker,name,target", [
    ("P-HOST-RECEIVER-MEMBER", "attr", "Tag.attr"),
    ("P-MEMBER-HOST-RECEIVER-MEMBER", "attr", "Tag.attr"),
    ("P-IMPORTED-HOST-RECEIVER-MEMBER", "attr", "Tag.attr"),
    ("P-NAMED-ARGUMENT-RECEIVER-MEMBER", "attr", "Tag.attr"),
    ("P-POSITIONAL-ARGUMENT-RECEIVER-MEMBER", "attr", "Tag.attr"),
    ("P-MIXED-HOST-RECEIVER-LAMBDA", "attr", "Tag.attr"),
    ("P-ALIAS-RECEIVER-MEMBER", "text", "Tag.text"),
    ("P-NULLABLE-RECEIVER-MEMBER", "text", "Tag.text"),
    ("P-APPLY-RECEIVER-MEMBER", "attr", "Tag.attr"),
])
def test_a_lambda_with_receiver_calls_the_receiver_member_not_the_class_or_package_one(run, marker, name, target):
    at, _ = run
    row = at(PAGE, marker, name)
    _edge(row, T + target, "kotlin_receiver_lambda_member_call")
    assert row["callee_symbol"] not in (PG + "Page.attr", T + "attr")


def test_a_receiver_lambda_outside_any_class(run):
    at, _ = run
    _edge(at(PAGE, "F-HOST-RECEIVER-MEMBER", "attr"), T + "Tag.attr", "kotlin_receiver_lambda_member_call")
    _edge(at(PAGE, "F-HOST-TOP-LEVEL", "footer"), T + "footer", "kotlin_same_package_function_call")


@pytest.mark.parametrize("marker", [
    "P-HOST-RECEIVER-LACKS-NAME", "P-RUN-RECEIVER-LACKS-NAME", "P-PLAIN-LAMBDA-CLASS-MEMBER", "P-LET-CLASS-MEMBER",
    "P-SELF-APPLY-CLASS-MEMBER", "P-FOREACH-CLASS-MEMBER",
])
def test_a_name_the_lambda_receiver_lacks_is_the_enclosing_class_member(run, marker):
    at, _ = run
    _edge(at(PAGE, marker, "title"), PG + "Page.title", "kotlin_self_class_method_call")


def test_the_argument_slot_decides_whether_the_lambda_has_a_receiver(run):
    at, _ = run
    _edge(at(PAGE, "P-MIXED-HOST-PLAIN-LAMBDA", "attr"), PG + "Page.attr", "kotlin_self_class_method_call")
    _edge(at(PAGE, "P-MIXED-HOST-RECEIVER-LAMBDA", "attr"), T + "Tag.attr", "kotlin_receiver_lambda_member_call")


def test_a_name_neither_receiver_nor_class_declares_is_the_package_function(run):
    at, _ = run
    _edge(at(PAGE, "P-HOST-TOP-LEVEL", "footer"), T + "footer", "kotlin_same_package_function_call")


def test_a_string_builder_member_inside_build_string_is_a_library_call(run):
    at, _ = run
    row = at(PAGE, "P-BUILDSTRING-APPEND", "append")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "kotlin_library_receiver_member_call"), row
    assert not row.get("callee_symbol"), row


@pytest.mark.parametrize("marker,name,target", [
    ("P-WITH-RECEIVER-MEMBER", "attr", T + "Tag.attr"),
    ("P-NESTED-RECEIVER-MEMBER", "text", T + "Tag.text"),
    ("P-LAMBDA-PARAMETER-RECEIVER", "attr", T + "Tag.attr"),
    ("P-BUILDSTRING-CLASS-MEMBER", "title", PG + "Page.title"),
])
def test_a_receiver_the_rules_cannot_type_never_yields_an_edge_to_another_function(run, marker, name, target):
    at, _ = run
    assert at(PAGE, marker, name).get("callee_symbol") in (None, target)


def test_a_library_receiver_lambda_never_yields_a_repository_edge(run):
    at, _ = run
    row = at(PAGE, "P-LIBRARY-RECEIVER-MEMBER", "append")
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row
    # the host's parameter is `StringBuilder.() -> Unit` (no import: Kotlin's default kotlin.text name), so
    # `append` is StringBuilder's: the call leaves the repository (it was UNRESOLVED)
    assert (row["status"], row["reason"]) == ("EXTERNAL", "kotlin_library_receiver_member_call"), row


@pytest.mark.parametrize("marker,name", [
    ("T-FUNCTION-PARAMETER-INVOKED", "action"),
    ("T-PARAMETER-SHADOWS-FUNCTION", "validate"),
    ("T-LOCAL-LAMBDA-SHADOWS-FUNCTION", "validate"),
])
def test_calling_a_function_typed_value_is_not_a_call_of_the_function_of_its_name(run, marker, name):
    at, _ = run
    _no_edge(at(TAG, marker, name), "kotlin_local_callable_value_call")


def test_a_local_function_shadows_the_package_function(run):
    at, _ = run
    _no_edge(at(TAG, "T-LOCAL-FUNCTION-SHADOWS-FUNCTION", "footer"), "kotlin_local_function_call")


def test_a_parameter_that_cannot_be_invoked_does_not_shadow_the_function(run):
    at, _ = run
    _edge(at(TAG, "T-STRING-PARAMETER-IS-NOT-CALLABLE", "footer"), T + "footer", "kotlin_same_package_function_call")
    _edge(at(TAG, "T-PASSES-PARAMETER-ON", "tag"), T + "tag", "kotlin_same_package_function_call")


def test_invoking_a_receiver_function_parameter_is_never_a_repository_edge(run):
    at, _ = run
    row = at(TAG, "T-RECEIVER-PARAMETER-INVOKED", "init")
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row


def test_the_bundle_lists_the_function_value_calls_as_unresolved_or_dynamic(run):
    """Accuracy overhaul: a function-typed PARAMETER invoked is DYNAMIC (decided at run time); an invocable local
    value (a lambda, may be known code) stays UNRESOLVED."""
    _, bundle = run
    diag = bundle["call_graph"]["diagnostics"]
    rows = [(d["callee_name"], st) for st in ("unresolved", "dynamic") for d in diag.get(st) or ()
            if d["reason"] == "kotlin_local_callable_value_call"]
    names = sorted(n for n, _ in rows)
    assert names == ["action", "before", "validate", "validate"], names
    assert ("action", "dynamic") in rows and ("validate", "unresolved") in rows, rows
    edges = [e for e in bundle["call_graph"]["edges"] if e["reason"] == "kotlin_receiver_lambda_member_call"]
    assert {e["callee_symbol"] for e in edges} == {T + "Tag.attr", T + "Tag.text", T + "Tag.child"}, edges


def test_invoking_a_function_typed_parameter_on_a_receiver_is_not_a_library_call(run):
    """`nested.init()` with `init: Tag.() -> Unit` a parameter of the caller: a function value is called. It was
    counted EXTERNAL because no declaration of the repository is named `init`."""
    at, _ = run
    row = at(TAG, "T-RECEIVER-PARAMETER-INVOKED", "init")
    assert row["status"] == "UNRESOLVED" and not row.get("callee_symbol"), row

