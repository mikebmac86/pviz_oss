# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.symbol_list
=============================
Language-neutral flattened symbol inventory.

This slice extracts declarations, methods/functions, exports, constants, globals,
and other symbol-like facts from language_facts into searchable rows.

It does not embed full language_facts payloads.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional

from ..loader import BundleGraph
from ._language_semantics import dedupe_symbol_rows, iter_symbol_entries
from ._ranking import bounded_markers


SCHEMA = "pviz.slice.symbol_list.v1"


def _passes_filters(
    row: Dict[str, Any],
    *,
    language: Optional[str],
    kind: Optional[str],
    framework_role: Optional[str],
) -> bool:
    if language and row.get("language") != language:
        return False

    if kind and row.get("kind") != kind:
        return False

    if framework_role and row.get("framework_role") != framework_role:
        return False

    return True


def build_symbol_list_slice(
    graph: BundleGraph,
    *,
    language: Optional[str] = None,
    kind: Optional[str] = None,
    framework_role: Optional[str] = None,
    max_rows: int = 0,
) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []

    for node_id, node in graph.nodes.items():
        for row in iter_symbol_entries(node_id, node):
            if _passes_filters(
                row,
                language=language,
                kind=kind,
                framework_role=framework_role,
            ):
                rows.append(row)

    rows = dedupe_symbol_rows(rows)
    rows = sorted(
        rows,
        key=lambda r: (
            str(r.get("language") or ""),
            str(r.get("kind") or ""),
            str(r.get("symbol") or ""),
            str(r.get("file") or ""),
        ),
    )

    total_rows_before_limit = len(rows)

    by_language: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    by_framework_role: Counter[str] = Counter()
    by_source: Counter[str] = Counter()

    # PVIZ-232 (PASS-88): the by_* aggregates describe every matching row;
    # only the emitted rows are bounded by max_rows (rows_total/_truncated).
    for row in rows:
        if row.get("language"):
            by_language[str(row["language"])] += 1
        if row.get("kind"):
            by_kind[str(row["kind"])] += 1
        if row.get("framework_role"):
            by_framework_role[str(row["framework_role"])] += 1
        if row.get("source"):
            by_source[str(row["source"])] += 1

    if max_rows and max_rows > 0:
        rows = rows[:max_rows]

    return {
        "schema": SCHEMA,
        "format": {
            "encoding": "flat-symbol-list",
            "row_schema": [
                "symbol",
                "kind",
                "file",
                "node",
                "language",
                "framework_role",
                "owner",
                "visibility",
                "line",
                "source",
            ],
            "notes": [
                "Rows are flattened from language_facts and legacy node symbol fields.",
                "Full language_facts payloads are intentionally omitted.",
                "framework_role is populated only when exposed by language_facts.",
            ],
        },
        "summary": {
            "total_nodes": graph.node_count,
            "total_edges": graph.edge_count,
            "symbols_exported": len(rows),
            "symbols_before_limit": total_rows_before_limit,
            "max_rows": max_rows,
            "filtered": bool(language or kind or framework_role),
            "languages": len(by_language),
            "kinds": len(by_kind),
            "framework_roles": len(by_framework_role),
            "sources": len(by_source),
        },
        "filters": {
            "language": language,
            "kind": kind,
            "framework_role": framework_role,
            "max_rows": max_rows,
        },
        "by_language": dict(sorted(by_language.items())),
        "by_kind": dict(sorted(by_kind.items())),
        "by_framework_role": dict(sorted(by_framework_role.items())),
        "by_source": dict(sorted(by_source.items())),
        "rows": rows,
        **bounded_markers("rows", total_rows_before_limit, len(rows)),
        "warnings": [],
    }


def build(graph: BundleGraph, **kwargs: Any) -> Dict[str, Any]:
    return build_symbol_list_slice(graph, **kwargs)