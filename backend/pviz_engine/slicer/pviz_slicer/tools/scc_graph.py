# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.scc_graph
===========================

SCC-focused component graph slice.

This is a structural projection, not traversal analysis.

It collapses nontrivial SCCs into components and reports:
- SCC component metadata
- edges between nontrivial SCC components
- incoming edges from outside each SCC
- outgoing edges from each SCC to outside
- internal edges within each SCC

The slice intentionally avoids:
- path search
- reachability analysis
- importance/risk labels
- inferred architectural roles
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from ..loader import BundleGraph
from ._ranking import bounded_markers


SCHEMA = "pviz.slice.scc_graph.v1"

DEFAULT_TOP_N = 25
DEFAULT_TOP_REASON_N = 8
DEFAULT_TOP_DIRECTORY_N = 8


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _normalize_path(value: Any) -> str:
    text = str(value or "").replace("\\", "/").strip()
    while "//" in text:
        text = text.replace("//", "/")
    return text.strip("/")


def _parent_dir(path: str) -> str:
    path = _normalize_path(path)
    if not path or "/" not in path:
        return ""
    return str(PurePosixPath(path).parent)


def _node_id(node: Any, fallback: str = "") -> str:
    return _normalize_path(
        _get(node, "node_id")
        or _get(node, "id")
        or _get(node, "file")
        or _get(node, "path")
        or fallback
    )


def _node_language(node: Any) -> str:
    return str(_get(node, "language") or _get(node, "lang") or "unknown")


def _node_sloc(node: Any) -> int:
    return _safe_int(_get(node, "sloc"), 0)


def _node_loc(node: Any) -> int:
    return _safe_int(_get(node, "loc"), 0)


def _node_scc_id(node: Any) -> str:
    return str(_get(node, "scc_id") or "")


def _node_scc_size(node: Any) -> int:
    return _safe_int(_get(node, "scc_size"), 1)


def _edge_src(edge: Any) -> str:
    return _normalize_path(
        _get(edge, "src")
        or _get(edge, "source")
        or _get(edge, "from")
        or _get(edge, "from_node")
        or _get(edge, "source_id")
        or _get(edge, "src_id")
        or ""
    )


def _edge_dst(edge: Any) -> str:
    return _normalize_path(
        _get(edge, "dst")
        or _get(edge, "target")
        or _get(edge, "to")
        or _get(edge, "to_node")
        or _get(edge, "target_id")
        or _get(edge, "dst_id")
        or ""
    )


def _edge_reason(edge: Any) -> str:
    return str(
        _get(edge, "kind")
        or _get(edge, "reason")
        or _get(edge, "type")
        or _get(edge, "edge_type")
        or "unknown"
    )


def _iter_nodes(graph: BundleGraph) -> Iterable[Tuple[str, Any]]:
    nodes = getattr(graph, "nodes", None)
    if isinstance(nodes, Mapping):
        for key, node in nodes.items():
            yield str(key), node
    elif isinstance(nodes, list):
        for i, node in enumerate(nodes):
            yield str(i), node


def _iter_edges(graph: BundleGraph) -> Iterable[Any]:
    edges = getattr(graph, "edges", None)
    if isinstance(edges, list):
        return edges
    return []


def _top_counter(counter: Counter[str], *, limit: int) -> Dict[str, int]:
    if limit <= 0:
        return {}

    return dict(
        sorted(
            counter.items(),
            key=lambda kv: (-kv[1], kv[0]),
        )[:limit]
    )


def _component_id(scc_id: str) -> str:
    return f"scc:{scc_id}"


def _build_nontrivial_components(
    graph: BundleGraph,
) -> Tuple[
    Dict[str, List[str]],
    Dict[str, str],
    Dict[str, Any],
]:
    """
    Returns:
      components_by_id: component_id -> node ids
      node_to_component: node id -> component_id for nontrivial SCC nodes only
      node_by_id: node id -> raw node record
    """
    grouped: Dict[str, List[str]] = defaultdict(list)
    node_by_id: Dict[str, Any] = {}

    for fallback, node in _iter_nodes(graph):
        nid = _node_id(node, fallback=fallback)
        if not nid:
            continue

        node_by_id[nid] = node

        scc_id = _node_scc_id(node)
        scc_size = _node_scc_size(node)

        if scc_id and scc_size > 1:
            grouped[_component_id(scc_id)].append(nid)

    node_to_component: Dict[str, str] = {}

    for cid, node_ids in grouped.items():
        for nid in node_ids:
            node_to_component[nid] = cid

    return dict(grouped), node_to_component, node_by_id


