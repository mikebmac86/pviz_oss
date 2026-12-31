# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.hub_summary
=============================

Objective hub/concentration slice for dependency traffic.

This slice is intentionally count-based only:
- no rankings beyond sorted counts
- no labels such as "important", "risky", "critical", etc.
- no inferred architectural interpretation

It provides a navigation layer over edge-list / edge-summary by showing where
incoming, outgoing, total, directory, reason, language, and framework-role counts
are concentrated.

Language/framework additions are intentionally shallow:
- language
- Rails role
- declaration/method counts
- language fact keys

The full semantic payload belongs in the language-facts slice.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from ..loader import BundleGraph
from ._ranking import bounded_markers


SCHEMA = "pviz.slice.hub_summary.v1"

DEFAULT_TOP_N = 25


def _safe_int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except Exception:
        return 0


def _node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, Mapping):
        return node.get(key, default)
    return getattr(node, key, default)


def _edge_get(edge: Any, key: str, default: Any = None) -> Any:
    if isinstance(edge, Mapping):
        return edge.get(key, default)
    return getattr(edge, key, default)


def _first_present(obj: Any, keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        value = _edge_get(obj, key, None)
        if value not in (None, ""):
            return value
    return default


def _normalize_path(value: Any) -> str:
    text = str(value or "").replace("\\", "/").strip()
    while "//" in text:
        text = text.replace("//", "/")
    return text.strip("/")


def _parent_dir(path: str) -> str:
    path = _normalize_path(path)
    if not path or "/" not in path:
        return ""
    return str(PurePosixPath(path).parent)


def _edge_src(edge: Any) -> str:
    return _normalize_path(
        _first_present(
            edge,
            (
                "src",
                "source",
                "from",
                "from_node",
                "source_id",
                "src_id",
            ),
            "",
        )
    )


def _edge_dst(edge: Any) -> str:
    return _normalize_path(
        _first_present(
            edge,
            (
                "dst",
                "target",
                "to",
                "to_node",
                "target_id",
                "dst_id",
            ),
            "",
        )
    )


def _edge_reason(edge: Any) -> str:
    reason = _first_present(
        edge,
        (
            "reason",
            "kind",
            "type",
            "edge_type",
            "relationship",
        ),
        "unknown",
    )
    return str(reason or "unknown")


def _iter_nodes(graph: BundleGraph) -> Iterable[Any]:
    nodes = getattr(graph, "nodes", None)
    if isinstance(nodes, Mapping):
        return nodes.values()
    if nodes is not None:
        return nodes

    bundle = getattr(graph, "bundle", None)
    if isinstance(bundle, Mapping):
        raw = bundle.get("nodes") or bundle.get("nodefacts") or {}
        if isinstance(raw, Mapping):
            return raw.values()
        if isinstance(raw, list):
            return raw

    return []


def _iter_edges(graph: BundleGraph) -> Iterable[Any]:
    edges = getattr(graph, "edges", None)
    if edges is not None:
        return edges

    bundle = getattr(graph, "bundle", None)
    if isinstance(bundle, Mapping):
        raw = bundle.get("edges") or []
        if isinstance(raw, list):
            return raw

    return []


def _node_identity(node: Any) -> str:
    value = (
        _node_get(node, "node_id")
        or _node_get(node, "id")
        or _node_get(node, "file")
        or _node_get(node, "path")
        or _node_get(node, "name")
        or ""
    )
    return _normalize_path(value)


def _node_loc(node: Any) -> int:
    return _safe_int(
        _node_get(node, "sloc")
        or _node_get(node, "loc")
        or _node_get(node, "lines")
        or 0
    )


def _node_language(node: Any) -> str:
    language = _node_get(node, "language") or _node_get(node, "lang")
    if isinstance(language, str) and language:
        return language

    language_facts = _node_language_facts(node)
    if len(language_facts) == 1:
        only = next(iter(language_facts.keys()))
        if isinstance(only, str) and only:
            return only

    return "unknown"


def _node_language_facts(node: Any) -> Dict[str, Any]:
    language_facts = _node_get(node, "language_facts")
    return language_facts if isinstance(language_facts, dict) else {}


def _node_language_fact_keys(node: Any) -> List[str]:
    keys: set[str] = set()

    language_facts = _node_language_facts(node)
    for payload in language_facts.values():
        if isinstance(payload, dict):
            keys.update(str(k) for k in payload.keys())

    return sorted(keys)


def _ruby_payload(node: Any) -> Dict[str, Any]:
    language_facts = _node_language_facts(node)
    ruby = language_facts.get("ruby")
    return ruby if isinstance(ruby, dict) else {}


def _ruby_rails_role(node: Any) -> Optional[str]:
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


def _top_counter(counter: Counter[str], *, top_n: int) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for key, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]:
        rows.append(
            {
                "value": key,
                "count": count,
            }
        )
    return rows


