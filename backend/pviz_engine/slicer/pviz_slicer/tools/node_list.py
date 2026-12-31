# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.node_list
===========================
Flat file/module inventory slice.

This slice is intentionally row-oriented and compact. It does not embed full
language_facts payloads. Instead, it exposes shallow language/fact indicators
that make the inventory searchable and useful alongside the language-facts slice.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional

from ..loader import BundleGraph
from ._test_paths import is_test_path


SCHEMA = "pviz.slice.node_list.v1"


def _safe_int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except Exception:
        return 0


def _safe_ratio(num: int, den: int) -> Optional[float]:
    if den <= 0:
        return None
    return round(num / den, 6)


def _node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, Mapping):
        return node.get(key, default)
    return getattr(node, key, default)


def _file_ext(path: str) -> str:
    name = path.replace("\\", "/").split("/")[-1]
    if "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[-1]


def _dir_of(path: str) -> str:
    parts = path.replace("\\", "/").split("/")
    if len(parts) <= 1:
        return ""
    return "/".join(parts[:-1])


def _language_facts(node: Any) -> Dict[str, Any]:
    value = _node_get(node, "language_facts", {})
    return value if isinstance(value, dict) else {}


def _language_fact_keys(node: Any) -> List[str]:
    keys: set[str] = set()

    for payload in _language_facts(node).values():
        if isinstance(payload, dict):
            keys.update(str(k) for k in payload.keys())

    return sorted(keys)


def _language_from_node(node: Any) -> Optional[str]:
    lang = _node_get(node, "language", None) or _node_get(node, "lang", None)
    if isinstance(lang, str) and lang:
        return lang

    facts = _language_facts(node)
    if len(facts) == 1:
        only = next(iter(facts.keys()))
        if isinstance(only, str) and only:
            return only

    return None


def _ruby_payload(node: Any) -> Dict[str, Any]:
    facts = _language_facts(node)
    ruby = facts.get("ruby")
    return ruby if isinstance(ruby, dict) else {}


def _rails_role(node: Any) -> Optional[str]:
    ruby = _ruby_payload(node)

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


def _declared_type_count(node: Any) -> int:
    ruby = _ruby_payload(node)

    declarations = ruby.get("declarations")
    if isinstance(declarations, list):
        return len(declarations)

    symbols = ruby.get("symbols")
    if isinstance(symbols, dict):
        declared = symbols.get("declared_types_fq") or symbols.get("declared_types")
        if isinstance(declared, list):
            return len(declared)

    classes = _node_get(node, "classes")
    if isinstance(classes, list):
        return len(classes)

    return 0


def _method_count(node: Any) -> int:
    ruby = _ruby_payload(node)

    methods = ruby.get("methods")
    if isinstance(methods, list):
        return len(methods)

    symbols = ruby.get("symbols")
    if isinstance(symbols, dict):
        methods_fq = symbols.get("methods_fq")
        if isinstance(methods_fq, list):
            return len(methods_fq)

    functions = _node_get(node, "functions")
    if isinstance(functions, list):
        return len(functions)

    return 0


def _require_count(node: Any) -> int:
    ruby = _ruby_payload(node)
    requires = ruby.get("requires")
    if isinstance(requires, list):
        return len(requires)

    imports = _node_get(node, "imports")
    if isinstance(imports, list):
        return len(imports)

    return 0


def _dynamic_require_count(node: Any) -> int:
    ruby = _ruby_payload(node)
    dynamic_requires = ruby.get("dynamic_requires")
    if isinstance(dynamic_requires, list):
        return len(dynamic_requires)
    return 0


def _internal_require_count(node: Any) -> int:
    ruby = _ruby_payload(node)
    internal = ruby.get("internal_require_specs")
    if isinstance(internal, list):
        return len(internal)
    return 0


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


