# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/jvm_adapter.py
"""
JVM imperative / DSL route adapters (FW-15, campaign PVIZ-FRAMEWORK-20261020,
pass F02): Ktor routing DSL (Kotlin), Vert.x Web Router, Spring WebFlux
functional RouterFunctions and Dropwizard `environment.jersey().register(..)`
(Java).

Registrar proof is import-proven JVM identity:
  Java    a static call on an imported external type (`Router.router(v)` ->
          `io.vertx.ext.web.Router.router`), a static-imported member
          (`route(..)` -> `...RouterFunctions.route`, never when the caller's
          own class declares that name), or a receiver whose written declared
          type resolves (Java scoping: enclosing members > single-type import
          > same package > on-demand) to the framework type -- an internal
          class named `Router` is never a registrar.
  Kotlin  an unqualified DSL call whose name is imported from
          `io.ktor.server.routing` (explicit or star import) and is not
          shadowed (local / same-file / parameter / value) and not declared
          by the file's own package (Kotlin: same-package declarations win
          over star imports) -- a user function named `routing` is never a
          registrar. DSL nesting is the helper's `lambda_host` chain.

Handlers (FW-08): Java method references resolve through the Java
resolver's own index (`this::h`, `Type::h`, `var::h` by the variable's
declared type) -- one declaration EXACT, overloads AMBIGUOUS; lambdas and
Ktor route bodies are EXACT `<caller>.<lambda#N>` scope identities flagged
`anonymous` (the call graphs attribute lambda-body calls to the enclosing
callable).
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.imperative import DYN, Arg, Engine, Rule, Site
from analyzer_store import framework_facts as ff

ADAPTER = "jvm.imperative@1"

VERTX_ROUTER = "io.vertx.ext.web.Router"
WEBFLUX = "org.springframework.web.reactive.function.server"
KTOR_ROUTING = "io.ktor.server.routing"
KTOR_APP = "io.ktor.server.application"
DW_ENVS = ("io.dropwizard.core.setup.Environment", "io.dropwizard.setup.Environment")
_VERBS = ("get", "post", "put", "patch", "delete", "head", "options")


def _rules() -> Tuple[Dict[str, Rule], Dict[str, Rule]]:
    r: Dict[str, Rule] = {}
    c: Dict[str, Rule] = {}
    # Vert.x
    c[f"{VERTX_ROUTER}.router"] = Rule("vertx", "root", returns="vertx.Router", rule="vertx.Router.router")
    for v in _VERBS:
        r[f"vertx.Router.{v}"] = Rule("vertx", "builder", method=v.upper(), prefix_arg=0, returns="vertx.Route",
                                      rule=f"vertx.{v}")
    r["vertx.Router.route"] = Rule("vertx", "builder", method="*", prefix_arg=0, returns="vertx.Route", rule="vertx.route")
    r["vertx.Route.handler"] = Rule("vertx", "route", handler="0", rule="vertx.handler")
    r["vertx.Route.blockingHandler"] = Rule("vertx", "route", handler="0", rule="vertx.blockingHandler")
    r["vertx.Route.subRouter"] = Rule("vertx", "mount", value_arg=0, prefix_from_builder=True, rule="vertx.subRouter")
    # WebFlux functional
    r[f"{WEBFLUX}.RouterFunctions.route/2"] = Rule("spring_web", "route", path_arg=0, handler="1",
                                                    returns="webflux.RouterFunction", rule="webflux.route")
    r["webflux.RouterFunction.andRoute"] = Rule("spring_web", "route", path_arg=0, handler="1", returns="same",
                                               rule="webflux.andRoute")
    c[f"{WEBFLUX}.RouterFunctions.route/0"] = Rule("spring_web", "root", returns="webflux.Builder", rule="webflux.builder")
    for v in _VERBS:
        r[f"webflux.Builder.{v.upper()}"] = Rule("spring_web", "route", method=v.upper(), path_arg=0, handler="1",
                                                 returns="same", rule=f"webflux.builder.{v.upper()}")
    r["webflux.Builder.build"] = Rule("spring_web", "passthrough", rule="webflux.build")
    # Ktor
    c[f"{KTOR_ROUTING}.routing"] = Rule("ktor", "root", returns="ktor.Route", rule="ktor.routing")
    r["ktor.Route.route"] = Rule("ktor", "scope", prefix_arg=0, callback_arg=-1, returns="ktor.Route", rule="ktor.route")
    for v in _VERBS:
        r[f"ktor.Route.{v}"] = Rule("ktor", "route", method=v.upper(), path_arg=0, handler="last", rule=f"ktor.{v}")
    # FW-22 (pass F05): Ktor plugins (application-level or inside a route block)
    r[f"{KTOR_APP}.install"] = Rule("ktor", "middleware", rule="ktor.install")
    return r, c


RULES, CONSTRUCTORS = _rules()
_PREDICATES = {f"{WEBFLUX}.RequestPredicates.{v.upper()}": v.upper() for v in _VERBS}


def _arg(raw: Mapping[str, Any]) -> Arg:
    kind = str(raw.get("kind") or "other")
    a = Arg(index=int(raw.get("index") or 0), kind=kind, value=raw.get("value"), partial=bool(raw.get("partial")),
            name=raw.get("name"))
    if kind == "name" and raw.get("const_value") is not None:
        a.kind, a.value = "const_ref", raw.get("const_value")
    if kind == "string" and raw.get("truncated"):
        a.partial = True
    a.raw = str(raw.get("scope") or "") + ("::" if kind in ("method_ref", "callable_ref") else ".") + str(raw.get("name")) \
        if raw.get("name") and raw.get("scope") else str(raw.get("name") or raw.get("value") or kind)
    return a


def jvm_registrations(
    *,
    language: str,
    parse_cache: Mapping[str, Any],
    calls: Sequence[Any],
    detection: Any,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "maven"))

    if language == "java":
        return _java(parse_cache, detected)
    if language == "kotlin":
        return _kotlin(parse_cache, detected)
    return [], []


# ---------------------------------------------------------------------------
# Java: Vert.x, WebFlux functional, Dropwizard
# ---------------------------------------------------------------------------

def _java(parse_cache: Mapping[str, Any], detected: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    from analyzer.java import java_call_graph as jcg
    from analyzer_store.call_graph_types import make_symbol_id

    idx = jcg._build_index(parse_cache)

    def type_fq(fid: str, owner: str, written: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        """("internal"|"external", fq) of a written type name, by Java
        scoping; (None, None) when not proven."""
        if not written:
            return None, None
        w = jcg._strip_type_args(str(written)).strip()
        if not w:
            return None, None
        state, fq, _detail = jcg._resolve_type_name(idx, fid, owner, w)
        if state == jcg._SUPER_INTERNAL and fq:
            return "internal", fq
        first, _, rest = w.partition(".")
        imported = idx.file_type_imports.get(fid, {}).get(first)
        if imported and imported.rpartition(".")[0] not in idx.internal_packages:
            return "external", f"{imported}.{rest}" if rest else imported
        if rest and "." in w and w.split(".")[0].islower() and w not in idx.type_files:
            return "external", w
        return None, None

    def caller_symbol(fid: str, rec: Mapping[str, Any]) -> str:
        return make_symbol_id(fid, name=f"{rec.get('caller_owner_fq')}.{jcg._caller_member_name(idx, fid, rec)}")

    def method_ref_target(fid: str, rec: Mapping[str, Any], a: Mapping[str, Any]) -> Dict[str, Any]:
        owner_caller = str(rec.get("caller_owner_fq") or "")
        sk = a.get("scope_kind")
        owner: Optional[str] = None
        if sk == "this":
            owner = owner_caller
        elif sk == "type":
            kind, fq = type_fq(fid, owner_caller, a.get("scope"))
            if kind == "external":
                return {"status": ff.EXTERNAL, "external_symbol": f"{fq}::{a.get('name')}", "reason": "java_external_method_reference"}
            owner = fq if kind == "internal" else None
        elif sk == "name":
            kind, fq = type_fq(fid, owner_caller, a.get("decl_type"))
            if kind == "external":
                return {"status": ff.EXTERNAL, "external_symbol": f"{fq}::{a.get('name')}", "reason": "java_external_method_reference"}
            owner = fq if kind == "internal" else None
        if not owner:
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "resolver_reason": "method_reference_owner_unproven"}
        decls = idx.class_methods.get(owner, {}).get(str(a.get("name") or ""), [])
        syms = sorted({jcg._decl_symbol(idx, owner, str(a.get("name")), d) for d in decls})
        if len(syms) == 1:
            return {"status": ff.EXACT, "symbol": syms[0], "reason": f"java_method_reference_{sk}"}
        if len(syms) >= 2:
            return {"status": ff.AMBIGUOUS, "candidates": syms, "reason": "java_method_reference_overloaded"}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "resolver_reason": "method_not_declared_on_owner"}

    def target_of(fid: str, rec: Mapping[str, Any], a: Mapping[str, Any]) -> Dict[str, Any]:
        k = a.get("kind")
        if k == "method_ref":
            return method_ref_target(fid, rec, a)
        if k == "lambda" and a.get("lambda"):
            return {"status": ff.EXACT, "symbol": f"{caller_symbol(fid, rec)}.<lambda#{a['lambda']}>",
                    "reason": "java_lambda_handler", "anonymous": True}
        if k == "name":
            t: Dict[str, Any] = {"status": ff.UNRESOLVED, "reason": "parameter_value" if a.get("decl") in ("param", "lambda_param") else "dynamic_expression"}
            if a.get("binding"):
                t["value_site"] = (fid, int(a["binding"][0]), int(a["binding"][1]))
            return t
        if k == "new":
            kind, fq = type_fq(fid, str(rec.get("caller_owner_fq") or ""), a.get("type"))
            if kind == "internal":
                return {"status": ff.EXACT, "symbol": make_symbol_id(idx.type_file_by_fq.get(fq) or fid, name=fq),
                        "target_kind": "type", "reason": "java_constructed_type"}
            if kind == "external":
                return {"status": ff.EXTERNAL, "external_symbol": fq, "target_kind": "type", "reason": "java_external_type"}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}

    def identity_of(fid: str, rec: Mapping[str, Any]) -> Optional[str]:
        name = str(rec.get("name") or "")
        rk = rec.get("receiver_kind")
        owner = str(rec.get("caller_owner_fq") or "")
        nargs = len(rec.get("args") or ())
        if rk == "none":
            if name in idx.class_methods.get(owner, {}):
                return None  # the caller's own class declares it: never the static import
            sowner = idx.file_static_imports.get(fid, {}).get(name)
            if sowner and sowner.rpartition(".")[0] not in idx.internal_packages:
                ident = f"{sowner}.{name}"
                return f"{ident}/{nargs}" if f"{ident}/{nargs}" in RULES or f"{ident}/{nargs}" in CONSTRUCTORS else ident
            return None
        if rk == "simple_name" and not rec.get("receiver_decl"):
            kind, fq = type_fq(fid, owner, rec.get("receiver_name"))
            if kind == "external":
                ident = f"{fq}.{name}"
                return f"{ident}/{nargs}" if f"{ident}/{nargs}" in RULES or f"{ident}/{nargs}" in CONSTRUCTORS else ident
            return None
        if rec.get("receiver_decl_type"):
            kind, fq = type_fq(fid, owner, rec.get("receiver_decl_type"))
            if kind == "external":
                return f"{fq}#{name}"
        return None

    engine = Engine(language="java", adapter=ADAPTER, rules=RULES, constructors=CONSTRUCTORS, detected=detected)
    dw_regs: List[Tuple[str, Mapping[str, Any], Site]] = []
    jersey_sites: Dict[Tuple[str, int, int], str] = {}
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        for rec in getattr(pf, "method_calls", None) or ():
            if not isinstance(rec, Mapping) or not rec.get("pos"):
                continue
            line, col = int(rec["pos"][0]), int(rec["pos"][1])
            ident = identity_of(fid, rec)
            site = Site(language="java", file=fid, line=line, col=col, caller_symbol=caller_symbol(fid, rec),
                        leaf=str(rec.get("name") or ""), registrar=ident,
                        raw=f"{rec.get('receiver_name') or ''}.{rec.get('name')}",
                        inputs=("javaparser.call_args", "java.imports", "java.call_graph_index"))
            if ident in DW_ENVS_JERSEY:
                jersey_sites[site.key] = ident
            if rec.get("recv_call"):
                site.recv_site = (fid, int(rec["recv_call"]["line"]), int(rec["recv_call"]["col"]))
            elif rec.get("receiver_binding"):
                site.recv_site = (fid, int(rec["receiver_binding"][0]), int(rec["receiver_binding"][1]))
            elif rec.get("receiver_kind") == "none":
                site.static_root = True
            args: List[Arg] = []
            raw_args = list(rec.get("args") or ())
            for a in raw_args:
                arg = _arg(a)
                if arg.kind not in ("string", "const_ref", "number", "bool", "null", "concat"):
                    arg.target = target_of(fid, rec, a)
                args.append(arg)
            # WebFlux request predicate `GET("/x")` -> method + path
            if ident in (f"{WEBFLUX}.RouterFunctions.route/2",) or (rec.get("name") == "andRoute"):
                pred = raw_args[0] if raw_args else None
                m = None
                if isinstance(pred, Mapping) and pred.get("kind") == "call":
                    pname = str(pred.get("name") or "")
                    sowner = idx.file_static_imports.get(fid, {}).get(pname)
                    m = _PREDICATES.get(f"{sowner}.{pname}") if sowner else None
                    inner = (pred.get("args") or [None])[0]
                    if m and isinstance(inner, Mapping):
                        args[0] = _arg(dict(inner, index=0))
                if m is None:
                    args[0] = Arg(index=0, kind="other", raw="request_predicate")
                site.method_override = m or DYN
            site.args = args
            if rec.get("name") == "register" and site.recv_site is not None:
                dw_regs.append((fid, rec, site))
            engine.add(site)
    regs, diags = engine.run()
    # Dropwizard: environment.jersey().register(new Resource()) -> the
    # registered JAX-RS resource TYPE (its @Path routes are declarative, F03)
    for fid, rec, site in dw_regs:
        if jersey_sites.get(site.recv_site) is None or not site.args:
            continue
        if not detected("dropwizard", fid):
            continue
        tgt = dict(site.args[0].target or {"status": ff.UNRESOLVED, "reason": "dynamic_expression"})
        tgt.setdefault("target_kind", "type")
        tgt.pop("value_site", None)
        if tgt.get("status") == ff.AMBIGUOUS:
            tgt = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "target_kind": "type"}
        regs.append(ff.make_registration(
            framework="dropwizard", language="java", kind="ROUTE_SCOPE", mechanism="imperative_call",
            site={"file": site.file, "line": site.line, "col": site.col, "caller_symbol": site.caller_symbol,
                  "registrar": "io.dropwizard.jersey.setup.JerseyEnvironment#register"},
            target=tgt, adapter=ADAPTER, rule="dropwizard.jersey.register",
            inputs=site.inputs, attributes={"scope": {"registers": "jaxrs_resource"}}, registrar_leaf="register",
            liveness="none",
        ))
    return _strip(regs), diags


DW_ENVS_JERSEY = tuple(f"{e}#jersey" for e in DW_ENVS)


# ---------------------------------------------------------------------------
# Kotlin: Ktor routing DSL
# ---------------------------------------------------------------------------

def _kotlin(parse_cache: Mapping[str, Any], detected: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    from analyzer_store.call_graph_types import make_symbol_id
    from analyzer_store.kotlin_symbol_identity import caller_symbol_name, overloaded_groups

    # same-package top-level function names (Kotlin: they win over star imports)
    pkg_funcs: Dict[str, set] = {}
    for fid, pf in parse_cache.items():
        pkg = str(getattr(pf, "package_name", "") or "")
        for fn in getattr(pf, "functions", None) or ():
            fq = str(getattr(fn, "fq_name", "") or "")
            name = str(getattr(fn, "name", "") or "")
            if fq == (f"{pkg}.{name}" if pkg else name) and not getattr(fn, "receiver_type", None):
                pkg_funcs.setdefault(pkg, set()).add(name)

    engine = Engine(language="kotlin", adapter=ADAPTER, rules=RULES, constructors=CONSTRUCTORS, detected=detected)
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        raw = getattr(pf, "raw", None) or {}
        sites = raw.get("call_sites") if isinstance(raw, Mapping) else None
        if not sites:
            continue
        pkg = str(getattr(pf, "package_name", "") or "")
        explicit: Dict[str, str] = {}
        stars: set = set()
        for imp in getattr(pf, "imports", None) or ():
            path = str(getattr(imp, "path", "") or "")
            if getattr(imp, "is_wildcard", False):
                stars.add(path[:-2] if path.endswith(".*") else path)
            elif path:
                explicit[str(getattr(imp, "alias", None) or path.rsplit(".", 1)[-1])] = path
        overloaded = overloaded_groups(getattr(pf, "functions", None) or ())

        def proven(name: str, shadowed: bool) -> Optional[str]:
            if shadowed:
                return None
            if name in explicit:
                return explicit[name]
            if name in pkg_funcs.get(pkg, set()):
                return None
            if KTOR_ROUTING in stars:
                return f"{KTOR_ROUTING}.{name}"
            return None

        for rec in sites:
            if not isinstance(rec, Mapping) or not rec.get("pos") or not rec.get("caller_function_fq"):
                continue
            name = str(rec.get("name") or "")
            if rec.get("qualified"):
                continue
            ident = proven(name, bool(rec.get("shadowed")))
            if name == "install" and not rec.get("shadowed") and name not in pkg_funcs.get(pkg, set()):
                # FW-22: `install(Plugin)` from io.ktor.server.application
                ident = explicit.get("install") or (f"{KTOR_APP}.install" if KTOR_APP in stars else None)
                if ident != f"{KTOR_APP}.install":
                    continue
            elif not ident or not ident.startswith(KTOR_ROUTING + "."):
                continue
            csym = make_symbol_id(fid, name=caller_symbol_name(
                caller_fq=str(rec["caller_function_fq"]), caller_class_fq=rec.get("caller_class_fq"),
                caller_receiver_type=rec.get("caller_receiver_type"), caller_signature=rec.get("caller_signature"),
                package=pkg, overloaded=overloaded,
            ))
            args: List[Arg] = []
            for a in rec.get("args") or ():
                arg = Arg(index=int(a.get("index") or 0), kind=str(a.get("kind") or "other"), value=a.get("value"),
                          partial=bool(a.get("partial")), name=a.get("name"))
                arg.raw = str(a.get("name") or a.get("value") or arg.kind)
                if arg.kind == "lambda" and a.get("lambda"):
                    arg.target = {"status": ff.EXACT, "symbol": f"{csym}.<lambda#{a['lambda']}>",
                                  "reason": "kotlin_dsl_lambda_body", "anonymous": True}
                elif arg.kind == "callable_ref":
                    arg.target = {"status": ff.UNRESOLVED, "reason": "unsupported_form"}
                elif name == "install" and arg.kind == "name" and str(explicit.get(str(a.get("name") or ""), "")).startswith("io.ktor."):
                    arg.target = {"status": ff.EXTERNAL, "external_symbol": explicit[str(a.get("name"))],
                                  "reason": "kotlin_external_plugin"}
                elif arg.kind not in ("string", "template", "number", "bool"):
                    arg.target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
                args.append(arg)
            pos = rec["pos"]
            site = Site(language="kotlin", file=fid, line=int(pos[0]), col=int(pos[1]), caller_symbol=csym, leaf=name,
                        args=args, raw=name, inputs=("kotlinparser.call_sites", "kotlin.imports"))
            if name in ("routing", "install"):
                site.registrar = ident
            host = rec.get("lambda_host")
            if host:
                site.block_of = (fid, int(host[0]), int(host[1]))
            elif name == "install":
                site.static_root = True   # the Application module body
            else:
                # `fun Route.x() { get(..) }`: a Route-receiver extension; prefix unknown
                recv_t = str(rec.get("caller_receiver_type") or "")
                rt_fq = explicit.get(recv_t) or (f"{KTOR_ROUTING}.{recv_t}" if KTOR_ROUTING in stars and recv_t else "")
                if rt_fq == f"{KTOR_ROUTING}.Route" and name in _VERBS + ("route",):
                    site.recv_param = ((fid, -1, -1), 0)
            engine.add(site)
    # the synthetic Route-receiver root (prefix unknown)
    engine.sites[("", -1, -1)] = Site(language="kotlin", file="", line=-1, col=-1, caller_symbol="", leaf="route",
                                      registrar=None)
    for s in engine.sites.values():
        if s.recv_param and s.recv_param[0] == (s.file, -1, -1):
            s.recv_param = None
            s.recv_unknown = "route_receiver_extension"
            s.block_of = ("", -1, -1)
    orig = engine.rule_for

    def rule_for(site: Site, recv: Any) -> Optional[Rule]:
        if site.key == ("", -1, -1):
            return Rule("ktor", "root", returns="ktor.Route", sub_router=True, rule="ktor.route_receiver")
        return orig(site, recv)

    engine.rule_for = rule_for  # type: ignore[assignment]
    regs, diags = engine.run()
    return _strip(regs), diags


def _strip(regs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for r in regs:
        t = r.get("target") or {}
        t.pop("value_site", None)
        if t.get("anonymous"):
            r.setdefault("attributes", {})["handler"] = {"anonymous": True}
    return regs
