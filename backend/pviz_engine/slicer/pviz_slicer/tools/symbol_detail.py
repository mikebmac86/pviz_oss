# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.symbol_detail
===============================
Language-neutral symbol detail slice.

Given a symbol name, return matching symbol rows, declaring/containing nodes,
and immediate graph neighbors for those nodes.

This is intentionally generic. It does not create language-specific output.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List

from ..loader import BundleGraph
from ._language_semantics import (
    dedupe_symbol_rows,
    fact_keys,
    framework_role,
    iter_symbol_entries,
    language_facts,
    node_file,
    node_language,
    semantic_counts,
    symbol_matches,
)
from ._ranking import bounded_markers
from ._symbol_query import (
    CALLEE_ID_FIELDS,
    CALLER_ID_FIELDS,
    COUNT_UNITS,
    MatchLedger,
    PkgvarSuggestions,
    match_basis,
    row_site_counts,
)
from .framework import framework_roles_for


SCHEMA = "pviz.slice.symbol_detail.v1"


def _edge_row(edge: Any) -> Dict[str, Any]:
    if isinstance(edge, dict):
        src = edge.get("src") or edge.get("source") or edge.get("from")
        dst = edge.get("dst") or edge.get("target") or edge.get("to")
        kind = edge.get("kind") or edge.get("type") or edge.get("reason")
        raw = edge
    else:
        src = getattr(edge, "src", None)
        dst = getattr(edge, "dst", None)
        kind = getattr(edge, "kind", None)
        raw = getattr(edge, "_raw", None)

    row: Dict[str, Any] = {
        "src": str(src or ""),
        "dst": str(dst or ""),
        "kind": str(kind or "unknown"),
    }
    # PVIZ-088 (PASS-28): carry the edge's trust semantics so an agent can
    # tell a heuristic-only relation from a proven one (absent = legacy).
    if isinstance(raw, dict):
        if isinstance(raw.get("heuristic"), bool):
            row["heuristic"] = raw["heuristic"]
        if isinstance(raw.get("evidence_support"), str):
            row["evidence_support"] = raw["evidence_support"]
    return row


def _node_summary(node_id: str, node: Any) -> Dict[str, Any]:
    counts = semantic_counts(node)

    return {
        "node": node_id,
        "file": node_file(node_id, node),
        "language": node_language(node),
        "framework_role": framework_role(node),
        "has_language_facts": bool(language_facts(node)),
        "fact_keys": fact_keys(node),
        "declarations": counts["declarations"],
        "methods": counts["methods"],
        "exports": counts["exports"],
        "requires": counts["requires"],
        "dynamic_requires": counts["dynamic_requires"],
        "internal_requires": counts["internal_requires"],
    }


def _symbol_name_matches(symbol_id: str, query: str, *, match: str) -> bool:
    """Match a call_graph `caller_symbol`/`callee_symbol` ("<file>#<name>")
    against the query with the shared rule (_symbol_query.match_basis): the
    full id, the qualified name after the file id, then -- for unqualified
    queries only -- the trailing member leaf, exactly as symbol rows match.

    PVIZ-150 (PASS-54): Ruby `<file>#Owner#m` answers to `Owner#m` and `m`.
    PVIZ-202 (PASS-80): Go `<file>#Base.Flush`, Java `<file>#p.Svc.helperA`
    and Rust `<file>#{fn outer}.helper` answer to their leaf like their rows."""
    return match_basis(symbol_id, query, match=match) is not None


# Call-graph edge fields carrying a symbol identity, in report order.
# PVIZ-045 (PASS-58): a Go closure caller ("...#Run.<closure#1>") also
# belongs to its enclosing named function. PVIZ-191 (PASS-74): a
# signature-qualified Java overload id ("...#p.C.m(String)") also answers to
# its legacy alias ("...#p.C.m").
_EDGE_SYMBOL_FIELDS = (
    "caller_symbol",
    "callee_symbol",
    "caller_enclosing_symbol",
    "caller_legacy_symbol",
    "callee_legacy_symbol",
)


