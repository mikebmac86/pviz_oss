# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_declarative.py
"""
TS/JS decorator routes + dependency injection (FW-16 / FW-17, campaign
PVIZ-FRAMEWORK-20261020, pass F03): NestJS (`@Controller` + `@Get` ..,
`@Injectable`, `@Module({providers})`, `@Inject(token)`) and Angular
(`@Injectable`, `@Component` / `@Directive` / `@Pipe` / `@NgModule`
`providers`, constructor injection, `inject(T)` field initializers).

Registrar proof: the decorator / `inject` callee is an ESM import binding of
the framework package (`import { Get } from '@nestjs/common'`, namespace
`common.Get`) -- a same-named decorator from any other module (a local
`function Get(..)`, `import { Get } from './my-decorators'`) proves nothing
and is never a route (the legacy `runtime_hook_policy` leaf table still
credits it as before; it stays the fallback). Facts come from
analyzer/ts/extract_decorators.py.

Routes: `@Controller('users')` / `@Controller({ path })` / array prefixes x
method decorator paths (string / array; none = ''). Composed keys are
relative to the application's global prefix (`app.setGlobalPrefix`, not
modelled: LIMITATION in the pass note).

DI tokens are runtime identities, not structural types: a class token is the
class itself (an `@Injectable` class provides ONLY its own token -- Nest and
Angular never inject a subclass for a superclass token unless a provider
says `{ provide: Base, useClass: Impl }`), a string token `'X'` is
`token:X`, a constant token is the constant's declaration
(`const:<file>#NAME`). An interface-typed parameter without `@Inject(token)`
has no runtime token (erased): UNRESOLVED `unsupported_form`.

Injected-receiver typing: a call `this.<member>.m()` in the consumer class,
where `<member>` is a parameter property / `inject()` field whose injection
resolved EXACT to a provider class P, is resolved to P's own declaration of
`m` with reason `ts_js_di_injected_receiver_call` -- only when the TS/JS
call graph left it UNRESOLVED / AMBIGUOUS (a concrete class type is already
resolved by the PVIZ-259 declared-type receiver typing).
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.declarative import (
    DeclRoute, DeclScope, Injection, Provider, compose_declared, di_records, literal_paths,
)
from analyzer_store import framework_facts as ff

ADAPTER = "ts.declarative@1"

NEST = "@nestjs/common"
NG = "@angular/core"
NEST_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Delete": "DELETE", "Patch": "PATCH",
              "Options": "OPTIONS", "Head": "HEAD", "All": "*"}
NEST_CONSUMERS = {"Injectable", "Controller", "Module", "Resolver", "WebSocketGateway", "Catch"}
NG_CONSUMERS = {"Injectable", "Component", "Directive", "Pipe", "NgModule"}
FRAMEWORK_OF = {NEST: "nestjs", NG: "angular"}


def ts_declarative(
    *,
    detection: Any = None,
    decorator_facts_by_file: Mapping[str, Mapping[str, Any]],
    raw_imports_by_file: Mapping[str, Sequence[Any]],
    graph_inputs: Mapping[str, Any],
    call_sites_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    const_literals_by_file: Any = None,
) -> Dict[str, List[Any]]:
    from analyzer.ts.ts_js_call_graph import _build_file_index, _resolve_heritage_spec
    from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

    if not decorator_facts_by_file:
        return {}

    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "npm"))

    resolved_imports = graph_inputs.get("resolved_imports_by_file") or {}
    decls = graph_inputs.get("decls_by_file") or {}
    fi = _build_file_index(
        calls_by_file={}, decls_by_file=decls, classes_by_file=graph_inputs.get("classes_by_file") or {},
        resolved_imports_by_file=resolved_imports, class_records_by_file=graph_inputs.get("class_records_by_file"),
        lexical_bindings_by_file=graph_inputs.get("lexical_bindings_by_file"),
        export_evidence_by_file=graph_inputs.get("export_evidence_by_file"),
    )

    imports: Dict[str, Dict[str, Tuple[str, str, Optional[str], Optional[str]]]] = {}
    for f, ris in raw_imports_by_file.items():
        m: Dict[str, Tuple[str, str, Optional[str], Optional[str]]] = {}
        dst_by_spec: Dict[str, Optional[str]] = {}
        for ri in resolved_imports.get(f) or ():
            dst_by_spec.setdefault(str(getattr(ri, "spec", "")), getattr(ri, "dst_node_id", None))
        for ri in ris or ():
            if getattr(ri, "kind", "") != "import":
                continue
            spec = str(getattr(ri, "spec", ""))
            for b in getattr(ri, "bindings", None) or ():
                if isinstance(b, Mapping) and b.get("local"):
                    m[str(b["local"])] = (spec, str(b.get("kind") or "named"), b.get("imported"), dst_by_spec.get(spec))
        imports[f] = m

    def proven(f: str, name: Optional[str], obj: Optional[str] = None) -> Optional[Tuple[str, str]]:
        """(package, exported name) of a decorator / callee bound by import."""
        if not name:
            return None
        if obj:
            b = imports.get(f, {}).get(obj)
            if b and b[1] == "namespace" and b[0] in FRAMEWORK_OF:
                return b[0], name
            return None
        b = imports.get(f, {}).get(name)
        if b and b[1] == "named" and b[0] in FRAMEWORK_OF:
            return b[0], str(b[2] or name)
        return None

    def class_hit(f: str, ident: str, pos: int, type_position: bool) -> Tuple[str, Optional[Tuple[str, str]]]:
        state, hit, _how = _resolve_heritage_spec(fi, f, {"kind": "identifier", "name": ident}, pos,
                                                  type_position=type_position)
        return state, hit

    def is_interface(hit: Tuple[str, str]) -> bool:
        idx = fi.get(hit[0])
        return idx is not None and hit[1] in idx.interface_counts and hit[1] not in idx.classes

    def token_key(f: str, a: Optional[Mapping[str, Any]], pos: int) -> Tuple[Optional[str], Optional[str]]:
        """(key, raw) of a token expression: string literal, class, constant."""
        if not isinstance(a, Mapping):
            return None, None
        k = a.get("kind")
        if k == "string":
            return f"token:{a.get('value')}", f"'{a.get('value')}'"
        if k == "ident":
            nm = str(a.get("name") or "")
            state, hit = class_hit(f, nm, int(a.get("pos") or pos), False)
            if state == "resolved" and hit is not None:
                return make_symbol_id(hit[0], name=hit[1]), nm
            b = imports.get(f, {}).get(nm)
            if b is not None:
                if b[3] and b[1] == "named":
                    return f"const:{b[3]}#{b[2] or nm}", nm
                return (f"ext:{b[0]}:{b[2] or nm}", nm) if b[3] is None else (None, nm)
            if any(isinstance(d, Mapping) and d.get("name") == nm for d in (graph_inputs.get("lexical_bindings_by_file") or {}).get(f) or ()):
                return None, nm
            return f"const:{f}#{nm}", nm
        return None, str(a.get("value") or a.get("name") or k)

    routes: List[DeclRoute] = []
    providers: List[Provider] = []
    injections: List[Injection] = []
    diags: List[Dict[str, Any]] = []
    value_tokens: set = set()
    # (file, class) -> {member: injection}
    member_inj: Dict[Tuple[str, str], Dict[str, Injection]] = {}
    inputs = ("ts.decorator_facts", "ts.import_bindings")

    def npm_scope(f: str) -> str:
        man = getattr(detection, "manifests", None)
        return (man.scope_for("npm", f) if man is not None else None) or "."

    def gate(fw: str, f: str, line: Optional[int], raw: str, kind: str = "ROUTE_HANDLER") -> bool:
        if detected(fw, f):
            return True
        diags.append(ff.registrar_unproven_row(framework=fw, language="typescript_javascript", kind=kind,
                                               site={"file": f, "line": line}, raw=raw,
                                               rule=f"{ADAPTER}.framework_not_detected"))
        return False

    def provider_items(f: str, owner_id: str, dec: Mapping[str, Any], fw: str, registrar: str) -> None:
        """`providers: [A, { provide: T, useClass: C }, ..]` of a Module /
        NgModule / Component decorator."""
        opts = next((a for a in dec.get("args") or () if isinstance(a, Mapping) and a.get("kind") == "object"), None)
        arr = ((opts or {}).get("fields") or {}).get("providers")
        if not isinstance(arr, Mapping) or arr.get("kind") != "array":
            return
        for it in arr.get("items") or ():
            if not isinstance(it, Mapping):
                continue
            if it.get("kind") == "ident":
                key, raw = token_key(f, it, int(dec.get("site") or 0))
                if key and "#" in key and not key.startswith(("const:", "token:")):
                    providers.append(Provider(
                        framework=fw, language="typescript_javascript", mechanism="decorator", file=f,
                        line=dec.get("line"), symbol=key, target_kind="type", provided=(key,), provided_status=ff.EXACT,
                        registrar=registrar, rule=f"{fw}.module_provider", inputs=inputs, adapter=ADAPTER,
                        caller_symbol=owner_id))
                continue
            if it.get("kind") != "object":
                continue
            flds = it.get("fields") or {}
            tkey, traw = token_key(f, flds.get("provide"), int(dec.get("site") or 0))
            if not tkey:
                continue
            for use in ("useClass", "useExisting", "useFactory", "useValue"):
                v = flds.get(use)
                if v is None:
                    continue
                if use == "useValue":
                    value_tokens.add(tkey)
                    break
                sym: Optional[str] = None
                tk = "type"
                if isinstance(v, Mapping) and v.get("kind") == "ident":
                    if use == "useFactory":
                        fn = str(v.get("name") or "")
                        if any(d.get("name") == fn and not d.get("owner_class") for d in decls.get(f) or () if isinstance(d, Mapping)):
                            sym, tk = make_symbol_id(f, name=fn), "callable"
                    else:
                        k2, _r = token_key(f, v, int(dec.get("site") or 0))
                        if k2 and not k2.startswith(("const:", "token:", "ext:")):
                            sym = k2
                if sym is None:
                    diags.append({"framework": fw, "language": "typescript_javascript", "kind": "DI_PROVIDER",
                                  "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": f"{use}:{traw}",
                                  "site": {"file": f, "line": dec.get("line")}, "rule": f"{ADAPTER}.provider_value"})
                    break
                providers.append(Provider(
                    framework=fw, language="typescript_javascript", mechanism="decorator", file=f,
                    line=dec.get("line"), symbol=sym, target_kind=tk, provided=(tkey,), provided_status=ff.EXACT,
                    registrar=registrar, rule=f"{fw}.module_provider.{use}", inputs=inputs, adapter=ADAPTER,
                    caller_symbol=owner_id, extra={"token": traw, "binding": use}))
                break

    for f in sorted(decorator_facts_by_file):
        payload = decorator_facts_by_file[f] or {}
        for cls in payload.get("classes") or ():
            cname = str(cls.get("name") or "")
            if not cname:
                continue
            owner_id = make_symbol_id(f, name=cname)
            cdecs = []
            for d in cls.get("decorators") or ():
                p = proven(f, d.get("name"), d.get("object"))
                if p is not None:
                    cdecs.append((p, d))
            fws = {FRAMEWORK_OF[p[0]] for p, _ in cdecs}
            # ---- NestJS routes
            ctl = next((d for (pkg, n), d in cdecs if pkg == NEST and n == "Controller"), None)
            if ctl is not None and gate("nestjs", f, ctl.get("line"), f"@Controller {cname}"):
                a0 = (ctl.get("args") or [None])[0]
                if isinstance(a0, Mapping) and a0.get("kind") == "object":
                    a0 = (a0.get("fields") or {}).get("path")
                prefixes = literal_paths(a0) if a0 is not None else [("", ff.EXACT)]
                scope = DeclScope(framework="nestjs", language="typescript_javascript", mechanism="decorator",
                                  file=f, line=ctl.get("line"), symbol=owner_id, registrar=f"{NEST}:Controller",
                                  prefixes=prefixes or [("", ff.EXACT)], rule="nestjs.Controller", inputs=inputs,
                                  adapter=ADAPTER)
                for m in cls.get("members") or ():
                    if m.get("kind") != "method":
                        continue
                    for d in m.get("decorators") or ():
                        p = proven(f, d.get("name"), d.get("object"))
                        if p is None or p[0] != NEST or p[1] not in NEST_VERBS:
                            continue
                        a = (d.get("args") or [None])[0]
                        paths = literal_paths(a) if a is not None else [("", ff.EXACT)]
                        sym = make_symbol_id(f, name=ts_js_member_name(cname, str(m["name"]), bool(m.get("static"))))
                        routes.append(DeclRoute(
                            framework="nestjs", language="typescript_javascript", mechanism="decorator", file=f,
                            line=d.get("line"), target={"status": ff.EXACT, "symbol": sym, "reason": "ts_js_decorated_method"},
                            registrar=f"{NEST}:{p[1]}", methods=(NEST_VERBS[p[1]],), paths=paths or [("", ff.EXACT)],
                            rule=f"nestjs.{p[1]}", inputs=inputs, adapter=ADAPTER, scope=scope,
                            # FW-22 (pass F05): global < controller < method middleware levels
                            mw_levels=[f"global:nestjs:{npm_scope(f)}", f"decl:{owner_id}", f"method:{sym}"]))
            # ---- DI providers
            for (pkg, n), d in cdecs:
                fw = FRAMEWORK_OF[pkg]
                if n == "Injectable" and not cls.get("abstract") and gate(fw, f, d.get("line"), f"@Injectable {cname}", "DI_PROVIDER"):
                    extra = {}
                    opts = next((a for a in d.get("args") or () if isinstance(a, Mapping) and a.get("kind") == "object"), None)
                    pin = ((opts or {}).get("fields") or {}).get("providedIn")
                    if isinstance(pin, Mapping) and pin.get("kind") == "string":
                        extra["provided_in"] = pin.get("value")
                    providers.append(Provider(
                        framework=fw, language="typescript_javascript", mechanism="decorator", file=f, line=d.get("line"),
                        symbol=owner_id, target_kind="type", provided=(owner_id,), provided_status=ff.EXACT,
                        registrar=f"{pkg}:Injectable", rule=f"{fw}.Injectable", inputs=inputs, adapter=ADAPTER,
                        extra=extra))
                if (pkg, n) in ((NEST, "Module"), (NG, "NgModule"), (NG, "Component"), (NG, "Directive")) \
                        and detected(fw, f):
                    provider_items(f, owner_id, d, fw, f"{pkg}:{n}")
            # ---- DI injection points
            consumer_fw = None
            for (pkg, n), _d in cdecs:
                if (pkg == NEST and n in NEST_CONSUMERS) or (pkg == NG and n in NG_CONSUMERS):
                    consumer_fw = FRAMEWORK_OF[pkg]
                    break
            if consumer_fw is None or not detected(consumer_fw, f):
                continue
            ctor_sym = make_symbol_id(f, name=ts_js_member_name(cname, "constructor", False))
            for prm in cls.get("ctor_params") or ():
                key: Optional[str] = None
                raw: Optional[str] = None
                reason = None
                inj_dec = None
                for d in prm.get("decorators") or ():
                    p = proven(f, d.get("name"), d.get("object"))
                    if p is not None and p[1] == "Inject":
                        inj_dec = d
                if inj_dec is not None:
                    key, raw = token_key(f, (inj_dec.get("args") or [None])[0], int(inj_dec.get("site") or 0))
                    if key is None:
                        reason = "dynamic_expression"
                else:
                    spec = prm.get("type")
                    if isinstance(spec, Mapping) and spec.get("kind") == "identifier":
                        raw = str(spec.get("name"))
                        state, hit = class_hit(f, raw, int(spec.get("pos") or 0), True)
                        if state == "resolved" and hit is not None:
                            if is_interface(hit):
                                reason = "unsupported_form"  # interface: no runtime token
                            else:
                                key = make_symbol_id(hit[0], name=hit[1])
                        elif state == "external":
                            b = imports.get(f, {}).get(raw)
                            key = f"ext:{b[0]}:{b[2] or raw}" if b else f"ext:{raw}"
                    else:
                        reason = "unsupported_form"
                if key in value_tokens and not any(key in p.provided for p in providers):
                    key, reason = None, "dynamic_expression"
                inj = Injection(framework=consumer_fw, language="typescript_javascript", file=f,
                                line=cls.get("line"), consumer=ctor_sym, owner=owner_id, site_kind="constructor_param",
                                type_key=key, type_raw=raw, registrar=f"{consumer_fw}:constructor",
                                rule=f"{consumer_fw}.constructor_param", adapter=ADAPTER,
                                name=prm.get("name"), index=prm.get("index"),
                                member=prm.get("name") if prm.get("property") else None,
                                unresolved_reason=reason)
                injections.append(inj)
                if inj.member:
                    member_inj.setdefault((f, cname), {})[inj.member] = inj
            for m in cls.get("members") or ():
                ic = m.get("inject") if m.get("kind") == "field" else None
                if not isinstance(ic, Mapping):
                    continue
                p = proven(f, ic.get("callee"), ic.get("object"))
                if p is None or p != (NG, "inject"):
                    continue
                key, raw = token_key(f, (ic.get("args") or [None])[0], 0)
                inj = Injection(framework="angular", language="typescript_javascript", file=f, line=ic.get("line"),
                                consumer=make_symbol_id(f, name=ts_js_member_name(cname, str(m["name"]), False)),
                                owner=owner_id, site_kind="inject_call", type_key=key, type_raw=raw,
                                registrar=f"{NG}:inject", rule="angular.inject", adapter=ADAPTER,
                                name=str(m["name"]), member=str(m["name"]),
                                unresolved_reason=None if key else "dynamic_expression")
                injections.append(inj)
                member_inj.setdefault((f, cname), {})[str(m["name"])] = inj

    regs, rels, decl_rows, res = di_records(providers, injections)
    by_inj = {id(r.injection): r for r in res}
    # ---- injected-receiver typing
    methods_of: Dict[Tuple[str, str], Dict[str, int]] = {}
    for f, ds in decls.items():
        for d in ds or ():
            if isinstance(d, Mapping) and d.get("owner_class") and not d.get("is_static") and d.get("name"):
                k = (f, str(d["owner_class"]))
                methods_of.setdefault(k, {})[str(d["name"])] = methods_of.get(k, {}).get(str(d["name"]), 0) + 1
    receiver_calls: List[Dict[str, Any]] = []
    for f in sorted(call_sites_by_file or {}):
        for rec in (call_sites_by_file or {}).get(f) or ():
            if not isinstance(rec, Mapping) or rec.get("is_static") or not rec.get("owner_class"):
                continue
            obj = rec.get("object") or {}
            if obj.get("kind") != "member" or (obj.get("object") or {}).get("kind") != "this":
                continue
            inj = member_inj.get((f, str(rec["owner_class"])), {}).get(str(obj.get("name") or ""))
            r = by_inj.get(id(inj)) if inj is not None else None
            if r is None or r.status != ff.EXACT or r.provider is None or r.provider.target_kind != "type":
                continue
            pf, _, pc = r.provider.symbol.partition("#")
            name = str((rec.get("callee") or {}).get("name") or "")
            if methods_of.get((pf, pc), {}).get(name) != 1:
                continue
            caller = make_symbol_id(f, name=ts_js_member_name(str(rec["owner_class"]), str(rec.get("caller") or ""), False))
            sym = make_symbol_id(pf, name=ts_js_member_name(pc, name, False))
            for recv in (f"this.{obj.get('name')}", ""):
                receiver_calls.append({"caller_symbol": caller, "line": int(rec.get("line") or 0), "callee_name": name,
                                       "receiver": recv, "callee_symbol": sym, "callee_file": pf})
    return {
        "registrations": compose_declared(routes) + regs,
        "relations": rels,
        "declarations": decl_rows,
        "diagnostics": diags,
        "receiver_calls": receiver_calls,
    }
