# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, findings M5-M7 (measured by tests/accuracy): engine patch 0124.

Owner decision 2026-11-11: when a call's DECLARED target is known but the run-time target may be an override
(a receiver typed by a base class or interface, a trait method called through `self` / `dyn Trait` / a generic),
the declared target is the edge. It is marked as dispatch (its own reason, confidence 0.7) and the overrides that
may run instead stay listed as possible callees. Before, such a call was AMBIGUOUS with no edge, which is why the
baseline recall was 44% on google/gson and 46% on square/okio. Java is covered in test_cr01_call_resolution.py.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

KOTLIN = {
    "src/main/kotlin/demo/Shapes.kt":
        "package demo\n\n"
        "open class Shape {\n    open fun area(): Int = 0\n}\n\n"
        "class Square : Shape() {\n    override fun area(): Int = 1\n}\n\n"
        "interface Store {\n    fun put()\n}\n\n"
        "class MemStore : Store {\n    override fun put() {}\n}\n\n"
        "class Plain {\n    fun only(): Int = 2\n}\n",
    "src/main/kotlin/demo/Use.kt":
        "package demo\n\n"
        "fun use(s: Shape, st: Store, p: Plain): Int {\n"
        "    st.put()\n"
        "    p.only()\n"
        "    return s.area()\n"
        "}\n",
}
RUST = {
    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs":
        "pub trait Matcher {\n"
        "    fn find(&self) -> u32;\n"
        "    fn check(&self) -> u32 {\n        self.find()\n    }\n"
        "}\n\n"
        "pub struct A;\n\nimpl Matcher for A {\n    fn find(&self) -> u32 {\n        1\n    }\n}\n\n"
        "pub struct B;\n\nimpl Matcher for B {\n    fn find(&self) -> u32 {\n        2\n    }\n}\n\n"
        "pub fn run(m: &dyn Matcher) -> u32 {\n    m.find()\n}\n",
}


def _analyze(tmp_path_factory, name, tree):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / name
    for rel, text in tree.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=f"cg06-{name}")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def kotlin(tmp_path_factory):
    return _analyze(tmp_path_factory, "kotlin-dispatch", KOTLIN)


@pytest.fixture(scope="module")
def rust(tmp_path_factory):
    return _analyze(tmp_path_factory, "rust-dispatch", RUST)


def _edges(bundle, caller_suffix):
    return {e["callee_symbol"].split("#", 1)[1].split("(")[0]: e
            for e in bundle["call_graph"]["edges"] if e["caller_symbol"].endswith(caller_suffix)}


def test_kotlin_declared_member_is_the_edge(kotlin):
    edges = _edges(kotlin, "demo.use")
    area, put = edges["demo.Shape.area"], edges["demo.Store.put"]
    for e in (area, put):
        assert "declared_member_virtual_dispatch" in e["reason"] and e["confidence"] == 0.7, e
    assert "demo.Square.area" not in edges and "demo.MemStore.put" not in edges      # never the override


def test_kotlin_exact_calls_are_unchanged(kotlin):
    only = _edges(kotlin, "demo.use")["demo.Plain.only"]                             # final class, no override
    assert "virtual_dispatch" not in only["reason"] and only["confidence"] > 0.7, only


def test_rust_trait_declaration_is_the_edge(rust):
    by_caller = {}
    for e in rust["call_graph"]["edges"]:
        by_caller.setdefault(e["caller_symbol"].split("#", 1)[1], []).append(e)
    for caller in ("Matcher.check", "run"):                                          # self.find() and dyn Matcher
        hits = [e for e in by_caller.get(caller, []) if e["callee_symbol"].endswith("#Matcher.find")]
        assert len(hits) == 1, (caller, by_caller.get(caller))
        assert hits[0]["reason"] == "rust_trait_declared_method_dispatch" and hits[0]["confidence"] == 0.7, hits[0]
    assert not [e for es in by_caller.values() for e in es if e["callee_symbol"].endswith(("#A.find", "#B.find"))]


def test_runs_stay_complete(kotlin, rust):
    assert kotlin["meta"]["analysis_health"] == "complete" and rust["meta"]["analysis_health"] == "complete"
