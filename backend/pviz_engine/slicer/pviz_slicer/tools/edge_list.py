# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from .scc_list import _collect_precomputed_sccs


_EDGE_KIND_ABBREV = {
    "import": "imp",
    "dynamic_import": "dyn",
    "require": "req",
    "reexport": "rex",
    # Ruby
    "rails_association": "ra",
    "call": "call",
    # Go
    "go:import:internal": "go:imp",
    # Java
    "java:import:internal": "java:imp",
    # Kotlin
    "kotlin:import:internal": "kt:imp",
    "kotlin:symbol:internal": "kt:sym",
    # Rust
    "rust:dep:internal": "rs:dep",
    # Polyglot
    "crosstalk": "xt",
}

_EVIDENCE_KIND_ABBREV = {
    "ts_import": "ts",
    "py_import": "py",
    "rust_import": "rs",
    "java_import": "java",
    "kotlin_import": "kt",
    "ruby_import": "rb",
}

_TOKEN_ABBREV = {
    "import": "imp",
    "dynamic_import": "dyn",
    "require": "req",
    "reexport": "rex",
    "from": "frm",
}


def _edge_get(edge: Any, key: str, default: Any = None) -> Any:
    if isinstance(edge, Mapping):
        return edge.get(key, default)
    return getattr(edge, key, default)


def _shorten(value: Any, max_len: int = 80) -> Any:
    if not isinstance(value, str):
        return value

    value = value.strip()
    if len(value) <= max_len:
        return value

    return value[: max_len - 1] + "…"


def _compact_reason(reason: Any) -> str:
    if not isinstance(reason, str):
        return ""

    reason = reason.strip()

    for prefix in (
        "dynamic_import ",
        "import ",
        "require ",
        "reexport ",
        "from ",
    ):
        if reason.startswith(prefix):
            reason = reason[len(prefix) :].strip()
            break

    # Strip repeated surrounding whitespace/quotes only lightly.
    return str(_shorten(reason, 80) or "")


def _compact_evidence_reason(evidence: Any, edge_kind: str) -> str:
    """
    Build a compact grouping key for evidence/reason.

    Group key format:
        reason
        reason|evidence_kind
        reason|evidence_kind|token
        reason|evidence_kind|token|confidence

    This keeps edges grouped by the import/reason string first while preserving
    the parser evidence signal when it exists.
    """

    edge_kind_s = _EDGE_KIND_ABBREV.get(str(edge_kind), str(edge_kind))

    if evidence is None:
        return edge_kind_s

    if not isinstance(evidence, Mapping):
        raw = _shorten(str(evidence), 80)
        return f"{edge_kind_s}|raw:{raw}" if raw else edge_kind_s

    ev_kind = evidence.get("kind")
    token = evidence.get("token")
    reason = evidence.get("reason")
    confidence = evidence.get("confidence")

    reason_s = _compact_reason(reason)
    ev_kind_s = _EVIDENCE_KIND_ABBREV.get(ev_kind, ev_kind)
    token_s = _TOKEN_ABBREV.get(token, token)

    parts: List[str] = []

    if reason_s:
        parts.append(reason_s)
    else:
        parts.append(edge_kind_s)

    if ev_kind_s:
        parts.append(str(ev_kind_s))

    if token_s:
        parts.append(str(token_s))

    if isinstance(confidence, (int, float)):
        parts.append(str(round(float(confidence), 3)))

    return "|".join(parts)


def _node_index(node: str, node_ids: List[str], node_to_idx: Dict[str, int]) -> int:
    existing = node_to_idx.get(node)
    if existing is not None:
        return existing

    idx = len(node_ids)
    node_to_idx[node] = idx
    node_ids.append(node)
    return idx


# The analyzer decides which edges count toward a cycle (core/artifact_sets_merge/scc.py, canonical view) and records
# that decision only as node facts (scc_id / scc_size). The edges it leaves out are not in the cycle graph, so a reader
# who recomputes cycles from the plain edge list gets more (tokio, Kotlin, Go) than the analyzer reports. This slice
# therefore says, for every link, whether it counts. The rule below mirrors the analyzer's; a test pins the two together.
CYCLE_BASIS = (
    "A link counts toward a cycle unless every edge between the two files is marked test-only (scope production=false, "
    "test=true) or non-structural (structural=false, e.g. a Rust `mod` declaration or a Kotlin symbol reference). "
    "components is the analyzer's own cycle membership, not recomputed here."
)


