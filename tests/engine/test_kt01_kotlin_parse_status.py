# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin files were reported as partly parsed (node parse_status "warn") for constructs the helper reads fully,
and enum entries were counted as classes of their file (see the last test).

The Kotlin helper's declaration walker knew classes, functions, type aliases and properties; anything else became an
`unknown_declaration` problem, and any problem made the whole file "warn":

    class A(val x: Int) {
        init { ... }                            // unknown_declaration:KtClassInitializer
        constructor(s: String) : this(...) {}   // unknown_declaration:KtSecondaryConstructor
    }
    build.gradle.kts                            // unknown_declaration:KtScript (every script)

Measured on this suite's fixture with the image before the fix: both scripts and A.kt were "warn", B.kt (none of
these) "ok". An init block and a secondary constructor declare no symbol of their own (their calls are call sites of
`<class>.<init>`); a script's declarations are top-level declarations.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "settings.gradle.kts": 'rootProject.name = "x"\n',
    "build.gradle.kts": 'plugins { kotlin("jvm") version "2.0.0" }\n',
    "src/main/kotlin/p/A.kt":
        "package p\n\n"
        "class A(val x: Int) {\n"
        "    init { require(x > 0) }  // INIT\n"
        "    constructor(s: String) : this(s.length) { log(s) }  // SECONDARY\n"
        "    fun log(s: String) = println(s)\n"
        "}\n",
    "src/main/kotlin/p/B.kt": "package p\n\nfun b(): Int = A(1).x\n",
    "tools/gen.kts": "fun helper(): Int = 1\nprintln(helper())  // SCRIPT\n",
    "src/main/kotlin/p/Color.kt": 'package p\n\nenum class Color { RED, GREEN { override fun toString() = "g" } }\nclass Box\n',
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def analysis(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("kt01")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="kt01-kotlin-parse-status")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    calls = json.loads(next(work.rglob("call_graph_kotlin.json")).read_text())["calls"]
    return bundle, calls


def test_init_blocks_secondary_constructors_and_scripts_are_fully_parsed(analysis):
    bundle, _ = analysis
    status = {path: bundle["nodes"][path].get("parse_status") for path in FILES}
    assert status == {path: "ok" for path in FILES}, status
    assert bundle["meta"]["analysis_health"] == "complete"


def test_calls_in_init_blocks_secondary_constructors_and_scripts_are_still_call_sites(analysis):
    _, calls = analysis

    def at(marker, name):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        return [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == name]

    assert len(at("INIT", "require")) == 1
    assert len(at("SECONDARY", "log")) == 1
    # Not asserted: a script's top-level statements are not call sites (no named caller). Unchanged by this fix:
    # the image before it recorded no call of any .kts file either (mostly Gradle DSL calls).
    assert at("SCRIPT", "helper") == []


def test_enum_entries_are_not_classes_of_the_file(analysis):
    """KtEnumEntry is a KtClass in the PSI, and the helper recorded each entry as a class: measured before the fix,
    this node's classes were ['Box', 'GREEN', 'RED'] and its declared types listed both entries too."""
    bundle, _ = analysis
    node = bundle["nodes"]["src/main/kotlin/p/Color.kt"]
    assert node["classes"] == ["Box"] and node["declared_types"] == ["Box", "Color"] and node["enums"] == ["Color"]
    assert node["language_facts"]["kotlin"]["classes"] == ["Box"]
