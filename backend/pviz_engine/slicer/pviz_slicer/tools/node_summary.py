# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.node_summary
==============================
Aggregate summary of file/module composition.

Purpose:
    Provide a high-level view of node (file/module) distribution
    without introducing graph-derived relationships.

This slice answers:
    - How large are files/modules?
    - What languages/extensions dominate?
    - How is code size distributed?
    - How much language-specific semantic payload exists?
    - What Rails roles / language fact keys are present?

This remains node-composition-only. It does not inspect edges.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional

from ..loader import BundleGraph
from ._ranking import bounded_section
from ._test_paths import is_test_path


SCHEMA = "pviz.slice.node_summary.v1"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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


def _bucket_sloc(n: int) -> str:
    if n == 0:
        return "0"
    if 1 <= n <= 50:
        return "1-50"
    if 51 <= n <= 100:
        return "51-100"
    if 101 <= n <= 250:
        return "101-250"
    if 251 <= n <= 500:
        return "251-500"
    if 501 <= n <= 1000:
        return "501-1000"
    return "1001+"


def _language_facts(node: Any) -> Dict[str, Any]:
    value = _node_get(node, "language_facts", {})
    return value if isinstance(value, dict) else {}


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


def _fact_keys(node: Any) -> List[str]:
    keys: set[str] = set()

    for payload in _language_facts(node).values():
        if isinstance(payload, dict):
            keys.update(str(k) for k in payload.keys())

    return sorted(keys)


def _ruby_payload(node: Any) -> Dict[str, Any]:
    ruby = _language_facts(node).get("ruby")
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


def _rails_dsl_counts(node: Any) -> Counter[str]:
    counts: Counter[str] = Counter()

    ruby = _ruby_payload(node)
    rails = ruby.get("rails")
    if not isinstance(rails, dict):
        return counts

    dsl = rails.get("dsl")
    if not isinstance(dsl, dict):
        return counts

    for key, value in dsl.items():
        if isinstance(value, list):
            counts[str(key)] += len(value)
        elif isinstance(value, dict):
            counts[str(key)] += len(value)
        elif value:
            counts[str(key)] += 1

    return counts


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


