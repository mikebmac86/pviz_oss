# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools._language_semantics
=====================================
Shared language_facts helpers for semantic slices.

These helpers are intentionally language-neutral. They understand common
language_facts shapes, including declarations, methods, symbols, exports,
requires/imports, roles, and framework-role metadata when present.

They do not create language-specific slices.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from ..loader import NodeRecord


def node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, Mapping):
        return node.get(key, default)
    return getattr(node, key, default)


def normalize_text(value: Any) -> str:
    return str(value or "").strip()


def normalize_path(value: Any) -> str:
    text = normalize_text(value).replace("\\", "/")
    while "//" in text:
        text = text.replace("//", "/")
    return text.strip("/")


def as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def language_facts(node: Any) -> Dict[str, Any]:
    value = node_get(node, "language_facts", {})
    return value if isinstance(value, dict) else {}


def node_language(node: Any) -> str:
    lang = node_get(node, "language", None) or node_get(node, "lang", None)
    if isinstance(lang, str) and lang:
        return lang

    facts = language_facts(node)
    if len(facts) == 1:
        only = next(iter(facts.keys()))
        if isinstance(only, str) and only:
            return only

    return "unknown"


def node_file(node_id: str, node: Any) -> str:
    return normalize_path(node_get(node, "file", None) or node_get(node, "path", None) or node_id)


def fact_keys(node: Any) -> List[str]:
    keys: set[str] = set()
    for payload in language_facts(node).values():
        if isinstance(payload, dict):
            keys.update(str(k) for k in payload.keys())
    return sorted(keys)


def framework_role(node: Any) -> Optional[str]:
    """
    Return a framework/language role when present.

    Examples:
      - rails.role
      - framework.role
      - role
      - symbols.rails_role
      - symbols.framework_role
    """
    for payload in language_facts(node).values():
        if not isinstance(payload, dict):
            continue

        for container_key in ("framework", "rails"):
            container = payload.get(container_key)
            if isinstance(container, dict):
                role = container.get("role")
                if isinstance(role, str) and role:
                    return role

        role = payload.get("role")
        if isinstance(role, str) and role:
            return role

        symbols = payload.get("symbols")
        if isinstance(symbols, dict):
            for key in ("framework_role", "rails_role", "role"):
                role = symbols.get(key)
                if isinstance(role, str) and role:
                    return role

    return None


def _name_from_item(item: Any) -> Optional[str]:
    if isinstance(item, str):
        return item if item else None

    if not isinstance(item, dict):
        return None

    for key in (
        "fq_name",
        "qualified_name",
        "full_name",
        "symbol",
        "name",
        "id",
    ):
        value = item.get(key)
        if isinstance(value, str) and value:
            return value

    return None


def _kind_from_item(item: Any, default: str) -> str:
    if isinstance(item, dict):
        for key in ("kind", "type", "symbol_kind", "declaration_kind"):
            value = item.get(key)
            if isinstance(value, str) and value:
                return value
    return default


def _line_from_item(item: Any) -> Optional[int]:
    if not isinstance(item, dict):
        return None

    for key in ("line", "start_line", "lineno"):
        value = item.get(key)
        try:
            if value is not None:
                return int(value)
        except Exception:
            pass

    loc = item.get("loc")
    if isinstance(loc, dict):
        for key in ("line", "start_line", "start"):
            value = loc.get(key)
            try:
                if value is not None:
                    return int(value)
            except Exception:
                pass

    return None


def _owner_from_item(item: Any) -> Optional[str]:
    if not isinstance(item, dict):
        return None

    for key in ("owner", "parent", "container", "class", "module"):
        value = item.get(key)
        if isinstance(value, str) and value:
            return value

    return None


def _visibility_from_item(item: Any) -> Optional[str]:
    if not isinstance(item, dict):
        return None

    value = item.get("visibility")
    return value if isinstance(value, str) and value else None


def _entry(
    *,
    node_id: str,
    node: Any,
    language: str,
    kind: str,
    symbol: str,
    source: str,
    item: Any = None,
) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "symbol": symbol,
        "kind": kind,
        "file": node_file(node_id, node),
        "node": node_id,
        "language": language,
        "source": source,
    }

    role = framework_role(node)
    if role:
        row["framework_role"] = role

    owner = _owner_from_item(item)
    if owner:
        row["owner"] = owner

    visibility = _visibility_from_item(item)
    if visibility:
        row["visibility"] = visibility

    line = _line_from_item(item)
    if line is not None:
        row["line"] = line

    return row