def _reason_rows(counter: Counter[str], *, top_n: int) -> Dict[str, int]:
    return dict(sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n])


# PVIZ-232 (PASS-88): every top-N cut in this slice reports <key>_total /
# <key>_truncated. Hub containers stay homogeneous maps of rankings (consumers
# iterate their values), so their markers live in "<container>_bounds".
def _counter_markers(key: str, counter: Counter[str], *, top_n: int) -> Dict[str, Any]:
    return bounded_markers(key, len(counter), min(len(counter), top_n))


def _reason_markers(counter: Counter[str], *, top_n: int) -> Dict[str, Any]:
    return _counter_markers("reasons", counter, top_n=top_n)


def _hub_list_markers(pool: int, *, top_n: int) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in ("by_outgoing_edges", "by_incoming_edges", "by_total_edges"):
        out.update(bounded_markers(key, pool, min(pool, top_n)))
    return out


def _grouped_reason_markers(
    key: str, reasons: Mapping[str, Counter[str]], groups: Iterable[str], *, top_n: int
) -> Dict[str, Any]:
    ordered = sorted(groups)
    return {
        f"{key}_total": {g: len(reasons.get(g, Counter())) for g in ordered},
        f"{key}_truncated": {g: len(reasons.get(g, Counter())) > top_n for g in ordered},
    }


def _node_row(
    node_id: str,
    *,
    incoming: Counter[str],
    outgoing: Counter[str],
    reason_counts: Mapping[str, Counter[str]],
    node_loc: Mapping[str, int],
    node_language: Mapping[str, str],
    node_rails_role: Mapping[str, Optional[str]],
    node_declared_type_count: Mapping[str, int],
    node_method_count: Mapping[str, int],
    node_language_fact_keys: Mapping[str, List[str]],
    top_reason_n: int,
) -> Dict[str, Any]:
    inc = incoming[node_id]
    out = outgoing[node_id]

    row: Dict[str, Any] = {
        "node": node_id,
        "directory": _parent_dir(node_id),
        "loc": _safe_int(node_loc.get(node_id, 0)),
        "incoming": inc,
        "outgoing": out,
        "total": inc + out,
        "reasons": _reason_rows(reason_counts.get(node_id, Counter()), top_n=top_reason_n),
        **_reason_markers(reason_counts.get(node_id, Counter()), top_n=top_reason_n),
    }

    language = node_language.get(node_id)
    if language:
        row["language"] = language

    rails_role = node_rails_role.get(node_id)
    if rails_role:
        row["rails_role"] = rails_role

    declared_count = _safe_int(node_declared_type_count.get(node_id, 0))
    method_count = _safe_int(node_method_count.get(node_id, 0))

    if declared_count:
        row["declared_type_count"] = declared_count
    if method_count:
        row["method_count"] = method_count

    fact_keys = node_language_fact_keys.get(node_id)
    if fact_keys:
        row["language_fact_keys"] = fact_keys

    return row


