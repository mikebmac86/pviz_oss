# SPDX-License-Identifier: AGPL-3.0-only
# i_o/export_llm_json/builders_framework.py
"""
Bundle `framework` section + complete-population sidecar (FW-01, campaign
PVIZ-FRAMEWORK-20261020, pass F01).

Inputs: the per-language `framework_facts_<language>.json` store artifacts
(analyzer_store/framework_facts.py), discovered like every other optional
artifact (find_optional_artifact).

Bundle section (bounded, ranked; every cut list carries `<key>_total` and
`<key>_truncated` beside it, the PASS-88 bounded_section convention):

  framework.summary         counts per status / kind / framework
  framework.detections      Detection records
  framework.inventories     per kind (routes, entries, lifecycle, providers,
                            events, scheduled, commands, rpc, ...), EXACT first
  framework.relations       EXACT relations only (REGISTERS, ..., pass F07
                            CROSS_RUNTIME_CALL)
  framework.cross_runtime   pass F07 (FW-27): client site -> server
                            registration joins (summary + bounded rows)
  framework.diagnostics     non-EXACT registrations + registrar_unproven /
                            vendored-copy rows (a bounded sample)
  framework.population      sidecar reference {sidecar, sha256, bytes,
                            rows_total, rows_by_status, complete}

The complete population (every record of every language, canonical bytes,
no timestamps / absolute paths) is the sidecar `<bundle stem>.framework_
facts.json` beside the bundle, referenced by sha256 exactly like
`<stem>.call_diagnostics.json` (PVIZ-231).

Framework wiring is never written into `edges` or `call_graph.edges`.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

SECTION_SCHEMA = "framework@v1"
POPULATION_SCHEMA = "pviz.framework_facts_population.v1"
SIDECAR_SUFFIX = ".framework_facts.json"

# Self-contained bundle (owner decision 2026-11-12): no list is cut (cap 0 = every row). The
# `<key>_total` / `<key>_truncated` fields stay beside each list and now always agree with it.
_CAP_DETECTIONS = 0
_CAP_INVENTORY = 0
_CAP_RELATIONS = 0
_CAP_DIAGNOSTICS = 0

# inventory key -> registration kind
INVENTORY_KINDS = (
    ("routes", "ROUTE_HANDLER"),
    ("file_routes", "FILE_ROUTE"),
    ("entries", "RUNTIME_ENTRY"),
    ("route_scopes", "ROUTE_SCOPE"),
    ("middleware", "MIDDLEWARE"),
    ("lifecycle", "LIFECYCLE_HOOK"),
    ("providers", "DI_PROVIDER"),
    ("events", "EVENT_SUBSCRIBER"),
    ("scheduled", "SCHEDULED_ENTRY"),
    ("commands", "COMMAND_ENTRY"),
    ("rpc", "RPC_IMPLEMENTATION"),
    ("ecs_systems", "ECS_SYSTEM"),
)
# pass F06 (FW-25 / FW-26): declaration inventories (inventory key -> kind)
DECLARATION_INVENTORIES = (
    ("entities", "ORM_ENTITY"),
    ("idl_services", "IDL_SERVICE"),
    ("generated_files", "GENERATED_FILE"),
    ("mapped_statements", "MAPPED_STATEMENT"),
    # pass F08 (FW-28): Bevy ECS component / resource / event types
    ("ecs_components", "ECS_COMPONENT"),
)

# artifact search paths per language (mirrors call_graph_<lang>.json lookup)
ARTIFACT_PATHS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("python", ("framework_facts_python.json", "sets/classic/framework_facts_python.json")),
    ("ruby", ("analyzers/ruby/framework_facts_ruby.json", "ruby/framework_facts_ruby.json", "framework_facts_ruby.json")),
    ("rust", ("analyzers/rust/framework_facts_rust.json", "rust/framework_facts_rust.json", "framework_facts_rust.json")),
    ("go", ("analyzers/go/framework_facts_go.json", "go/framework_facts_go.json", "framework_facts_go.json")),
    ("kotlin", ("analyzers/kotlin/framework_facts_kotlin.json", "kotlin/framework_facts_kotlin.json", "framework_facts_kotlin.json")),
    ("java", ("analyzers/java/framework_facts_java.json", "java/framework_facts_java.json", "framework_facts_java.json")),
    ("typescript_javascript", ("analyzers/ts/framework_facts_ts_js.json", "ts/framework_facts_ts_js.json", "framework_facts_ts_js.json")),
)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _bounded(key: str, items: Sequence[Any], cap: int) -> Dict[str, Any]:
    shown = list(items[:cap]) if cap > 0 else list(items)
    return {key: shown, f"{key}_total": len(items), f"{key}_truncated": len(shown) < len(items)}


def framework_sidecar_name(bundle_name: str) -> str:
    """`current.json` -> `current.framework_facts.json`."""
    stem = bundle_name[:-5] if bundle_name.endswith(".json") else bundle_name
    return f"{stem}{SIDECAR_SUFFIX}"


def collect_artifacts(loaded: Mapping[str, Any]) -> Dict[str, Mapping[str, Any]]:
    """{language: payload} for every well-formed framework_facts@v1 payload."""
    out: Dict[str, Mapping[str, Any]] = {}
    for lang in sorted(loaded):
        payload = loaded[lang]
        if isinstance(payload, Mapping) and payload.get("schema_version") == ff.SCHEMA_VERSION:
            out[lang] = payload
    return out


def _all(artifacts: Mapping[str, Mapping[str, Any]], key: str) -> List[Mapping[str, Any]]:
    rows: List[Mapping[str, Any]] = []
    for lang in sorted(artifacts):
        rows.extend(r for r in artifacts[lang].get(key) or () if isinstance(r, Mapping))
    return rows


def _status_rank(status: Any) -> int:
    return {ff.EXACT: 0, ff.AMBIGUOUS: 1, ff.UNRESOLVED: 2, ff.EXTERNAL: 3}.get(str(status), 4)


def _inventory_row(reg: Mapping[str, Any]) -> Dict[str, Any]:
    site = reg.get("site") or {}
    target = reg.get("target") or {}
    row: Dict[str, Any] = {
        "id": reg.get("id"),
        "framework": reg.get("framework"),
        "language": reg.get("language"),
        "status": reg.get("status"),
        "mechanism": reg.get("mechanism"),
        "site_file": site.get("file"),
    }
    if isinstance(site.get("line"), int):
        row["site_line"] = site["line"]
    if target.get("symbol"):
        row["target"] = target["symbol"]
    if target.get("candidates"):
        row["candidates"] = list(target["candidates"])
    if reg.get("status") not in (ff.EXACT, ff.AMBIGUOUS):
        row["raw"] = target.get("raw")
        row["reason"] = target.get("reason")
    attrs = reg.get("attributes") or {}
    route = attrs.get("route")
    if isinstance(route, Mapping):
        for k in ("method", "path", "path_status", "join", "controller_action", "mount_status", "role"):
            if route.get(k) is not None:
                row[k] = route[k]
    entry = attrs.get("entry")
    if isinstance(entry, Mapping):
        row["entry_kind"] = entry.get("entry_kind")
        if entry.get("runtime"):
            row["runtime"] = entry.get("runtime")
    cb = attrs.get("callback")
    if isinstance(cb, Mapping):
        row["verb"] = cb.get("verb")
        row["phase"] = cb.get("phase")

    # pass F05 (FW-22/23/24): ordering, lifecycle, events, schedules, commands
    if isinstance(route, Mapping) and isinstance(attrs.get("middleware_chain"), list):
        chain = [c for c in attrs["middleware_chain"] if isinstance(c, Mapping)]
        row["middleware_chain_status"] = attrs.get("middleware_chain_status")
        row["middleware_chain"] = [{k: c.get(k) for k in ("position", "phase", "relation", "target", "external_symbol",
                                                           "raw", "status", "order_status", "applies_status",
                                                           "route_local") if c.get(k) is not None} for c in chain]
    mw = attrs.get("middleware")
    if isinstance(mw, Mapping):
        for k in ("phase", "relation", "scope_kind", "scope", "matcher", "matcher_status", "route_local"):
            if mw.get(k) is not None:
                row[k if k not in ("scope",) else "middleware_scope"] = mw[k]
        if reg.get("order") is not None:
            row["order"], row["order_status"] = reg.get("order"), reg.get("order_status")
    lc = attrs.get("lifecycle")
    if isinstance(lc, Mapping):
        for k in ("phase", "owner", "test_owner"):
            if lc.get(k) is not None:
                row[k] = lc[k]
    ev = attrs.get("event")
    if isinstance(ev, Mapping):
        for k in ("bus", "key", "key_status", "key_id"):
            if ev.get(k) is not None:
                row[f"event_{k}" if k != "bus" else "event_bus"] = ev[k]
    sc = attrs.get("schedule")
    if isinstance(sc, Mapping):
        row["schedule_kind"], row["schedule"], row["schedule_status"] = sc.get("kind"), sc.get("value"), sc.get("schedule_status")
    cmd = attrs.get("command")
    if isinstance(cmd, Mapping):
        for k in ("channel", "name", "path", "path_status", "registered"):
            if cmd.get(k) is not None:
                row[f"command_{k}"] = cmd[k]
    # pass F08 (FW-28): Bevy ECS systems -- role, ordering, data-access set
    ecs = attrs.get("ecs")
    if isinstance(ecs, Mapping):
        for k in ("role", "ordering_status", "condition_of"):
            if ecs.get(k) is not None:
                row[f"ecs_{k}"] = ecs[k]
        for k in ("before", "after"):
            refs = [str(x.get("system") or x.get("set") or x.get("label")) for x in ecs.get(k) or () if isinstance(x, Mapping)]
            if refs:
                row[f"ecs_{k}"] = refs
        for mode in ("read", "write"):
            types = sorted({str(a.get("type_id")) for a in ecs.get("access") or ()
                            if isinstance(a, Mapping) and a.get("mode") == mode and a.get("type_id")})
            if types:
                row[f"ecs_{mode}s"] = types
    # pass F06 (FW-26): RPC implementations bound to IDL methods / tRPC paths
    rpc = attrs.get("rpc")
    if isinstance(rpc, Mapping):
        for k in ("protocol", "service", "method", "idl_method", "procedure_kind", "implementation", "impl_type",
                  "transport", "join"):
            if rpc.get(k) is not None:
                row[f"rpc_{k}"] = rpc[k]
    return {k: v for k, v in row.items() if v is not None}


def component_row(decl: Mapping[str, Any]) -> Dict[str, Any]:
    """A COMPONENT declaration -> its inventory row (pass F04, FW-21)."""
    attrs = decl.get("attributes") or {}
    ev = decl.get("evidence") or {}
    row = {"framework": decl.get("framework"), "language": decl.get("language"), "status": decl.get("status"),
           "symbol": decl.get("symbol"), "name": attrs.get("name"), "component_kind": attrs.get("component_kind"),
           "selector": attrs.get("selector"), "tag": attrs.get("tag"), "file": ev.get("file")}
    return {k: v for k, v in row.items() if v is not None}


_DECL_FIELDS = {
    "ORM_ENTITY": ("entity_kind", "table", "table_status", "table_source", "table_shared_with", "table_entity"),
    "IDL_SERVICE": ("idl", "package", "service"),
    "GENERATED_FILE": ("generator", "generator_family", "link_status", "linked", "source", "reason"),
    "MAPPED_STATEMENT": ("statement_kind", "source", "namespace", "id", "tables", "entities"),
    "ECS_COMPONENT": ("name", "ecs_kinds"),
}


def declaration_row(decl: Mapping[str, Any]) -> Dict[str, Any]:
    """An ORM_ENTITY / IDL_SERVICE / GENERATED_FILE / MAPPED_STATEMENT
    declaration -> its inventory row (pass F06, FW-25 / FW-26)."""
    attrs = decl.get("attributes") or {}
    ev = decl.get("evidence") or {}
    row: Dict[str, Any] = {"framework": decl.get("framework"), "language": decl.get("language"),
                           "status": decl.get("status"), "symbol": decl.get("symbol"), "file": ev.get("file")}
    if isinstance(ev.get("line"), int):
        row["line"] = ev["line"]
    for k in _DECL_FIELDS.get(str(decl.get("kind")), ()):
        if attrs.get(k) is not None:
            row[k] = attrs[k]
    if decl.get("kind") == "IDL_SERVICE":
        row["methods"] = [str((m or {}).get("name")) for m in attrs.get("methods") or () if isinstance(m, Mapping)]
    return {k: v for k, v in row.items() if v is not None}


def _rows_by_status(regs: Sequence[Mapping[str, Any]], diags: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    out = {s: 0 for s in ff.TARGET_STATUSES}
    for r in list(regs) + list(diags):
        s = str(r.get("status") or "")
        if s in out:
            out[s] += 1
    return out


def population_payload(artifacts: Mapping[str, Mapping[str, Any]],
                       crossruntime: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    regs = _all(artifacts, "registrations")
    diags = _all(artifacts, "diagnostics")
    extra: Dict[str, Any] = {}
    # pass F07 (FW-27): client sites + the cross-runtime join (only when a
    # language published client sites, so earlier sidecars keep their bytes)
    clients = _all(artifacts, "client_sites")
    if clients:
        extra["client_sites"] = clients
    if crossruntime:
        extra["cross_runtime"] = {k: crossruntime.get(k) for k in ("schema_version", "summary", "calls", "relations")}
        if crossruntime.get("file_edges"):
            # Phase 7: the file-level view of the proven joins (not module-graph edges)
            extra["cross_runtime"]["file_edges"] = crossruntime["file_edges"]
    return {
        **extra,
        "schema": POPULATION_SCHEMA,
        "facts_schema": ff.SCHEMA_VERSION,
        "languages": sorted(artifacts),
        "rows_by_status": _rows_by_status(regs, diags),
        "detections": _all(artifacts, "detections"),
        "registrations": regs,
        "relations": _all(artifacts, "relations"),
        "declarations": _all(artifacts, "declarations"),
        "diagnostics": diags,
        "coverage": {lang: artifacts[lang].get("coverage") or {} for lang in sorted(artifacts)},
    }


def encode_population(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def population_reference(payload: Mapping[str, Any], data: bytes, sidecar_name: str) -> Dict[str, Any]:
    rows = payload.get("rows_by_status") or {}
    return {
        "schema": POPULATION_SCHEMA,
        "sidecar": sidecar_name,
        "location": "same directory as this bundle file",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "rows_total": int(sum(rows.values())),
        "rows_by_status": dict(rows),
        "detections_total": len(payload.get("detections") or ()),
        "relations_total": len(payload.get("relations") or ()),
        "complete": True,
    }


_CAP_CROSS_RUNTIME = 0


def embedded_population(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """`framework.population` of a self-contained bundle: the complete population itself (every record
    of every language, the shape the sidecar file had), with the totals the former reference carried.
    The inventories above it are the same registrations as short rows; these are the full records
    (site, registrar, scope chain, attributes, liveness), which the framework slices read."""
    rows = payload.get("rows_by_status") or {}
    return {
        **payload,
        "location": "in this bundle",
        "embedded": True,
        "rows_total": int(sum(rows.values())),
        "detections_total": len(payload.get("detections") or ()),
        "relations_total": len(payload.get("relations") or ()),
        "complete": True,
    }


def cross_runtime_row(row: Mapping[str, Any]) -> Dict[str, Any]:
    """A framework_crossruntime.json call row -> its bounded bundle row."""
    cl = row.get("client") or {}
    sv = row.get("server") or {}
    attrs = row.get("attributes") or {}
    out: Dict[str, Any] = {
        "id": row.get("id"), "channel": row.get("channel"), "status": row.get("status"), "key": row.get("key"),
        "key_status": row.get("key_status"), "client_language": cl.get("language"),
        "client_framework": cl.get("framework"), "client_file": cl.get("file"), "client_line": cl.get("line"),
        "caller": cl.get("caller_symbol"), "client": cl.get("client"),
        "server_registration": sv.get("registration"), "server_language": sv.get("language"),
        "server_framework": sv.get("framework"), "handler": sv.get("handler"), "reason": row.get("reason"),
        "raw": row.get("raw") if row.get("status") != ff.EXACT else None,
        "method": attrs.get("method"), "host": attrs.get("host"),
    }
    for k in ("candidates", "candidate_languages", "pattern_candidates", "unregistered", "other_mode_registrations"):
        if row.get(k):
            out[k] = list(row[k])
    return {k: v for k, v in out.items() if v is not None}


def cross_runtime_section(crossruntime: Mapping[str, Any]) -> Dict[str, Any]:
    """framework.cross_runtime (pass F07, FW-27): summary + bounded call rows
    (EXACT first); the complete rows are in the sidecar's `cross_runtime`."""
    rows = sorted((r for r in crossruntime.get("calls") or () if isinstance(r, Mapping)),
                  key=lambda r: (_status_rank(r.get("status")), str(r.get("channel")), str(r.get("id"))))
    file_edges = [dict(e) for e in crossruntime.get("file_edges") or () if isinstance(e, Mapping)]
    return {"schema_version": crossruntime.get("schema_version"), "summary": dict(crossruntime.get("summary") or {}),
            **_bounded("calls", [cross_runtime_row(r) for r in rows], _CAP_CROSS_RUNTIME),
            **(_bounded("file_edges", file_edges, _CAP_CROSS_RUNTIME) if file_edges else {})}


