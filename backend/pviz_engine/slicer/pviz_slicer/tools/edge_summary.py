# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from collections import Counter
from statistics import mean
from typing import Any, Dict, List, Mapping, Set


def _edge_get(edge: Any, key: str, default: Any = None) -> Any:
    if isinstance(edge, Mapping):
        return edge.get(key, default)
    return getattr(edge, key, default)


def _pct(part: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(part / total, 6)


def compute_edge_summary(graph: Any) -> Dict[str, Any]:
    """
    Edge summary slice.

    Purpose:
        Summarize edge composition and graph relationship structure without
        emitting the full edge list and without ranking high-pressure nodes.

    This intentionally does NOT include:
        - top incoming nodes
        - top outgoing nodes
        - hub ranking
        - blast radius traversal

    Those belong in separate hub / blast-radius slices.
    """

    raw_edges = list(getattr(graph, "edges", []) or [])

    by_kind: Counter[str] = Counter()
    source_edge_counts: Counter[str] = Counter()
    source_kind_sets: Dict[str, Set[str]] = {}
    source_target_sets: Dict[str, Set[str]] = {}

    malformed_edges: List[Dict[str, Any]] = []
    self_edges = 0

    for idx, raw_edge in enumerate(raw_edges):
        src = _edge_get(raw_edge, "src") or _edge_get(raw_edge, "source")
        dst = _edge_get(raw_edge, "dst") or _edge_get(raw_edge, "target")
        kind = _edge_get(raw_edge, "kind", "unknown") or "unknown"

        kind_s = str(kind)

        if not src or not dst:
            malformed_edges.append(
                {
                    "index": idx,
                    "src": src,
                    "dst": dst,
                    "kind": kind_s,
                }
            )
            continue

        src_s = str(src)
        dst_s = str(dst)

        by_kind[kind_s] += 1
        source_edge_counts[src_s] += 1
        source_kind_sets.setdefault(src_s, set()).add(kind_s)
        source_target_sets.setdefault(src_s, set()).add(dst_s)

        if src_s == dst_s:
            self_edges += 1

    total_edges = sum(by_kind.values())
    total_source_nodes = len(source_edge_counts)

    source_counts = list(source_edge_counts.values())
    unique_target_counts = [len(v) for v in source_target_sets.values()]
    kind_group_counts = [len(v) for v in source_kind_sets.values()]

    single_edge_sources = sum(1 for c in source_counts if c == 1)
    multi_edge_sources = sum(1 for c in source_counts if c > 1)

    single_kind_sources = sum(1 for c in kind_group_counts if c == 1)
    multi_kind_sources = sum(1 for c in kind_group_counts if c > 1)

    return {
        "summary": {
            "total_edges": total_edges,
            "total_source_nodes": total_source_nodes,
            "total_nodes_referenced": len(
                set(source_edge_counts.keys())
                | {dst for targets in source_target_sets.values() for dst in targets}
            ),
            "self_edges": self_edges,
            "malformed_edges": len(malformed_edges),
        },
        "edge_kinds": dict(sorted(by_kind.items())),
        "edge_kind_pct": {
            kind: _pct(count, total_edges)
            for kind, count in sorted(by_kind.items())
        },
        "source_structure": {
            "single_edge_sources": single_edge_sources,
            "multi_edge_sources": multi_edge_sources,
            "single_edge_source_pct": _pct(single_edge_sources, total_source_nodes),
            "multi_edge_source_pct": _pct(multi_edge_sources, total_source_nodes),
            "single_kind_sources": single_kind_sources,
            "multi_kind_sources": multi_kind_sources,
            "single_kind_source_pct": _pct(single_kind_sources, total_source_nodes),
            "multi_kind_source_pct": _pct(multi_kind_sources, total_source_nodes),
        },
        "source_edge_distribution": {
            "avg_edges_per_source": round(mean(source_counts), 3) if source_counts else 0.0,
            "max_edges_from_single_source": max(source_counts) if source_counts else 0,
            "avg_unique_targets_per_source": (
                round(mean(unique_target_counts), 3) if unique_target_counts else 0.0
            ),
            "max_unique_targets_from_single_source": (
                max(unique_target_counts) if unique_target_counts else 0
            ),
            "avg_edge_kinds_per_source": (
                round(mean(kind_group_counts), 3) if kind_group_counts else 0.0
            ),
            "max_edge_kinds_from_single_source": (
                max(kind_group_counts) if kind_group_counts else 0
            ),
        },
        "warnings": (
            [
                {
                    "kind": "malformed_edges",
                    "count": len(malformed_edges),
                    "samples": malformed_edges[:10],
                    # PVIZ-232 (PASS-88)
                    "samples_total": len(malformed_edges),
                    "samples_truncated": len(malformed_edges) > 10,
                }
            ]
            if malformed_edges
            else []
        ),
    }