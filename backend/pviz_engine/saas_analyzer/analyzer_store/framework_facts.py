# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/framework_facts.py
"""
Framework facts store contract (`framework_facts@v1`, FW-01, campaign
PVIZ-FRAMEWORK-20261020 pass F01).

Framework-created runtime wiring (a route handler, a runtime entry, a
callback registration) is NOT a language call and NOT a file dependency, so it
never becomes a `call_graph.edges` row or a file-level `edges` row (SCCs,
hubs and zones consume every file edge kind). It is published here instead,
one `framework_facts_<language>.json` per language run, with four record
types:

  detections     framework present in a scope (manifest + import evidence)
  registrations  one record per registration site / declaration
  relations      framework wiring between EXACT identities only
  declarations   framework-declared structure (unused by F01 adapters)

plus `diagnostics` (registrar_unproven and vendored-copy rows, which no
consumer reads as evidence) and per-framework `coverage` counts.

Exactness (FRAMEWORK_SEMANTIC_MODEL.md sec. 4) is three independent fields:
  site.registrar_status   only EXACT registrars produce registrations; an
                          unproven name match is a `registrar_unproven`
                          diagnostics row and a coverage count
  target.status           EXACT | AMBIGUOUS | UNRESOLVED | EXTERNAL (target
                          ids are the call-graph ids of the language's own
                          resolver, never a bare-name join)
  attribute statuses      EXACT | PARTIAL | UNRESOLVED (route path, ...)

Every list is canonically sorted and the bytes are deterministic across
PYTHONHASHSEED values (no sets are serialized, no line numbers in ids).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SCHEMA_VERSION = "framework_facts@v1"
ARTIFACT_PREFIX = "framework_facts_"

EXACT = "EXACT"
AMBIGUOUS = "AMBIGUOUS"
UNRESOLVED = "UNRESOLVED"
EXTERNAL = "EXTERNAL"
PARTIAL = "PARTIAL"

TARGET_STATUSES = (EXACT, AMBIGUOUS, UNRESOLVED, EXTERNAL)
DETECTION_STATUSES = (EXACT, AMBIGUOUS)
ATTRIBUTE_STATUSES = (EXACT, PARTIAL, UNRESOLVED)

# Normalized kinds (FRAMEWORK_SEMANTIC_MODEL.md sec. 3).
REGISTRATION_KINDS = (
    "RUNTIME_ENTRY",       # FP02
    "ROUTE_HANDLER",       # FP03
    "FILE_ROUTE",          # FP04
    "ROUTE_SCOPE",         # FP05
    "MIDDLEWARE",          # FP06
    "LIFECYCLE_HOOK",      # FP07
    "DI_PROVIDER",         # FP08
    "EVENT_SUBSCRIBER",    # FP11
    "SCHEDULED_ENTRY",     # FP12
    "COMMAND_ENTRY",       # FP13
    "RPC_IMPLEMENTATION",  # FP14
    "ECS_SYSTEM",          # FP19
)
RELATION_KINDS = (
    "REGISTERS",
    "MIDDLEWARE_BEFORE", "MIDDLEWARE_AFTER", "MIDDLEWARE_WRAPS",
    "FRAMEWORK_LIFECYCLE", "DI_PROVIDES", "DI_INJECTS", "COMPONENT_USES",
    "EVENT_PUBLISHES", "RPC_IMPLEMENTS", "ORM_RELATION", "GENERATED_BINDING",
    "CROSS_RUNTIME_CALL", "ECS_ACCESS",
    # pass F09 (FW-29): data-access call -> ORM entity (Prisma client delegates)
    "ORM_ACCESS",
)
MECHANISMS = (
    "imperative_call", "annotation", "decorator", "attribute_macro", "dsl_call",
    "file_convention", "config_file", "idl", "generated", "type_contract",
    "language_convention",
)
TARGET_KINDS = ("callable", "type", "file", "module", "member", "scope")
# A ROUTE_SCOPE (FW-11, pass F02) whose target is the framework scope object
# the site creates (a group / sub-router / route builder) names itself:
# `target.symbol` is SCOPE_SELF until `finalize_registrations` replaces it
# with the record's own id. Scope targets never produce REGISTERS relations
# or framework roles (nothing of the application is registered).
SCOPE_SELF = "<scope:self>"

# Kinds whose EXACT target is invoked by a runtime/framework rather than by a
# statically observed call (FP02-FP04, FP06-FP08, FP11-FP14, FP19): these
# feed the dead-code liveness projection (FW-03).
RUNTIME_INVOKED_KINDS = frozenset({
    "RUNTIME_ENTRY", "ROUTE_HANDLER", "FILE_ROUTE", "MIDDLEWARE", "LIFECYCLE_HOOK",
    "DI_PROVIDER", "EVENT_SUBSCRIBER", "SCHEDULED_ENTRY", "COMMAND_ENTRY",
    "RPC_IMPLEMENTATION", "ECS_SYSTEM",
})
# Kinds that are application entry points (architecture.entry_points).
ENTRY_KINDS = frozenset({"RUNTIME_ENTRY", "ROUTE_HANDLER", "FILE_ROUTE", "COMMAND_ENTRY", "RPC_IMPLEMENTATION"})

# Liveness projection of a registration (FW-03 / FW-04):
#   framework_registration  the generic projection credits the EXACT target
#                           (suppression_class framework_registration) and
#                           AMBIGUOUS candidates (possible credit)
#   legacy_leaf             a reference adapter whose liveness is ALREADY the
#                           pre-F01 leaf view (Python decorator leaves, Rails
#                           rails_dsl raw_metadata); the generic projection
#                           does not re-credit it, so dead code is unchanged
#   none                    not runtime-invoked (scopes, relations only)
LIVENESS_PROJECTIONS = ("framework_registration", "legacy_leaf", "none")

# UNRESOLVED / registrar diagnostics reason vocabulary (closed).
UNRESOLVED_REASONS = (
    "dynamic_expression", "parameter_value", "string_target_unmatched",
    "string_target_ambiguous", "unsupported_form", "external_unknown",
    "registrar_unproven", "vendored_copy",
)

_CONFIDENCE = {EXACT: 0.95, AMBIGUOUS: 0.5, UNRESOLVED: 0.0, EXTERNAL: 0.0}


def confidence_for(target_status: str, attribute_statuses: Iterable[str] = ()) -> float:
    """The single confidence rule table (model sec. 4): EXACT 0.95, EXACT
    with a PARTIAL attribute 0.8, AMBIGUOUS 0.5, UNRESOLVED/EXTERNAL 0.0."""
    if target_status == EXACT and any(s == PARTIAL for s in attribute_statuses):
        return 0.8
    return _CONFIDENCE.get(target_status, 0.0)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def registration_id(framework: str, kind: str, anchor: str, registrar_leaf: str, ordinal: int) -> str:
    """`fw:<framework>:<kind>:<site caller symbol or declaration id>:<registrar
    leaf>#<ordinal>` -- durable (no line numbers); the ordinal counts sites
    of the same registrar leaf within that anchor in source order."""
    return f"fw:{framework}:{kind}:{anchor}:{registrar_leaf}#{ordinal}"


def make_detection(
    *,
    framework: str,
    family: str,
    language: str,
    scope: str,
    status: str,
    evidence: Sequence[Mapping[str, Any]],
    version: Optional[str] = None,
    version_spec: Optional[str] = None,
) -> Dict[str, Any]:
    if status not in DETECTION_STATUSES:
        raise ValueError(f"detection status {status!r}")
    rec: Dict[str, Any] = {
        "framework": framework,
        "family": family,
        "language": language,
        "scope": scope or ".",
        "status": status,
        "evidence": sorted((dict(e) for e in evidence), key=_canonical),
    }
    if version:
        rec["version"] = version
    if version_spec:
        rec["version_spec"] = version_spec
    return rec


def make_registration(
    *,
    framework: str,
    language: str,
    kind: str,
    mechanism: str,
    site: Mapping[str, Any],
    target: Mapping[str, Any],
    adapter: str,
    rule: str,
    inputs: Sequence[str],
    attributes: Optional[Mapping[str, Any]] = None,
    registrar_leaf: Optional[str] = None,
    liveness: Optional[str] = None,
    scope_chain: Sequence[str] = (),
    order: Optional[int] = None,
    order_status: Optional[str] = None,
) -> Dict[str, Any]:
    """One Registration record (model sec. 2.2) without its id; ids are
    assigned by `finalize_registrations` once every site of the anchor is
    known (ordinal in source order)."""
    if kind not in REGISTRATION_KINDS:
        raise ValueError(f"registration kind {kind!r}")
    if mechanism not in MECHANISMS:
        raise ValueError(f"mechanism {mechanism!r}")
    status = str(target.get("status") or "")
    if status not in TARGET_STATUSES:
        raise ValueError(f"target status {status!r}")
    if str(site.get("registrar_status") or EXACT) != EXACT:
        raise ValueError("only EXACT registrars produce registrations (use registrar_unproven diagnostics)")
    tgt = {k: v for k, v in dict(target).items() if v not in (None, "", [])}
    if status == EXACT and not tgt.get("symbol"):
        raise ValueError("EXACT target needs a symbol")
    if status != EXACT:
        tgt.pop("symbol", None)
    if status == AMBIGUOUS:
        cands = sorted({str(c) for c in target.get("candidates") or ()})
        if len(cands) < 2:
            raise ValueError("AMBIGUOUS target needs >= 2 candidates")
        tgt["candidates"] = cands
    tgt.setdefault("target_kind", "callable")
    if tgt["target_kind"] not in TARGET_KINDS:
        raise ValueError(f"target_kind {tgt['target_kind']!r}")
    if status == UNRESOLVED and tgt.get("reason") not in UNRESOLVED_REASONS:
        raise ValueError(f"UNRESOLVED reason {tgt.get('reason')!r}")
    attrs = dict(attributes or {})
    attr_statuses: List[str] = []
    for value in attrs.values():
        if isinstance(value, Mapping):
            attr_statuses.extend(str(v) for k, v in value.items() if k.endswith("_status"))
    if liveness is None:
        liveness = "framework_registration" if kind in RUNTIME_INVOKED_KINDS else "none"
    if liveness not in LIVENESS_PROJECTIONS:
        raise ValueError(f"liveness {liveness!r}")
    s = {k: v for k, v in dict(site).items() if v not in (None, "")}
    s["registrar_status"] = EXACT
    rec: Dict[str, Any] = {
        "framework": framework,
        "language": language,
        "kind": kind,
        "mechanism": mechanism,
        "site": s,
        "target": tgt,
        "status": status,
        "attributes": attrs,
        "scope_chain": list(scope_chain),
        "liveness": liveness,
        "provenance": {"adapter": adapter, "rule": rule, "inputs": sorted(set(inputs))},
        "confidence": confidence_for(status, attr_statuses),
        "_registrar_leaf": registrar_leaf or str(s.get("registrar") or kind).rsplit(".", 1)[-1].rsplit("#", 1)[-1],
    }
    if order is not None:
        rec["order"] = order
        rec["order_status"] = order_status or EXACT
    return rec


def registrar_unproven_row(
    *,
    framework: str,
    language: str,
    kind: str,
    site: Mapping[str, Any],
    raw: str,
    rule: str,
) -> Dict[str, Any]:
    """Diagnostics row for a registrar-shaped construct whose registrar
    identity is NOT proven (a same-named method on a non-framework object,
    a leaf decorator with no framework import). Never read as evidence."""
    return {
        "framework": framework,
        "language": language,
        "kind": kind,
        "status": UNRESOLVED,
        "reason": "registrar_unproven",
        "site": {k: v for k, v in dict(site).items() if v not in (None, "")},
        "raw": raw,
        "rule": rule,
    }


def _site_sort_key(rec: Mapping[str, Any]) -> Tuple[Any, ...]:
    site = rec.get("site") or {}
    line = site.get("line")
    return (
        str(site.get("file") or ""),
        line if isinstance(line, int) else -1,
        int(site.get("col") or 0) if isinstance(site.get("col"), int) else 0,
        str(rec.get("framework") or ""),
        str(rec.get("kind") or ""),
        _canonical(rec.get("target")),
        _canonical(rec.get("attributes")),
    )


def finalize_registrations(regs: Iterable[Dict[str, Any]],
                           ref_map_out: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Assign durable ids (ordinal per (framework, kind, anchor, registrar
    leaf) in source order), drop exact duplicates, sort canonically.
    `ref_map_out` (pass F03) receives the `_ref` token -> final id map so
    relations built before ids exist can name their registration (`via`)."""
    ordered = sorted(regs, key=_site_sort_key)
    counters: Dict[Tuple[str, str, str, str], int] = {}
    out: Dict[str, Dict[str, Any]] = {}
    seen: set = set()
    for rec in ordered:
        rec = dict(rec)
        leaf = str(rec.pop("_registrar_leaf", "") or rec.get("kind"))
        payload_key = _canonical({k: v for k, v in rec.items() if k != "id"})
        if payload_key in seen:
            continue
        seen.add(payload_key)
        site = rec.get("site") or {}
        anchor = str(site.get("caller_symbol") or (rec.get("target") or {}).get("symbol") or site.get("file") or "")
        key = (str(rec["framework"]), str(rec["kind"]), anchor, leaf)
        counters[key] = counters.get(key, 0) + 1
        rec["id"] = registration_id(rec["framework"], rec["kind"], anchor, leaf, counters[key])
        tgt = rec.get("target") or {}
        if tgt.get("symbol") == SCOPE_SELF:
            rec["target"] = dict(tgt, symbol=rec["id"])
        out[rec["id"]] = rec
    # FW-11 (pass F02): a record may name another record of the same
    # artifact before ids exist through a `_ref` token (scope chains); the
    # tokens are replaced by the final ids (an unknown token is dropped).
    refs = {str(r.pop("_ref")): k for k, r in out.items() if r.get("_ref")}
    if ref_map_out is not None:
        ref_map_out.update(refs)
    for r in out.values():
        r.pop("_ref", None)
        if r.get("scope_chain"):
            r["scope_chain"] = [refs.get(str(t), str(t)) for t in r["scope_chain"]
                                if not str(t).startswith("<ref:") or str(t) in refs]
    return [out[k] for k in sorted(out)]