def _emit_items(
    *,
    node_id: str,
    node: Any,
    language: str,
    items: Iterable[Any],
    default_kind: str,
    source: str,
) -> Iterable[Dict[str, Any]]:
    for item in items:
        name = _name_from_item(item)
        if not name:
            continue

        yield _entry(
            node_id=node_id,
            node=node,
            language=language,
            kind=_kind_from_item(item, default_kind),
            symbol=name,
            source=source,
            item=item,
        )


def _emit_method_symbols(
    *,
    node_id: str,
    node: Any,
    language: str,
    items: Iterable[Any],
) -> Iterable[Dict[str, Any]]:
    """PVIZ-233 (PASS-88): one row per `method_symbols` record (Java / Go).

    The row's symbol is the call-graph id without its "<file>#" prefix
    ("p.Svc.helperA", "p.Svc.m(String)", "Base.Flush"), its file is the
    declaring file and `id` is the full call-graph identity, so
    "<file>#<symbol>" of the row equals the id call_graph edges use."""
    for item in items:
        if not isinstance(item, dict):
            continue
        sid = item.get("id")
        if not isinstance(sid, str) or "#" not in sid:
            continue
        file_part, qualified = sid.split("#", 1)
        if not qualified:
            continue
        row = _entry(
            node_id=node_id,
            node=node,
            language=language,
            # FW-06 (pass F01): free-function rows carry kind "function".
            kind=str(item.get("kind") or "method"),
            symbol=qualified,
            source="method_symbols",
            item=item,
        )
        row["file"] = file_part
        row["id"] = sid
        roles = item.get("framework_roles")
        if isinstance(roles, list) and roles:
            row["framework_roles"] = [r for r in roles if isinstance(r, dict)]
        if isinstance(item.get("legacy_id"), str) and item["legacy_id"]:
            row["legacy_id"] = item["legacy_id"]
        yield row


# Sources whose bare names a Go node also lists for receiver methods.
_BARE_NAME_SOURCES = {"exports", "node.functions", "symbols.functions", "symbols.public_exports"}


def _method_only_names(facts: Dict[str, Any]) -> set:
    """PVIZ-233: names a payload lists only because a receiver method has
    that name (Go `functions`/`exports` include "Flush" for Base.Flush).
    Applies only where the payload says which names are real functions
    (`function_symbols`); a name that is also a function, type or global is
    kept."""
    out: set = set()
    for payload in facts.values():
        if not isinstance(payload, dict) or not isinstance(payload.get("function_symbols"), dict):
            continue
        leaves = {
            str(item.get("name"))
            for item in as_list(payload.get("method_symbols"))
            if isinstance(item, dict) and item.get("name")
        }
        real = set(payload["function_symbols"])
        for key in ("classes", "globals", "declared_types", "constants"):
            real.update(str(v) for v in as_list(payload.get(key)) if isinstance(v, str))
        out |= leaves - real
    return out


def iter_symbol_entries(node_id: str, node: Any) -> Iterable[Dict[str, Any]]:
    """
    Flatten known language_facts symbol-like payloads into generic rows.
    """
    method_only = _method_only_names(language_facts(node))
    for row in _iter_symbol_entries_raw(node_id, node):
        if method_only and row.get("source") in _BARE_NAME_SOURCES and row.get("symbol") in method_only:
            continue
        yield row


