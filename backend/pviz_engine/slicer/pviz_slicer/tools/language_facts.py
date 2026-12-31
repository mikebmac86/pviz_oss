# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.language_facts
================================
Full language_facts extraction slice.

Returns only the result body. The CLI entrypoint is responsible for wrapping
this in the shared pviz_slice envelope via make_envelope().
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional

from pviz_slicer.loader import BundleGraph, NodeRecord
from pviz_slicer.tools._test_paths import is_test_path


RESULT_SCHEMA = "pviz.slice.language_facts.v1"


def _is_test_file(path: str) -> bool:
    lowered = path.lower()
    # PVIZ-230 (PASS-88): the shared classifier adds root/nested tests/ dirs.
    return is_test_path(path) or (
        lowered.startswith("spec/")
        or lowered.startswith("test/")
        or "/spec/" in lowered
        or "/test/" in lowered
        or lowered.endswith("_spec.rb")
        or lowered.endswith("_test.rb")
        or lowered.endswith(".test.ts")
        or lowered.endswith(".test.tsx")
        or lowered.endswith(".spec.ts")
        or lowered.endswith(".spec.tsx")
        or lowered.endswith(".test.js")
        or lowered.endswith(".spec.js")
    )


def _is_fixture_file(path: str) -> bool:
    lowered = path.lower()
    return (
        "/fixtures/" in lowered
        or lowered.startswith("fixtures/")
        or lowered.startswith("spec/fixtures/")
        or lowered.startswith("test/fixtures/")
    )


def _safe_len(value: Any) -> int:
    if isinstance(value, (list, tuple, set, dict)):
        return len(value)
    if value is None:
        return 0
    return 1


def _iter_language_payloads(node: NodeRecord) -> Iterable[tuple[str, Any]]:
    for language, payload in node.language_facts.items():
        if isinstance(language, str) and language:
            yield language, payload


def _collect_language_counts(nodes: Iterable[NodeRecord]) -> Dict[str, int]:
    counts: Counter[str] = Counter()

    for node in nodes:
        for language, _payload in _iter_language_payloads(node):
            counts[language] += 1

    return dict(sorted(counts.items()))


def _collect_fact_key_counts(nodes: Iterable[NodeRecord]) -> Dict[str, int]:
    counts: Counter[str] = Counter()

    for node in nodes:
        for _language, payload in _iter_language_payloads(node):
            if isinstance(payload, dict):
                for key in payload.keys():
                    counts[str(key)] += 1

    return dict(sorted(counts.items()))


def _ruby_rails_role(node: NodeRecord) -> Optional[str]:
    ruby = node.language_facts.get("ruby")
    if not isinstance(ruby, dict):
        return None

    rails = ruby.get("rails")
    if isinstance(rails, dict):
        role = rails.get("role")
        if isinstance(role, str) and role:
            return role

    symbols = ruby.get("symbols")
    if isinstance(symbols, dict):
        role = symbols.get("rails_role")
        if isinstance(role, str) and role:
            return role

    return None


def _collect_rails_role_counts(nodes: Iterable[NodeRecord]) -> Dict[str, int]:
    counts: Counter[str] = Counter()

    for node in nodes:
        role = _ruby_rails_role(node)
        if role:
            counts[role] += 1

    return dict(sorted(counts.items()))


def _collect_payload_counts(nodes: Iterable[NodeRecord]) -> Dict[str, Dict[str, int]]:
    """
    Count shallow payload cardinalities by language and fact key.

    Example:
      {
        "ruby": {
          "methods.nodes": 746,
          "methods.items": 3005
        }
      }
    """
    per_key_nodes: dict[str, Counter[str]] = defaultdict(Counter)
    per_key_items: dict[str, Counter[str]] = defaultdict(Counter)

    for node in nodes:
        for language, payload in _iter_language_payloads(node):
            if not isinstance(payload, dict):
                continue

            for key, value in payload.items():
                per_key_nodes[language][str(key)] += 1
                per_key_items[language][str(key)] += _safe_len(value)

    out: Dict[str, Dict[str, int]] = {}

    for language in sorted(per_key_nodes.keys()):
        lang_out: Dict[str, int] = {}
        keys = sorted(set(per_key_nodes[language]) | set(per_key_items[language]))

        for key in keys:
            lang_out[f"{key}.nodes"] = int(per_key_nodes[language][key])
            lang_out[f"{key}.items"] = int(per_key_items[language][key])

        out[language] = lang_out

    return out


def _node_to_entry(node: NodeRecord) -> Dict[str, Any]:
    return {
        "id": node.node_id,
        "file": node.file,
        "name": node.name,
        "language": node.language,
        "package": node.package,
        "parse_status": node.parse_status,
        "loc": node.loc,
        "sloc": node.sloc,
        "is_test": _is_test_file(node.file),
        "is_fixture": _is_fixture_file(node.file),
        "scc_id": node.scc_id,
        "scc_size": node.scc_size,
        "scc_id_runtime": node.scc_id_runtime,
        "scc_size_runtime": node.scc_size_runtime,
        "language_facts": node.language_facts,
    }


def build_language_facts_slice(
    graph: BundleGraph,
    *,
    include_empty: bool = False,
) -> Dict[str, Any]:
    """
    Build a full language_facts result body.

    This returns only the result object. The CLI wraps it with make_envelope().
    """
    all_nodes = list(graph.nodes.values())
    nodes_with_language_facts = [n for n in all_nodes if n.language_facts]

    selected_nodes = all_nodes if include_empty else nodes_with_language_facts
    exported = [_node_to_entry(node) for node in selected_nodes]

    tests_exported = sum(1 for n in selected_nodes if _is_test_file(n.file))
    fixtures_exported = sum(1 for n in selected_nodes if _is_fixture_file(n.file))

    return {
        "schema": RESULT_SCHEMA,
        "format": {
            "encoding": "full-language-facts",
            "node_schema": [
                "id",
                "file",
                "name",
                "language",
                "package",
                "parse_status",
                "loc",
                "sloc",
                "is_test",
                "is_fixture",
                "scc_id",
                "scc_size",
                "scc_id_runtime",
                "scc_size_runtime",
                "language_facts",
            ],
            "notes": [
                "language_facts is preserved in full.",
                "language_facts is keyed by language name, e.g. ruby, kotlin, java.",
                "This slice exposes semantic language payloads, not only graph topology.",
            ],
        },
        "summary": {
            "total_nodes": graph.node_count,
            "total_edges": graph.edge_count,
            "nodes_exported": len(exported),
            "nodes_with_language_facts": len(nodes_with_language_facts),
            "nodes_without_language_facts": graph.node_count - len(nodes_with_language_facts),
            "languages_seen": _collect_language_counts(selected_nodes),
            "fact_keys_seen": _collect_fact_key_counts(selected_nodes),
            "rails_roles_seen": _collect_rails_role_counts(selected_nodes),
            "payload_counts": _collect_payload_counts(selected_nodes),
            "tests_exported": tests_exported,
            "fixtures_exported": fixtures_exported,
            "include_empty": include_empty,
        },
        "nodes": exported,
        "warnings": [],
    }


def run(graph: BundleGraph, **kwargs: Any) -> Dict[str, Any]:
    return build_language_facts_slice(
        graph,
        include_empty=bool(kwargs.get("include_empty", False)),
    )