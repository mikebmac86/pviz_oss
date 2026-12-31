# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.snapshot_diff
================================

Bundle-vs-bundle structural diff slice.

Purpose
-------
`pviz-analyze.py` already writes one snapshot bundle per invocation under
`/workspace/pviz/bundles/snapshots/`. Nothing previously read two of those
snapshots back-to-back to answer "what changed in the dependency graph
between a baseline and the current run?" This slice closes that gap.

Scope / design
---------------
This is intentionally a *structural* diff over two already-normalized
``BundleGraph`` objects (same shape produced by ``loader.load_bundle`` for
every other slice tool). It does not re-parse source, does not infer intent
behind a change, and does not rank changes by "risk" -- it reports objective
set differences:

  - nodes added / removed / common (by node id)
  - edges added / removed, keyed by the ``(src, dst, kind)`` triple so that
    a kind change on an otherwise-unchanged edge shows as both an addition
    and a removal (this is correct: it *is* a different edge)
  - per-kind edge count deltas
  - dependency-count (fan-out) delta for nodes present in both snapshots,
    sorted by absolute delta, for quick "what got more/less coupled" triage

Determinism: all list outputs are sorted by a stable key before truncation,
so repeated runs over the same two bundles produce identical output.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Tuple

from ._ranking import bounded_section


def _edge_get(edge: Any, key: str, default: Any = None) -> Any:
    if isinstance(edge, Mapping):
        return edge.get(key, default)
    return getattr(edge, key, default)


def _edge_key(edge: Any) -> Tuple[str, str, str]:
    src = str(_edge_get(edge, "src") or _edge_get(edge, "source") or "")
    dst = str(_edge_get(edge, "dst") or _edge_get(edge, "target") or "")
    kind = str(_edge_get(edge, "kind", "unknown") or "unknown")
    return (src, dst, kind)


def _edge_set(graph: Any) -> Dict[Tuple[str, str, str], Any]:
    result: Dict[Tuple[str, str, str], Any] = {}
    for edge in list(getattr(graph, "edges", []) or []):
        key = _edge_key(edge)
        if key[0] and key[1]:
            result[key] = edge
    return result


def _dependencies_count(graph: Any, node_id: str) -> int:
    return len(getattr(graph, "edges_out", {}).get(node_id, []) or [])


def build_snapshot_diff_slice(
    baseline_graph: Any,
    current_graph: Any,
    *,
    max_edges: int = 0,
) -> Dict[str, Any]:
    """
    Compute a deterministic structural diff between two loaded bundles.

    ``max_edges`` caps the number of added/removed edge rows emitted
    (0 means no cap); counts in the summary are always exact regardless
    of truncation.
    """

    baseline_nodes = set(getattr(baseline_graph, "nodes", {}).keys())
    current_nodes = set(getattr(current_graph, "nodes", {}).keys())

    nodes_added = sorted(current_nodes - baseline_nodes)
    nodes_removed = sorted(baseline_nodes - current_nodes)
    nodes_common = sorted(current_nodes & baseline_nodes)

    baseline_edges = _edge_set(baseline_graph)
    current_edges = _edge_set(current_graph)

    added_keys = sorted(set(current_edges) - set(baseline_edges))
    removed_keys = sorted(set(baseline_edges) - set(current_edges))

    by_kind_baseline: Dict[str, int] = {}
    by_kind_current: Dict[str, int] = {}
    for (_, _, kind) in baseline_edges:
        by_kind_baseline[kind] = by_kind_baseline.get(kind, 0) + 1
    for (_, _, kind) in current_edges:
        by_kind_current[kind] = by_kind_current.get(kind, 0) + 1

    all_kinds = sorted(set(by_kind_baseline) | set(by_kind_current))
    kind_deltas = [
        {
            "kind": kind,
            "baseline_count": by_kind_baseline.get(kind, 0),
            "current_count": by_kind_current.get(kind, 0),
            "delta": by_kind_current.get(kind, 0) - by_kind_baseline.get(kind, 0),
        }
        for kind in all_kinds
    ]

    def _rows(name: str, keys: List[Tuple[str, str, str]]) -> Dict[str, Any]:
        # PVIZ-232 (PASS-88): <name>_total / <name>_truncated per edge list.
        rows = [{"src": k[0], "dst": k[1], "kind": k[2]} for k in keys]
        return bounded_section(name, rows, max_edges)

    dependency_deltas = []
    for node_id in nodes_common:
        before = _dependencies_count(baseline_graph, node_id)
        after = _dependencies_count(current_graph, node_id)
        if before != after:
            dependency_deltas.append(
                {
                    "node_id": node_id,
                    "baseline_dependencies": before,
                    "current_dependencies": after,
                    "delta": after - before,
                }
            )

    dependency_deltas.sort(key=lambda row: (-abs(row["delta"]), row["node_id"]))

    return {
        "summary": {
            "baseline_node_count": len(baseline_nodes),
            "current_node_count": len(current_nodes),
            "nodes_added": len(nodes_added),
            "nodes_removed": len(nodes_removed),
            "nodes_common": len(nodes_common),
            "baseline_edge_count": len(baseline_edges),
            "current_edge_count": len(current_edges),
            "edges_added": len(added_keys),
            "edges_removed": len(removed_keys),
            "edges_unchanged": len(set(baseline_edges) & set(current_edges)),
            "nodes_with_dependency_count_change": len(dependency_deltas),
            "edge_rows_truncated": bool(
                max_edges and (len(added_keys) > max_edges or len(removed_keys) > max_edges)
            ),
        },
        "nodes_added": nodes_added,
        "nodes_removed": nodes_removed,
        "edge_kind_deltas": kind_deltas,
        **_rows("edges_added", added_keys),
        **_rows("edges_removed", removed_keys),
        "dependency_count_deltas": dependency_deltas,
    }