def _directory_row(
    directory: str,
    *,
    incoming: Counter[str],
    outgoing: Counter[str],
    internal: Counter[str],
    external: Counter[str],
    reason_counts: Mapping[str, Counter[str]],
    directory_languages: Mapping[str, Counter[str]],
    directory_rails_roles: Mapping[str, Counter[str]],
    top_reason_n: int,
) -> Dict[str, Any]:
    inc = incoming[directory]
    out = outgoing[directory]

    row: Dict[str, Any] = {
        "directory": directory,
        "incoming": inc,
        "outgoing": out,
        "total": inc + out,
        "internal_edges": internal[directory],
        "external_edges": external[directory],
        "reasons": _reason_rows(reason_counts.get(directory, Counter()), top_n=top_reason_n),
        **_reason_markers(reason_counts.get(directory, Counter()), top_n=top_reason_n),
    }

    languages = directory_languages.get(directory)
    if languages:
        row["languages"] = dict(sorted(languages.items(), key=lambda kv: (-kv[1], kv[0])))

    rails_roles = directory_rails_roles.get(directory)
    if rails_roles:
        row["rails_roles"] = dict(sorted(rails_roles.items(), key=lambda kv: (-kv[1], kv[0])))

    return row


def _sorted_node_rows(
    node_ids: Iterable[str],
    *,
    incoming: Counter[str],
    outgoing: Counter[str],
    reason_counts: Mapping[str, Counter[str]],
    node_loc: Mapping[str, int],
    node_language: Mapping[str, str],
    node_rails_role: Mapping[str, Optional[str]],
    node_declared_type_count: Mapping[str, int],
    node_method_count: Mapping[str, int],
    node_language_fact_keys: Mapping[str, List[str]],
    sort_key: str,
    top_n: int,
    top_reason_n: int,
) -> List[Dict[str, Any]]:
    def metric(node_id: str) -> Tuple[int, str]:
        if sort_key == "incoming":
            value = incoming[node_id]
        elif sort_key == "outgoing":
            value = outgoing[node_id]
        else:
            value = incoming[node_id] + outgoing[node_id]
        return (-value, node_id)

    rows: List[Dict[str, Any]] = []
    for node_id in sorted(node_ids, key=metric)[:top_n]:
        rows.append(
            _node_row(
                node_id,
                incoming=incoming,
                outgoing=outgoing,
                reason_counts=reason_counts,
                node_loc=node_loc,
                node_language=node_language,
                node_rails_role=node_rails_role,
                node_declared_type_count=node_declared_type_count,
                node_method_count=node_method_count,
                node_language_fact_keys=node_language_fact_keys,
                top_reason_n=top_reason_n,
            )
        )
    return rows


def _sorted_directory_rows(
    directories: Iterable[str],
    *,
    incoming: Counter[str],
    outgoing: Counter[str],
    internal: Counter[str],
    external: Counter[str],
    reason_counts: Mapping[str, Counter[str]],
    directory_languages: Mapping[str, Counter[str]],
    directory_rails_roles: Mapping[str, Counter[str]],
    sort_key: str,
    top_n: int,
    top_reason_n: int,
) -> List[Dict[str, Any]]:
    def metric(directory: str) -> Tuple[int, str]:
        if sort_key == "incoming":
            value = incoming[directory]
        elif sort_key == "outgoing":
            value = outgoing[directory]
        else:
            value = incoming[directory] + outgoing[directory]
        return (-value, directory)

    rows: List[Dict[str, Any]] = []
    for directory in sorted(directories, key=metric)[:top_n]:
        rows.append(
            _directory_row(
                directory,
                incoming=incoming,
                outgoing=outgoing,
                internal=internal,
                external=external,
                reason_counts=reason_counts,
                directory_languages=directory_languages,
                directory_rails_roles=directory_rails_roles,
                top_reason_n=top_reason_n,
            )
        )
    return rows


def _language_role_key(language: str, rails_role: Optional[str]) -> str:
    if rails_role:
        return f"{language}:{rails_role}"
    return language or "unknown"


