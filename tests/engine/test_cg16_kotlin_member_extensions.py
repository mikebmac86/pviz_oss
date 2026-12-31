# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M7 (measured by tests/accuracy, square/okio): engine patch 0134.

    class ByteString { companion object { fun String.encodeUtf8(): ByteString = .. } }
    import okio.ByteString.Companion.encodeUtf8
    "abc".encodeUtf8()

The compiler-assisted layer names the exact declaration, but member extensions were missing from the callable index, so
the verdict was dropped and the row fell back to the PSI rules, which never resolve a member extension: about 1,200 call
sites in okio (`toPath`, `encodeUtf8`, `decodeHex`, ..) stayed UNRESOLVED. Member extensions are now indexed under their
owner for the compiler evidence to name; the PSI rules alone still never resolve one.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
K = "src/main/kotlin/com/acme/"

FILES = {
    K + "Bytes.kt":
        "package com.acme\n\n"
        "class Bytes(val n: Int) {\n"
        "    fun size(): Int = n\n\n"
        "    companion object {\n"
        "        fun String.encode(): Bytes = Bytes(length)\n"
        "        fun String.decode(): Bytes = Bytes(length / 2)\n"
        "        fun String.decode(strict: Boolean): Bytes = Bytes(if (strict) 1 else 2)\n"
        "        fun ByteArray.wrap(): Bytes = Bytes(size)\n"
        "    }\n"
        "}\n\n"
        "object Tools {\n"
        "    fun Int.twice(): Int = this * 2\n"
        "}\n",
    K + "Use.kt":
        "package com.acme\n\n"
        "import com.acme.Bytes.Companion.decode\n"
        "import com.acme.Bytes.Companion.encode\n"
        "import com.acme.Bytes.Companion.wrap\n"
        "import com.acme.Tools.twice\n\n"
        "fun use(s: String, raw: ByteArray): Int {\n"
        "    val a = \"abc\".encode() // X-literal\n"
        "    val b = s.decode() // X-overload-0\n"
        "    val c = s.decode(true) // X-overload-1\n"
        "    val d = raw.wrap() // X-other-receiver\n"
        "    val e = 2.twice() // X-object\n"
        "    return a.size() + b.size() + c.size() + d.size() + e\n"
        "}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _run(tmp_path_factory, name, semantic):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp(name)
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    if semantic:
        os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
    else:
        os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    try:
        run_pviz_analyzer(repo_path=str(root), job_id=f"cg16-{name}")
    finally:
        if old is None:
            os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
        else:
            os.environ["PVIZ_KOTLIN_SEMANTIC"] = old
    calls = json.loads(next(Path(work).rglob("call_graph_kotlin.json")).read_text())["calls"]
    f = K + "Use.kt"
    lines = FILES[f].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return find


@pytest.fixture(scope="module")
def at(tmp_path_factory):
    return _run(tmp_path_factory, "kotlin-member-extensions", semantic=True)


@pytest.fixture(scope="module")
def at_psi(tmp_path_factory):
    return _run(tmp_path_factory, "kotlin-member-extensions-psi", semantic=False)


@pytest.mark.parametrize("marker,callee,target", [
    ("X-literal", "encode", "com.acme.Bytes.Companion.String.encode"),
    ("X-overload-0", "decode", "com.acme.Bytes.Companion.String.decode()"),
    ("X-overload-1", "decode", "com.acme.Bytes.Companion.String.decode(Boolean)"),
    ("X-other-receiver", "wrap", "com.acme.Bytes.Companion.ByteArray.wrap"),
    ("X-object", "twice", "com.acme.Tools.Int.twice"),
])
def test_an_imported_member_extension_resolves_to_its_declaration(at, marker, callee, target):
    r = at(marker, callee)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "kotlin_semantic_call"), r
    assert r["callee_symbol"] == K + "Bytes.kt#" + target, r


@pytest.mark.parametrize("marker,callee", [("X-literal", "encode"), ("X-overload-1", "decode"), ("X-object", "twice")])
def test_without_compiler_evidence_a_member_extension_is_never_an_edge(at_psi, marker, callee):
    r = at_psi(marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL", r