def _edge_cycle_exclusion(raw_edge: Any) -> Optional[str]:
    """Why the analyzer leaves this edge out of the cycle graph: "test_only", "non_structural", or None if it counts."""
    raw = _edge_get(raw_edge, "_raw")
    if not isinstance(raw, Mapping):
        raw = raw_edge if isinstance(raw_edge, Mapping) else {}
    scope = raw.get("scope")
    if isinstance(scope, Mapping) and scope.get("production") is False and scope.get("test") is True:
        return "test_only"
    if raw.get("structural") is False:
        return "non_structural"
    return None


def _not_cycle_links(graph: Any, raw_edges: List[Any]) -> Dict[Tuple[str, str], str]:
    """(src, dst) -> reason, for each pair of files whose every edge is left out of the cycle graph."""
    known = getattr(graph, "nodes", None)
    known_ids: Optional[Set[str]] = set(map(str, known.keys())) if isinstance(known, Mapping) else None
    counts: Dict[Tuple[str, str], bool] = {}
    reasons: Dict[Tuple[str, str], Set[str]] = {}
    for raw_edge in raw_edges:
        src = _edge_get(raw_edge, "src") or _edge_get(raw_edge, "source")
        dst = _edge_get(raw_edge, "dst") or _edge_get(raw_edge, "target")
        if not src or not dst or str(src) == str(dst):
            continue
        pair = (str(src), str(dst))
        if known_ids is not None and (pair[0] not in known_ids or pair[1] not in known_ids):
            continue
        why = _edge_cycle_exclusion(raw_edge)
        if why is None:
            counts[pair] = True
        else:
            counts.setdefault(pair, False)
            reasons.setdefault(pair, set()).add(why)
    # a pair is test-only only when all its edges are; a mix of reasons is non-structural
    return {
        pair: ("test_only" if reasons[pair] == {"test_only"} else "non_structural")
        for pair, has_counting_edge in counts.items()
        if not has_counting_edge
    }


def compute_edge_list(graph: Any, include_evidence: bool = False) -> Dict[str, Any]:
    """PVIZ-253 (campaign PVIZ-FRAMEWORK-20261020, pass F09): the grouped
    edge list; `include_evidence` adds `edge_evidence` -- one row per edge
    that carries evidence (top level or any observation), in edge order, with
    the per-key counts (keys documented in guide.schema_reference.
    edge_evidence_keys)."""
    result = _compute_edge_list(graph)
    if not include_evidence:
        return result
    rows: List[Dict[str, Any]] = []
    key_counts: Counter[str] = Counter()
    for idx, raw_edge in enumerate(list(getattr(graph, "edges", []) or [])):
        src = _edge_get(raw_edge, "src") or _edge_get(raw_edge, "source")
        dst = _edge_get(raw_edge, "dst") or _edge_get(raw_edge, "target")
        if not src or not dst:
            continue
        evidence = _edge_get(raw_edge, "evidence")
        raw = _edge_get(raw_edge, "_raw") or (raw_edge if isinstance(raw_edge, Mapping) else {})
        obs = [o.get("evidence") for o in (raw.get("observations") or ()) if isinstance(o, Mapping)
               and isinstance(o.get("evidence"), Mapping)]
        if not evidence and not obs:
            continue
        keys = set(evidence) if isinstance(evidence, Mapping) else set()
        for o in obs:
            keys.update(o)
        key_counts.update(str(k) for k in keys)
        row: Dict[str, Any] = {"index": idx, "src": str(src), "dst": str(dst),
                               "kind": str(_edge_get(raw_edge, "kind", "unknown") or "unknown"), "evidence": evidence}
        if obs:
            row["observations_evidence"] = obs
        rows.append(row)
    result["edge_evidence"] = rows
    result["summary"]["edges_with_evidence_rows"] = len(rows)
    result["summary"]["evidence_keys"] = dict(sorted(key_counts.items()))
    return result


