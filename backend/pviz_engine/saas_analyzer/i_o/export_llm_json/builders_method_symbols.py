# SPDX-License-Identifier: AGPL-3.0-only
# i_o/export_llm_json/builders_method_symbols.py
"""
Owner-qualified method declarations on bundle nodes (PVIZ-233, PASS-88).

Java nodes carried no method facts at all and Go nodes listed receiver
methods as bare names (`functions: ["Flush"]`), so slicer symbol rows could not
be joined with call-graph ids (`<file>#p.Svc.helperA`, `<file>#Base.Flush`).

The per-language `method_ownership_<lang>.json` artifacts already name every
declared method by exactly the identity the call graph uses
(`method_symbol_id`). This builder publishes those records, unchanged in
identity, as `language_facts.<lang>.method_symbols` on the node that holds the
declaring file (Java: the file node; Go: the package node whose
`member_files` contains the file):

    {"id": "<file>#<Owner>.<name>", "name", "owner", "owner_kind", "file",
     "line"?        (Go: symbol_locations.methods),
     "legacy_id"?   (Java overloads: the pre-PASS-74 per-name alias),
     "owner_identity"? (Go: package-qualified receiver type)}

Only Java and Go are published (the PVIZ-233 scope); other languages keep
their existing facts. Records whose file has no node are counted, not
guessed.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

METHOD_SYMBOL_LANGUAGES = ("java", "go")


def _file_to_node(nodes: Mapping[str, Any], lang: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for nid in sorted(nodes):
        node = nodes[nid]
        if not isinstance(node, Mapping):
            continue
        facts = node.get("language_facts")
        payload = facts.get(lang) if isinstance(facts, Mapping) else None
        if not isinstance(payload, Mapping):
            continue
        files = [node.get("file")]
        members = payload.get("member_files")
        if isinstance(members, list):
            files.extend(members)
        for f in files:
            if isinstance(f, str) and f and f not in out:
                out[f] = nid
    return out


def _go_line(payload: Mapping[str, Any], qualified: str, file: str) -> Optional[int]:
    locs = payload.get("symbol_locations")
    methods = locs.get("methods") if isinstance(locs, Mapping) else None
    entries = methods.get(qualified) if isinstance(methods, Mapping) else None
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, (list, tuple)) and len(entry) == 2 and entry[0] == file and isinstance(entry[1], int):
            return entry[1]
    return None


def _java_call_graph_rows(
    call_graph: Optional[Mapping[str, Any]], owned: Any,
) -> Dict[str, Dict[str, Any]]:
    """PVIZ-251 (campaign PVIZ-FRAMEWORK-20261020, pass F03): Java
    constructors (`<file>#p.C.<init>`, overloaded `<init>(int)`) and
    local / anonymous-class members (`<file>#p.C$1L.m`) have call-graph ids
    but no method_ownership record. Every such caller id and RESOLVED_INTERNAL
    callee id gets a row with the call-graph identity unchanged (overloaded
    constructors also carry the per-name `legacy_id`)."""
    out: Dict[str, Dict[str, Any]] = {}
    if not isinstance(call_graph, Mapping):
        return out
    for call in call_graph.get("calls") or ():
        if not isinstance(call, Mapping):
            continue
        cands = [(call.get("caller_symbol"), call.get("caller_file"))]
        if call.get("status") == "RESOLVED_INTERNAL":
            cands.append((call.get("callee_symbol"), call.get("callee_file")))
        for sid, file in cands:
            if not isinstance(sid, str) or "#" not in sid or sid in owned or sid in out:
                continue
            qualified = sid.split("#", 1)[1]
            base = qualified.split("(", 1)[0]
            owner, _, name = base.rpartition(".")
            if name != "<init>" and "$" not in owner:
                continue
            item: Dict[str, Any] = {
                "id": sid,
                "name": name,
                "owner": owner,
                "owner_kind": "constructor" if name == "<init>" else "local_class",
                "file": str(file or sid.split("#", 1)[0]),
                "source": "call_graph",
            }
            if qualified.endswith(")"):
                item["legacy_id"] = sid.split("#", 1)[0] + "#" + base
            out[sid] = item
    return out


def attach_method_symbols(
    nodes: Dict[str, Any], ownership_artifacts: Mapping[str, Optional[Mapping[str, Any]]],
    call_graph_artifacts: Optional[Mapping[str, Optional[Mapping[str, Any]]]] = None,
) -> Dict[str, Dict[str, int]]:
    """Mutates `nodes` (copying each touched node and its facts payload);
    returns per-language {"published": n, "unplaced": m} counts.
    `call_graph_artifacts` (PVIZ-251): Java constructor / local-class rows."""
    stats: Dict[str, Dict[str, int]] = {}
    for lang in METHOD_SYMBOL_LANGUAGES:
        artifact = ownership_artifacts.get(lang)
        records = artifact.get("records") if isinstance(artifact, Mapping) else None
        if not isinstance(records, list):
            continue
        file_to_node = _file_to_node(nodes, lang)
        by_node: Dict[str, Dict[str, Dict[str, Any]]] = {}
        unplaced = 0
        for rec in records:
            if not isinstance(rec, Mapping):
                continue
            sid = rec.get("method_symbol_id")
            file = rec.get("file")
            if not isinstance(sid, str) or "#" not in sid or not isinstance(file, str):
                continue
            nid = file_to_node.get(file)
            if nid is None:
                unplaced += 1
                continue
            item: Dict[str, Any] = {
                "id": sid,
                "name": str(rec.get("method_name") or sid.split("#", 1)[1].rsplit(".", 1)[-1]),
                "owner": rec.get("owner_id"),
                "owner_kind": rec.get("owner_kind"),
                "file": file,
            }
            if rec.get("legacy_symbol_id"):
                item["legacy_id"] = rec.get("legacy_symbol_id")
            if rec.get("owner_identity"):
                item["owner_identity"] = rec.get("owner_identity")
            by_node.setdefault(nid, {})[sid] = item
        if lang == "java":
            # PVIZ-251 (pass F03): constructor / local-class declaration rows
            owned = {r.get("method_symbol_id") for r in records if isinstance(r, Mapping)}
            extra: Dict[str, Dict[str, Any]] = {}
            for row in (artifact.get("declaration_rows") if isinstance(artifact, Mapping) else None) or ():
                sid = row.get("method_symbol_id") if isinstance(row, Mapping) else None
                if not isinstance(sid, str) or "#" not in sid or sid in owned:
                    continue
                item = {"id": sid, "name": str(row.get("method_name") or "").split("(", 1)[0],
                        "owner": row.get("owner_id"), "owner_kind": row.get("owner_kind"),
                        "file": str(row.get("file") or sid.split("#", 1)[0]), "source": "declaration"}
                if row.get("legacy_symbol_id"):
                    item["legacy_id"] = row.get("legacy_symbol_id")
                extra[sid] = item
            if call_graph_artifacts:
                for sid, item in _java_call_graph_rows(call_graph_artifacts.get("java"), owned).items():
                    extra.setdefault(sid, item)
            for sid, item in sorted(extra.items()):
                nid = file_to_node.get(item["file"])
                if nid is None:
                    unplaced += 1
                    continue
                by_node.setdefault(nid, {})[sid] = item
        published = 0
        for nid, items in by_node.items():
            node = dict(nodes[nid])
            facts = dict(node.get("language_facts") or {})
            payload = dict(facts.get(lang) or {})
            rows: List[Dict[str, Any]] = []
            for sid in sorted(items):
                item = items[sid]
                if lang == "go":
                    line = _go_line(payload, sid.split("#", 1)[1], item["file"])
                    if line is not None:
                        item["line"] = line
                rows.append(item)
            payload["method_symbols"] = rows
            facts[lang] = payload
            node["language_facts"] = facts
            nodes[nid] = node
            published += len(rows)
        stats[lang] = {"published": published, "unplaced": unplaced}
    return stats


# ---------------------------------------------------------------------------
# FW-06 (campaign PVIZ-FRAMEWORK-20261020, pass F01): method_symbols rows for
# TypeScript/JavaScript, Kotlin, Rust and Ruby, plus free-function rows from
# call-graph declaration ids and `framework_roles` on every row.
# ---------------------------------------------------------------------------

import re as _re

EXTENDED_METHOD_SYMBOL_LANGUAGES = ("kotlin", "ruby", "rust", "typescript_javascript")

# A caller id whose qualified part is ONLY a synthetic marker (`<file>`,
# `<module>`) names a file body, not a declaration: no row (listed in the
# returned stats as synthetic exclusions). Every RESOLVED_INTERNAL callee id
# is a declaration and always gets a row.
_PURE_SYNTHETIC = _re.compile(r"^<[^<>]*>$")
_LEAF_SPLIT = _re.compile(r"[.#:]+")


_SYNTHETIC_LEAF = _re.compile(r"<[^<>]*>$")


def _leaf_name(qualified: str) -> str:
    base = qualified.split("(", 1)[0]
    # pass F05: a trailing synthetic scope token (`<anonymous#1>`, `<lambda#2>`,
    # `<closure#1>`, `<pkgvar:x>`) is the leaf as a whole -- splitting it on
    # '#' / ':' named the row "1>"
    m = _SYNTHETIC_LEAF.search(base)
    if m:
        return m.group(0)
    parts = [p for p in _LEAF_SPLIT.split(base) if p]
    return parts[-1] if parts else qualified


def _file_node_map(nodes: Mapping[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for nid in sorted(nodes):
        node = nodes[nid]
        if not isinstance(node, Mapping):
            continue
        f = node.get("file")
        for cand in (f if isinstance(f, str) and f else None, nid):
            if cand and cand not in out:
                out[cand] = nid
    return out


def attach_extended_method_symbols(
    nodes: Dict[str, Any],
    ownership_artifacts: Mapping[str, Optional[Mapping[str, Any]]],
    call_graph_artifacts: Mapping[str, Optional[Mapping[str, Any]]],
    framework_roles: Optional[Mapping[str, List[Mapping[str, Any]]]] = None,
) -> Dict[str, Dict[str, int]]:
    """Publish `language_facts.<lang>.method_symbols` rows for the FW-06
    languages: one row per ownership record (`source: method_ownership`),
    one per call-graph declaration id not owned by a record (free functions,
    `source: call_graph`) and one per EXACT framework registration target
    of the language that is neither (`source: framework_facts`). Ids are
    the call-graph identities unchanged; rows carry `framework_roles` when
    a framework registration names them. Must run AFTER dead code (the rows
    are a navigation surface, never use evidence)."""
    roles = framework_roles or {}
    file_to_node = _file_node_map(nodes)
    stats: Dict[str, Dict[str, int]] = {}
    role_langs: Dict[str, str] = {}
    for sid, rs in roles.items():
        for r in rs:
            lang = str(r.get("language") or "")
            if lang:
                role_langs.setdefault(sid, lang)
    # Fork patch 0042: + registered bucket languages present in the inputs (analyzer/bucket_languages.py).
    from analyzer.bucket_languages import by_canonical as _registered_by_canonical

    _registered = _registered_by_canonical()
    _extra_langs = tuple(sorted(l for l in set(ownership_artifacts) | set(call_graph_artifacts)
                                if l in _registered and l not in EXTENDED_METHOD_SYMBOL_LANGUAGES))
    for lang in EXTENDED_METHOD_SYMBOL_LANGUAGES + _extra_langs:
        items: Dict[str, Dict[str, Any]] = {}
        own = ownership_artifacts.get(lang)
        for rec in (own.get("records") if isinstance(own, Mapping) else None) or ():
            if not isinstance(rec, Mapping):
                continue
            sid, file = rec.get("method_symbol_id"), rec.get("file")
            if not isinstance(sid, str) or "#" not in sid or not isinstance(file, str):
                continue
            item: Dict[str, Any] = {
                "id": sid,
                "name": str(rec.get("method_name") or _leaf_name(sid.split("#", 1)[1])),
                "owner": rec.get("owner_id"),
                "owner_kind": rec.get("owner_kind"),
                "file": file,
                "kind": "method",
                "source": "method_ownership",
            }
            if rec.get("owner_identity"):
                item["owner_identity"] = rec.get("owner_identity")
            if rec.get("qualified_name"):
                item["qualified_name"] = rec.get("qualified_name")
            items[sid] = item
        synthetic = 0
        cg = call_graph_artifacts.get(lang)
        decl_ids: Dict[str, str] = {}
        for call in (cg.get("calls") if isinstance(cg, Mapping) else None) or ():
            if not isinstance(call, Mapping):
                continue
            caller = call.get("caller_symbol")
            if isinstance(caller, str) and "#" in caller:
                if _PURE_SYNTHETIC.match(caller.split("#", 1)[1]):
                    synthetic += 1
                else:
                    decl_ids.setdefault(caller, str(call.get("caller_file") or caller.split("#", 1)[0]))
            callee = call.get("callee_symbol")
            if call.get("status") == "RESOLVED_INTERNAL" and isinstance(callee, str) and "#" in callee:
                decl_ids.setdefault(callee, str(call.get("callee_file") or callee.split("#", 1)[0]))
        cg_ids = set(decl_ids)
        for sid in roles:
            if role_langs.get(sid) == lang and "#" in sid:
                decl_ids.setdefault(sid, sid.split("#", 1)[0])
        for sid in sorted(decl_ids):
            if sid in items:
                continue
            qualified = sid.split("#", 1)[1]
            items[sid] = {
                "id": sid,
                "name": _leaf_name(qualified),
                "owner": None,
                "owner_kind": None,
                "file": decl_ids[sid],
                "kind": "function",
                "source": "call_graph" if sid in cg_ids else "framework_facts",
            }
        by_node: Dict[str, Dict[str, Dict[str, Any]]] = {}
        unplaced = 0
        for sid, item in items.items():
            if roles.get(sid):
                item["framework_roles"] = [
                    {k: v for k, v in r.items() if k != "language"} for r in roles[sid]
                ]
            nid = file_to_node.get(item["file"])
            if nid is None:
                unplaced += 1
                continue
            by_node.setdefault(nid, {})[sid] = item
        published = 0
        for nid, rows_by_id in by_node.items():
            node = dict(nodes[nid])
            facts = dict(node.get("language_facts") or {})
            payload = dict(facts.get(lang) or {})
            payload["method_symbols"] = [rows_by_id[s] for s in sorted(rows_by_id)]
            facts[lang] = payload
            node["language_facts"] = facts
            nodes[nid] = node
            published += len(rows_by_id)
        if items or synthetic:
            stats[lang] = {"published": published, "unplaced": unplaced, "synthetic_callers_excluded": synthetic}
    return stats


# ---------------------------------------------------------------------------
# FW-29 (campaign PVIZ-FRAMEWORK-20261020, pass F09): `framework_roles` on the
# Java / Go method_symbols rows (PVIZ-233 / PVIZ-251 rows, published before
# dead code) plus one `source: framework_facts` row per EXACT registration
# target of the language that has no row (Go free-function handlers, Java
# provider classes). Runs AFTER code_quality like the FW-06 rows: navigation
# only, never use evidence.
# ---------------------------------------------------------------------------

def attach_framework_roles(
    nodes: Dict[str, Any],
    framework_roles: Mapping[str, List[Mapping[str, Any]]],
    languages: Tuple[str, ...] = METHOD_SYMBOL_LANGUAGES,
) -> Dict[str, Dict[str, int]]:
    stats: Dict[str, Dict[str, int]] = {}
    for lang in languages:
        targets = {sid: [r for r in rs if r.get("language") == lang] for sid, rs in framework_roles.items()}
        targets = {sid: rs for sid, rs in targets.items() if rs and "#" in sid}
        if not targets:
            continue
        file_to_node = _file_to_node(nodes, lang)
        tagged = added = unplaced = 0
        seen: Set[str] = set()
        by_node: Dict[str, List[str]] = {}
        for sid in sorted(targets):
            nid = file_to_node.get(sid.split("#", 1)[0])
            if nid is None:
                unplaced += 1
                continue
            by_node.setdefault(nid, []).append(sid)
        for nid, sids in sorted(by_node.items()):
            node = dict(nodes[nid])
            facts = dict(node.get("language_facts") or {})
            payload = dict(facts.get(lang) or {})
            rows = [dict(r) for r in payload.get("method_symbols") or () if isinstance(r, Mapping)]
            index = {str(r.get("id")): r for r in rows}
            for sid in sids:
                roles = [{k: v for k, v in r.items() if k != "language"} for r in targets[sid]]
                row = index.get(sid)
                if row is None:
                    row = {"id": sid, "name": _leaf_name(sid.split("#", 1)[1]), "owner": None, "owner_kind": None,
                           "file": sid.split("#", 1)[0], "kind": "registration_target", "source": "framework_facts"}
                    rows.append(row)
                    index[sid] = row
                    added += 1
                else:
                    tagged += 1
                row["framework_roles"] = roles
                seen.add(sid)
            payload["method_symbols"] = sorted(rows, key=lambda r: str(r.get("id")))
            facts[lang] = payload
            node["language_facts"] = facts
            nodes[nid] = node
        stats[lang] = {"tagged": tagged, "added": added, "unplaced": unplaced}
    return stats
