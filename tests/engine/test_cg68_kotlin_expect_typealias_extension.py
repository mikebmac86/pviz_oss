# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin: an extension of an `expect` class whose `actual` is a typealias applies to the aliased type.

okio declares `expect class Lock` and `expect inline fun <T> Lock.withLock(..)` in common code, and on the JVM
`actual typealias Lock = ReentrantLock`. A test then writes `val lock: ReentrantLock = ..; lock.withLock { }`:
that is okio's extension, because Lock IS ReentrantLock there.

The rule "a call on an outside type that only look-alike extensions name is external" (open defect K13) read
the `expect class Lock` as a repository class that ReentrantLock cannot be, and called those calls EXTERNAL
(found by the accuracy corpus: 12 calls in okio). An extension whose receiver type has more than one
declaration, or is a typealias, now never makes that verdict.

Run with the semantic helper off, as the K13 tests: the rows are the syntactic rules' own answer.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

COMMON = "src/commonMain/kotlin/okio/Platform.kt"
JVM = "src/jvmMain/kotlin/okio/JvmPlatform.kt"
TEST = "src/jvmTest/kotlin/okio/LockTest.kt"
FILES = {
    "build.gradle.kts": 'plugins { kotlin("multiplatform") version "1.9.22" }\n',
    COMMON: """\
package okio

expect class Lock

expect inline fun <T> Lock.withLock(action: () -> T): T

class Doc

fun Doc.trim(): Doc = this
""",
    JVM: """\
package okio

import java.util.concurrent.locks.ReentrantLock

actual typealias Lock = ReentrantLock

actual inline fun <T> Lock.withLock(action: () -> T): T {
    lock()
    try {
        return action()
    } finally {
        unlock()
    }
}
""",
    TEST: """\
package okio

import java.util.concurrent.locks.ReentrantLock

class LockTest {
    val lock: ReentrantLock = ReentrantLock()

    fun signaled(): Int = lock.withLock { 1 } // ACTUAL-TYPEALIAS-RECEIVER

    fun trimmed(name: String): String = name.trim() // PLAIN-LOOK-ALIKE
}
""",
}


@pytest.fixture(scope="module")
def at(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg68")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    try:
        run_pviz_analyzer(repo_path=str(root), job_id="cg68-expect-typealias")
    finally:
        if old is None:
            os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
        else:
            os.environ["PVIZ_KOTLIN_SEMANTIC"] = old
    calls = json.loads(next(work.rglob("call_graph_kotlin.json")).read_text(encoding="utf-8"))["calls"]

    def find(marker, name):
        line = next(i for i, ln in enumerate(FILES[TEST].splitlines(), 1) if ln.rstrip().endswith("// " + marker))
        hits = [r for r in calls if r.get("caller_file") == TEST and r.get("line") == line and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, hits)
        return hits[0]

    return find


def test_an_extension_of_an_expect_class_aliased_to_the_receiver_type_is_never_called_external(at):
    row = at("ACTUAL-TYPEALIAS-RECEIVER", "withLock")
    assert row["status"] != "EXTERNAL", row
    assert row["reason"] != "kotlin_extension_of_other_type_external_receiver", row


def test_a_plain_look_alike_still_leaves_the_repository(at):
    row = at("PLAIN-LOOK-ALIKE", "trim")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "kotlin_extension_of_other_type_external_receiver"), row
