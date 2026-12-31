# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M7 (measured by tests/accuracy, square/okio): engine patch 0135.

Two expect / actual gaps kept about 1,400 okio call sites without an edge:

  - the helper matched an `actual` member to its `expect` counterpart by FQ name and parameter COUNT, so overloads with
    the same count (`write(ByteArray)` / `write(ByteString)`) had no unique counterpart and the call stayed AMBIGUOUS
    (`kotlin_typed_receiver_member_ambiguous`, `kotlin_semantic_duplicate_declaration`). The key now carries the written
    parameter types;
  - an extension called on an expect / actual class was never trusted (the compiler sees ONE version of the class, another
    version could have a member of that name). The helper now checks every declaration of the class, inherited members
    included, and marks the call (`rxn`) when none has such a member.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
C, J, N = "lib/src/commonMain/kotlin/com/acme/", "lib/src/jvmMain/kotlin/com/acme/", "lib/src/nativeMain/kotlin/com/acme/"

FILES = {
    C + "Buf.kt":
        "package com.acme\n\n"
        "class Bytes(val n: Int)\n\n"
        "expect class Buf() {\n"
        "    fun write(source: ByteArray): Buf\n"
        "    fun write(source: Bytes): Buf\n"
        "    fun size(): Int\n"
        "}\n",
    J + "Buf.kt":
        "package com.acme\n\n"
        "actual class Buf actual constructor() {\n"
        "    actual fun write(source: ByteArray): Buf = this\n"
        "    actual fun write(source: Bytes): Buf = this\n"
        "    actual fun size(): Int = 0\n"
        "    fun jvmExtra(): Int = 1\n"
        "}\n",
    N + "Buf.kt":
        "package com.acme\n\n"
        "actual class Buf actual constructor() {\n"
        "    actual fun write(source: ByteArray): Buf = this\n"
        "    actual fun write(source: Bytes): Buf = this\n"
        "    actual fun size(): Int = 0\n"
        "}\n",
    C + "Ext.kt":
        "package com.acme\n\n"
        "fun Buf.commonClear(): Int = 0\n\n"
        "fun Buf.jvmExtra(): Int = 2\n",
    C + "Use.kt":
        "package com.acme\n\n"
        "fun use(b: Buf, raw: ByteArray, bytes: Bytes): Int {\n"
        "    b.write(raw) // E-overload-array\n"
        "    b.write(bytes) // E-overload-bytes\n"
        "    b.commonClear() // E-extension\n"
        "    b.jvmExtra() // E-extension-shadowed-on-jvm\n"
        "    return b.size() // E-plain\n"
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
    tmp = tmp_path_factory.mktemp("kotlin-expect-actual")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
    try:
        run_pviz_analyzer(repo_path=str(root), job_id="cg17-kotlin-expect-actual")
    finally:
        if old is not None:
            os.environ["PVIZ_KOTLIN_SEMANTIC"] = old
    calls = json.loads(next(Path(work).rglob("call_graph_kotlin.json")).read_text())["calls"]
    f = C + "Use.kt"
    lines = FILES[f].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return find


@pytest.mark.parametrize("marker,target", [
    ("E-overload-array", "com.acme.Buf.write(ByteArray)"),
    ("E-overload-bytes", "com.acme.Buf.write(Bytes)"),
])
def test_an_overloaded_member_of_an_expect_class_resolves_to_its_expect_declaration(at, marker, target):
    r = at(marker, "write")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == C + "Buf.kt#" + target, r


def test_an_extension_no_version_of_the_class_declares_is_the_target(at):
    r = at("E-extension", "commonClear")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == C + "Ext.kt#com.acme.Buf::commonClear", r


def test_an_extension_one_actual_declares_as_a_member_is_never_the_edge(at):
    """On the JVM `b.jvmExtra()` is the member of the actual class, elsewhere the extension: no single target."""
    r = at("E-extension-shadowed-on-jvm", "jvmExtra")
    assert r["status"] != "RESOLVED_INTERNAL" or not r["callee_symbol"].endswith("Buf::jvmExtra"), r


def test_a_plain_member_still_resolves_to_the_expect_declaration(at):
    r = at("E-plain", "size")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].startswith(C + "Buf.kt#com.acme.Buf.size"), r