def _component_row(
    component_id: str,
    node_ids: List[str],
    *,
    node_by_id: Mapping[str, Any],
    internal_edges: Counter[str],
    incoming_external: Counter[str],
    outgoing_external: Counter[str],
    incoming_reasons: Mapping[str, Counter[str]],
    outgoing_reasons: Mapping[str, Counter[str]],
    internal_reasons: Mapping[str, Counter[str]],
    incoming_dirs: Mapping[str, Counter[str]],
    outgoing_dirs: Mapping[str, Counter[str]],
    top_reason_n: int,
    top_directory_n: int,
) -> Dict[str, Any]:
    languages: Counter[str] = Counter()
    directories: Counter[str] = Counter()

    loc_total = 0
    sloc_total = 0

    for nid in node_ids:
        node = node_by_id.get(nid)
        if node is not None:
            languages[_node_language(node)] += 1
            loc_total += _node_loc(node)
            sloc_total += _node_sloc(node)
        directories[_parent_dir(nid)] += 1

    scc_id = component_id[len("scc:") :] if component_id.startswith("scc:") else component_id

    return {
        "component_id": component_id,
        "scc_id": scc_id,
        "size": len(node_ids),
        "loc": loc_total,
        "sloc": sloc_total,
        "nodes": sorted(node_ids),
        "directories": _top_counter(directories, limit=top_directory_n),
        "languages": _top_counter(languages, limit=top_directory_n),
        # PVIZ-232 (PASS-88): the per-component rankings are top-N cuts.
        **bounded_markers("directories", len(directories), min(len(directories), max(top_directory_n, 0))),
        **bounded_markers("languages", len(languages), min(len(languages), max(top_directory_n, 0))),
        "edges": {
            "internal": internal_edges[component_id],
            "incoming_external": incoming_external[component_id],
            "outgoing_external": outgoing_external[component_id],
            "total_touching_component": (
                internal_edges[component_id]
                + incoming_external[component_id]
                + outgoing_external[component_id]
            ),
        },
        "reasons": {
            "internal": _top_counter(
                internal_reasons.get(component_id, Counter()),
                limit=top_reason_n,
            ),
            "incoming_external": _top_counter(
                incoming_reasons.get(component_id, Counter()),
                limit=top_reason_n,
            ),
            "outgoing_external": _top_counter(
                outgoing_reasons.get(component_id, Counter()),
                limit=top_reason_n,
            ),
        },
        "external_directories": {
            "incoming": _top_counter(
                incoming_dirs.get(component_id, Counter()),
                limit=top_directory_n,
            ),
            "outgoing": _top_counter(
                outgoing_dirs.get(component_id, Counter()),
                limit=top_directory_n,
            ),
        },
    }


def _component_edge_row(
    source_component: str,
    target_component: str,
    *,
    edge_count: int,
    reasons: Counter[str],
    top_reason_n: int,
) -> Dict[str, Any]:
    return {
        "source_component": source_component,
        "target_component": target_component,
        "edge_count": edge_count,
        "reasons": _top_counter(reasons, limit=top_reason_n),
    }