def build_framework_section(artifacts: Mapping[str, Mapping[str, Any]],
                            crossruntime: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    dets = sorted(_all(artifacts, "detections"), key=lambda d: (str(d.get("framework")), str(d.get("scope")), str(d.get("language"))))
    regs = _all(artifacts, "registrations")
    # pass F07 (FW-27): EXACT CROSS_RUNTIME_CALL relations join the language relations
    xr_rels = [r for r in (crossruntime or {}).get("relations") or () if isinstance(r, Mapping)]
    rels = sorted(_all(artifacts, "relations") + xr_rels,
                  key=lambda r: (str(r.get("kind")), str(r.get("src")), str(r.get("dst"))))
    diags = _all(artifacts, "diagnostics")

    by_kind: Dict[str, int] = {}
    by_framework: Dict[str, Dict[str, int]] = {}
    for r in regs:
        by_kind[str(r.get("kind"))] = by_kind.get(str(r.get("kind")), 0) + 1
        slot = by_framework.setdefault(str(r.get("framework")), {s: 0 for s in ff.TARGET_STATUSES})
        slot[str(r.get("status"))] = slot.get(str(r.get("status")), 0) + 1

    inventories: Dict[str, Any] = {}
    for key, kind in INVENTORY_KINDS:
        rows = sorted(
            (r for r in regs if r.get("kind") == kind),
            key=lambda r: (_status_rank(r.get("status")), str(r.get("id"))),
        )
        if rows:
            inventories.update(_bounded(key, [_inventory_row(r) for r in rows], _CAP_INVENTORY))
    # FW-21 (pass F04): COMPONENT declarations (React/Vue/Svelte/Astro/Angular/
    # Lit/Compose components) as an inventory; their uses are relations.
    comps = sorted((d for d in _all(artifacts, "declarations") if d.get("kind") == "COMPONENT"),
                   key=lambda d: (str(d.get("framework")), str(d.get("symbol"))))
    if comps:
        inventories.update(_bounded("components", [component_row(d) for d in comps], _CAP_INVENTORY))
    # pass F06 (FW-25 / FW-26): entities, IDL services, generated files,
    # mapped statements (declarations; their wiring is in `relations`)
    decl_counts: Dict[str, int] = {}
    for key, kind in DECLARATION_INVENTORIES:
        drows = sorted((d for d in _all(artifacts, "declarations") if d.get("kind") == kind),
                       key=lambda d: (_status_rank(d.get("status")), str(d.get("framework")), str(d.get("symbol"))))
        if drows:
            inventories.update(_bounded(key, [declaration_row(d) for d in drows], _CAP_INVENTORY))
    # every declaration kind is counted, not only those with an inventory of their own (components and DI
    # injection points were declared in the population and missing from this summary)
    for d in _all(artifacts, "declarations"):
        if d.get("kind"):
            decl_counts[str(d["kind"])] = decl_counts.get(str(d["kind"]), 0) + 1

    diag_rows: List[Dict[str, Any]] = [
        {**_inventory_row(r), "kind": r.get("kind")} for r in regs if r.get("status") != ff.EXACT
    ]
    for d in diags:
        site = d.get("site") or {}
        diag_rows.append({k: v for k, v in {
            "framework": d.get("framework"), "language": d.get("language"), "kind": d.get("kind"),
            "status": d.get("status"), "reason": d.get("reason"), "site_file": site.get("file"),
            "site_line": site.get("line"), "registrar": site.get("registrar"), "raw": d.get("raw"),
        }.items() if v is not None})
    diag_rows.sort(key=lambda r: (_status_rank(r.get("status")), str(r.get("framework")), str(r.get("site_file")), _canonical(r)))

    section: Dict[str, Any] = {
        "schema_version": SECTION_SCHEMA,
        "languages_present": sorted(artifacts),
        "summary": {
            "detections_total": len(dets),
            "detections_by_status": {s: sum(1 for d in dets if d.get("status") == s) for s in ff.DETECTION_STATUSES},
            "frameworks_detected": sorted({str(d.get("framework")) for d in dets}),
            "registrations_total": len(regs),
            "registrations_by_status": {s: sum(1 for r in regs if r.get("status") == s) for s in ff.TARGET_STATUSES},
            "registrations_by_kind": dict(sorted(by_kind.items())),
            "registrations_by_framework": dict(sorted(by_framework.items())),
            "relations_total": len(rels),
            "diagnostics_total": len(diag_rows),
            "registrar_unproven_total": sum(1 for d in diags if d.get("reason") == "registrar_unproven"),
            **({"declarations_by_kind": dict(sorted(decl_counts.items()))} if decl_counts else {}),
            **({"cross_runtime_calls_by_status": dict((crossruntime.get("summary") or {}).get("calls_by_status") or {})}
               if crossruntime else {}),
        },
        **_bounded("detections", dets, _CAP_DETECTIONS),
        "inventories": inventories,
        **({"cross_runtime": cross_runtime_section(crossruntime)} if crossruntime else {}),
        **_bounded("relations", rels, _CAP_RELATIONS),
        **_bounded("diagnostics", diag_rows, _CAP_DIAGNOSTICS),
    }
    return section


def framework_entry_rows(artifacts: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """EXACT entry-kind registrations (FP02/FP03/FP04/FP13/FP14) for
    architecture.entry_points (source framework_registration)."""
    out: List[Dict[str, Any]] = []
    for r in _all(artifacts, "registrations"):
        if r.get("status") != ff.EXACT or r.get("kind") not in ff.ENTRY_KINDS:
            continue
        sym = str((r.get("target") or {}).get("symbol") or "")
        if not sym:
            continue
        out.append({
            "file": sym.split("#", 1)[0],
            "symbol": sym,
            "kind": r.get("kind"),
            "framework": r.get("framework"),
            "registration": r.get("id"),
        })
    return sorted(out, key=lambda e: (e["file"], e["symbol"], str(e["registration"])))


def framework_analysis_meta(
    artifacts: Mapping[str, Mapping[str, Any]], contract: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """meta.framework_analysis: per framework with facts in this bundle, its
    contract-claimed support level and coverage counts (FW-30)."""
    claims = {}
    if isinstance(contract, Mapping):
        for row in contract.get("frameworks") or ():
            if isinstance(row, Mapping):
                claims[str(row.get("framework"))] = str(row.get("claimed_level"))
    coverage: Dict[str, Dict[str, Any]] = {}
    for lang in sorted(artifacts):
        for fw, cov in (artifacts[lang].get("coverage") or {}).items():
            slot = coverage.setdefault(fw, {
                "languages": [], "detections": {s: 0 for s in ff.DETECTION_STATUSES},
                "registrations": {s: 0 for s in ff.TARGET_STATUSES}, "relations": 0,
                "registrar_unproven": 0, "vendored_copies": 0,
            })
            slot["languages"].append(lang)
            for s, n in (cov.get("detections") or {}).items():
                slot["detections"][s] = slot["detections"].get(s, 0) + int(n)
            for s, n in (cov.get("registrations") or {}).items():
                slot["registrations"][s] = slot["registrations"].get(s, 0) + int(n)
            for k in ("relations", "registrar_unproven", "vendored_copies"):
                slot[k] += int(cov.get(k) or 0)
    frameworks = {
        fw: {**coverage[fw], "support_level": claims.get(fw, "NONE")} for fw in sorted(coverage)
    }
    out: Dict[str, Any] = {
        "facts_schema": ff.SCHEMA_VERSION,
        "languages_with_facts": sorted(artifacts),
        "frameworks": frameworks,
    }
    if isinstance(contract, Mapping):
        levels: Dict[str, int] = {}
        for lvl in claims.values():
            levels[lvl] = levels.get(lvl, 0) + 1
        out["support_contract"] = {
            "schema": contract.get("schema"),
            "frameworks_total": len(claims),
            "claimed_levels": dict(sorted(levels.items())),
        }
    return out
