# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, audit gap G7, superseded by the accuracy overhaul (Go declared targets, owner decision
2026-11-11 / fork patch 0124 extended to Go):

    func Total(s Shape) int { return s.Area() }       // edge to the DECLARED target, shape.go#Shape.Area (0.7)

A call through an interface value has a known declared target: the interface's method. That declaration is the
edge (`go_interface_declared_method_dispatch`, confidence 0.7) and the types that implement the interface keep
their methods in `possible_callee_symbols`. G7 offered the one implementation as a candidate edge of an AMBIGUOUS
call; the call is no longer AMBIGUOUS, so there is no candidate edge.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "go.mod": "module example.com/demo\n\ngo 1.22\n",
    "shape/shape.go":
        "package shape\n\n"
        "type Shape interface { Area() int }\n\n"
        "type Square struct{ N int }\n\n"
        "func (s Square) Area() int { return s.N * s.N }\n\n"
        "type Namer interface { Name() string }\n\n"
        "type Cat struct{}\n\n"
        "func (c Cat) Name() string { return \"cat\" }\n\n"
        "type Dog struct{}\n\n"
        "func (d Dog) Name() string { return \"dog\" }\n\n"
        "func Total(s Shape) int {\n"
        "\treturn s.Area() // C-one-implementation\n"
        "}\n\n"
        "func Hello(n Namer) string {\n"
        "\treturn n.Name() // N-two-implementations\n"
        "}\n",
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
    tmp = tmp_path_factory.mktemp("go-iface-candidates")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg37-go-iface-candidates")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    calls = []
    for p in sorted(work.rglob("call_graph_*.json")):
        calls.extend(json.loads(p.read_text()).get("calls") or [])

    def at(marker):
        line = next(i for i, ln in enumerate(FILES["shape/shape.go"].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "shape/shape.go" and r.get("line") == line]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return bundle, at


def test_one_implementation_the_edge_is_the_declared_method(analysis):
    bundle, at = analysis
    r = at("C-one-implementation")
    assert (r["status"], r["reason"], r["confidence"]) == (
        "RESOLVED_INTERNAL", "go_interface_declared_method_dispatch", 0.7), r
    assert r["callee_symbol"] == "shape/shape.go#Shape.Area", r
    assert r["possible_callee_symbols"] == ["shape/shape.go#Square.Area"], r
    assert "candidate_callee_symbol" not in r
    assert bundle["call_graph"]["candidate_edges"] == []
    assert ("shape/shape.go#Total", "shape/shape.go#Shape.Area") in {
        (e["caller_symbol"], e["callee_symbol"]) for e in bundle["call_graph"]["edges"]}


def test_two_implementations_both_stay_possible(analysis):
    _bundle, at = analysis
    r = at("N-two-implementations")
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "shape/shape.go#Namer.Name"), r
    assert r["possible_callee_symbols"] == ["shape/shape.go#Cat.Name", "shape/shape.go#Dog.Name"], r
