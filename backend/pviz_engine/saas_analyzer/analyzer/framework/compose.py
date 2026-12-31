# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/compose.py
"""
Jetpack Compose component role marking (FP10 COMPONENT declarations, FW-21,
campaign PVIZ-FRAMEWORK-20261020, pass F04).

A `@Composable` function is a UI component. Composable use is an ordinary
Kotlin call (already in the call graph, model sec. 5), so Compose gets
COMPONENT declarations only -- no COMPONENT_USES relation, no registration
and no dead-code credit.

Registrar proof: the annotation's short name `Composable` must be imported
from `androidx.compose.runtime` (explicit `import
androidx.compose.runtime.Composable`, an alias of it, or the
`androidx.compose.runtime.*` wildcard) or written fully qualified; a file
declaring its own `Composable` annotation class, or importing another
`Composable`, never proves it (control). Identities are the Kotlin
call-graph ids: top-level functions `<file>#<function_symbol_name>`,
members through method_ownership_kotlin records (unique name per owner
only).
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence, Tuple

from analyzer_store import framework_facts as ff

ADAPTER = "kotlin.compose@1"
FQ = "androidx.compose.runtime.Composable"


def _s(v: Any) -> str:
    return str(v) if v is not None else ""


def _composable_names(pf: Any) -> List[str]:
    """Annotation spellings that denote androidx Composable in this file."""
    names: List[str] = [FQ]
    own = {_s(getattr(d, "name", None)) for k in ("classes", "interfaces", "objects", "enums")
           for d in getattr(pf, k, None) or ()}
    imported_other = False
    for imp in getattr(pf, "imports", None) or ():
        path = _s(getattr(imp, "path", None))
        alias = _s(getattr(imp, "alias", None))
        if path == FQ:
            names.append(alias or "Composable")
        elif getattr(imp, "is_wildcard", False) and path in ("androidx.compose.runtime", "androidx.compose.runtime.*"):
            names.append("Composable")
        elif not getattr(imp, "is_wildcard", False) and path.rsplit(".", 1)[-1] == "Composable" and not alias:
            imported_other = True
    if "Composable" in own or imported_other:
        names = [n for n in names if n != "Composable"]
    return sorted(set(names))


def compose_components(parse_cache: Mapping[str, Any], ownership_records: Sequence[Mapping[str, Any]],
                       detection: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    from analyzer_store.kotlin_symbol_identity import function_symbol_name, overloaded_groups

    by_owner: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
    for rec in ownership_records or ():
        if isinstance(rec, Mapping):
            by_owner.setdefault((_s(rec.get("file")), _s(rec.get("owner_id"))), []).append(rec)
    decls: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    for file_id in sorted(parse_cache or {}):
        pf = parse_cache[file_id]
        functions = list(getattr(pf, "functions", None) or ())
        if not any("Composable" in _s(a) for fn in functions for a in getattr(fn, "annotations", None) or ()):
            continue
        names = set(_composable_names(pf))
        package = _s(getattr(pf, "package_name", None))
        overloaded = overloaded_groups(functions)
        for fn in functions:
            annos = [_s(a).lstrip("@") for a in getattr(fn, "annotations", None) or ()]
            if not any(a.rsplit(".", 1)[-1] == "Composable" or a in names for a in annos):
                continue
            simple = _s(getattr(fn, "simple_name", None)) or _s(getattr(fn, "name", None))
            if not any(a in names for a in annos):
                diags.append({"framework": "compose", "language": "kotlin", "kind": "COMPONENT",
                              "status": ff.UNRESOLVED, "reason": "registrar_unproven", "site": {"file": file_id},
                              "raw": f"@Composable {simple}", "rule": "compose.composable"})
                continue
            if getattr(fn, "is_top_level", False) and not getattr(fn, "is_member", False):
                nm = function_symbol_name(fn, package, overloaded)
                symbol = f"{file_id}#{nm}" if nm else ""
            else:
                fq = _s(getattr(fn, "fq_name", None))
                owner = fq.rsplit(".", 1)[0] if "." in fq else ""
                recs = [r for r in by_owner.get((file_id, owner), ())
                        if _s(r.get("method_name")).split("(", 1)[0] == simple]
                symbol = _s(recs[0].get("method_symbol_id")) if len(recs) == 1 else ""
            if not symbol:
                continue
            decls.append({"kind": "COMPONENT", "framework": "compose", "language": "kotlin", "symbol": symbol,
                          "status": ff.EXACT,
                          "attributes": {"name": simple, "component_kind": "composable"},
                          "evidence": {"file": file_id, "marker": FQ, "rule": "compose.composable",
                                       "adapter": ADAPTER}})
    return decls, diags