def _compute_edge_list(graph: Any) -> Dict[str, Any]:
    """
    Exhaustive edge-list slice grouped by source node, then evidence/reason.

    Emits every edge exactly once, but replaces repeated src/dst paths with
    numeric node indexes.

    Decoding:
        node_ids[src_node_id] -> source node
        grouped_edges[src_node_id] -> reason groups for that source

        grouped_edges[src_node_id][reason_key] -> destination node ids

    Shape:
        {
          "grouped_edges": {
            "12": {
              "./utils.ts|ts|imp|0.8": [5, 9, 11]
            }
          }
        }
    """

    raw_edges = list(getattr(graph, "edges", []) or [])

    node_ids: List[str] = []
    node_to_idx: Dict[str, int] = {}

    grouped_edges: Dict[str, Dict[str, List[int]]] = {}
    by_kind: Counter[str] = Counter()
    by_kind_abbrev: Counter[str] = Counter()

    with_evidence = 0
    without_evidence = 0
    self_edges = 0
    malformed_edges: List[Dict[str, Any]] = []

    for idx, raw_edge in enumerate(raw_edges):
        src = _edge_get(raw_edge, "src") or _edge_get(raw_edge, "source")
        dst = _edge_get(raw_edge, "dst") or _edge_get(raw_edge, "target")
        kind = _edge_get(raw_edge, "kind", "unknown") or "unknown"
        evidence = _edge_get(raw_edge, "evidence")

        if not src or not dst:
            malformed_edges.append(
                {
                    "index": idx,
                    "src": src,
                    "dst": dst,
                    "kind": kind,
                }
            )
            continue

        src_s = str(src)
        dst_s = str(dst)
        kind_s = str(kind)
        kind_abbrev = _EDGE_KIND_ABBREV.get(kind_s, kind_s)

        src_idx = _node_index(src_s, node_ids, node_to_idx)
        dst_idx = _node_index(dst_s, node_ids, node_to_idx)

        src_key = str(src_idx)
        reason_key = _compact_evidence_reason(evidence, kind_s)

        if src_s == dst_s:
            self_edges += 1

        if evidence:
            with_evidence += 1
        else:
            without_evidence += 1

        grouped_edges.setdefault(src_key, {}).setdefault(reason_key, []).append(dst_idx)

        by_kind[kind_s] += 1
        by_kind_abbrev[kind_abbrev] += 1

    components = _collect_precomputed_sccs(graph)
    component_rows: List[List[Any]] = []
    for scc_id, members in sorted(components.items(), key=lambda item: (-len(item[1]), item[0])):
        component_rows.append([scc_id, len(members), [_node_index(m, node_ids, node_to_idx) for m in members]])

    not_cycle: Dict[str, Dict[str, List[int]]] = {"test_only": {}, "non_structural": {}}
    for (src_s, dst_s), why in sorted(_not_cycle_links(graph, raw_edges).items()):
        src_i = _node_index(src_s, node_ids, node_to_idx)
        dst_i = _node_index(dst_s, node_ids, node_to_idx)
        not_cycle[why].setdefault(str(src_i), []).append(dst_i)

    return {
        "format": {
            "encoding": "indexed-source-reason-grouped-edge-list",
            "node_ids": "Array index is the numeric node id used by grouped_edges",
            "grouped_edges": (
                "Object keyed by src_node_id string; each source maps to an object "
                "keyed by compact reason/evidence; each value is a list of dst_node_id"
            ),
            "edge_kind_abbrev": _EDGE_KIND_ABBREV,
            "evidence_kind_abbrev": _EVIDENCE_KIND_ABBREV,
            "token_abbrev": _TOKEN_ABBREV,
            "reason_key_schema": [
                "reason_or_edge_kind",
                "evidence_kind?",
                "token?",
                "confidence?",
            ],
            "cycles": (
                "components: [scc_id, size, member_node_ids] per nontrivial cycle, straight from the analyzer; "
                "not_cycle_links: {reason: {src_node_id: [dst_node_id]}} for links that do NOT count toward a cycle "
                "(reason test_only or non_structural); any link not listed there counts"
            ),
            "decode": {
                "src": "node_ids[int(src_node_id)]",
                "reason_group": "reason_key.split('|')",
                "dst": "node_ids[dst_node_id]",
            },
        },
        "summary": {
            "total_edges": sum(
                len(dst_ids)
                for reason_groups in grouped_edges.values()
                for dst_ids in reason_groups.values()
            ),
            "total_source_nodes": len(grouped_edges),
            "total_nodes_referenced": len(node_ids),
            "total_reason_groups": sum(len(v) for v in grouped_edges.values()),
            "by_kind": dict(sorted(by_kind.items())),
            "by_kind_abbrev": dict(sorted(by_kind_abbrev.items())),
            "with_evidence": with_evidence,
            "without_evidence": without_evidence,
            "self_edges": self_edges,
            "malformed_edges": len(malformed_edges),
        },
        "node_ids": node_ids,
        "grouped_edges": grouped_edges,
        "cycles": {
            "basis": CYCLE_BASIS,
            "components": component_rows,
            "not_cycle_links": not_cycle,
            "summary": {
                "components": len(component_rows),
                "cycle_nodes": sum(row[1] for row in component_rows),
                "not_cycle_links": {
                    why: sum(len(dsts) for dsts in by_src.values()) for why, by_src in not_cycle.items()
                },
            },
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