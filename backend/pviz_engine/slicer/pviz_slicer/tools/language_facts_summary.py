# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.language_facts_summary
========================================
Compact aggregate summary of language_facts coverage and semantic payloads.

This is the summary counterpart to the full language-facts extraction slice.
It does not embed full language_facts payloads.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List

from ..loader import BundleGraph
from ._ranking import bounded_section
from ._language_semantics import (
    fact_keys,
    framework_role,
    language_facts,
    node_file,
    node_language,
    semantic_counts,
)


SCHEMA = "pviz.slice.language_facts_summary.v1"
DEFAULT_TOP_N = 25


def _top_counter(name: str, counter: Counter[str], *, top_n: int) -> Dict[str, Any]:
    # PVIZ-232 (PASS-88): every top-N list carries <name>_total / <name>_truncated.
    rows = [
        {"value": key, "count": count}
        for key, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return bounded_section(name, rows, top_n)


def _top_nodes(name: str, rows: List[Dict[str, Any]], *, key: str, top_n: int) -> Dict[str, Any]:
    ordered = sorted(rows, key=lambda row: (-(row.get(key) or 0), row.get("file") or ""))
    return bounded_section(name, ordered, top_n)


def build_language_facts_summary(
    graph: BundleGraph,
    *,
    top_n: int = DEFAULT_TOP_N,
) -> Dict[str, Any]:
    top_n = max(int(top_n or DEFAULT_TOP_N), 1)

    by_language: Counter[str] = Counter()
    by_fact_key: Counter[str] = Counter()
    by_framework_role: Counter[str] = Counter()

    nodes_with_language_facts = 0
    nodes_without_language_facts = 0

    total_declarations = 0
    total_methods = 0
    total_exports = 0
    total_requires = 0
    total_dynamic_requires = 0
    total_internal_requires = 0

    semantic_rows: List[Dict[str, Any]] = []

    for node_id, node in graph.nodes.items():
        facts = language_facts(node)

        if facts:
            nodes_with_language_facts += 1
        else:
            nodes_without_language_facts += 1

        language = node_language(node)
        if language:
            by_language[language] += 1

        keys = fact_keys(node)
        for key in keys:
            by_fact_key[key] += 1

        role = framework_role(node)
        if role:
            by_framework_role[role] += 1

        counts = semantic_counts(node)

        total_declarations += counts["declarations"]
        total_methods += counts["methods"]
        total_exports += counts["exports"]
        total_requires += counts["requires"]
        total_dynamic_requires += counts["dynamic_requires"]
        total_internal_requires += counts["internal_requires"]

        if facts:
            semantic_rows.append(
                {
                    "file": node_file(node_id, node),
                    "node": node_id,
                    "language": language,
                    "framework_role": role,
                    "fact_keys": keys,
                    "declarations": counts["declarations"],
                    "methods": counts["methods"],
                    "exports": counts["exports"],
                    "requires": counts["requires"],
                    "dynamic_requires": counts["dynamic_requires"],
                    "internal_requires": counts["internal_requires"],
                }
            )

    return {
        "schema": SCHEMA,
        "format": {
            "encoding": "language-facts-summary",
            "notes": [
                "This slice summarizes language_facts coverage and payload size.",
                "Full language_facts payloads are intentionally omitted.",
                "framework_role is populated only when language_facts exposes a role-like field.",
            ],
        },
        "summary": {
            "total_nodes": graph.node_count,
            "total_edges": graph.edge_count,
            "nodes_with_language_facts": nodes_with_language_facts,
            "nodes_without_language_facts": nodes_without_language_facts,
            "language_facts_coverage": (
                round(nodes_with_language_facts / graph.node_count, 6)
                if graph.node_count
                else None
            ),
            "total_declarations": total_declarations,
            "total_methods": total_methods,
            "total_exports": total_exports,
            "total_requires": total_requires,
            "total_dynamic_requires": total_dynamic_requires,
            "total_internal_requires": total_internal_requires,
            "languages": len(by_language),
            "fact_keys": len(by_fact_key),
            "framework_roles": len(by_framework_role),
        },
        "by_language": dict(sorted(by_language.items())),
        "by_fact_key": dict(sorted(by_fact_key.items())),
        "by_framework_role": dict(sorted(by_framework_role.items())),
        **_top_counter("top_fact_keys", by_fact_key, top_n=top_n),
        **_top_nodes("top_nodes_by_declarations", semantic_rows, key="declarations", top_n=top_n),
        **_top_nodes("top_nodes_by_methods", semantic_rows, key="methods", top_n=top_n),
        **_top_nodes("top_nodes_by_requires", semantic_rows, key="requires", top_n=top_n),
        "warnings": [],
    }


def build(graph: BundleGraph, **kwargs: Any) -> Dict[str, Any]:
    return build_language_facts_summary(graph, **kwargs)