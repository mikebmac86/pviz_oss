# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.entry_candidates
==================================

Entry-point candidate slice.

Separates:

  - exact roots:
      nodes with zero incoming internal edges

  - structural candidates:
      low incoming + high outgoing nodes

Only roots are deterministic from the graph alone. Structural candidates are
topology-based orchestration candidates, not proven runtime entry points.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional

from ._ranking import bounded_section, ranked_section
from ._test_paths import FIXTURE_MARKERS, TEST_MARKERS, is_fixture_path, is_test_path


# PVIZ-230 (PASS-88): one shared classifier; directory markers are anchored at
# a path-segment boundary so a repo-root tests/ is test content too.
_TEST_MARKERS = TEST_MARKERS
_FIXTURE_MARKERS = FIXTURE_MARKERS


def _node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, Mapping):
        return node.get(key, default)
    return getattr(node, key, default)


def _edge_get(edge: Any, key: str, default: Any = None) -> Any:
    if isinstance(edge, Mapping):
        return edge.get(key, default)
    return getattr(edge, key, default)


def _edge_src(edge: Any) -> Optional[str]:
    return _edge_get(edge, "src") or _edge_get(edge, "source") or _edge_get(edge, "from")


def _edge_dst(edge: Any) -> Optional[str]:
    return _edge_get(edge, "dst") or _edge_get(edge, "target") or _edge_get(edge, "to")


def _node_id(node: Any) -> Optional[str]:
    nid = _node_get(node, "id")
    if isinstance(nid, str) and nid:
        return nid

    node_id = _node_get(node, "node_id")
    if isinstance(node_id, str) and node_id:
        return node_id

    return None

def _node_to_dict(node_id: str, node: Any) -> Dict[str, Any]:
    if isinstance(node, Mapping):
        data = dict(node)
    elif hasattr(node, "__dict__"):
        data = dict(vars(node))
    else:
        data = {}

    data.setdefault("id", node_id)
    data.setdefault("node_id", node_id)

    if "file" not in data:
        data["file"] = node_id

    return data


def _as_nodes_map(nodes: Any) -> Dict[str, Dict[str, Any]]:
    if isinstance(nodes, Mapping):
        return {
            str(k): _node_to_dict(str(k), v)
            for k, v in nodes.items()
        }

    if isinstance(nodes, list):
        out: Dict[str, Dict[str, Any]] = {}
        for item in nodes:
            if not isinstance(item, Mapping) and not hasattr(item, "__dict__"):
                continue

            item_dict = dict(item) if isinstance(item, Mapping) else dict(vars(item))
            nid = _node_id(item_dict)
            if nid:
                out[nid] = _node_to_dict(nid, item_dict)

        return out

    return {}

def _norm_path(value: Any) -> str:
    return str(value or "").replace("\\", "/")


def _path_for_node(node_id: str, node: Mapping[str, Any]) -> str:
    return _norm_path(node.get("file") or node_id)


def _is_test_path(path: str) -> bool:
    return is_test_path(path)


def _is_fixture_path(path: str) -> bool:
    return is_fixture_path(path)


def _directory_of(node_id: str) -> str:
    clean = _norm_path(node_id)
    if "/" not in clean:
        return ""
    return clean.rsplit("/", 1)[0]


def _small_node_record(
    node_id: str,
    node: Mapping[str, Any],
    *,
    incoming: int,
    outgoing: int,
    classification: str,
    confidence: str,
) -> Dict[str, Any]:
    path = _path_for_node(node_id, node)

    return {
        "id": node_id,
        "file": node.get("file", node_id),
        "name": node.get("name"),
        "directory": _directory_of(node_id),
        "incoming_edges": incoming,
        "outgoing_edges": outgoing,
        "total_edges": incoming + outgoing,
        "classification": classification,
        "confidence": confidence,
        "is_test": _is_test_path(path),
        "is_fixture": _is_fixture_path(path),
        "scc_id": node.get("scc_id"),
        "scc_size": node.get("scc_size"),
    }