def _call_graph_edge_basis(edge: Dict[str, Any], symbol: str, match: str) -> Dict[str, str]:
    """{field: basis} for every identity field of `edge` matching the query."""
    out: Dict[str, str] = {}
    for field in _EDGE_SYMBOL_FIELDS:
        value = str(edge.get(field) or "")
        basis = match_basis(value, symbol, match=match) if value else None
        if basis:
            out[field] = basis
    return out


def _call_graph_matches(call_graph: Dict[str, Any], symbol: str, match: str) -> List[Dict[str, Any]]:
    edges = call_graph.get("edges") if isinstance(call_graph, dict) else None
    if not isinstance(edges, list):
        return []

    return [e for e in edges if isinstance(e, dict) and _call_graph_edge_basis(e, symbol, match)]


def _producer_matches(call_graph: Dict[str, Any], symbol: str, match: str) -> List[Dict[str, Any]]:
    """PVIZ-017: producer (factory function / classmethod factory) entries
    whose producer_symbol or produced_class matches the query -- lets an
    agent see "this function/class is constructed indirectly via a proven
    factory" without reading analyzer source."""
    producers = call_graph.get("producers") if isinstance(call_graph, dict) else None
    if not isinstance(producers, list):
        return []
    out: List[Dict[str, Any]] = []
    for p in producers:
        if not isinstance(p, dict):
            continue
        producer_symbol = str(p.get("producer_symbol") or "")
        produced_class = str(p.get("produced_class") or "")
        if (producer_symbol and _symbol_name_matches(producer_symbol, symbol, match=match)) or (
            produced_class and symbol_matches(produced_class, symbol, match=match)
        ):
            out.append(p)
    return out


def _fixture_matches(call_graph: Dict[str, Any], symbol: str, match: str) -> List[Dict[str, Any]]:
    """PVIZ-060: pytest-fixture produced-type entries whose fixture_name,
    producer_symbol, or produced_class matches the query."""
    fixtures = call_graph.get("fixtures") if isinstance(call_graph, dict) else None
    if not isinstance(fixtures, list):
        return []
    out: List[Dict[str, Any]] = []
    for f in fixtures:
        if not isinstance(f, dict):
            continue
        fixture_name = str(f.get("fixture_name") or "")
        producer_symbol = str(f.get("producer_symbol") or "")
        produced_class = str(f.get("produced_class") or "")
        if (
            (fixture_name and symbol_matches(fixture_name, symbol, match=match))
            or (producer_symbol and _symbol_name_matches(producer_symbol, symbol, match=match))
            or (produced_class and symbol_matches(produced_class, symbol, match=match))
        ):
            out.append(f)
    return out


def _interface_satisfaction_matches(call_graph: Dict[str, Any], symbol: str, match: str) -> List[Dict[str, Any]]:
    """PVIZ-077: structural interface-satisfaction relations (Go) whose
    interface or concrete type matches the query -- by simple name or by
    package-qualified owner identity. Evidence of possible dispatch
    targets only: never a resolved call edge."""
    rels = call_graph.get("interface_satisfactions") if isinstance(call_graph, dict) else None
    if not isinstance(rels, list):
        return []
    out: List[Dict[str, Any]] = []
    for r in rels:
        if not isinstance(r, dict):
            continue
        for side in ("interface", "concrete"):
            owner = r.get(side) if isinstance(r.get(side), dict) else {}
            name = str(owner.get("name") or "")
            qualified = str(owner.get("owner_qualified") or "")
            if (name and symbol_matches(name, symbol, match=match)) or (
                qualified and symbol_matches(qualified, symbol, match=match)
            ):
                out.append(r)
                break
    return out


