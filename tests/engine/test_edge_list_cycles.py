# SPDX-License-Identifier: AGPL-3.0-only
"""The edge-list slice says which links count toward a cycle.

The analyzer leaves test-only and non-structural edges out of its cycle graph and records only the outcome
(node.scc_id / scc_size). A reader who recomputed cycles from the plain edge list therefore found larger cycles than
the analyzer reports (tokio, Kotlin, Go). The slice now carries the analyzer's membership (`cycles.components`) and
the links that do not count (`cycles.not_cycle_links`).

Runs inside the backend image (/app), or from a checkout (backend/ next to tests/).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_BACKEND = Path("/app") if Path("/app/pviz_engine").is_dir() else Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(_BACKEND / "pviz_engine" / "slicer"))
sys.path.insert(0, str(_BACKEND / "pviz_engine" / "saas_analyzer"))

from pviz_slicer.loader import load_bundle  # noqa: E402
from pviz_slicer.tools.edge_list import _edge_cycle_exclusion, compute_edge_list  # noqa: E402

TEST_ONLY = {"production": False, "test": True}
MIXED = {"production": True, "test": True}


def _slice(tmp_path, nodes, edges, sccs):
    """Run a small bundle through the real loader and the edge-list slice."""
    bundle = {
        "schema_version": "test",
        "meta": {"repo": "t"},
        "nodes": {
            n: {"node_id": n, "file": n, "scc_id": sccs.get(n, n), "scc_size": sum(1 for v in sccs.values() if v == sccs.get(n, n)) or 1}
            for n in nodes
        },
        "edges": edges,
        "summary": {},
    }
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(bundle), encoding="utf8")
    return compute_edge_list(load_bundle(path))


def _decode(result, table):
    ids = result["node_ids"]
    return {why: sorted((ids[int(s)], ids[d]) for s, ds in by_src.items() for d in ds) for why, by_src in table.items()}


def test_components_are_the_analyzers_and_excluded_links_are_named(tmp_path):
    # a <-> b is a real cycle. c only closes a loop through a test-only edge, d through a `mod` declaration.
    nodes = ["a", "b", "c", "d"]
    edges = [
        {"src": "a", "dst": "b", "kind": "import"},
        {"src": "b", "dst": "a", "kind": "import"},
        {"src": "a", "dst": "c", "kind": "import"},
        {"src": "c", "dst": "a", "kind": "import", "scope": TEST_ONLY},
        {"src": "a", "dst": "d", "kind": "import"},
        {"src": "d", "dst": "a", "kind": "rust:dep:internal", "structural": False},
    ]
    result = _slice(tmp_path, nodes, edges, sccs={"a": "a", "b": "a"})
    cycles = result["cycles"]
    ids = result["node_ids"]

    assert [(row[0], row[1], sorted(ids[i] for i in row[2])) for row in cycles["components"]] == [("a", 2, ["a", "b"])]
    assert _decode(result, cycles["not_cycle_links"]) == {"test_only": [("c", "a")], "non_structural": [("d", "a")]}
    assert cycles["summary"] == {"components": 1, "cycle_nodes": 2, "not_cycle_links": {"test_only": 1, "non_structural": 1}}
    # nothing else about the slice moved: every edge is still listed exactly once
    assert result["summary"]["total_edges"] == len(edges)


def test_a_pair_is_excluded_only_when_every_edge_between_the_files_is(tmp_path):
    nodes = ["a", "b", "c", "d"]
    edges = [
        # a -> b has one excluded and one counting edge: the link counts
        {"src": "a", "dst": "b", "kind": "import", "structural": False},
        {"src": "a", "dst": "b", "kind": "import"},
        # a -> c: test-only and non-structural together: named non_structural (a mix is not purely test-only)
        {"src": "a", "dst": "c", "kind": "import", "scope": TEST_ONLY},
        {"src": "a", "dst": "c", "kind": "import", "structural": False},
        # a -> d: a scope that is both production and test is not test-only
        {"src": "a", "dst": "d", "kind": "import", "scope": MIXED},
    ]
    result = _slice(tmp_path, nodes, edges, sccs={})
    assert _decode(result, result["cycles"]["not_cycle_links"]) == {"test_only": [], "non_structural": [("a", "c")]}


def test_self_edges_and_edges_to_unknown_files_are_not_listed(tmp_path):
    nodes = ["a", "b"]
    edges = [
        {"src": "a", "dst": "a", "kind": "import", "structural": False},
        {"src": "a", "dst": "missing", "kind": "import", "structural": False},
        {"src": "a", "dst": "b", "kind": "import"},
    ]
    result = _slice(tmp_path, nodes, edges, sccs={})
    assert result["cycles"]["not_cycle_links"] == {"test_only": {}, "non_structural": {}}


def test_a_bundle_with_no_cycles_has_an_empty_block(tmp_path):
    result = _slice(tmp_path, ["a", "b"], [{"src": "a", "dst": "b", "kind": "import"}], sccs={})
    assert result["cycles"]["components"] == []
    assert result["cycles"]["summary"] == {"components": 0, "cycle_nodes": 0, "not_cycle_links": {"test_only": 0, "non_structural": 0}}


CORPUS = [
    {},
    {"scope": TEST_ONLY},
    {"scope": MIXED},
    {"scope": {"production": True, "test": False}},
    {"scope": {"production": False, "test": False}},
    {"scope": "unscoped"},
    {"structural": False},
    {"structural": True},
    {"structural": None},
    {"structural": "no"},
    {"scope": TEST_ONLY, "structural": False},
    {"scope": MIXED, "structural": False},
    {"type_only": True},
    {"heuristic": True},
    {"type_checking": True},
]


@pytest.mark.parametrize("edge", CORPUS, ids=lambda e: json.dumps(e, sort_keys=True))
def test_the_slicer_rule_is_the_analyzers_rule(edge):
    """The slicer cannot import the analyzer, so it restates the canonical cycle rule. This keeps the two the same."""
    from core.artifact_sets_merge.scc import _edge_exclusion_reason

    canonical = _edge_exclusion_reason(edge, runtime_only=False, exclude_test_only=True)
    assert _edge_cycle_exclusion(edge) == canonical
    # and through the record the loader builds (the slicer reads the raw edge)
    record = type("Record", (), {"src": "a", "dst": "b", "_raw": edge})()
    assert _edge_cycle_exclusion(record) == canonical