def _top_rows(
    name: str,
    rows: List[Dict[str, Any]],
    *,
    key: str,
    limit: int = 20,
) -> Dict[str, Any]:
    # PVIZ-232 (PASS-88): <name>_total / <name>_truncated beside the top rows.
    ordered = sorted(
        rows,
        key=lambda x: (x.get(key) or 0),
        reverse=True,
    )
    return bounded_section(name, ordered, limit)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def compute_node_summary(graph: BundleGraph) -> Dict[str, Any]:
    total_nodes = len(graph.nodes)

    total_loc = 0
    total_sloc = 0
    total_comment_lines = 0
    total_blank_lines = 0

    by_lang: Counter[str] = Counter()
    by_ext: Counter[str] = Counter()
    size_dist: Counter[str] = Counter()

    by_rails_role: Counter[str] = Counter()
    by_language_fact_key: Counter[str] = Counter()
    by_rails_dsl_key: Counter[str] = Counter()

    max_sloc = 0
    zero_loc_nodes = 0
    test_nodes = 0
    fixture_nodes = 0

    nodes_with_language_facts = 0
    nodes_without_language_facts = 0

    total_declared_types = 0
    total_methods = 0
    total_requires = 0
    total_dynamic_requires = 0
    total_internal_requires = 0

    largest_nodes: List[Dict[str, Any]] = []
    largest_method_nodes: List[Dict[str, Any]] = []
    largest_declaration_nodes: List[Dict[str, Any]] = []
    largest_require_nodes: List[Dict[str, Any]] = []

    for node_id, node in graph.nodes.items():
        path = str(_node_get(node, "file", None) or node_id).replace("\\", "/")

        loc = _safe_int(_node_get(node, "loc", 0))
        sloc = _safe_int(_node_get(node, "sloc", 0))
        comments = _safe_int(_node_get(node, "comment_lines", 0))
        blanks = _safe_int(_node_get(node, "blank_lines", 0))
        lang = _language_from_node(node)

        facts = _language_facts(node)
        fact_keys = _fact_keys(node)
        rails_role = _rails_role(node)

        declared_type_count = _declared_type_count(node)
        method_count = _method_count(node)
        require_count = _require_count(node)
        dynamic_require_count = _dynamic_require_count(node)
        internal_require_count = _internal_require_count(node)

        total_loc += loc
        total_sloc += sloc
        total_comment_lines += comments
        total_blank_lines += blanks

        if loc == 0:
            zero_loc_nodes += 1

        if sloc > max_sloc:
            max_sloc = sloc

        if lang:
            by_lang[str(lang)] += 1

        ext = _file_ext(path)
        by_ext[ext] += 1

        size_dist[_bucket_sloc(sloc)] += 1

        if facts:
            nodes_with_language_facts += 1
        else:
            nodes_without_language_facts += 1

        for key in fact_keys:
            by_language_fact_key[key] += 1

        if rails_role:
            by_rails_role[rails_role] += 1

        dsl_counts = _rails_dsl_counts(node)
        by_rails_dsl_key.update(dsl_counts)

        if _is_test_file(path):
            test_nodes += 1
        if _is_fixture_file(path):
            fixture_nodes += 1

        total_declared_types += declared_type_count
        total_methods += method_count
        total_requires += require_count
        total_dynamic_requires += dynamic_require_count
        total_internal_requires += internal_require_count

        common_row = {
            "path": path,
            "loc": loc,
            "sloc": sloc,
            "lang": lang,
            "file_ext": ext,
            "rails_role": rails_role,
            "comment_pct": _safe_ratio(comments, loc),
            "has_language_facts": bool(facts),
            "declared_type_count": declared_type_count,
            "method_count": method_count,
            "require_count": require_count,
            "dynamic_require_count": dynamic_require_count,
            "internal_require_count": internal_require_count,
        }

        largest_nodes.append(common_row)

        if method_count:
            largest_method_nodes.append(common_row)

        if declared_type_count:
            largest_declaration_nodes.append(common_row)

        if require_count or dynamic_require_count or internal_require_count:
            largest_require_nodes.append(common_row)

    size_distribution = {
        "0": size_dist.get("0", 0),
        "1-50": size_dist.get("1-50", 0),
        "51-100": size_dist.get("51-100", 0),
        "101-250": size_dist.get("101-250", 0),
        "251-500": size_dist.get("251-500", 0),
        "501-1000": size_dist.get("501-1000", 0),
        "1001+": size_dist.get("1001+", 0),
    }

    return {
        "schema": SCHEMA,
        "summary": {
            "total_nodes": total_nodes,
            "total_loc": total_loc,
            "total_sloc": total_sloc,
            "total_comment_lines": total_comment_lines,
            "total_blank_lines": total_blank_lines,
            "comment_pct": _safe_ratio(total_comment_lines, total_loc),
            "code_density": _safe_ratio(total_sloc, total_loc),
            "avg_sloc_per_node": _safe_ratio(total_sloc, total_nodes),
            "max_sloc": max_sloc,
            "zero_loc_nodes": zero_loc_nodes,
            "test_nodes": test_nodes,
            "fixture_nodes": fixture_nodes,
            "nodes_with_language_facts": nodes_with_language_facts,
            "nodes_without_language_facts": nodes_without_language_facts,
            "language_facts_coverage": _safe_ratio(nodes_with_language_facts, total_nodes),
            "total_declared_types": total_declared_types,
            "total_methods": total_methods,
            "total_requires": total_requires,
            "total_dynamic_requires": total_dynamic_requires,
            "total_internal_requires": total_internal_requires,
        },
        "by_language": dict(sorted(by_lang.items())),
        "by_extension": dict(sorted(by_ext.items())),
        "by_rails_role": dict(sorted(by_rails_role.items())),
        "by_language_fact_key": dict(sorted(by_language_fact_key.items())),
        "by_rails_dsl_key": dict(sorted(by_rails_dsl_key.items())),
        "size_distribution": size_distribution,
        **_top_rows("largest_nodes", largest_nodes, key="sloc", limit=20),
        **_top_rows("largest_method_nodes", largest_method_nodes, key="method_count", limit=20),
        **_top_rows(
            "largest_declaration_nodes",
            largest_declaration_nodes,
            key="declared_type_count",
            limit=20,
        ),
        **_top_rows("largest_require_nodes", largest_require_nodes, key="require_count", limit=20),
        "warnings": [],
    }