def build_symbol_detail_slice(
    graph: BundleGraph,
    *,
    symbol: str,
    match: str = "exact",
    include_neighbors: bool = True,
    max_edges: int = 500,
) -> Dict[str, Any]:
    if match not in {"exact", "suffix", "contains"}:
        raise ValueError("match must be one of: exact, suffix, contains")

    max_edges = max(int(max_edges or 0), 0)

    matched_rows: List[Dict[str, Any]] = []
    # PVIZ-202 (PASS-80): rows and call-graph edges share one matching rule
    # and both report whether the query named one identity or a union.
    row_ledger = MatchLedger(symbol, match)
    edge_ledger = MatchLedger(symbol, match)

    for node_id, node in graph.nodes.items():
        for row in iter_symbol_entries(node_id, node):
            row_symbol = str(row.get("symbol") or "")
            basis = match_basis(row_symbol, symbol, match=match, file_prefixed=False)
            if basis:
                matched_rows.append(row)
                row_ledger.add(f"{row.get('file') or row.get('node')}#{row_symbol}", basis)

    matched_rows = dedupe_symbol_rows(matched_rows)

    matched_node_ids = sorted({str(row.get("node")) for row in matched_rows if row.get("node")})
    matched_nodes = [
        _node_summary(node_id, graph.nodes[node_id])
        for node_id in matched_node_ids
        if node_id in graph.nodes
    ]

    incoming_edges: List[Dict[str, Any]] = []
    outgoing_edges: List[Dict[str, Any]] = []
    incoming_total = outgoing_total = 0

    if include_neighbors:
        matched_set = set(matched_node_ids)

        for edge in graph.edges:
            row = _edge_row(edge)
            src = row["src"]
            dst = row["dst"]

            if src in matched_set:
                outgoing_edges.append(row)
            if dst in matched_set:
                incoming_edges.append(row)

        incoming_edges = sorted(incoming_edges, key=lambda r: (r["src"], r["dst"], r["kind"]))
        outgoing_edges = sorted(outgoing_edges, key=lambda r: (r["src"], r["dst"], r["kind"]))

        incoming_total = len(incoming_edges)
        outgoing_total = len(outgoing_edges)
        if max_edges > 0:
            incoming_edges = incoming_edges[:max_edges]
            outgoing_edges = outgoing_edges[:max_edges]

    by_kind: Counter[str] = Counter()
    by_language: Counter[str] = Counter()
    by_framework_role: Counter[str] = Counter()

    for row in matched_rows:
        if row.get("kind"):
            by_kind[str(row["kind"])] += 1
        if row.get("language"):
            by_language[str(row["language"])] += 1
        if row.get("framework_role"):
            by_framework_role[str(row["framework_role"])] += 1

    call_graph = getattr(graph, "call_graph", {}) or {}

    # PVIZ-236 (PASS-91): offer the exact "<pkgvar:NAME>" query when a bare
    # name is a Go package-level initializer's synthetic caller.
    pkgvar = PkgvarSuggestions(symbol)
    for edge in (call_graph.get("edges") or []) if isinstance(call_graph, dict) else []:
        if isinstance(edge, dict):
            pkgvar.observe(edge.get("caller_enclosing_symbol") or edge.get("caller_symbol"))
    query_suggestions = pkgvar.suggestions(unit="call_graph_edges")

    call_graph_edges = []
    for edge in _call_graph_matches(call_graph, symbol, match):
        bases = _call_graph_edge_basis(edge, symbol, match)
        for field, basis in bases.items():
            edge_ledger.add(str(edge.get(field)), basis)
        # A copy: the bundle's call_graph section is never mutated.
        call_graph_edges.append(dict(edge, match_basis=bases))
    call_graph_edges = sorted(
        call_graph_edges,
        key=lambda e: (
            str(e.get("caller_symbol") or ""),
            str(e.get("callee_symbol") or ""),
        ),
    )
    # PVIZ-087 (PASS-28): max_edges is a presentation bound over the
    # complete bundle call graph; report the full match count alongside it.
    call_graph_edges_matched = len(call_graph_edges)
    # PVIZ-263 (R00): call_graph_edges mixes directions and each row is an
    # aggregated caller->callee pair; report rows and call sites per
    # direction over every matched row (before the max_edges cut).
    call_site_summary = {
        **row_site_counts(
            "call_graph_incoming",
            [e for e in call_graph_edges if set(e["match_basis"]) & set(CALLEE_ID_FIELDS)],
        ),
        **row_site_counts(
            "call_graph_outgoing",
            [e for e in call_graph_edges if set(e["match_basis"]) & set(CALLER_ID_FIELDS)],
        ),
    }
    if max_edges > 0:
        call_graph_edges = call_graph_edges[:max_edges]

    # PVIZ-017/PVIZ-060: canonical producer/fixture evidence, so an agent
    # can tell "this is constructed via a factory/fixture, not directly"
    # from the same symbol-detail query, without reading analyzer code.
    producer_matches = sorted(
        _producer_matches(call_graph, symbol, match),
        key=lambda p: (str(p.get("producer_symbol") or ""), str(p.get("produced_class") or "")),
    )
    fixture_matches = sorted(
        _fixture_matches(call_graph, symbol, match),
        key=lambda f: (str(f.get("fixture_name") or ""), str(f.get("produced_class") or "")),
    )
    interface_satisfaction_matches = sorted(
        _interface_satisfaction_matches(call_graph, symbol, match),
        key=lambda r: (
            str((r.get("interface") or {}).get("owner_qualified") or ""),
            str((r.get("concrete") or {}).get("owner_qualified") or ""),
        ),
    )
    producer_total = len(producer_matches)
    fixture_total = len(fixture_matches)
    interface_total = len(interface_satisfaction_matches)
    if max_edges > 0:
        producer_matches = producer_matches[:max_edges]
        fixture_matches = fixture_matches[:max_edges]
        interface_satisfaction_matches = interface_satisfaction_matches[:max_edges]

    # FW-07 (pass F01): EXACT framework registrations of the matched symbol
    # (route handler, runtime entry, lifecycle hook, ...), same match rule.
    framework_roles, framework_source = framework_roles_for(graph, symbol, match)
    framework_roles_total = len(framework_roles)
    if max_edges > 0:
        framework_roles = framework_roles[:max_edges]

    warnings: List[str] = []

    if not matched_rows:
        warnings.append("No matching symbols found.")

    row_resolution, row_warnings = row_ledger.summary(label="symbol-row")
    edge_resolution, edge_warnings = edge_ledger.summary(label="call-graph symbol")
    warnings.extend(row_warnings + edge_warnings)
    for sug in query_suggestions:
        warnings.append(f"Query suggestion: {sug['query']!r} -- {sug['reason']}")

    return {
        "schema": SCHEMA,
        "format": {
            "encoding": "symbol-detail",
            "notes": [
                "Symbol matching is performed over flattened language_facts symbol entries.",
                "Matched nodes include compact semantic counts, not full language_facts payloads.",
                "Neighbor edges are immediate graph edges attached to matched nodes (file-level).",
                "call_graph_edges are function/method-level RESOLVED_INTERNAL call_graph rows, one per "
                "(caller, callee) pair (summary.count_units), "
                "whose caller_symbol or callee_symbol matches the query; empty if the bundle's "
                "call_graph has no language coverage for this symbol (see guide.call_graph_notes).",
                "Matching rule (PVIZ-202), shared by symbol rows, call_graph_edges and the "
                "call-diagnostics command: the full id, the qualified name after '<file>#', and -- "
                "for unqualified queries only -- the trailing member leaf ('Flush' finds "
                "'<file>#Base.Flush'; synthetic '<closure#N>'/'{fn x}' leaves never leaf-match). "
                "call_graph_edges[].match_basis names the matching field(s) and basis "
                "(id|qualified|leaf); match_resolution reports whether the query reached one "
                "identity or a name-level union of several.",
                "call_graph_edges[].reason distinguishes direct construction "
                "(python_*_instance_call) from indirect construction: "
                "python_factory_receiver_call (PVIZ-017, bound via a proven factory/"
                "provider function or classmethod), "
                "python_pytest_fixture_receiver_call (PVIZ-060, bound via a pytest "
                "fixture parameter with a proven produced type), "
                "python_container_receiver_call (PVIZ-068, extracted via a literal-"
                "key dict subscript -- call_graph_edges[].container_key carries the "
                "literal key), python_parameter_receiver_call (PVIZ-068, a plain "
                "function parameter whose value was proven at a resolved internal "
                "call site), and python_interprocedural_receiver_call (PVIZ-068, a "
                "plain parameter forwarded unchanged through >=2 resolved internal "
                "call hops before reaching real construction/container evidence).",
                "Go package-level initializers (PVIZ-236) call as the synthetic caller "
                "'<file>#<pkgvar:NAME>' ('<pkgvar:a,b>' for one initializer of several names, "
                "'<pkgvar:_>' for a file's blank initializers, '.<closure#N>' inside a function "
                "literal of one). The synthetic leaf never leaf-matches, so query the exact "
                "qualified form '<pkgvar:NAME>' (or the full '<file>#<pkgvar:NAME>' id); "
                "query_suggestions offers it when a bare query names such an initializer.",
                "interface_satisfaction_matches (Go, PVIZ-077) list structurally proven "
                "interface -> concrete type relations (value/pointer forms, matched methods) "
                "where either side matches the query; they name POSSIBLE dynamic-dispatch "
                "targets of go_interface_method_dispatch call sites, never resolved edges.",
                "framework_roles (FW-07) are EXACT framework registrations (framework section / "
                "framework_facts sidecar) whose target id matches the query: a route handler, runtime "
                "entry or registered hook is invoked by the framework, not by a call_graph caller.",
                "producer_matches/fixture_matches surface the canonical producer-> "
                "produced-type relationship itself (not just a call-site reason): "
                "a factory function/classmethod or pytest fixture whose "
                "producer_symbol or produced_class matches the query.",
            ],
        },
        "target": {
            "input": symbol,
            "match": match,
            "found": bool(matched_rows),
        },
        "summary": {
            "total_nodes": graph.node_count,
            "total_edges": graph.edge_count,
            "symbols_matched": len(matched_rows),
            "nodes_matched": len(matched_nodes),
            "incoming_edges": len(incoming_edges),
            "outgoing_edges": len(outgoing_edges),
            "call_graph_edges": len(call_graph_edges),
            "call_graph_edges_matched": call_graph_edges_matched,
            "call_graph_edges_truncated": len(call_graph_edges) < call_graph_edges_matched,
            **call_site_summary,
            "count_units": COUNT_UNITS,
            "producer_matches": len(producer_matches),
            "fixture_matches": len(fixture_matches),
            "interface_satisfaction_matches": len(interface_satisfaction_matches),
            "framework_roles": len(framework_roles),
            **bounded_markers("framework_roles", framework_roles_total, len(framework_roles)),
            # PVIZ-232 (PASS-88): every max_edges cut carries _total/_truncated.
            **bounded_markers("incoming_edges", incoming_total, len(incoming_edges)),
            **bounded_markers("outgoing_edges", outgoing_total, len(outgoing_edges)),
            **bounded_markers("producer_matches", producer_total, len(producer_matches)),
            **bounded_markers("fixture_matches", fixture_total, len(fixture_matches)),
            **bounded_markers(
                "interface_satisfaction_matches", interface_total, len(interface_satisfaction_matches)
            ),
            "include_neighbors": include_neighbors,
            "max_edges": max_edges,
        },
        "by_kind": dict(sorted(by_kind.items())),
        "by_language": dict(sorted(by_language.items())),
        "by_framework_role": dict(sorted(by_framework_role.items())),
        "matches": sorted(
            matched_rows,
            key=lambda r: (
                str(r.get("symbol") or ""),
                str(r.get("kind") or ""),
                str(r.get("file") or ""),
            ),
        ),
        "nodes": matched_nodes,
        "incoming_edges": incoming_edges,
        "outgoing_edges": outgoing_edges,
        "match_resolution": {
            "symbol_rows": row_resolution,
            "call_graph": edge_resolution,
        },
        "call_graph_edges": call_graph_edges,
        "producer_matches": producer_matches,
        "fixture_matches": fixture_matches,
        "interface_satisfaction_matches": interface_satisfaction_matches,
        "framework_roles": framework_roles,
        "framework_roles_source": framework_source,
        "query_suggestions": query_suggestions,
        "warnings": warnings,
    }


def build(graph: BundleGraph, **kwargs: Any) -> Dict[str, Any]:
    return build_symbol_detail_slice(graph, **kwargs)