def compute_node_list(graph: BundleGraph) -> Dict[str, Any]:
    rows: List[List[Any]] = []

    total_loc = 0
    total_sloc = 0
    total_comment_lines = 0
    total_blank_lines = 0

    language_counts: Counter[str] = Counter()
    extension_counts: Counter[str] = Counter()
    rails_role_counts: Counter[str] = Counter()
    fact_key_counts: Counter[str] = Counter()

    nodes_with_language_facts = 0
    test_nodes = 0
    fixture_nodes = 0

    total_declared_types = 0
    total_methods = 0
    total_requires = 0
    total_dynamic_requires = 0
    total_internal_requires = 0

    for node_id, node in sorted(graph.nodes.items(), key=lambda item: item[0]):
        path = str(_node_get(node, "file", None) or node_id).replace("\\", "/")
        ext = _file_ext(path)
        directory = _dir_of(path)

        loc = _safe_int(_node_get(node, "loc", 0))
        sloc = _safe_int(_node_get(node, "sloc", 0))
        comments = _safe_int(_node_get(node, "comment_lines", 0))
        blanks = _safe_int(_node_get(node, "blank_lines", 0))
        lang = _language_from_node(node)

        facts = _language_facts(node)
        has_language_facts = bool(facts)
        fact_keys = _language_fact_keys(node)
        fact_key_string = ",".join(fact_keys)

        rails_role = _rails_role(node)

        declared_type_count = _declared_type_count(node)
        method_count = _method_count(node)
        require_count = _require_count(node)
        dynamic_require_count = _dynamic_require_count(node)
        internal_require_count = _internal_require_count(node)

        is_test = _is_test_file(path)
        is_fixture = _is_fixture_file(path)

        total_loc += loc
        total_sloc += sloc
        total_comment_lines += comments
        total_blank_lines += blanks

        if lang:
            language_counts[str(lang)] += 1
        extension_counts[ext] += 1

        if has_language_facts:
            nodes_with_language_facts += 1

        if rails_role:
            rails_role_counts[rails_role] += 1

        for key in fact_keys:
            fact_key_counts[key] += 1

        if is_test:
            test_nodes += 1
        if is_fixture:
            fixture_nodes += 1

        total_declared_types += declared_type_count
        total_methods += method_count
        total_requires += require_count
        total_dynamic_requires += dynamic_require_count
        total_internal_requires += internal_require_count

        rows.append(
            [
                path,
                directory,
                ext,
                lang,
                loc,
                sloc,
                comments,
                blanks,
                _safe_ratio(comments, loc),
                _safe_ratio(sloc, loc),
                has_language_facts,
                fact_key_string,
                rails_role,
                declared_type_count,
                method_count,
                require_count,
                dynamic_require_count,
                internal_require_count,
                is_test,
                is_fixture,
            ]
        )

    return {
        "schema": SCHEMA,
        "format": {
            "encoding": "flat-node-list",
            "node_schema": [
                "path",
                "directory",
                "file_ext",
                "lang",
                "loc",
                "sloc",
                "comment_lines",
                "blank_lines",
                "comment_pct",
                "code_density",
                "has_language_facts",
                "language_fact_keys",
                "rails_role",
                "declared_type_count",
                "method_count",
                "require_count",
                "dynamic_require_count",
                "internal_require_count",
                "is_test",
                "is_fixture",
            ],
            "notes": [
                "language_fact_keys is a comma-separated list for compact row output.",
                "Full language_facts payloads are intentionally omitted; use the language-facts slice for full semantic detail.",
                "rails_role is populated when available from Ruby/Rails language facts.",
            ],
        },
        "summary": {
            "total_nodes": len(rows),
            "total_loc": total_loc,
            "total_sloc": total_sloc,
            "total_comment_lines": total_comment_lines,
            "total_blank_lines": total_blank_lines,
            "comment_pct": _safe_ratio(total_comment_lines, total_loc),
            "code_density": _safe_ratio(total_sloc, total_loc),
            "nodes_with_language_facts": nodes_with_language_facts,
            "nodes_without_language_facts": len(rows) - nodes_with_language_facts,
            "test_nodes": test_nodes,
            "fixture_nodes": fixture_nodes,
            "total_declared_types": total_declared_types,
            "total_methods": total_methods,
            "total_requires": total_requires,
            "total_dynamic_requires": total_dynamic_requires,
            "total_internal_requires": total_internal_requires,
            "languages_seen": dict(sorted(language_counts.items())),
            "extensions_seen": dict(sorted(extension_counts.items())),
            "rails_roles_seen": dict(sorted(rails_role_counts.items())),
            "language_fact_keys_seen": dict(sorted(fact_key_counts.items())),
        },
        "nodes": rows,
    }