def registers_relations(registrations: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """REGISTERS relations, derived 1:1 from EXACT registrations (model sec.
    5). src is the registering site's caller when it differs from the target
    (imperative / DSL registration), else the registration id itself
    (declarative and convention registrations name their target directly)."""
    out: List[Dict[str, Any]] = []
    for reg in registrations:
        if reg.get("status") != EXACT or (reg.get("target") or {}).get("target_kind") == "scope":
            continue
        target = str((reg.get("target") or {}).get("symbol") or "")
        caller = str((reg.get("site") or {}).get("caller_symbol") or "")
        src = caller if caller and caller != target else str(reg["id"])
        out.append({
            "kind": "REGISTERS",
            "src": src,
            "dst": target,
            "status": EXACT,
            "via": reg["id"],
            "framework": reg["framework"],
            "language": reg["language"],
        })
    return sorted(out, key=lambda r: (r["src"], r["dst"], r["via"]))


def _coverage(
    detections: Sequence[Mapping[str, Any]],
    registrations: Sequence[Mapping[str, Any]],
    relations: Sequence[Mapping[str, Any]],
    declarations: Sequence[Mapping[str, Any]],
    diagnostics: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    by_fw: Dict[str, Dict[str, Any]] = {}

    def slot(fw: str) -> Dict[str, Any]:
        return by_fw.setdefault(fw, {
            "detections": {s: 0 for s in DETECTION_STATUSES},
            "registrations": {s: 0 for s in TARGET_STATUSES},
            "relations": 0,
            "declarations": 0,
            "registrar_unproven": 0,
            "vendored_copies": 0,
        })

    for d in detections:
        slot(str(d["framework"]))["detections"][d["status"]] += 1
    for r in registrations:
        slot(str(r["framework"]))["registrations"][r["status"]] += 1
    for r in relations:
        slot(str(r["framework"]))["relations"] += 1
    for r in declarations:
        slot(str(r["framework"]))["declarations"] += 1
    for r in diagnostics:
        reason = r.get("reason")
        if reason == "registrar_unproven":
            slot(str(r["framework"]))["registrar_unproven"] += 1
        elif reason == "vendored_copy":
            slot(str(r["framework"]))["vendored_copies"] += 1
    return {fw: by_fw[fw] for fw in sorted(by_fw)}


def build_artifact(
    *,
    language: str,
    detections: Iterable[Mapping[str, Any]] = (),
    registrations: Iterable[Dict[str, Any]] = (),
    declarations: Iterable[Mapping[str, Any]] = (),
    diagnostics: Iterable[Mapping[str, Any]] = (),
    extra_relations: Iterable[Mapping[str, Any]] = (),
    client_sites: Iterable[Mapping[str, Any]] = (),
    config_reads: Iterable[Mapping[str, Any]] = (),
) -> Dict[str, Any]:
    """The canonical `framework_facts_<language>.json` payload.

    Phase 7: `config_reads` (reads of environment variables with a literal name,
    analyzer/framework/config_reads.py) are published only when the run has any.

    Pass F07 (FW-27): `client_sites` (cross-runtime client calls: HTTP
    clients, Tauri invoke, Electron IPC, tRPC / gRPC clients, server-function
    and wasm-export calls) are published under `client_sites` only when the
    run has any, so artifacts of runs without client sites keep their bytes;
    the cross-runtime join happens after every language
    (analyzer/framework/crossruntime.py, `framework_crossruntime.json`)."""
    dets = sorted((dict(d) for d in detections), key=lambda d: (d["framework"], d["scope"], d["language"], _canonical(d)))
    refs: Dict[str, str] = {}
    regs = finalize_registrations(registrations, refs)
    rels = registers_relations(regs)
    for rel in extra_relations:
        if rel.get("status") != EXACT:
            raise ValueError("relations are emitted only between EXACT endpoints")
        if rel.get("kind") not in RELATION_KINDS:
            raise ValueError(f"relation kind {rel.get('kind')!r}")
        rel = dict(rel)
        # pass F03: a relation may name its registration by `_ref` token
        if str(rel.get("via") or "").startswith("<ref:"):
            if str(rel["via"]) in refs:
                rel["via"] = refs[str(rel["via"])]
            else:
                rel.pop("via")
        # pass F05 (FW-22/23/24): ordering / lifecycle / event relations may
        # name registrations as endpoints; an unknown token drops the relation
        if any(str(rel.get(k) or "").startswith("<ref:") and str(rel[k]) not in refs for k in ("src", "dst")):
            continue
        for k in ("src", "dst"):
            if str(rel.get(k) or "").startswith("<ref:"):
                rel[k] = refs[str(rel[k])]
        if isinstance(rel.get("attributes"), Mapping):
            rel["attributes"] = dict(rel["attributes"])
            _fix_refs(rel["attributes"], refs)
        rels.append(rel)
    rels = sorted(rels, key=lambda r: (r["kind"], r["src"], r["dst"], str(r.get("via") or "")))
    # pass F05: `<ref:..>` tokens inside registration attributes (middleware
    # chains / scopes, event subscriber lists) -> final ids
    _resolve_attribute_refs(regs, refs)
    decls = sorted((dict(d) for d in declarations), key=_canonical)
    diags = sorted((dict(d) for d in diagnostics), key=lambda r: (_site_sort_key(r), _canonical(r)))
    payload = {
        "schema_version": SCHEMA_VERSION,
        "language": language,
        "detections": dets,
        "registrations": regs,
        "relations": rels,
        "declarations": decls,
        "diagnostics": diags,
        "coverage": _coverage(dets, regs, rels, decls, diags),
    }
    clients: Dict[str, Dict[str, Any]] = {}
    for c in client_sites:
        c = dict(c)
        clients.setdefault(_canonical(c), c)
    if clients:
        payload["client_sites"] = sorted(clients.values(), key=lambda r: (_site_sort_key(r), _canonical(r)))
    from analyzer.framework.config_reads import finalize as _finalize_config_reads

    reads = _finalize_config_reads(config_reads)
    if reads:
        payload["config_reads"] = reads
    return payload


_ATTRIBUTE_REF_KEYS = ("middleware", "via_stack", "scope", "subscriber", "publisher")


def _fix_refs(row: Dict[str, Any], refs: Mapping[str, str]) -> None:
    for k in _ATTRIBUTE_REF_KEYS:
        v = row.get(k)
        if isinstance(v, str) and v.startswith("<ref:"):
            if v in refs:
                row[k] = refs[v]
            else:
                row.pop(k)
        elif isinstance(v, list) and any(isinstance(x, str) and x.startswith("<ref:") for x in v):
            row[k] = sorted({refs[x] if isinstance(x, str) and x.startswith("<ref:") else x for x in v
                             if not (isinstance(x, str) and x.startswith("<ref:")) or x in refs})


def _resolve_attribute_refs(regs: Sequence[Dict[str, Any]], refs: Mapping[str, str]) -> None:
    """Pass F05: registration attributes may name other records of the same
    artifact by `_ref` token (an effective middleware chain entry names its
    MIDDLEWARE registration; a middleware names the ROUTE_SCOPE it is
    registered on). Tokens become final ids; an unknown token is dropped."""
    def fix(row: Dict[str, Any]) -> None:
        _fix_refs(row, refs)

    for reg in regs:
        attrs = reg.get("attributes") or {}
        for row in attrs.get("middleware_chain") or ():
            if isinstance(row, dict):
                fix(row)
        for key in ("middleware", "event", "command"):
            if isinstance(attrs.get(key), dict):
                fix(attrs[key])


def canonical_bytes(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload, sort_keys=True, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


# Declaration kinds (model sec. 2.4). Pass F03 (FW-17/FW-18): every DI
# injection point is a lossless DI_INJECTION_POINT declaration carrying its
# resolution (EXACT provider / AMBIGUOUS candidates / UNRESOLVED / EXTERNAL);
# only EXACT ones also become DI_INJECTS relations.
DECLARATION_KINDS = ("DI_INJECTION_POINT", "ORM_ENTITY", "IDL_SERVICE", "COMPONENT",
                     # pass F06 (FW-25 / FW-26): generated files (generator
                     # header + link status), MyBatis mapped statements
                     "GENERATED_FILE", "MAPPED_STATEMENT",
                     # pass F08 (FW-28): Bevy ECS component / resource /
                     # event / bundle / states types (FP19 access targets)
                     "ECS_COMPONENT")


# Store file-name spelling per record language (mirrors call_graph_ts_js.json).
_FILE_LANGUAGE = {"typescript_javascript": "ts_js"}
FACT_LANGUAGES = ("go", "java", "kotlin", "python", "ruby", "rust", "typescript_javascript")


def artifact_file_name(language: str) -> str:
    return f"{ARTIFACT_PREFIX}{_FILE_LANGUAGE.get(language, language)}.json"


def write_artifact(artifact_dir: Path, payload: Mapping[str, Any]) -> Path:
    path = Path(artifact_dir) / artifact_file_name(str(payload["language"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(canonical_bytes(payload))
    tmp.replace(path)
    return path


# ---------------------------------------------------------------------------
# Consumers
# ---------------------------------------------------------------------------

def iter_registrations(artifacts: Optional[Mapping[str, Any]]) -> Iterable[Mapping[str, Any]]:
    for lang in sorted(artifacts or {}):
        payload = (artifacts or {}).get(lang)
        if not isinstance(payload, Mapping):
            continue
        for reg in payload.get("registrations") or ():
            if isinstance(reg, Mapping):
                yield reg


class FrameworkLiveness:
    """Framework liveness index (FW-03): exact symbol id -> registrations,
    consumed by dead_code's function loop AND method loop.

      exact[sid]     EXACT, runtime-invoked, liveness framework_registration
                     -> RUNTIME_HOOK, suppression_class framework_registration
      possible[sid]  AMBIGUOUS candidates -> possible-framework-registration-
                     target credit (the PVIZ-101 possible-callee policy)
      unresolved_by_file[file] UNRESOLVED registrations whose site is in
                     that file -> no credit, module annotation only

    Keys are call-graph symbol ids; there is no bare-name lookup."""

    def __init__(self, artifacts: Optional[Mapping[str, Any]] = None) -> None:
        self.exact: Dict[str, List[Mapping[str, Any]]] = {}
        self.possible: Dict[str, List[Mapping[str, Any]]] = {}
        self.unresolved_by_file: Dict[str, int] = {}
        for reg in iter_registrations(artifacts):
            if reg.get("liveness") != "framework_registration" or reg.get("kind") not in RUNTIME_INVOKED_KINDS:
                continue
            target = reg.get("target") or {}
            status = reg.get("status")
            if status == EXACT and target.get("symbol"):
                self.exact.setdefault(str(target["symbol"]), []).append(reg)
            elif status == AMBIGUOUS:
                for cand in target.get("candidates") or ():
                    self.possible.setdefault(str(cand), []).append(reg)
            elif status == UNRESOLVED:
                f = str((reg.get("site") or {}).get("file") or "")
                if f:
                    self.unresolved_by_file[f] = self.unresolved_by_file.get(f, 0) + 1

    def __bool__(self) -> bool:
        return bool(self.exact or self.possible or self.unresolved_by_file)

    def entry_files(self) -> List[str]:
        """Files holding an EXACT RUNTIME_ENTRY target (a FILE target is
        the file itself): reachability roots for module deadness. Pass F04
        (FW-19): an EXACT FILE_ROUTE also roots its route file (the site:
        the framework loads it by convention) and its target's file."""
        out = set()
        for sid, regs in self.exact.items():
            if any(r.get("kind") == "RUNTIME_ENTRY" for r in regs):
                out.add(sid.split("#", 1)[0])
            for r in regs:
                if r.get("kind") == "FILE_ROUTE":
                    out.add(sid.split("#", 1)[0])
                    site_file = str((r.get("site") or {}).get("file") or "")
                    if site_file:
                        out.add(site_file)
        return sorted(out)

    def exact_reason(self, symbol_ids: Iterable[str]) -> Optional[str]:
        for sid in symbol_ids:
            regs = self.exact.get(sid)
            if regs:
                reg = sorted(regs, key=lambda r: str(r.get("id")))[0]
                return (
                    f"framework registration {reg.get('id')} ({reg.get('framework')} "
                    f"{reg.get('kind')}, {reg.get('mechanism')}) - invoked by the framework/runtime, "
                    "not by a statically observed call"
                )
        return None

    def possible_reason(self, symbol_ids: Iterable[str]) -> Optional[str]:
        for sid in symbol_ids:
            regs = self.possible.get(sid)
            if regs:
                reg = sorted(regs, key=lambda r: str(r.get("id")))[0]
                return (
                    f"possible-framework-registration-target: AMBIGUOUS registration {reg.get('id')} "
                    "may bind this exact declaration but its target is not proven"
                )
        return None


def framework_roles_index(artifacts: Optional[Mapping[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """symbol id -> sorted framework roles (method_symbols `framework_roles`,
    slicer symbol-detail). EXACT targets only."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for reg in iter_registrations(artifacts):
        if reg.get("status") != EXACT or (reg.get("target") or {}).get("target_kind") == "scope":
            continue
        sid = str((reg.get("target") or {}).get("symbol") or "")
        if not sid:
            continue
        role: Dict[str, Any] = {
            "language": reg.get("language"),
            "framework": reg.get("framework"),
            "kind": reg.get("kind"),
            "registration": reg.get("id"),
        }
        route = (reg.get("attributes") or {}).get("route")
        if isinstance(route, Mapping) and route.get("join"):
            role["route"] = route.get("join")
        entry = (reg.get("attributes") or {}).get("entry")
        if isinstance(entry, Mapping) and entry.get("entry_kind"):
            role["entry_kind"] = entry.get("entry_kind")
        out.setdefault(sid, {})[str(reg.get("id"))] = role
    return {sid: [roles[k] for k in sorted(roles)] for sid, roles in sorted(out.items())}
