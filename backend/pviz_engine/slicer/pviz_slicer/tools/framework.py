# SPDX-License-Identifier: AGPL-3.0-only
"""
Framework views (FW-07, campaign PVIZ-FRAMEWORK-20261020, pass F01).

  framework-summary      detections per scope + per-framework coverage
  framework-inventory    registrations of one kind (routes, entries, ...);
                         pass F07: `--kind cross_runtime` lists client site ->
                         server registration joins (CROSS_RUNTIME_CALL)
  framework-diagnostics  non-EXACT registrations, registrar_unproven and
                         vendored-copy rows

Rows come from the complete population sidecar (`<bundle stem>.framework_
facts.json`) when the bundle's `framework.population` reference resolves
beside the bundle with the same sha256 and row counts (rows_source
"sidecar"); otherwise from the bundle's bounded lists (rows_source
"bundle", rows_complete false). Output is deterministic and bounded with
`<key>_total` / `<key>_truncated` markers (PASS-88 convention).
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..loader import BundleGraph
from ._ranking import bounded_section, ranked_section
from ._symbol_query import match_basis

POPULATION_SCHEMA = "pviz.framework_facts_population.v1"
STATUSES = ("EXACT", "AMBIGUOUS", "UNRESOLVED", "EXTERNAL")
INVENTORY_KINDS = {
    "routes": "ROUTE_HANDLER", "file_routes": "FILE_ROUTE", "entries": "RUNTIME_ENTRY",
    "route_scopes": "ROUTE_SCOPE", "middleware": "MIDDLEWARE", "lifecycle": "LIFECYCLE_HOOK",
    "providers": "DI_PROVIDER", "events": "EVENT_SUBSCRIBER", "scheduled": "SCHEDULED_ENTRY",
    "commands": "COMMAND_ENTRY", "rpc": "RPC_IMPLEMENTATION", "ecs_systems": "ECS_SYSTEM",
    # pass F04 (FW-21): COMPONENT declarations, not registrations
    "components": "COMPONENT",
    # pass F06 (FW-25 / FW-26): ORM entities, IDL services, generated files,
    # MyBatis mapped statements (declarations, not registrations)
    "entities": "ORM_ENTITY", "idl_services": "IDL_SERVICE", "generated_files": "GENERATED_FILE",
    "mapped_statements": "MAPPED_STATEMENT",
    # pass F08 (FW-28): Bevy ECS component / resource / event declarations
    "ecs_components": "ECS_COMPONENT",
    # pass F07 (FW-27): cross-runtime client site -> server registration joins
    "cross_runtime": "CROSS_RUNTIME_CALL",
}
# pass F09 (FW-29): application inventories spanning several registration
# kinds (`endpoints`: every externally invokable route / file route / RPC
# implementation) and an alias (`services`: DI providers)
COMPOSITE_KINDS = {
    "endpoints": ("ROUTE_HANDLER", "FILE_ROUTE", "RPC_IMPLEMENTATION"),
    "services": ("DI_PROVIDER",),
}
DECLARATION_KINDS = ("COMPONENT", "ORM_ENTITY", "IDL_SERVICE", "GENERATED_FILE", "MAPPED_STATEMENT", "ECS_COMPONENT")
CROSS_RUNTIME_KIND = "CROSS_RUNTIME_CALL"
_DECL_FIELDS = {
    "COMPONENT": ("name", "component_kind", "selector", "tag"),
    "ORM_ENTITY": ("entity_kind", "table", "table_status", "table_source", "table_shared_with", "table_entity"),
    "IDL_SERVICE": ("idl", "package", "service"),
    "GENERATED_FILE": ("generator", "generator_family", "link_status", "linked", "source", "reason"),
    "MAPPED_STATEMENT": ("statement_kind", "source", "namespace", "id", "tables", "entities"),
    "ECS_COMPONENT": ("name", "ecs_kinds"),
}
_STATUS_RANK = {s: i for i, s in enumerate(STATUSES)}


def _section(graph: BundleGraph) -> Dict[str, Any]:
    fw = getattr(graph, "framework", None)
    return fw if isinstance(fw, dict) else {}


def load_framework_population(graph: BundleGraph) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """(population payload | None, state block) -- the sidecar is used only
    when it sits beside the bundle with the referenced sha256 and counts."""
    ref = _section(graph).get("population")
    if not isinstance(ref, dict):
        return None, {"state": "not_published"}
    if ref.get("embedded") and ref.get("schema") == POPULATION_SCHEMA and isinstance(ref.get("registrations"), list):
        # Self-contained bundle: the complete population is in the bundle itself.
        return dict(ref), {"state": "used", "location": "bundle", "rows_total": ref.get("rows_total")}
    name = str(ref.get("sidecar") or "")
    info: Dict[str, Any] = {"state": "unavailable", "sidecar": name, "sha256": ref.get("sha256"),
                            "rows_total": ref.get("rows_total")}
    bundle_path = getattr(graph, "bundle_path", None)
    if not name or "/" in name or "\\" in name or not bundle_path:
        info["state"] = "unresolvable_reference"
        return None, info
    path = Path(bundle_path).parent / name
    if not path.is_file():
        info["state"] = "missing_file"
        return None, info
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ref.get("sha256"):
        info["state"] = "sha256_mismatch"
        return None, info
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        info["state"] = "unreadable"
        return None, info
    if not isinstance(payload, dict) or payload.get("schema") != POPULATION_SCHEMA:
        info["state"] = "unknown_schema"
        return None, info
    if dict(payload.get("rows_by_status") or {}) != dict(ref.get("rows_by_status") or {}):
        info["state"] = "row_count_mismatch"
        return None, info
    info["state"] = "used"
    return payload, info


def _reg_row(reg: Dict[str, Any]) -> Dict[str, Any]:
    """A population registration -> the bundle inventory row shape."""
    site = reg.get("site") or {}
    target = reg.get("target") or {}
    row: Dict[str, Any] = {
        "id": reg.get("id"), "framework": reg.get("framework"), "language": reg.get("language"),
        "kind": reg.get("kind"), "status": reg.get("status"), "mechanism": reg.get("mechanism"),
        "site_file": site.get("file"), "site_line": site.get("line"), "target": target.get("symbol"),
        "candidates": target.get("candidates"),
    }
    if reg.get("status") not in ("EXACT", "AMBIGUOUS"):
        row["raw"] = target.get("raw")
        row["reason"] = target.get("reason")
    attrs = reg.get("attributes") or {}
    route = attrs.get("route") if isinstance(attrs.get("route"), dict) else {}
    for k in ("method", "path", "path_status", "join", "controller_action", "mount_status", "role"):
        if route.get(k) is not None:
            row[k] = route[k]
    entry = attrs.get("entry") if isinstance(attrs.get("entry"), dict) else {}
    if entry.get("entry_kind"):
        row["entry_kind"] = entry["entry_kind"]
    cb = attrs.get("callback") if isinstance(attrs.get("callback"), dict) else {}
    if cb:
        row["verb"], row["phase"] = cb.get("verb"), cb.get("phase")

    # pass F05 (FW-22/23/24): ordering, lifecycle, events, schedules, commands
    if route and isinstance(attrs.get("middleware_chain"), list):
        chain = [c for c in attrs["middleware_chain"] if isinstance(c, dict)]
        row["middleware_chain_status"] = attrs.get("middleware_chain_status")
        row["middleware_chain"] = [{k: c.get(k) for k in ("position", "phase", "relation", "target", "external_symbol",
                                                           "raw", "status", "order_status", "applies_status",
                                                           "route_local") if c.get(k) is not None} for c in chain]
    mw = attrs.get("middleware")
    if isinstance(mw, dict):
        for k in ("phase", "relation", "scope_kind", "scope", "matcher", "matcher_status", "route_local"):
            if mw.get(k) is not None:
                row[k if k not in ("scope",) else "middleware_scope"] = mw[k]
        if reg.get("order") is not None:
            row["order"], row["order_status"] = reg.get("order"), reg.get("order_status")
    lc = attrs.get("lifecycle")
    if isinstance(lc, dict):
        for k in ("phase", "owner", "test_owner"):
            if lc.get(k) is not None:
                row[k] = lc[k]
    ev = attrs.get("event")
    if isinstance(ev, dict):
        for k in ("bus", "key", "key_status", "key_id"):
            if ev.get(k) is not None:
                row[f"event_{k}" if k != "bus" else "event_bus"] = ev[k]
    sc = attrs.get("schedule")
    if isinstance(sc, dict):
        row["schedule_kind"], row["schedule"], row["schedule_status"] = sc.get("kind"), sc.get("value"), sc.get("schedule_status")
    cmd = attrs.get("command")
    if isinstance(cmd, dict):
        for k in ("channel", "name", "path", "path_status", "registered"):
            if cmd.get(k) is not None:
                row[f"command_{k}"] = cmd[k]
    # pass F06 (FW-26): RPC implementations bound to IDL methods / tRPC paths
    rpc = attrs.get("rpc")
    if isinstance(rpc, dict):
        for k in ("protocol", "service", "method", "idl_method", "procedure_kind", "implementation", "impl_type",
                  "transport", "join"):
            if rpc.get(k) is not None:
                row[f"rpc_{k}"] = rpc[k]
    # pass F08 (FW-28): Bevy ECS systems -- role, ordering, data-access set
    ecs = attrs.get("ecs")
    if isinstance(ecs, dict):
        for k in ("role", "ordering_status", "condition_of"):
            if ecs.get(k) is not None:
                row[f"ecs_{k}"] = ecs[k]
        for k in ("before", "after"):
            refs = [str(x.get("system") or x.get("set") or x.get("label")) for x in ecs.get(k) or () if isinstance(x, dict)]
            if refs:
                row[f"ecs_{k}"] = refs
        for mode in ("read", "write"):
            types = sorted({str(a.get("type_id")) for a in ecs.get("access") or ()
                            if isinstance(a, dict) and a.get("mode") == mode and a.get("type_id")})
            if types:
                row[f"ecs_{mode}s"] = types
    return {k: v for k, v in row.items() if v is not None}


def _diag_row(d: Dict[str, Any]) -> Dict[str, Any]:
    site = d.get("site") or {}
    return {k: v for k, v in {
        "framework": d.get("framework"), "language": d.get("language"), "kind": d.get("kind"),
        "status": d.get("status"), "reason": d.get("reason"), "site_file": site.get("file"),
        "site_line": site.get("line"), "registrar": site.get("registrar"), "raw": d.get("raw"),
    }.items() if v is not None}


def _component_rows(graph: BundleGraph, kind: str = "COMPONENT") -> Tuple[List[Dict[str, Any]], Dict[str, Any], bool]:
    """Declarations as inventory rows: COMPONENT (pass F04, FW-21) and the
    pass F06 ORM_ENTITY / IDL_SERVICE / GENERATED_FILE / MAPPED_STATEMENT."""
    population, info = load_framework_population(graph)
    if population is not None:
        rows = []
        for d in population.get("declarations") or ():
            if isinstance(d, dict) and d.get("kind") == kind:
                attrs, ev = d.get("attributes") or {}, d.get("evidence") or {}
                row = {"kind": kind, "framework": d.get("framework"), "language": d.get("language"),
                       "status": d.get("status"), "target": d.get("symbol"), "site_file": ev.get("file")}
                for k in _DECL_FIELDS.get(kind, ()):
                    row[k] = attrs.get(k)
                if kind == "IDL_SERVICE":
                    row["methods"] = [str((m or {}).get("name")) for m in attrs.get("methods") or () if isinstance(m, dict)]
                rows.append({k: v for k, v in row.items() if v is not None})
        return rows, info, True
    key = next(k for k, v in INVENTORY_KINDS.items() if v == kind)
    inv = _section(graph).get("inventories") or {}
    rows = [{**{("target" if k == "symbol" else ("site_file" if k == "file" else k)): v for k, v in r.items()},
             "kind": kind} for r in inv.get(key) or () if isinstance(r, dict)]
    return rows, info, not inv.get(f"{key}_truncated")


def _cross_row(r: Dict[str, Any]) -> Dict[str, Any]:
    """A sidecar cross_runtime call row -> the bundle `framework.cross_runtime.calls` row shape."""
    cl = r.get("client") or {}
    sv = r.get("server") or {}
    attrs = r.get("attributes") or {}
    row = {"id": r.get("id"), "channel": r.get("channel"), "status": r.get("status"), "key": r.get("key"),
           "key_status": r.get("key_status"), "client_language": cl.get("language"),
           "client_framework": cl.get("framework"), "client_file": cl.get("file"), "client_line": cl.get("line"),
           "caller": cl.get("caller_symbol"), "client": cl.get("client"),
           "server_registration": sv.get("registration"), "server_language": sv.get("language"),
           "server_framework": sv.get("framework"), "handler": sv.get("handler"), "reason": r.get("reason"),
           "raw": r.get("raw") if r.get("status") != "EXACT" else None, "method": attrs.get("method"),
           "host": attrs.get("host")}
    for k in ("candidates", "candidate_languages", "pattern_candidates", "unregistered", "other_mode_registrations"):
        if r.get(k):
            row[k] = list(r[k])
    return {k: v for k, v in row.items() if v is not None}


def _cross_rows(graph: BundleGraph) -> Tuple[List[Dict[str, Any]], Dict[str, Any], bool]:
    """CROSS_RUNTIME_CALL rows (pass F07): the sidecar's complete `cross_runtime.calls`, else the
    bundle's bounded `framework.cross_runtime.calls`. `framework` / `language` are the client's,
    `target` the server handler symbol (EXACT rows) so --symbol matches either end via `caller`."""
    population, info = load_framework_population(graph)
    if population is not None:
        raw = [_cross_row(r) for r in ((population.get("cross_runtime") or {}).get("calls") or ()) if isinstance(r, dict)]
        complete = True
    else:
        sec = _section(graph).get("cross_runtime") or {}
        raw = [r for r in sec.get("calls") or () if isinstance(r, dict)]
        complete = not sec.get("calls_truncated")
    rows = [{**r, "kind": CROSS_RUNTIME_KIND, "framework": r.get("client_framework"),
             "language": r.get("client_language"), "target": r.get("handler")} for r in raw]
    return [{k: v for k, v in r.items() if v is not None} for r in rows], info, complete


def _registration_rows(graph: BundleGraph) -> Tuple[List[Dict[str, Any]], Dict[str, Any], bool]:
    population, info = load_framework_population(graph)
    if population is not None:
        rows = [_reg_row(r) for r in population.get("registrations") or () if isinstance(r, dict)]
        return rows, info, True
    sec = _section(graph)
    rows: List[Dict[str, Any]] = []
    for key, kind in INVENTORY_KINDS.items():
        if kind in DECLARATION_KINDS or kind == CROSS_RUNTIME_KIND:
            continue  # declarations, see _component_rows; cross-runtime joins, see _cross_rows
        for r in (sec.get("inventories") or {}).get(key) or ():
            if isinstance(r, dict):
                rows.append({**r, "kind": kind})
    complete = all(not (sec.get("inventories") or {}).get(f"{k}_truncated") for k, v in INVENTORY_KINDS.items()
                   if v not in DECLARATION_KINDS and v != CROSS_RUNTIME_KIND)
    return rows, info, complete


def _sort_rows(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(rows, key=lambda r: (_STATUS_RANK.get(str(r.get("status")), 9), str(r.get("framework")),
                                       str(r.get("id") or r.get("site_file") or ""), json.dumps(r, sort_keys=True)))


def _split(values: Optional[Iterable[str]]) -> List[str]:
    out: List[str] = []
    for v in values or ():
        out.extend(x.strip() for x in str(v).split(",") if x.strip())
    return sorted(set(out))


def _source_block(info: Dict[str, Any], complete: bool) -> Dict[str, Any]:
    source = "bundle" if info.get("location") == "bundle" or info.get("state") != "used" else "sidecar"
    return {"rows_source": source, "rows_complete": bool(complete), "population": info}


def build_framework_summary_slice(
    graph: BundleGraph, *, framework: Optional[Sequence[str]] = None, language: Optional[Sequence[str]] = None,
    max_rows: int = 200,
) -> Dict[str, Any]:
    fws, langs = _split(framework), _split(language)
    sec = _section(graph)
    population, info = load_framework_population(graph)
    dets = (population or {}).get("detections") if population is not None else sec.get("detections")
    dets = [d for d in dets or () if isinstance(d, dict)
            and (not fws or d.get("framework") in fws) and (not langs or d.get("language") in langs)]
    dets = sorted(dets, key=lambda d: (str(d.get("framework")), str(d.get("scope")), str(d.get("language"))))
    rows, info2, complete = _registration_rows(graph)
    rows = [r for r in rows if (not fws or r.get("framework") in fws) and (not langs or r.get("language") in langs)]
    by_fw: Dict[str, Dict[str, int]] = {}
    for r in rows:
        slot = by_fw.setdefault(str(r.get("framework")), {s: 0 for s in STATUSES})
        slot[str(r.get("status"))] = slot.get(str(r.get("status")), 0) + 1
    meta_fw = ((graph.meta or {}).get("framework_analysis") or {}).get("frameworks") or {}
    return {
        "schema": "pviz.slice.framework_summary.v1",
        "available": bool(sec),
        "filters": {"framework": fws, "language": langs},
        **_source_block(info2, complete),
        **bounded_section("detections", [
            {k: d.get(k) for k in ("framework", "family", "language", "scope", "status", "version", "version_spec", "evidence") if d.get(k) is not None}
            for d in dets
        ], max_rows),
        "frameworks": {fw: {"registrations_by_status": by_fw.get(fw, {s: 0 for s in STATUSES}),
                            "support_level": (meta_fw.get(fw) or {}).get("support_level", "NONE")}
                       for fw in sorted(set(by_fw) | {str(d.get("framework")) for d in dets})},
        **ranked_section("registrations_by_kind", Counter(str(r.get("kind")) for r in rows)),
        **ranked_section("registrations_by_status", Counter(str(r.get("status")) for r in rows)),
        "summary": sec.get("summary") or {},
        "warnings": [] if sec else ["The bundle has no framework section (no framework facts were produced)."],
    }


def build_framework_inventory_slice(
    graph: BundleGraph, *, kind: Optional[str] = None, framework: Optional[Sequence[str]] = None,
    language: Optional[Sequence[str]] = None, status: Optional[Sequence[str]] = None,
    symbol: Optional[str] = None, match: str = "exact", max_rows: int = 200,
) -> Dict[str, Any]:
    composite = COMPOSITE_KINDS.get(kind or "")
    want_kind = None if composite else (INVENTORY_KINDS.get(kind or "", kind) if kind else None)
    fws, langs, sts = _split(framework), _split(language), [s.upper() for s in _split(status)]
    rows, info, complete = (_component_rows(graph, want_kind) if want_kind in DECLARATION_KINDS
                            else _cross_rows(graph) if want_kind == CROSS_RUNTIME_KIND
                            else _registration_rows(graph))
    out: List[Dict[str, Any]] = []
    for r in rows:
        if want_kind and r.get("kind") != want_kind:
            continue
        if composite and r.get("kind") not in composite:
            continue
        if fws and r.get("framework") not in fws:
            continue
        if langs and r.get("language") not in langs:
            continue
        if sts and r.get("status") not in sts:
            continue
        if symbol:
            cands = [str(r.get("target") or "")] + [str(c) for c in r.get("candidates") or ()]
            if want_kind == CROSS_RUNTIME_KIND:
                cands.append(str(r.get("caller") or ""))
            bases = [b for c in cands if c for b in [match_basis(c, symbol, match=match, file_prefixed=True)] if b]
            if not bases:
                continue
            r = {**r, "match_basis": bases[0]}
        out.append(r)
    out = _sort_rows(out)
    return {
        "schema": "pviz.slice.framework_inventory.v1",
        "filters": {"kind": want_kind or (kind if composite else None), **({"kinds": list(composite)} if composite else {}),
                    "framework": fws, "language": langs, "status": sts, "symbol": symbol, "match": match},
        **_source_block(info, complete),
        **ranked_section("by_status", Counter(str(r.get("status")) for r in out)),
        **ranked_section("by_framework", Counter(str(r.get("framework")) for r in out)),
        **bounded_section("rows", out, max_rows),
        "notes": [
            "Framework registrations are not calls: a handler reached by a router has no call_graph caller.",
            "Only EXACT rows bind `target` (the call-graph id); AMBIGUOUS rows list `candidates`; "
            "UNRESOLVED/EXTERNAL rows carry `raw` + `reason`.",
        ],
    }


def build_framework_diagnostics_slice(
    graph: BundleGraph, *, framework: Optional[Sequence[str]] = None, language: Optional[Sequence[str]] = None,
    status: Optional[Sequence[str]] = None, reason: Optional[Sequence[str]] = None, max_rows: int = 200,
) -> Dict[str, Any]:
    fws, langs = _split(framework), _split(language)
    sts, reasons = [s.upper() for s in _split(status)], _split(reason)
    population, info = load_framework_population(graph)
    if population is not None:
        rows = [{**_reg_row(r)} for r in population.get("registrations") or () if isinstance(r, dict) and r.get("status") != "EXACT"]
        rows += [_diag_row(d) for d in population.get("diagnostics") or () if isinstance(d, dict)]
        complete = True
    else:
        sec = _section(graph)
        rows = [r for r in sec.get("diagnostics") or () if isinstance(r, dict)]
        complete = not sec.get("diagnostics_truncated")
    out = [r for r in rows
           if (not fws or r.get("framework") in fws) and (not langs or r.get("language") in langs)
           and (not sts or r.get("status") in sts) and (not reasons or r.get("reason") in reasons)]
    out = _sort_rows(out)
    return {
        "schema": "pviz.slice.framework_diagnostics.v1",
        "filters": {"framework": fws, "language": langs, "status": sts, "reason": reasons},
        **_source_block(info, complete),
        **ranked_section("by_reason", Counter(str(r.get("reason")) for r in out)),
        **ranked_section("by_status", Counter(str(r.get("status")) for r in out)),
        **bounded_section("rows", out, max_rows),
        "notes": [
            "registrar_unproven rows are registration-shaped constructs whose registrar identity is not "
            "proven (e.g. a `.route` decorator on a non-framework object); they give no inventory or "
            "liveness credit (legacy leaf rules may still suppress dead code for them).",
        ],
    }


def framework_roles_for(graph: BundleGraph, symbol: str, match: str = "exact") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """EXACT registrations whose target matches `symbol` (symbol-detail
    framework_roles) -- the same match rule as symbol rows / call edges."""
    rows, info, complete = _registration_rows(graph)
    out: List[Dict[str, Any]] = []
    for r in rows:
        tgt = str(r.get("target") or "")
        if r.get("status") != "EXACT" or not tgt:
            continue
        basis = match_basis(tgt, symbol, match=match, file_prefixed=True)
        if basis:
            out.append({**r, "match_basis": basis})
    return _sort_rows(out), _source_block(info, complete)