def compute_scc_graph(
    graph: BundleGraph,
    *,
    top_n: int = DEFAULT_TOP_N,
    top_reason_n: int = DEFAULT_TOP_REASON_N,
    top_directory_n: int = DEFAULT_TOP_DIRECTORY_N,
) -> Dict[str, Any]:
    """
    Build an SCC-focused component graph.

    This does not emit a full graph condensation over every singleton file.
    It focuses on nontrivial SCCs and the directed dependency traffic touching
    those SCC components.
    """

    top_n = max(int(top_n or DEFAULT_TOP_N), 1)
    top_reason_n = max(int(top_reason_n or DEFAULT_TOP_REASON_N), 1)
    top_directory_n = max(int(top_directory_n or DEFAULT_TOP_DIRECTORY_N), 1)

    components, node_to_component, node_by_id = _build_nontrivial_components(graph)

    internal_edges: Counter[str] = Counter()
    incoming_external: Counter[str] = Counter()
    outgoing_external: Counter[str] = Counter()

    internal_reasons: Dict[str, Counter[str]] = defaultdict(Counter)
    incoming_reasons: Dict[str, Counter[str]] = defaultdict(Counter)
    outgoing_reasons: Dict[str, Counter[str]] = defaultdict(Counter)

    incoming_dirs: Dict[str, Counter[str]] = defaultdict(Counter)
    outgoing_dirs: Dict[str, Counter[str]] = defaultdict(Counter)

    component_edge_counts: Counter[Tuple[str, str]] = Counter()
    component_edge_reasons: Dict[Tuple[str, str], Counter[str]] = defaultdict(Counter)

    edges_seen = 0
    edges_touching_scc = 0
    edges_internal_to_scc = 0
    edges_between_sccs = 0
    edges_scc_to_singleton = 0
    edges_singleton_to_scc = 0

    for edge in _iter_edges(graph):
        edges_seen += 1

        src = _edge_src(edge)
        dst = _edge_dst(edge)
        reason = _edge_reason(edge)

        if not src or not dst:
            continue

        src_component = node_to_component.get(src)
        dst_component = node_to_component.get(dst)

        if src_component is None and dst_component is None:
            continue

        edges_touching_scc += 1

        src_dir = _parent_dir(src)
        dst_dir = _parent_dir(dst)

        if src_component and dst_component and src_component == dst_component:
            internal_edges[src_component] += 1
            internal_reasons[src_component][reason] += 1
            edges_internal_to_scc += 1
            continue

        if src_component and dst_component and src_component != dst_component:
            outgoing_external[src_component] += 1
            incoming_external[dst_component] += 1

            outgoing_reasons[src_component][reason] += 1
            incoming_reasons[dst_component][reason] += 1

            outgoing_dirs[src_component][dst_dir] += 1
            incoming_dirs[dst_component][src_dir] += 1

            key = (src_component, dst_component)
            component_edge_counts[key] += 1
            component_edge_reasons[key][reason] += 1

            edges_between_sccs += 1
            continue

        if src_component and dst_component is None:
            outgoing_external[src_component] += 1
            outgoing_reasons[src_component][reason] += 1
            outgoing_dirs[src_component][dst_dir] += 1
            edges_scc_to_singleton += 1
            continue

        if src_component is None and dst_component:
            incoming_external[dst_component] += 1
            incoming_reasons[dst_component][reason] += 1
            incoming_dirs[dst_component][src_dir] += 1
            edges_singleton_to_scc += 1
            continue

    component_rows = [
        _component_row(
            component_id,
            node_ids,
            node_by_id=node_by_id,
            internal_edges=internal_edges,
            incoming_external=incoming_external,
            outgoing_external=outgoing_external,
            incoming_reasons=incoming_reasons,
            outgoing_reasons=outgoing_reasons,
            internal_reasons=internal_reasons,
            incoming_dirs=incoming_dirs,
            outgoing_dirs=outgoing_dirs,
            top_reason_n=top_reason_n,
            top_directory_n=top_directory_n,
        )
        for component_id, node_ids in components.items()
    ]

    component_rows.sort(
        key=lambda row: (
            -_safe_int(row.get("size")),
            -_safe_int(row.get("edges", {}).get("total_touching_component")),
            row.get("component_id", ""),
        )
    )

    component_edge_rows = [
        _component_edge_row(
            source_component,
            target_component,
            edge_count=count,
            reasons=component_edge_reasons[(source_component, target_component)],
            top_reason_n=top_reason_n,
        )
        for (source_component, target_component), count in sorted(
            component_edge_counts.items(),
            key=lambda kv: (-kv[1], kv[0][0], kv[0][1]),
        )
    ]

    size_distribution: Counter[str] = Counter()
    for row in component_rows:
        size = _safe_int(row.get("size"), 0)
        if size <= 1:
            bucket = "1"
        elif size <= 3:
            bucket = "2-3"
        elif size <= 10:
            bucket = "4-10"
        elif size <= 25:
            bucket = "11-25"
        elif size <= 50:
            bucket = "26-50"
        elif size <= 100:
            bucket = "51-100"
        else:
            bucket = "100+"
        size_distribution[bucket] += 1

    return {
        "schema": SCHEMA,
        "summary": {
            "nontrivial_scc_components": len(component_rows),
            "nodes_in_nontrivial_sccs": sum(len(nodes) for nodes in components.values()),
            "component_edges": len(component_edge_rows),
            "edges_seen": edges_seen,
            "edges_touching_nontrivial_sccs": edges_touching_scc,
            "edges_internal_to_nontrivial_sccs": edges_internal_to_scc,
            "edges_between_nontrivial_sccs": edges_between_sccs,
            "edges_from_nontrivial_sccs_to_singletons": edges_scc_to_singleton,
            "edges_from_singletons_to_nontrivial_sccs": edges_singleton_to_scc,
        },
        "size_distribution": dict(size_distribution),
        "components": component_rows,
        "component_edges": component_edge_rows,
        "previews": {
            "largest_components": component_rows[:top_n],
            "largest_component_edges": component_edge_rows[:top_n],
        },
        # PVIZ-232 (PASS-88): previews are top-N cuts of the full lists above;
        # "previews" stays a homogeneous map, so its markers live here.
        "previews_bounds": {
            **bounded_markers("largest_components", len(component_rows), len(component_rows[:top_n])),
            **bounded_markers(
                "largest_component_edges", len(component_edge_rows), len(component_edge_rows[:top_n])
            ),
        },
    }


def build(graph: BundleGraph, **kwargs: Any) -> Dict[str, Any]:
    return compute_scc_graph(graph, **kwargs)