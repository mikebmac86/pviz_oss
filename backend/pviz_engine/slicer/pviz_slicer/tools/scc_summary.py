# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Set, Tuple

from ._ranking import bounded_markers, bounded_section, ranked_section


def _node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, Mapping):
        return node.get(key, default)
    return getattr(node, key, default)


def _iter_nodes(graph: Any) -> Iterable[Tuple[str, Any]]:
    nodes = getattr(graph, "nodes", None)

    if isinstance(nodes, Mapping):
        for key, node in nodes.items():
            yield str(key), node
    elif isinstance(nodes, list):
        for i, node in enumerate(nodes):
            node_id = (
                _node_get(node, "node_id")
                or _node_get(node, "id")
                or _node_get(node, "file")
                or str(i)
            )
            yield str(node_id), node


def _node_identity(key: str, node: Any) -> str:
    return str(
        _node_get(node, "node_id")
        or _node_get(node, "id")
        or _node_get(node, "file")
        or key
    )


def _safe_int(value: Any, default: int = 1) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def _common_prefix(paths: List[str]) -> str:
    if not paths:
        return ""

    split_paths = [p.split("/") for p in paths]
    prefix: List[str] = []

    for parts in zip(*split_paths):
        if len(set(parts)) == 1:
            prefix.append(parts[0])
        else:
            break

    return "/".join(prefix)


def _relative_dir(path: str, prefix: str) -> str:
    if prefix and path.startswith(prefix + "/"):
        path = path[len(prefix) + 1 :]

    parent = str(PurePosixPath(path).parent)
    return "" if parent == "." else parent


def _summarize_scc_nodes(nodes: List[str], *, sample_size: int = 8) -> Dict[str, Any]:
    ordered = sorted(nodes)
    prefix = _common_prefix(ordered)

    dirs = Counter(_relative_dir(node, prefix) for node in ordered)

    return {
        "common_prefix": prefix,
        # PVIZ-198 (PASS-80): top_directories_total / top_directories_truncated.
        **ranked_section("top_directories", dirs, 10),
        # PVIZ-232 (PASS-88): sample_nodes_total / sample_nodes_truncated.
        **bounded_section("sample_nodes", ordered, sample_size),
    }


def _collect_precomputed_sccs(graph: Any) -> Dict[str, List[str]]:
    """
    Group nodes by analyzer-computed conceptual SCC membership (node.scc_id /
    node.scc_size), the same canonical fields scc_list and scc_graph read.

    Does not calculate SCCs from edges: a second from-scratch traversal here
    previously used unfiltered raw edges (including test-only, non-structural,
    and self-loop edges the canonical producer excludes), which could disagree
    with scc_list/scc_graph/architecture.cycles about cycle membership on the
    same bundle. Reading the precomputed fields keeps one source of truth.
    """
    grouped: Dict[str, List[str]] = defaultdict(list)

    for key, node in _iter_nodes(graph):
        node_id = _node_identity(key, node)
        if not node_id:
            continue

        scc_id = _node_get(node, "scc_id")
        scc_size = _safe_int(_node_get(node, "scc_size"), 1)

        if not scc_id or scc_size <= 1:
            continue

        grouped[str(scc_id)].append(node_id)

    return {
        scc_id: sorted(set(members))
        for scc_id, members in grouped.items()
        if len(set(members)) > 1
    }


def _bucket_size(n: int) -> str:
    if n == 2:
        return "2"
    if 3 <= n <= 5:
        return "3-5"
    if 6 <= n <= 10:
        return "6-10"
    if 11 <= n <= 25:
        return "11-25"
    if 26 <= n <= 50:
        return "26-50"
    return "51+"


def compute_scc_summary(graph: Any) -> Dict[str, Any]:
    """
    SCC summary slice.

    Purpose:
        Describe cycle structure of the graph using the analyzer's
        precomputed SCC decomposition (node.scc_id / node.scc_size).

    Output is objective:
        - counts
        - distributions
        - largest SCCs
    """

    grouped = _collect_precomputed_sccs(graph)
    nontrivial: List[Tuple[str, List[str]]] = list(grouped.items())

    total_nodes = getattr(graph, "node_count", len(list(_iter_nodes(graph))))
    total_edges = getattr(graph, "edge_count", 0)

    cycle_nodes_set: Set[str] = set()
    for _, members in nontrivial:
        cycle_nodes_set.update(members)

    largest_sccs = sorted(
        nontrivial,
        key=lambda item: (-len(item[1]), item[0]),
    )[:10]

    size_dist: Dict[str, int] = {
        "2": 0,
        "3-5": 0,
        "6-10": 0,
        "11-25": 0,
        "26-50": 0,
        "51+": 0,
    }

    for _, members in nontrivial:
        bucket = _bucket_size(len(members))
        size_dist[bucket] += 1

    warnings: List[str] = []
    if not nontrivial:
        warnings.append(
            "No precomputed nontrivial SCCs found in bundle node facts. "
            "Expected node.scc_id and node.scc_size fields."
        )

    return {
        "summary": {
            "total_nodes": total_nodes,
            "total_edges": total_edges,
            "total_sccs": len(nontrivial),
            "nontrivial_sccs": len(nontrivial),
            "cycle_nodes": len(cycle_nodes_set),
            "largest_scc_size": max((len(members) for _, members in nontrivial), default=0),
        },
        "size_distribution": size_dist,
        "largest_sccs": [
            {
                "scc_id": scc_id,
                "size": len(members),
                **_summarize_scc_nodes(members),
            }
            for scc_id, members in largest_sccs
        ],
        **bounded_markers("largest_sccs", len(nontrivial), len(largest_sccs)),
        "warnings": warnings,
    }
