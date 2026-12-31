# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 for Kotlin: a constructor call of a type every file sees without an import (kotlin.*,
kotlin.collections.*, java.lang.*: `ByteArray(8)`, `IllegalStateException("x")`, `ReplaceWith("..")`) that no declaration of the
repository supplies is EXTERNAL; one the repository declares under that name is its own (okio: 255 capitalised calls open).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

SRC = (
    "package app\n\n"
    "class ArrayDeque(val n: Int)\n\n"
    "class Box {\n"
    "    fun make(): Any {\n"
    "        val a = ByteArray(8) // E-bytearray\n"
    "        val e = IllegalStateException(\"x\") // E-exception\n"
    "        val d = ArrayDeque(3) // R-own-class\n"
    "        val m = NotAType(1) // O-unknown\n"
    "        return a\n"
    "    }\n"
    "}\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "ktapp"
    for rel, text in {"src/main/kotlin/app/Box.kt": SRC}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg96-kotlin")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _find(rows, marker):
    line = next(i for i, ln in enumerate(SRC.splitlines(), 1) if marker in ln)
    hits = [r for r in rows if r.get("line") == line]
    assert hits, (marker, rows)
    return hits[0]


def test_default_import_types_are_external(rows):
    for marker in ("E-bytearray", "E-exception"):
        r = _find(rows, marker)
        assert r["status"] == "EXTERNAL" and r["reason"] in ("kotlin_default_import_type_constructor_call",
                                                          "kotlin_external_type_constructor_call"), r


def test_a_repository_class_of_the_same_name_is_not_external(rows):
    r = _find(rows, "R-own-class")
    assert r["status"] != "EXTERNAL", r


def test_a_capitalised_name_outside_the_pack_stays_open(rows):
    assert _find(rows, "O-unknown")["status"] != "EXTERNAL"
