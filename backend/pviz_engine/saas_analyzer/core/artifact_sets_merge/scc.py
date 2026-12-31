# SPDX-License-Identifier: AGPL-3.0-only
# backend/saas_analyzer/core/artifact_sets_merge/scc.py

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Tuple

from analyzer.scc_labels import tarjan_scc


SCC_FIELDS = {
    "scc_id",
    "scc_size",
    "scc_id_runtime",
    "scc_size_runtime",
}


def _edge_get(edge: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = edge.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _tarjan_scc(
    node_ids: Iterable[str],
    adj: Mapping[str, Iterable[str]],
) -> Tuple[Dict[str, str], Dict[str, int]]:
    """
    Tarjan's strongly connected components algorithm, O(V+E) - iterative.

    PVIZ-163 (PASS-54): the explicit-work-stack implementation now lives in
    analyzer/scc_labels.tarjan_scc and is shared with the classic and
    per-language nodefacts builders; components are labeled by their
    smallest member id.
    """
    return tarjan_scc(node_ids, adj)


def _is_test_only_edge(edge: Mapping[str, Any]) -> bool:
    """
    Return True only for an edge explicitly observed from test sources and not
    observed from production sources.

    Missing scope remains backward compatible: unscoped edges participate in
    canonical SCCs because their production/test origin is unknown.
    """
    scope = edge.get("scope")
    if not isinstance(scope, Mapping):
        return False

    return (
        scope.get("production") is False
        and scope.get("test") is True
    )


def _is_non_structural_reference_edge(edge: Mapping[str, Any]) -> bool:
    """
    Return True for edges intentionally retained for navigation or discovery
    but not considered reliable enough to define canonical architecture.

    The policy is generic: producers declare ``structural=False`` rather than
    requiring this SCC layer to recognize language-specific heuristic kinds.
    Missing metadata remains backward compatible and therefore structural.
    """
    return edge.get("structural") is False


def _edge_exclusion_reason(
    edge: Mapping[str, Any],
    *,
    runtime_only: bool,
    exclude_test_only: bool,
) -> str | None:
    """Return the canonical SCC policy reason for excluding ``edge``."""
    if exclude_test_only and _is_test_only_edge(edge):
        return "test_only"
    if _is_non_structural_reference_edge(edge):
        return "non_structural"
    if runtime_only and _is_type_checking_only_edge(edge):
        return "type_checking"
    return None


def _build_adj_from_edges(
    *,
    node_ids: set[str],
    edges: Iterable[Mapping[str, Any]],
    runtime_only: bool = False,
    exclude_test_only: bool = False,
    diagnostics: MutableMapping[str, Any] | None = None,
) -> Dict[str, List[str]]:
    adj: Dict[str, set[str]] = {node_id: set() for node_id in node_ids}

    if diagnostics is not None:
        diagnostics.setdefault("edges_considered", 0)
        diagnostics.setdefault("edges_excluded_test_only", 0)
        diagnostics.setdefault("edges_excluded_non_structural", 0)
        diagnostics.setdefault("edges_excluded_type_checking", 0)
        diagnostics.setdefault("excluded_non_structural_by_kind", {})

    for edge in edges:
        if not isinstance(edge, Mapping):
            continue

        src = _edge_get(edge, "src", "source", "from", "a")
        dst = _edge_get(edge, "dst", "target", "to", "b")

        if not src or not dst:
            continue
        if src not in node_ids or dst not in node_ids:
            continue
        if src == dst:
            continue

        if diagnostics is not None:
            diagnostics["edges_considered"] += 1

        exclusion_reason = _edge_exclusion_reason(
            edge,
            runtime_only=runtime_only,
            exclude_test_only=exclude_test_only,
        )
        if exclusion_reason is not None:
            if diagnostics is not None:
                if exclusion_reason == "test_only":
                    diagnostics["edges_excluded_test_only"] += 1
                elif exclusion_reason == "non_structural":
                    diagnostics["edges_excluded_non_structural"] += 1
                    kind = str(edge.get("kind") or "")
                    by_kind = diagnostics["excluded_non_structural_by_kind"]
                    by_kind[kind] = int(by_kind.get(kind, 0)) + 1
                elif exclusion_reason == "type_checking":
                    diagnostics["edges_excluded_type_checking"] += 1
            continue

        adj[src].add(dst)

    return {node_id: sorted(targets) for node_id, targets in adj.items()}


def _is_type_checking_only_edge(edge: Mapping[str, Any]) -> bool:
    if edge.get("type_checking") is True:
        return True
    if edge.get("conditional") == "TYPE_CHECKING":
        return True
    if edge.get("runtime") is False:
        return True

    subkind = edge.get("subkind")
    if isinstance(subkind, str) and subkind.lower() in {
        "type_checking",
        "typing",
        "type-only",
        "type_only",
    }:
        return True

    evidence = edge.get("evidence")
    if isinstance(evidence, Mapping):
        if evidence.get("type_checking") is True:
            return True
        if evidence.get("runtime") is False:
            return True
        reason = evidence.get("reason")
        if isinstance(reason, str) and "type_checking" in reason.lower():
            return True

    reasons = edge.get("reasons")
    if isinstance(reasons, list):
        for reason in reasons:
            if not isinstance(reason, Mapping):
                continue
            if reason.get("type_checking") is True:
                return True
            if reason.get("runtime") is False:
                return True
            if reason.get("conditional") is True:
                symbols = reason.get("symbols")
                if isinstance(symbols, list) and any(
                    isinstance(s, str) and "TYPE_CHECKING" in s
                    for s in symbols
                ):
                    return True

    return False


def _summary_from_scc_sizes(scc_size_by_id: Mapping[str, int]) -> Dict[str, int]:
    nontrivial = [int(size) for size in scc_size_by_id.values() if int(size) > 1]
    return {
        "cycle_nodes": sum(nontrivial),
        "largest_scc_size": max(nontrivial, default=0),
        "scc_count": len(nontrivial),
    }


def inject_scc_fields_from_edges(
    merged_nodes: MutableMapping[str, MutableMapping[str, Any]],
    merged_edges: Iterable[Mapping[str, Any]],
    *,
    include_runtime: bool = True,
) -> Dict[str, Any]:
    """
    Compute canonical SCC fields after all language artifacts have been merged.

    The canonical architectural graph excludes only edges explicitly marked as
    test-only via:

        "scope": {"production": false, "test": true}

    Unscoped edges remain included for backward compatibility. The runtime view
    applies the same test-only exclusion, then additionally excludes type-only
    edges using existing runtime/type-checking metadata.

    Mutates merged_nodes in place.

    Writes:
      - scc_id
      - scc_size
      - scc_id_runtime
      - scc_size_runtime

    Returns meta summary:
      {
        "scc_conceptual": {...},
        "scc_runtime": {...},
        "tc_inflation": int,
      }
    """
    node_ids = set(str(node_id) for node_id in merged_nodes.keys() if node_id)
    edge_list = [e for e in merged_edges if isinstance(e, Mapping)]

    conceptual_diagnostics: Dict[str, Any] = {}
    adj = _build_adj_from_edges(
        node_ids=node_ids,
        edges=edge_list,
        runtime_only=False,
        exclude_test_only=True,
        diagnostics=conceptual_diagnostics,
    )

    scc_id_by_node, scc_size_by_id = _tarjan_scc(node_ids, adj)

    for node_id, node in merged_nodes.items():
        sid = scc_id_by_node.get(node_id, node_id)
        node["scc_id"] = sid
        node["scc_size"] = int(scc_size_by_id.get(sid, 1))

    conceptual_summary = _summary_from_scc_sizes(scc_size_by_id)

    runtime_summary = {
        "cycle_nodes": 0,
        "largest_scc_size": 0,
        "scc_count": 0,
    }

    if include_runtime:
        runtime_diagnostics: Dict[str, Any] = {}
        adj_rt = _build_adj_from_edges(
            node_ids=node_ids,
            edges=edge_list,
            runtime_only=True,
            exclude_test_only=True,
            diagnostics=runtime_diagnostics,
        )

        scc_id_by_node_rt, scc_size_by_id_rt = _tarjan_scc(node_ids, adj_rt)

        for node_id, node in merged_nodes.items():
            sid_rt = scc_id_by_node_rt.get(node_id, node_id)
            node["scc_id_runtime"] = sid_rt
            node["scc_size_runtime"] = int(scc_size_by_id_rt.get(sid_rt, 1))

        runtime_summary = _summary_from_scc_sizes(scc_size_by_id_rt)
    else:
        for node_id, node in merged_nodes.items():
            node["scc_id_runtime"] = node.get("scc_id", node_id)
            node["scc_size_runtime"] = node.get("scc_size", 1)

        runtime_summary = dict(conceptual_summary)
        runtime_diagnostics = dict(conceptual_diagnostics)

    return {
        "scc_conceptual": conceptual_summary,
        "scc_runtime": runtime_summary,
        "tc_inflation": (
            conceptual_summary["largest_scc_size"]
            - runtime_summary["largest_scc_size"]
        ),
        "scc_edge_diagnostics": {
            "conceptual": conceptual_diagnostics,
            "runtime": runtime_diagnostics,
        },
    }
