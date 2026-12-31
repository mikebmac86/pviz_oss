# SPDX-License-Identifier: AGPL-3.0-only
"""Java calls of a Kotlin Multiplatform class.

Kotlin Multiplatform declares a class once as `expect` (common source set) and once more as `actual` per
platform. Exposed to Java as they stand, every method had two or three declarations and each Java call of one
was AMBIGUOUS (okio: 173 of 587 Java call sites). They are one class; the static target is the `expect`
declaration, the convention Kotlin's own calls already follow.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
COMMON = "lib/src/commonMain/kotlin/demo/Buffer.kt"
JVM = "lib/src/jvmMain/kotlin/demo/Buffer.kt"
NATIVE = "lib/src/nativeMain/kotlin/demo/Buffer.kt"
JAVA = "lib/src/jvmTest/java/demo/UseBuffer.java"

FILES = {
    COMMON:
        "package demo\n\n"
        "expect class Buffer() {\n"
        "    fun size(): Long\n"
        "    fun clear()\n"
        "}\n",
    JVM:
        "package demo\n\n"
        "actual class Buffer actual constructor() {\n"
        "    actual fun size(): Long = 0L\n"
        "    actual fun clear() {}\n"
        "}\n",
    NATIVE:
        "package demo\n\n"
        "actual class Buffer actual constructor() {\n"
        "    actual fun size(): Long = 1L\n"
        "    actual fun clear() {}\n"
        "}\n",
    JAVA:
        "package demo;\n\n"
        "public class UseBuffer {\n"
        "    long run(Buffer buffer) {\n"
        "        Buffer made = new Buffer(); // NEW\n"
        "        made.clear(); // CLEAR\n"
        "        return buffer.size(); // SIZE\n"
        "    }\n"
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
    tmp = tmp_path_factory.mktemp("java-kotlin-mpp")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg46-java-kotlin-mpp")
    assert json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["meta"]["analysis_health"] == "complete"
    rows = []
    for p in sorted(work.rglob("call_graph_java.json")):
        rows.extend(json.loads(p.read_text()).get("calls") or [])

    def find(marker, name):
        line = next(i for i, ln in enumerate(FILES[JAVA].splitlines(), 1) if marker in ln)
        hits = [r for r in rows if r.get("line") == line and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, [r for r in rows if r.get("line") == line])
        return hits[0]

    return find


@pytest.mark.parametrize("marker,name,member", [("NEW", "<init>", "<init>"), ("CLEAR", "clear", "clear"),
                                                ("SIZE", "size", "size")])
def test_the_expect_declaration_is_the_target(at, marker, name, member):
    row = at(marker, name)
    assert (row["status"], row["callee_file"], row["callee_symbol"]) == \
        ("RESOLVED_INTERNAL", COMMON, f"{COMMON}#demo.Buffer.{member}"), row