def build_entry_candidates_slice(
    graph: Any,
    *,
    top_n: int = 100,
    low_incoming_max: int = 1,
    high_outgoing_min: int = 10,
    include_tests: bool = False,
    include_fixtures: bool = False,
) -> Dict[str, Any]:
    """
    Build entry-point candidates from graph topology.

    Exact roots:
        incoming degree == 0

    Structural candidates:
        incoming degree <= low_incoming_max
        outgoing degree >= high_outgoing_min

    By default, test and fixture files are excluded because they dominate
    zero-incoming roots in large repositories.
    """
    raw_nodes = getattr(graph, "nodes", None)
    raw_edges = getattr(graph, "edges", None)

    if raw_nodes is None and isinstance(graph, Mapping):
        raw_nodes = graph.get("nodes")

    if raw_edges is None and isinstance(graph, Mapping):
        raw_edges = graph.get("edges")

    all_nodes = _as_nodes_map(raw_nodes)
    edges = list(raw_edges or [])

    top_n = max(int(top_n or 0), 1)
    low_incoming_max = max(int(low_incoming_max or 0), 0)
    high_outgoing_min = max(int(high_outgoing_min or 0), 1)

    excluded_tests = 0
    excluded_fixtures = 0
    filtered_nodes: Dict[str, Dict[str, Any]] = {}

    for node_id, node in all_nodes.items():
        path = _path_for_node(node_id, node)
        is_test = _is_test_path(path)
        is_fixture = _is_fixture_path(path)

        if is_test and not include_tests:
            excluded_tests += 1
            continue

        if is_fixture and not include_fixtures:
            excluded_fixtures += 1
            continue

        filtered_nodes[node_id] = node

    incoming_counts: Counter[str] = Counter()
    outgoing_counts: Counter[str] = Counter()
    seen_edges = 0
    skipped_edges_filtered_node = 0

    for edge in edges:
        src = _edge_src(edge)
        dst = _edge_dst(edge)

        if not src or not dst:
            continue

        src = str(src)
        dst = str(dst)

        if src not in all_nodes or dst not in all_nodes:
            continue

        if src not in filtered_nodes or dst not in filtered_nodes:
            skipped_edges_filtered_node += 1
            continue

        outgoing_counts[src] += 1
        incoming_counts[dst] += 1
        seen_edges += 1

    exact_roots: List[Dict[str, Any]] = []
    structural_candidates: List[Dict[str, Any]] = []

    for node_id, node in filtered_nodes.items():
        inc = int(incoming_counts.get(node_id, 0))
        out = int(outgoing_counts.get(node_id, 0))

        if inc == 0:
            exact_roots.append(
                _small_node_record(
                    node_id,
                    node,
                    incoming=inc,
                    outgoing=out,
                    classification="root",
                    confidence="exact",
                )
            )

        if inc != 0 and inc <= low_incoming_max and out >= high_outgoing_min:
            structural_candidates.append(
                _small_node_record(
                    node_id,
                    node,
                    incoming=inc,
                    outgoing=out,
                    classification="low_in_high_out",
                    confidence="structural",
                )
            )

    total_exact_roots_after_filter = len(exact_roots)
    total_structural_after_filter = len(structural_candidates)

    exact_roots.sort(key=lambda r: (-int(r["outgoing_edges"]), str(r["id"])))
    structural_candidates.sort(
        key=lambda r: (
            -int(r["outgoing_edges"]),
            int(r["incoming_edges"]),
            str(r["id"]),
        )
    )

    # PVIZ-232 (PASS-88): directory aggregates cover every candidate, not just
    # the listed top_n; the lists themselves carry _total/_truncated markers.
    root_dirs = Counter(r["directory"] for r in exact_roots)
    structural_dirs = Counter(r["directory"] for r in structural_candidates)
    exact_roots_section = bounded_section("exact_roots", exact_roots, top_n)
    structural_section = bounded_section("structural_candidates", structural_candidates, top_n)

    return {
        "schema": "pviz.slice.entry_candidates.v1",
        "format": {
            "encoding": "entry-candidates",
            "node_schema": [
                "id",
                "file",
                "name",
                "directory",
                "incoming_edges",
                "outgoing_edges",
                "total_edges",
                "classification",
                "confidence",
                "is_test",
                "is_fixture",
                "scc_id",
                "scc_size",
            ],
        },
        "params": {
            "top_n": top_n,
            "low_incoming_max": low_incoming_max,
            "high_outgoing_min": high_outgoing_min,
            "include_tests": include_tests,
            "include_fixtures": include_fixtures,
        },
        "summary": {
            "total_nodes": len(all_nodes),
            "filtered_nodes": len(filtered_nodes),
            "excluded_tests": excluded_tests,
            "excluded_fixtures": excluded_fixtures,
            "total_edges_seen": seen_edges,
            "skipped_edges_filtered_node": skipped_edges_filtered_node,
            "exact_root_candidates_total": total_exact_roots_after_filter,
            "structural_candidates_total": total_structural_after_filter,
            "exact_root_candidates_listed": len(exact_roots_section["exact_roots"]),
            "structural_candidates_listed": len(structural_section["structural_candidates"]),
            "low_incoming_max": low_incoming_max,
            "high_outgoing_min": high_outgoing_min,
        },
        **exact_roots_section,
        **structural_section,
        "aggregates": {
            # PVIZ-198 (PASS-80): <key>_total / <key>_truncated markers.
            **ranked_section("root_directories", root_dirs, 50),
            **ranked_section("structural_candidate_directories", structural_dirs, 50),
        },
        "notes": [
            "exact_roots are deterministic graph roots with zero incoming internal edges after filtering.",
            "structural_candidates are topology-based orchestration candidates, not proven runtime entry points.",
            "tests and fixtures are excluded by default because they often dominate zero-incoming roots.",
        ],
    }


def build_slice(
    graph: Any,
    *,
    top_n: int = 100,
    low_incoming_max: int = 1,
    high_outgoing_min: int = 10,
    include_tests: bool = False,
    include_fixtures: bool = False,
) -> Dict[str, Any]:
    return build_entry_candidates_slice(
        graph,
        top_n=top_n,
        low_incoming_max=low_incoming_max,
        high_outgoing_min=high_outgoing_min,
        include_tests=include_tests,
        include_fixtures=include_fixtures,
    )