def build_hub_summary(
    graph: BundleGraph,
    *,
    top_n: int = DEFAULT_TOP_N,
    top_reason_n: int = 8,
) -> Dict[str, Any]:
    """
    Build an objective hub/concentration summary.

    Parameters
    ----------
    graph:
        Loaded PViz bundle graph.
    top_n:
        Maximum rows per hub table.
    top_reason_n:
        Maximum reason counts embedded per node/directory row.
    """

    top_n = max(int(top_n or DEFAULT_TOP_N), 1)
    top_reason_n = max(int(top_reason_n or 8), 1)

    nodes = list(_iter_nodes(graph))
    edges = list(_iter_edges(graph))

    node_loc: Dict[str, int] = {}
    node_language: Dict[str, str] = {}
    node_rails_role: Dict[str, Optional[str]] = {}
    node_declared_type_count: Dict[str, int] = {}
    node_method_count: Dict[str, int] = {}
    node_language_fact_keys: Dict[str, List[str]] = {}

    known_nodes: set[str] = set()
    nodes_with_language_facts = 0

    language_node_totals: Counter[str] = Counter()
    rails_role_node_totals: Counter[str] = Counter()
    language_role_node_totals: Counter[str] = Counter()

    directory_languages: Dict[str, Counter[str]] = defaultdict(Counter)
    directory_rails_roles: Dict[str, Counter[str]] = defaultdict(Counter)

    for node in nodes:
        node_id = _node_identity(node)
        if not node_id:
            continue

        known_nodes.add(node_id)
        directory = _parent_dir(node_id)

        language = _node_language(node)
        rails_role = _ruby_rails_role(node)
        language_facts = _node_language_facts(node)

        node_loc[node_id] = _node_loc(node)
        node_language[node_id] = language
        node_rails_role[node_id] = rails_role
        node_declared_type_count[node_id] = _declared_type_count(node)
        node_method_count[node_id] = _method_count(node)
        node_language_fact_keys[node_id] = _node_language_fact_keys(node)

        if language_facts:
            nodes_with_language_facts += 1

        language_node_totals[language] += 1
        directory_languages[directory][language] += 1

        if rails_role:
            rails_role_node_totals[rails_role] += 1
            language_role_node_totals[_language_role_key(language, rails_role)] += 1
            directory_rails_roles[directory][rails_role] += 1

    node_incoming: Counter[str] = Counter()
    node_outgoing: Counter[str] = Counter()
    node_reasons: Dict[str, Counter[str]] = defaultdict(Counter)

    dir_incoming: Counter[str] = Counter()
    dir_outgoing: Counter[str] = Counter()
    dir_internal: Counter[str] = Counter()
    dir_external: Counter[str] = Counter()
    dir_reasons: Dict[str, Counter[str]] = defaultdict(Counter)

    reason_totals: Counter[str] = Counter()

    language_incoming: Counter[str] = Counter()
    language_outgoing: Counter[str] = Counter()
    language_reasons: Dict[str, Counter[str]] = defaultdict(Counter)

    rails_role_incoming: Counter[str] = Counter()
    rails_role_outgoing: Counter[str] = Counter()
    rails_role_reasons: Dict[str, Counter[str]] = defaultdict(Counter)

    language_role_incoming: Counter[str] = Counter()
    language_role_outgoing: Counter[str] = Counter()
    language_role_reasons: Dict[str, Counter[str]] = defaultdict(Counter)

    valid_edge_count = 0
    skipped_edge_count = 0

    for edge in edges:
        src = _edge_src(edge)
        dst = _edge_dst(edge)
        reason = _edge_reason(edge)

        if not src or not dst:
            skipped_edge_count += 1
            continue

        valid_edge_count += 1

        known_nodes.add(src)
        known_nodes.add(dst)

        src_dir = _parent_dir(src)
        dst_dir = _parent_dir(dst)

        src_language = node_language.get(src, "unknown")
        dst_language = node_language.get(dst, "unknown")

        src_role = node_rails_role.get(src)
        dst_role = node_rails_role.get(dst)

        src_language_role = _language_role_key(src_language, src_role)
        dst_language_role = _language_role_key(dst_language, dst_role)

        node_outgoing[src] += 1
        node_incoming[dst] += 1
        node_reasons[src][reason] += 1
        node_reasons[dst][reason] += 1

        dir_outgoing[src_dir] += 1
        dir_incoming[dst_dir] += 1
        dir_reasons[src_dir][reason] += 1
        dir_reasons[dst_dir][reason] += 1

        language_outgoing[src_language] += 1
        language_incoming[dst_language] += 1
        language_reasons[src_language][reason] += 1
        language_reasons[dst_language][reason] += 1

        language_role_outgoing[src_language_role] += 1
        language_role_incoming[dst_language_role] += 1
        language_role_reasons[src_language_role][reason] += 1
        language_role_reasons[dst_language_role][reason] += 1

        if src_role:
            rails_role_outgoing[src_role] += 1
            rails_role_reasons[src_role][reason] += 1
        if dst_role:
            rails_role_incoming[dst_role] += 1
            rails_role_reasons[dst_role][reason] += 1

        if src_dir == dst_dir:
            dir_internal[src_dir] += 1
        else:
            dir_external[src_dir] += 1
            dir_external[dst_dir] += 1

        reason_totals[reason] += 1

    active_nodes = {
        node_id
        for node_id in known_nodes
        if node_incoming[node_id] or node_outgoing[node_id]
    }

    active_dirs = {
        directory
        for directory in set(dir_incoming) | set(dir_outgoing) | set(dir_internal) | set(dir_external)
        if directory != ""
        or dir_incoming[directory]
        or dir_outgoing[directory]
        or dir_internal[directory]
        or dir_external[directory]
    }

    active_languages = {
        language
        for language in set(language_incoming) | set(language_outgoing)
        if language_incoming[language] or language_outgoing[language]
    }

    active_rails_roles = {
        role
        for role in set(rails_role_incoming) | set(rails_role_outgoing)
        if rails_role_incoming[role] or rails_role_outgoing[role]
    }

    active_language_roles = {
        key
        for key in set(language_role_incoming) | set(language_role_outgoing)
        if language_role_incoming[key] or language_role_outgoing[key]
    }

    return {
        "schema": SCHEMA,
        "totals": {
            "nodes_seen": len(known_nodes),
            "nodes_with_edges": len(active_nodes),
            "nodes_with_language_facts": nodes_with_language_facts,
            "edges_seen": len(edges),
            "edges_counted": valid_edge_count,
            "edges_skipped_missing_endpoint": skipped_edge_count,
            "directories_with_edges": len(active_dirs),
            "languages_with_edges": len(active_languages),
            "rails_roles_with_edges": len(active_rails_roles),
            "language_role_groups_with_edges": len(active_language_roles),
            "reasons": len(reason_totals),
        },
        "node_hubs": {
            "by_outgoing_edges": _sorted_node_rows(
                active_nodes,
                incoming=node_incoming,
                outgoing=node_outgoing,
                reason_counts=node_reasons,
                node_loc=node_loc,
                node_language=node_language,
                node_rails_role=node_rails_role,
                node_declared_type_count=node_declared_type_count,
                node_method_count=node_method_count,
                node_language_fact_keys=node_language_fact_keys,
                sort_key="outgoing",
                top_n=top_n,
                top_reason_n=top_reason_n,
            ),
            "by_incoming_edges": _sorted_node_rows(
                active_nodes,
                incoming=node_incoming,
                outgoing=node_outgoing,
                reason_counts=node_reasons,
                node_loc=node_loc,
                node_language=node_language,
                node_rails_role=node_rails_role,
                node_declared_type_count=node_declared_type_count,
                node_method_count=node_method_count,
                node_language_fact_keys=node_language_fact_keys,
                sort_key="incoming",
                top_n=top_n,
                top_reason_n=top_reason_n,
            ),
            "by_total_edges": _sorted_node_rows(
                active_nodes,
                incoming=node_incoming,
                outgoing=node_outgoing,
                reason_counts=node_reasons,
                node_loc=node_loc,
                node_language=node_language,
                node_rails_role=node_rails_role,
                node_declared_type_count=node_declared_type_count,
                node_method_count=node_method_count,
                node_language_fact_keys=node_language_fact_keys,
                sort_key="total",
                top_n=top_n,
                top_reason_n=top_reason_n,
            ),
        },
        "node_hubs_bounds": _hub_list_markers(len(active_nodes), top_n=top_n),
        "directory_hubs": {
            "by_outgoing_edges": _sorted_directory_rows(
                active_dirs,
                incoming=dir_incoming,
                outgoing=dir_outgoing,
                internal=dir_internal,
                external=dir_external,
                reason_counts=dir_reasons,
                directory_languages=directory_languages,
                directory_rails_roles=directory_rails_roles,
                sort_key="outgoing",
                top_n=top_n,
                top_reason_n=top_reason_n,
            ),
            "by_incoming_edges": _sorted_directory_rows(
                active_dirs,
                incoming=dir_incoming,
                outgoing=dir_outgoing,
                internal=dir_internal,
                external=dir_external,
                reason_counts=dir_reasons,
                directory_languages=directory_languages,
                directory_rails_roles=directory_rails_roles,
                sort_key="incoming",
                top_n=top_n,
                top_reason_n=top_reason_n,
            ),
            "by_total_edges": _sorted_directory_rows(
                active_dirs,
                incoming=dir_incoming,
                outgoing=dir_outgoing,
                internal=dir_internal,
                external=dir_external,
                reason_counts=dir_reasons,
                directory_languages=directory_languages,
                directory_rails_roles=directory_rails_roles,
                sort_key="total",
                top_n=top_n,
                top_reason_n=top_reason_n,
            ),
        },
        "directory_hubs_bounds": _hub_list_markers(len(active_dirs), top_n=top_n),
        "language_hubs": {
            "by_language_nodes": _top_counter(language_node_totals, top_n=top_n),
            "by_language_outgoing_edges": _top_counter(language_outgoing, top_n=top_n),
            "by_language_incoming_edges": _top_counter(language_incoming, top_n=top_n),
            "by_rails_role_nodes": _top_counter(rails_role_node_totals, top_n=top_n),
            "by_rails_role_outgoing_edges": _top_counter(rails_role_outgoing, top_n=top_n),
            "by_rails_role_incoming_edges": _top_counter(rails_role_incoming, top_n=top_n),
            "by_language_role_nodes": _top_counter(language_role_node_totals, top_n=top_n),
            "by_language_role_outgoing_edges": _top_counter(language_role_outgoing, top_n=top_n),
            "by_language_role_incoming_edges": _top_counter(language_role_incoming, top_n=top_n),
            "language_reasons": {
                key: _reason_rows(language_reasons.get(key, Counter()), top_n=top_reason_n)
                for key in sorted(active_languages)
            },
            "rails_role_reasons": {
                key: _reason_rows(rails_role_reasons.get(key, Counter()), top_n=top_reason_n)
                for key in sorted(active_rails_roles)
            },
            "language_role_reasons": {
                key: _reason_rows(language_role_reasons.get(key, Counter()), top_n=top_reason_n)
                for key in sorted(active_language_roles)
            },
        },
        "language_hubs_bounds": {
            **_counter_markers("by_language_nodes", language_node_totals, top_n=top_n),
            **_counter_markers("by_language_outgoing_edges", language_outgoing, top_n=top_n),
            **_counter_markers("by_language_incoming_edges", language_incoming, top_n=top_n),
            **_counter_markers("by_rails_role_nodes", rails_role_node_totals, top_n=top_n),
            **_counter_markers("by_rails_role_outgoing_edges", rails_role_outgoing, top_n=top_n),
            **_counter_markers("by_rails_role_incoming_edges", rails_role_incoming, top_n=top_n),
            **_counter_markers("by_language_role_nodes", language_role_node_totals, top_n=top_n),
            **_counter_markers("by_language_role_outgoing_edges", language_role_outgoing, top_n=top_n),
            **_counter_markers("by_language_role_incoming_edges", language_role_incoming, top_n=top_n),
            **_grouped_reason_markers(
                "language_reasons", language_reasons, active_languages, top_n=top_reason_n
            ),
            **_grouped_reason_markers(
                "rails_role_reasons", rails_role_reasons, active_rails_roles, top_n=top_reason_n
            ),
            **_grouped_reason_markers(
                "language_role_reasons", language_role_reasons, active_language_roles, top_n=top_reason_n
            ),
        },
        "reason_hubs": {
            "by_reason": _top_counter(reason_totals, top_n=top_n),
        },
        "reason_hubs_bounds": _counter_markers("by_reason", reason_totals, top_n=top_n),
    }


def build(graph: BundleGraph, **kwargs: Any) -> Dict[str, Any]:
    return build_hub_summary(graph, **kwargs)