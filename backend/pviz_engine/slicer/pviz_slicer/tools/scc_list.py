# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Set, Tuple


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


def _node_index(node: str, node_ids: List[str], node_to_idx: Dict[str, int]) -> int:
    existing = node_to_idx.get(node)
    if existing is not None:
        return existing

    idx = len(node_ids)
    node_to_idx[node] = idx
    node_ids.append(node)
    return idx


def _collect_precomputed_sccs(graph: Any) -> Dict[str, List[str]]:
    """
    Collect analyzer-computed conceptual SCC membership from node facts.

    Uses:
      - node.scc_id
      - node.scc_size

    Does not calculate SCCs from edges.
    """

    grouped: Dict[str, List[str]] = defaultdict(list)

    for key, node in _iter_nodes(graph):
        node_id = _node_identity(key, node)
        if not node_id:
            continue

        scc_id = _node_get(node, "scc_id")
        scc_size = _safe_int(_node_get(node, "scc_size"), 1)

        if not scc_id:
            continue

        if scc_size <= 1:
            continue

        grouped[str(scc_id)].append(node_id)

    return {
        scc_id: sorted(set(members))
        for scc_id, members in grouped.items()
        if len(set(members)) > 1
    }


def compute_scc_list(graph: Any) -> Dict[str, Any]:
    """
    Exhaustive SCC membership slice.

    Compiles analyzer-computed SCCs from bundle node facts.

    Expected source fields:
        node.scc_id
        node.scc_size

    Emits all nontrivial SCCs with node membership encoded by numeric node ids.

    Decoding:
        node_ids[scc[2][i]] -> node path

    SCC row schema:
        [scc_id, size, node_ids]
    """

    grouped = _collect_precomputed_sccs(graph)

    nontrivial = list(grouped.items())
    nontrivial.sort(key=lambda item: (-len(item[1]), item[0]))

    node_ids: List[str] = []
    node_to_idx: Dict[str, int] = {}

    scc_rows: List[List[Any]] = []
    cycle_nodes: Set[str] = set()

    warnings: List[str] = []

    if not nontrivial:
        warnings.append(
            "No precomputed nontrivial SCCs found in bundle node facts. "
            "Expected node.scc_id and node.scc_size fields."
        )

    for row_idx, (scc_id, component) in enumerate(nontrivial):
        member_ids: List[int] = []

        for node in component:
            cycle_nodes.add(node)
            member_ids.append(_node_index(node, node_ids, node_to_idx))

        scc_rows.append([scc_id, len(member_ids), member_ids])

    return {
        "format": {
            "encoding": "indexed-scc-list",
            "source": "precomputed-nodefacts",
            "node_ids": "Array index is the numeric node id used by sccs",
            "scc_schema": ["scc_id", "size", "node_ids"],
            "decode": {
                "node": "node_ids[node_id]",
                "scc_id": "scc[0]",
                "size": "scc[1]",
                "members": "scc[2]",
            },
        },
        "summary": {
            "total_sccs": len(nontrivial),
            "nontrivial_sccs": len(nontrivial),
            "cycle_nodes": len(cycle_nodes),
            "largest_scc_size": max((len(component) for _, component in nontrivial), default=0),
            "listed_sccs": len(scc_rows),
            "listed_nodes": len(node_ids),
        },
        "node_ids": node_ids,
        "sccs": scc_rows,
        "warnings": warnings,
    }