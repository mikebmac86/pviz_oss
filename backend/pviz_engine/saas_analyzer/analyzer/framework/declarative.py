# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/declarative.py
"""
Declarative registration + dependency-injection engines (campaign
PVIZ-FRAMEWORK-20261020, pass F03; FRAMEWORK_SEMANTIC_MODEL.md sec. 7
`declarative_registration`, `route_compose`, `di_resolution`).

Language adapters (jvm_declarative, ts_declarative, rust_declarative and the
Go Fx/Wire section of go_adapter) translate their parse facts into the
normalized inputs below; nothing here is framework-specific.

Declarative routes (FW-16)
  A `DeclScope` is a declaration-level prefix (Spring class
  `@RequestMapping`, JAX-RS class `@Path`, Micronaut / NestJS
  `@Controller`, poem-openapi `#[OpenApi(prefix_path)]`). It becomes one
  ROUTE_SCOPE registration per prefix whose target is the owner TYPE
  (target_kind type, liveness none). A `DeclRoute` is one annotated /
  decorated / attributed handler declaration: methods (verb leaf or
  `method=` member; "*" when the mapping names none), local paths and its
  exact call-graph id. Route keys are the cartesian product scope prefix x
  local path x method, composed with the imperative engine's `join_path` /
  `route_join` (so declarative and imperative keys share one syntax). A
  path from a non-literal member renders `{?}` (PARTIAL); a scope whose
  prefix is unknown contributes `{?}` and makes the key PARTIAL.

Dependency injection (FW-17 / FW-18)
  `Provider` = one DI binding that produces values of `provided` type keys
  (a stereotype class provides itself and its internal supertypes, a
  `@Bean` / `@Provides` / factory provides its produced type). It becomes a
  DI_PROVIDER registration (runtime-invoked: the container instantiates /
  calls it) plus one DI_PROVIDES relation per EXACT internal type id.
  `Injection` = one injection point (constructor / method parameter,
  field, setter, `inject(T)`). Resolution happens in ONE container scope
  (the detection scope of the language run) by (type key, qualifier):

    exactly one provider                    -> EXACT  (DI_INJECTS relation)
    several, exactly one marked primary and
      no qualifier at the injection point   -> EXACT  (reason di_primary)
    several                                 -> AMBIGUOUS (candidates)
    none, the type is external              -> EXTERNAL (external_type)
    none                                    -> UNRESOLVED (no_provider /
                                               unsupported_form)

  Every injection point is a lossless DI_INJECTION_POINT declaration with
  its resolution; only EXACT ones also become DI_INJECTS relations (model
  sec. 2.3: relations only between EXACT endpoints). Injection is never a
  call and never a REGISTERS relation: the only call-graph effect is the
  injected-receiver typing applied by the language adapters
  (`<lang>_di_injected_receiver_call`, model sec. 1 rule 1).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.imperative import DYN, join_path, route_join
from analyzer_store import framework_facts as ff

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE")


# ---------------------------------------------------------------------------
# Declarative routes
# ---------------------------------------------------------------------------

@dataclass
class DeclScope:
    framework: str
    language: str
    mechanism: str
    file: str
    line: Optional[int]
    symbol: str                                   # owner type id (call-graph identity)
    registrar: str                                # proven annotation / decorator / attribute identity
    prefixes: List[Tuple[str, str]]               # [(text, status)]; [] = no prefix
    rule: str
    inputs: Tuple[str, ...]
    adapter: str
    attributes: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DeclRoute:
    framework: str
    language: str
    mechanism: str
    file: str
    line: Optional[int]
    target: Dict[str, Any]                        # {status, symbol|candidates|reason, target_kind?}
    registrar: str
    methods: Tuple[str, ...]                      # ("GET",) / ("*",) / (DYN,)
    paths: List[Tuple[str, str]]                  # local paths [(text, status)]; [("", EXACT)] = none
    rule: str
    inputs: Tuple[str, ...]
    adapter: str
    scope: Optional[DeclScope] = None
    scope_unknown: Optional[str] = None           # reason the enclosing mount prefix is unknown
    outer: Optional[Tuple[Tuple[str, ...], bool, Tuple[str, ...]]] = None  # (prefix pieces, exact, scope refs) from an imperative mount
    caller_symbol: Optional[str] = None           # declaration id (defaults to the target symbol)
    extra: Dict[str, Any] = field(default_factory=dict)
    # FW-22 (pass F05): middleware scope keys of this route, outermost first
    # (`global:<fw>:<scope>`, `decl:<owner type>`, `method:<handler>`)
    mw_levels: Optional[List[str]] = None


def registrar_leaf(registrar: str) -> str:
    """Leaf of a registrar identity for registration ids: `a.b.GetMapping`,
    `actix_web::get`, `@nestjs/common:Get` -> GetMapping / get / Get."""
    return re.split(r"::|[.:/]", registrar)[-1] or registrar


def _scope_ref(scope: DeclScope, i: int) -> str:
    return f"<ref:decl:{scope.framework}:{scope.symbol}:{scope.registrar}:{i}>"


def compose_declared(routes: Sequence[DeclRoute]) -> List[Dict[str, Any]]:
    """ROUTE_SCOPE + ROUTE_HANDLER registrations of declarative routes."""
    regs: List[Dict[str, Any]] = []
    scopes_done: set = set()
    for r in routes:
        sc = r.scope
        prefixes: List[Tuple[Optional[str], str, Optional[str]]] = [(None, ff.EXACT, None)]
        if sc is not None and sc.prefixes:
            prefixes = [(t, st, _scope_ref(sc, i)) for i, (t, st) in enumerate(sc.prefixes)]
            key = (sc.framework, sc.symbol, sc.registrar)
            if key not in scopes_done:
                scopes_done.add(key)
                for i, (t, st) in enumerate(sc.prefixes):
                    rec = ff.make_registration(
                        framework=sc.framework, language=sc.language, kind="ROUTE_SCOPE", mechanism=sc.mechanism,
                        site={"file": sc.file, "line": sc.line, "caller_symbol": sc.symbol, "registrar": sc.registrar},
                        target={"status": ff.EXACT, "symbol": sc.symbol, "target_kind": "type"},
                        adapter=sc.adapter, rule=sc.rule, inputs=sc.inputs,
                        attributes={"scope": dict({"prefix": t, "prefix_status": st}, **sc.attributes)},
                        registrar_leaf=registrar_leaf(sc.registrar), liveness="none",
                    )
                    rec["_ref"] = _scope_ref(sc, i)
                    regs.append(rec)
        for ptext, pst, pref in prefixes:
            for ltext, lst in (r.paths or [("", ff.EXACT)]):
                for method in (r.methods or ("*",)):
                    pieces: List[str] = []
                    exact = True
                    chain: List[str] = []
                    if r.outer is not None:
                        pieces.extend(r.outer[0])
                        exact = exact and r.outer[1]
                        chain.extend(r.outer[2])
                    elif r.scope_unknown:
                        pieces.append(DYN)
                        exact = False
                    if ptext:
                        pieces.append(ptext)
                    exact = exact and pst == ff.EXACT
                    if pref:
                        chain.append(pref)
                    if lst == ff.UNRESOLVED:
                        full, full_status = None, ff.UNRESOLVED
                    else:
                        full = join_path(*(pieces + ([ltext] if ltext else [])))
                        full_status = ff.EXACT if (exact and lst == ff.EXACT) else ff.PARTIAL
                    route: Dict[str, Any] = {"protocol": "http", "method": method, "path": full,
                                             "path_status": full_status, "scopes_exact": exact}
                    if ltext:
                        route["local_path"] = ltext
                    if r.scope_unknown:
                        route["mount_status"] = ff.UNRESOLVED
                        route["mount_note"] = r.scope_unknown
                    if full is not None and method != DYN:
                        route["join"] = route_join(method, full, full_status == ff.EXACT)
                    route.update(r.extra.get("route") or {})
                    attrs: Dict[str, Any] = {"route": route}
                    for k, v in r.extra.items():
                        if k != "route":
                            attrs[k] = v
                    caller = r.caller_symbol or str(r.target.get("symbol") or "") or None
                    rec = ff.make_registration(
                        framework=r.framework, language=r.language, kind="ROUTE_HANDLER", mechanism=r.mechanism,
                        site={"file": r.file, "line": r.line, "caller_symbol": caller, "registrar": r.registrar},
                        target=r.target, adapter=r.adapter, rule=r.rule, inputs=r.inputs, attributes=attrs,
                        registrar_leaf=registrar_leaf(r.registrar),
                        scope_chain=chain,
                    )
                    if r.mw_levels:
                        rec["_mwctx"] = {"levels": [[k, None] for k in r.mw_levels], "unknown": False}
                    regs.append(rec)
    return regs


def literal_paths(member: Any) -> List[Tuple[str, str]]:
    """Path texts of an annotation / decorator member value (string,
    constant, array of them, concatenation) -> [(text, status)]."""
    if member is None:
        return []
    if isinstance(member, Mapping):
        kind = member.get("kind")
        if kind == "array":
            out: List[Tuple[str, str]] = []
            for it in member.get("items") or ():
                out.extend(literal_paths(it))
            return out
        if kind in ("string", "const_ref", "str") and member.get("value") is not None and not member.get("partial"):
            return [(str(member["value"]), ff.EXACT)]
        if kind in ("concat", "template") or member.get("partial"):
            v = member.get("value")
            return [(str(v), ff.PARTIAL)] if v is not None else [(DYN, ff.PARTIAL)]
        if kind in ("name", "const", "ident", "member", "dynamic", "other", "call", "field_access"):
            return [(DYN, ff.PARTIAL)]
    if isinstance(member, str):
        return [(member, ff.EXACT)]
    return [(DYN, ff.PARTIAL)]


# ---------------------------------------------------------------------------
# Dependency injection
# ---------------------------------------------------------------------------

@dataclass
class Provider:
    framework: str
    language: str
    mechanism: str
    file: str
    line: Optional[int]
    symbol: str                                   # provider declaration id (class / method / function)
    target_kind: str                              # type | callable | member
    provided: Tuple[str, ...]                     # type keys (internal type ids or `ext:<fq>`)
    provided_status: str                          # EXACT | UNRESOLVED (produced type unknown)
    registrar: str
    rule: str
    inputs: Tuple[str, ...]
    adapter: str
    qualifier: Optional[str] = None
    names: Tuple[str, ...] = ()                   # bean names / tokens
    primary: bool = False
    caller_symbol: Optional[str] = None           # imperative registration site caller (Fx/Wire/Nest module)
    site_line: Optional[int] = None
    site_file: Optional[str] = None
    scope: str = "."
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Injection:
    framework: str
    language: str
    file: str
    line: Optional[int]
    consumer: str                                 # injecting declaration id (ctor / field / method)
    owner: Optional[str]                          # owner type id
    site_kind: str                                # constructor_param | field | setter | method_param | inject_call | provider_param
    type_key: Optional[str]
    type_raw: Optional[str]
    registrar: str
    rule: str
    adapter: str
    qualifier: Optional[str] = None
    name: Optional[str] = None
    index: Optional[int] = None
    scope: str = "."
    member: Optional[str] = None                  # field / property name the value lands in (receiver typing)
    unresolved_reason: Optional[str] = None


@dataclass
class Resolution:
    injection: Injection
    status: str
    provider: Optional[Provider] = None
    candidates: Tuple[str, ...] = ()
    reason: str = ""


def _in_scope(p: Provider, inj: Injection) -> bool:
    if p.scope in (".", "") or inj.scope in (".", ""):
        return True
    return inj.scope == p.scope or inj.scope.startswith(p.scope.rstrip("/") + "/")


def resolve_injections(providers: Sequence[Provider], injections: Sequence[Injection]) -> List[Resolution]:
    by_type: Dict[str, List[Provider]] = {}
    for p in providers:
        for t in p.provided:
            by_type.setdefault(t, []).append(p)
    out: List[Resolution] = []
    for inj in injections:
        if not inj.type_key:
            out.append(Resolution(inj, ff.UNRESOLVED, reason=inj.unresolved_reason or "unsupported_form"))
            continue
        cands = [p for p in by_type.get(inj.type_key, ()) if _in_scope(p, inj)]
        if inj.qualifier is not None:
            cands = [p for p in cands if inj.qualifier == p.qualifier or inj.qualifier in p.names]
        uniq: Dict[str, Provider] = {}
        for p in cands:
            uniq.setdefault(p.symbol, p)
        cands = [uniq[k] for k in sorted(uniq)]
        if len(cands) == 1:
            out.append(Resolution(inj, ff.EXACT, provider=cands[0],
                                  reason="di_single_provider" if inj.qualifier is None else "di_qualified_provider"))
        elif len(cands) >= 2:
            prim = [p for p in cands if p.primary]
            if inj.qualifier is None and len(prim) == 1:
                out.append(Resolution(inj, ff.EXACT, provider=prim[0], reason="di_primary_provider",
                                      candidates=tuple(p.symbol for p in cands)))
            else:
                out.append(Resolution(inj, ff.AMBIGUOUS, candidates=tuple(p.symbol for p in cands),
                                      reason="di_multiple_providers"))
        elif inj.type_key.startswith("ext:"):
            out.append(Resolution(inj, ff.EXTERNAL, reason="external_type"))
        else:
            out.append(Resolution(inj, ff.UNRESOLVED, reason="no_provider"))
    return out


def _provider_ref(p: Provider) -> str:
    return f"<ref:di:{p.framework}:{p.symbol}:{p.registrar}:{p.site_file or p.file}:{p.site_line or p.line}>"


def di_records(
    providers: Sequence[Provider], injections: Sequence[Injection],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Resolution]]:
    """(DI_PROVIDER registrations, DI_PROVIDES + DI_INJECTS relations,
    DI_INJECTION_POINT declarations, resolutions)."""
    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    decls: List[Dict[str, Any]] = []
    seen: set = set()
    for p in providers:
        di: Dict[str, Any] = {"provided_types": sorted(set(p.provided)), "provided_type_status": p.provided_status}
        if p.qualifier is not None:
            di["qualifier"] = p.qualifier
        if p.names:
            di["names"] = sorted(set(p.names))
        if p.primary:
            di["primary"] = True
        di.update(p.extra)
        caller = p.caller_symbol or p.symbol
        rec = ff.make_registration(
            framework=p.framework, language=p.language, kind="DI_PROVIDER", mechanism=p.mechanism,
            site={"file": p.site_file or p.file, "line": p.site_line if p.site_line is not None else p.line,
                  "caller_symbol": caller, "registrar": p.registrar},
            target={"status": ff.EXACT, "symbol": p.symbol, "target_kind": p.target_kind},
            adapter=p.adapter, rule=p.rule, inputs=p.inputs, attributes={"di": di},
            registrar_leaf=registrar_leaf(p.registrar),
        )
        ref = _provider_ref(p)
        if ref in seen:
            continue
        seen.add(ref)
        rec["_ref"] = ref
        regs.append(rec)
        for t in sorted(set(p.provided)):
            if t.startswith("ext:") or "#" not in t:
                continue
            rels.append({"kind": "DI_PROVIDES", "src": p.symbol, "dst": t, "status": ff.EXACT, "via": ref,
                         "framework": p.framework, "language": p.language})
    res = resolve_injections(providers, injections)
    for r in res:
        inj = r.injection
        resolution: Dict[str, Any] = {"status": r.status, "reason": r.reason}
        if r.provider is not None:
            resolution["provider"] = r.provider.symbol
        if r.candidates and r.status == ff.AMBIGUOUS:
            resolution["candidates"] = list(r.candidates)
        attrs: Dict[str, Any] = {"site_kind": inj.site_kind, "type": inj.type_key or inj.type_raw,
                                 "resolution": resolution}
        if inj.type_raw is not None:
            attrs["type_raw"] = inj.type_raw
        for k in ("qualifier", "name", "index", "member", "owner"):
            v = getattr(inj, k)
            if v is not None:
                attrs[k] = v
        decls.append({
            "kind": "DI_INJECTION_POINT", "framework": inj.framework, "language": inj.language,
            "symbol": inj.consumer, "status": r.status, "attributes": attrs,
            "evidence": {"file": inj.file, "line": inj.line, "marker": inj.registrar, "rule": inj.rule,
                         "adapter": inj.adapter},
        })
        if r.status == ff.EXACT and r.provider is not None:
            rel = {"kind": "DI_INJECTS", "src": inj.consumer, "dst": r.provider.symbol, "status": ff.EXACT,
                   "via": _provider_ref(r.provider), "framework": inj.framework, "language": inj.language,
                   "attributes": {"site_kind": inj.site_kind, "type": inj.type_key}}
            if inj.qualifier is not None:
                rel["attributes"]["qualifier"] = inj.qualifier
            if inj.name is not None:
                rel["attributes"]["name"] = inj.name
            rels.append(rel)
    uniq: Dict[str, Dict[str, Any]] = {}
    for rel in rels:
        uniq.setdefault(ff._canonical(rel), rel)
    return regs, [uniq[k] for k in sorted(uniq)], decls, res


def merge_out(acc: Dict[str, List[Any]], part: Mapping[str, Iterable[Any]]) -> None:
    for k, v in part.items():
        acc.setdefault(k, []).extend(list(v or ()))