def _iter_symbol_entries_raw(node_id: str, node: Any) -> Iterable[Dict[str, Any]]:
    facts = language_facts(node)

    for language, payload in facts.items():
        if not isinstance(payload, dict):
            continue

        lang = str(language or node_language(node))

        yield from _emit_items(
            node_id=node_id,
            node=node,
            language=lang,
            items=as_list(payload.get("declarations")),
            default_kind="declaration",
            source="declarations",
        )

        yield from _emit_items(
            node_id=node_id,
            node=node,
            language=lang,
            items=as_list(payload.get("methods")),
            default_kind="method",
            source="methods",
        )

        yield from _emit_method_symbols(
            node_id=node_id,
            node=node,
            language=lang,
            items=as_list(payload.get("method_symbols")),
        )

        yield from _emit_items(
            node_id=node_id,
            node=node,
            language=lang,
            items=as_list(payload.get("exports")),
            default_kind="export",
            source="exports",
        )

        symbols = payload.get("symbols")
        if isinstance(symbols, dict):
            symbol_lists = (
                ("declared_types_fq", "declaration"),
                ("declared_types", "declaration"),
                ("classes", "class"),
                ("modules", "module"),
                ("constants", "constant"),
                ("methods_fq", "method"),
                ("top_level_methods", "method"),
                ("functions", "function"),
                ("public_exports", "export"),
                ("globals", "global"),
            )

            for key, kind in symbol_lists:
                yield from _emit_items(
                    node_id=node_id,
                    node=node,
                    language=lang,
                    items=as_list(symbols.get(key)),
                    default_kind=kind,
                    source=f"symbols.{key}",
                )

    # Legacy fallback fields.
    lang = node_language(node)

    yield from _emit_items(
        node_id=node_id,
        node=node,
        language=lang,
        items=as_list(node_get(node, "classes")),
        default_kind="class",
        source="node.classes",
    )

    yield from _emit_items(
        node_id=node_id,
        node=node,
        language=lang,
        items=as_list(node_get(node, "functions")),
        default_kind="function",
        source="node.functions",
    )

    yield from _emit_items(
        node_id=node_id,
        node=node,
        language=lang,
        items=as_list(node_get(node, "globals")),
        default_kind="global",
        source="node.globals",
    )


def dedupe_symbol_rows(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[Tuple[str, str, str, str]] = set()
    out: List[Dict[str, Any]] = []

    for row in rows:
        key = (
            normalize_text(row.get("symbol")),
            normalize_text(row.get("kind")),
            normalize_path(row.get("file")),
            normalize_text(row.get("source")),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(row)

    return out


def semantic_counts(node: Any) -> Dict[str, int]:
    declarations = 0
    methods = 0
    exports = 0
    requires = 0
    dynamic_requires = 0
    internal_requires = 0

    for payload in language_facts(node).values():
        if not isinstance(payload, dict):
            continue

        declarations += len(as_list(payload.get("declarations")))
        methods += len(as_list(payload.get("methods")))
        exports += len(as_list(payload.get("exports")))

        requires += len(as_list(payload.get("requires")))
        dynamic_requires += len(as_list(payload.get("dynamic_requires")))
        internal_requires += len(as_list(payload.get("internal_require_specs")))

        symbols = payload.get("symbols")
        if isinstance(symbols, dict):
            declarations += len(as_list(symbols.get("declared_types_fq")))
            declarations += len(as_list(symbols.get("declared_types")))
            declarations += len(as_list(symbols.get("classes")))
            declarations += len(as_list(symbols.get("modules")))
            declarations += len(as_list(symbols.get("constants")))

            methods += len(as_list(symbols.get("methods_fq")))
            methods += len(as_list(symbols.get("top_level_methods")))
            methods += len(as_list(symbols.get("functions")))

            exports += len(as_list(symbols.get("public_exports")))
            requires += len(as_list(symbols.get("imports_all_raw")))

    return {
        "declarations": declarations,
        "methods": methods,
        "exports": exports,
        "requires": requires,
        "dynamic_requires": dynamic_requires,
        "internal_requires": internal_requires,
    }


def symbol_matches(symbol: str, target: str, *, match: str = "exact") -> bool:
    symbol_norm = normalize_text(symbol)
    target_norm = normalize_text(target)

    if not symbol_norm or not target_norm:
        return False

    if match == "contains":
        return target_norm.lower() in symbol_norm.lower()

    if match == "suffix":
        if symbol_norm == target_norm or symbol_norm.endswith(f".{target_norm}") or symbol_norm.endswith(f"::{target_norm}"):
            return True
        # PVIZ-150 (PASS-54): an owner-qualified Ruby instance query
        # ("Owner#m") also matches at a '#' boundary ("lib/a.rb#Owner#m").
        # Only queries that are themselves '#'-qualified use it, so bare-name
        # suffix matching is unchanged.
        if "#" in target_norm and symbol_norm.endswith(f"#{target_norm}"):
            return True
        # PASS-26: overload-exact Kotlin ids carry a trailing parameter
        # signature ("p.Svc.run(Int)"); a suffix query for "run" (or
        # "Svc.run") still finds every overload. Exact matching is unchanged.
        if symbol_norm.endswith(")") and "(" in symbol_norm and "(" not in target_norm:
            base = symbol_norm.split("(", 1)[0]
            return base == target_norm or base.endswith(f".{target_norm}") or base.endswith(f"::{target_norm}")
        return False

    return symbol_norm == target_norm