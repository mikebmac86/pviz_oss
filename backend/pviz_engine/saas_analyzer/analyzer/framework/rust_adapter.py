# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rust_adapter.py
"""
Rust imperative route adapters (FW-14, campaign PVIZ-FRAMEWORK-20261020,
pass F02): Axum (`Router::new().route(p, get(h).post(h2))`, `nest`,
`merge`), Actix Web builders (`App::new().route(p, web::get().to(h))`,
`.service(web::scope(..))`, `web::resource(..)`), Poem (`Route::new().at(p,
get(h))`, `nest`) and Warp filter chains (PARTIAL route keys by design).

Registrar proof is `use` path resolution: a path callee is a registrar only
when the Rust call resolver classifies it EXTERNAL and its first segment
expands, through the file's own `use` aliases, to the framework crate
(`Router::new` + `use axum::Router` -> `axum::Router::new`). A same-file /
block-local fn named `get` resolves internally and is never a registrar; a
glob import proves nothing. Builder methods are typed by value flow from a
proven constructor through the helper's chain links (`recv_call`) and
lexical `let` bindings (`recv_binding`).

Handlers (FW-08) are resolved by the Rust resolver itself
(`_resolve_rust_callee_path`, the cascade every ordinary path call uses):
`handler`, `handlers::list`, `Self::h`. A closure handler is an EXACT
`<caller>.<closure#N>` scope identity flagged `anonymous` (the Rust call
graph attributes calls inside closures to the enclosing fn); a `let`-bound
value or any other expression is UNRESOLVED.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.imperative import DYN, Arg, Engine, Rule, Site
from analyzer_store import framework_facts as ff

ADAPTER = "rust.imperative@1"

_VERBS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")


def _rules() -> Tuple[Dict[str, Rule], Dict[str, Rule]]:
    r: Dict[str, Rule] = {}
    c: Dict[str, Rule] = {}
    c["axum::Router::new"] = Rule("axum", "root", returns="axum.Router", rule="axum.Router.new")
    r["axum.Router.route"] = Rule("axum", "passthrough", rule="axum.route")
    r["axum.route_spec"] = Rule("axum", "route", path_arg=0, handler="1", rule="axum.method_router")
    r["axum.Router.nest"] = Rule("axum", "mount", prefix_arg=0, value_arg=1, returns="same", rule="axum.nest")
    r["axum.Router.merge"] = Rule("axum", "mount", value_arg=0, returns="same", rule="axum.merge")
    r["axum.Router.with_state"] = Rule("axum", "passthrough", rule="axum.with_state")
    # FW-22 (pass F05): layers are chained middleware (value kept)
    r["axum.Router.layer"] = Rule("axum", "middleware", returns="same", rule="axum.layer")
    r["axum.Router.route_layer"] = Rule("axum", "middleware", returns="same", rule="axum.route_layer")
    c["tower::ServiceBuilder::new"] = Rule("tower", "root", returns="tower.ServiceBuilder", sub_router=True,
                                           rule="tower.ServiceBuilder.new")
    r["tower.ServiceBuilder.layer"] = Rule("tower", "middleware", returns="same", rule="tower.ServiceBuilder.layer")
    c["actix_web::App::new"] = Rule("actix_web", "root", returns="actix.App", rule="actix.App.new")
    c["actix_web::web::scope"] = Rule("actix_web", "root", returns="actix.Scope", prefix_arg=0, sub_router=True,
                                      rule="actix.scope")
    c["actix_web::Scope::new"] = c["actix_web::web::scope"]
    c["actix_web::web::resource"] = Rule("actix_web", "root", returns="actix.Resource", prefix_arg=0, sub_router=True,
                                         rule="actix.resource")
    c["actix_web::Resource::new"] = c["actix_web::web::resource"]
    for vt in ("actix.App", "actix.Scope"):
        r[f"{vt}.route"] = Rule("actix_web", "passthrough", rule="actix.route")
        r[f"{vt}.service"] = Rule("actix_web", "mount", value_arg=0, returns="same", rule="actix.service")
        r[f"{vt}.wrap"] = Rule("actix_web", "middleware", returns="same", rule="actix.wrap")
        r[f"{vt}.wrap_fn"] = Rule("actix_web", "middleware", returns="same", rule="actix.wrap_fn")
        r[f"{vt}.app_data"] = Rule("actix_web", "passthrough", rule="actix.app_data")
    r["actix.Resource.route"] = Rule("actix_web", "passthrough", rule="actix.resource.route")
    r["actix.Resource.to"] = Rule("actix_web", "route", method="*", handler="0", rule="actix.resource.to")
    r["actix_web.route_spec"] = Rule("actix_web", "route", path_arg=0, handler="1", rule="actix.route_spec")
    c["poem::Route::new"] = Rule("poem", "root", returns="poem.Route", rule="poem.Route.new")
    r["poem.Route.at"] = Rule("poem", "passthrough", rule="poem.at")
    r["poem.route_spec"] = Rule("poem", "route", path_arg=0, handler="1", rule="poem.endpoint")
    r["poem.Route.nest"] = Rule("poem", "mount", prefix_arg=0, value_arg=1, returns="same", rule="poem.nest")
    r["warp.route"] = Rule("warp", "route", path_arg=0, handler="1", path_partial=True, rule="warp.filter_chain")
    # pass F03 (FW-16): poem-openapi `OpenApiService::new(Api, ..)` is a
    # mountable value whose mount prefix the declarative `#[oai]` routes of
    # `Api` compose with; its builder methods keep the value.
    c["poem_openapi::OpenApiService::new"] = Rule("poem", "root", returns="poem.OpenApi", sub_router=True,
                                                  rule="poem_openapi.OpenApiService")
    for m in ("server", "summary", "description", "version", "license", "contact", "url_prefix",
              "external_document", "terms_of_service"):
        r[f"poem.OpenApi.{m}"] = Rule("poem", "passthrough", rule=f"poem_openapi.{m}")
    return r, c


RULES, CONSTRUCTORS = _rules()
_SPEC_RULE = {"axum": "axum.route_spec", "actix_web": "actix_web.route_spec", "poem": "poem.route_spec"}
_REGISTRAR_LEAVES = {"axum": ("route", "nest"), "actix_web": ("route", "service"), "poem": ("at", "nest")}
# method-router spec constructors: identity -> (framework, method)
_SPEC_FNS: Dict[str, Tuple[str, str]] = {}
for _v in _VERBS:
    _SPEC_FNS[f"axum::routing::{_v}"] = ("axum", _v.upper())
    _SPEC_FNS[f"actix_web::web::{_v}"] = ("actix_web", _v.upper())
    _SPEC_FNS[f"poem::{_v}"] = ("poem", _v.upper())
    _SPEC_FNS[f"poem::endpoint::{_v}"] = ("poem", _v.upper())
    _SPEC_FNS[f"poem::route::{_v}"] = ("poem", _v.upper())
_SPEC_FNS["axum::routing::any"] = ("axum", "*")
_SPEC_FNS["actix_web::web::route"] = ("actix_web", "*")
_WARP_METHODS = {f"warp::{v}": v.upper() for v in _VERBS}
# FW-22: middleware adapters whose registered middleware is the wrapped fn
_MW_WRAPPERS = {"axum::middleware::from_fn", "axum::middleware::from_fn_with_state",
                "axum::middleware::from_extractor", "actix_web::middleware::from_fn"}
_WARP_PATH = {"warp::path", "warp::path::path"}


class _Resolver:
    """The Rust call resolver's own tables (same construction as
    build_rust_call_graph), for path expansion and handler resolution."""

    def __init__(self, parse_cache: Mapping[str, Any]) -> None:
        from analyzer.rust import rust_call_graph as rcg

        self.rcg = rcg
        self.module_index: Dict[str, str] = {}
        self.file_symbols: Dict[str, Any] = {}
        for file_id, parsed in parse_cache.items():
            if not getattr(parsed, "ok", False):
                continue
            rcg._index_module(self.module_index, getattr(parsed, "module_path", None), file_id)
            self.file_symbols[file_id] = rcg._collect_file_symbols(parsed)
        self.trait_defaults = rcg._RustTraitDefaults(parse_cache, set(self.file_symbols))

    def resolve(self, file_id: str, call: Any, path: str) -> Tuple[str, str, Optional[str], List[str]]:
        rcg = self.rcg
        own = self.file_symbols.get(file_id)
        if own is None or not path:
            return "UNRESOLVED", "rust_non_path_callee", None, []
        caller_name = str(getattr(call, "caller_name", "") or "")
        caller_owner = getattr(call, "caller_owner", None)
        caller_scope = str(getattr(call, "caller_scope", None) or "").strip() or None
        body = rcg._caller_body(caller_name, caller_owner, caller_scope)
        possible: List[str] = []
        st, _conf, reason, _f, sym = rcg._resolve_rust_callee_path(
            path, own=own, own_file_id=file_id, caller_owner=caller_owner, file_symbols=self.file_symbols,
            module_index=self.module_index, caller_body=body, trait_defaults=self.trait_defaults,
            possible_out=possible, site=rcg._SiteFacts(call, file_id, body),
        )
        return st, reason, sym, sorted(set(possible))

    def expand(self, file_id: str, path: str) -> Optional[str]:
        """Full external path of a use-resolved path (`Router::new` ->
        `axum::Router::new`); None for internal / unknown heads."""
        own = self.file_symbols.get(file_id)
        if own is None or not path:
            return None
        head, sep, rest = path.partition("::")
        if head in ("crate", "self", "super", "Self"):
            return None
        if head in own.use_alias_to_path:
            full = own.use_alias_to_path[head] + (sep + rest if sep else "")
        elif sep and head in getattr(own, "use_module_aliases", {}):
            # `use axum::middleware::{self}` then `middleware::from_fn`
            full = own.use_module_aliases[head] + sep + rest
        else:
            full = path
        first = full.split("::", 1)[0]
        if first in ("crate", "self", "super") or first == own.crate_name:
            return None
        return full


def _caller_symbol(file_id: str, call: Any) -> str:
    from analyzer.rust.rust_call_graph import _local_fn_symbol
    from analyzer_store.call_graph_types import make_symbol_id

    caller_name = str(getattr(call, "caller_name", "") or "")
    owner = getattr(call, "caller_owner", None)
    scope = str(getattr(call, "caller_scope", None) or "").strip() or None
    if scope and not owner:
        return _local_fn_symbol(file_id, scope, caller_name)
    return make_symbol_id(file_id, qualifier_chain=[owner] if owner else [], name=caller_name)


def rust_registrations(
    *,
    parse_cache: Mapping[str, Any],
    calls: Sequence[Any],
    detection: Any,
    value_mounts_out: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    res = _Resolver(parse_cache)
    first: Dict[Tuple[str, int, str, str], List[Any]] = {}
    for rc in calls or ():
        first.setdefault((rc.caller_file, int(rc.line or 0), rc.caller_symbol, str(rc.callee_name or "")), []).append(rc)

    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "cargo"))

    def path_identity(fid: str, call: Any, csym: str, path: str, line: int) -> Optional[str]:
        """Proven external identity of a path callee: the call graph says
        EXTERNAL (never a same-file / imported internal fn) and the path
        expands through `use` to an external crate."""
        hits = first.get((fid, line, csym, path)) or []
        if hits and not all(h.status == "EXTERNAL" for h in hits):
            return None
        if not hits:
            st, _r, _s, _p = res.resolve(fid, call, path)
            if st != "EXTERNAL":
                return None
        return res.expand(fid, path)

    def handler_target(fid: str, call: Any, csym: str, a: Mapping[str, Any]) -> Dict[str, Any]:
        kind = a.get("kind")
        if kind == "closure" and a.get("closure"):
            return {"status": ff.EXACT, "symbol": f"{csym}.<closure#{a['closure']}>", "reason": "rust_closure_handler",
                    "anonymous": True}
        if kind == "ref" and isinstance(a.get("recv"), Mapping):
            return handler_target(fid, call, csym, a["recv"])
        if kind == "path" and a.get("value"):
            if a.get("binding"):
                return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
            st, reason, sym, possible = res.resolve(fid, call, str(a["value"]))
            if st == "RESOLVED_INTERNAL" and sym:
                return {"status": ff.EXACT, "symbol": sym, "reason": reason}
            if st == "AMBIGUOUS" and len(possible) >= 2:
                return {"status": ff.AMBIGUOUS, "candidates": possible, "reason": reason}
            if st == "EXTERNAL":
                full = res.expand(fid, str(a["value"]))
                if full:
                    return {"status": ff.EXTERNAL, "external_symbol": full, "reason": reason}
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "resolver_reason": reason}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}

    def spec_expansions(fid: str, call: Any, csym: str, a: Mapping[str, Any]) -> Optional[List[Tuple[str, str, Mapping[str, Any], int]]]:
        """Method-router spec argument -> [(framework, method, handler arg,
        col)] or None when the spec is not proven (a local `get`)."""
        out: List[Tuple[str, str, Mapping[str, Any], int]] = []
        cur: Optional[Mapping[str, Any]] = a
        line = int(a.get("line") or 0)
        while isinstance(cur, Mapping):
            k = cur.get("kind")
            if k == "call":
                ident = path_identity(fid, call, csym, str(cur.get("value") or ""), int(cur.get("line") or line))
                spec = _SPEC_FNS.get(ident or "")
                if spec is None:
                    return None
                hargs = cur.get("args") or []
                if hargs:
                    out.append((spec[0], spec[1], hargs[0], int(cur.get("col") or 0)))
                    return out
                # `web::get()` without handler: only valid as `.to(h)`'s receiver
                return None
            if k == "method_call":
                name = str(cur.get("name") or "")
                recv = cur.get("recv")
                hargs = cur.get("args") or []
                if name == "to" and isinstance(recv, Mapping) and recv.get("kind") == "call" and not recv.get("args"):
                    ident = path_identity(fid, call, csym, str(recv.get("value") or ""), int(recv.get("line") or line))
                    spec = _SPEC_FNS.get(ident or "")
                    if spec is None or not hargs:
                        return None
                    out.append((spec[0], spec[1], hargs[0], int(cur.get("col") or 0)))
                    return out
                if name in _VERBS + ("any",) and hargs:
                    out.append(("", name.upper() if name != "any" else "*", hargs[0], int(cur.get("col") or 0)))
                    cur = recv
                    continue
                return None
            return None
        return None

    engine = Engine(language="rust", adapter=ADAPTER, rules=RULES, constructors=CONSTRUCTORS,
                    registrar_leaves=_REGISTRAR_LEAVES, detected=detected)
    warp_candidates: List[Tuple[str, Any, str]] = []
    # fns whose result is passed as a mount value (`nest("/v2", api())`,
    # `.service(scope())`): routers built there have an unknown prefix
    mounted_fns: set = set()
    # A router mounted as the RESULT of a function of the repository (`.nest("/api", api())`): the mounted
    # value is the one router that function builds. root sites by building function, and the mount arguments
    # waiting for them (the function may be read after its caller).
    roots_by_fn: Dict[str, List[Site]] = {}
    fn_result_args: List[Tuple[Arg, str]] = []
    by_key: Dict[Tuple[str, int, int], Any] = {}
    for fid, parsed in parse_cache.items():
        for call in getattr(parsed, "calls", None) or ():
            if getattr(call, "pos", None):
                by_key[(fid, int(call.pos[0]), int(call.pos[1]))] = call
            if str(getattr(call, "method_name", "") or "") in ("nest", "merge", "service", "nest_service"):
                for a in getattr(call, "args", None) or ():
                    if isinstance(a, Mapping) and a.get("kind") == "call" and a.get("value"):
                        st, _r, sym, _p = res.resolve(fid, call, str(a["value"]))
                        if st == "RESOLVED_INTERNAL" and sym:
                            mounted_fns.add(sym)
    for fid in sorted(parse_cache):
        parsed = parse_cache[fid]
        if not getattr(parsed, "ok", False):
            continue
        for call in getattr(parsed, "calls", None) or ():
            if not getattr(call, "pos", None):
                continue
            expr_line = int(getattr(call, "line", 0) or 0)
            line, col = int(call.pos[0]), int(call.pos[1])
            csym = _caller_symbol(fid, call)
            kind = str(getattr(call, "kind", "") or "")
            raw_args = list(getattr(call, "args", None) or ())
            if kind == "call":
                ident = path_identity(fid, call, csym, str(getattr(call, "callee_path", "") or ""), expr_line)
                if ident in CONSTRUCTORS:
                    args = [_arg(a) for a in raw_args]
                    # a router built in a fn that returns a value may be
                    # nested / merged by its caller: prefix unknown unless
                    # a mount of this very value is proven
                    escapes = csym in mounted_fns
                    root_site = Site(language="rust", file=fid, line=line, col=col, caller_symbol=csym,
                                     leaf=ident.rsplit("::", 1)[-1], args=args, registrar=ident, raw=ident,
                                     escapes=escapes, inputs=("rustparser.call_args", "rust.use_paths"))
                    if ident == "poem_openapi::OpenApiService::new":
                        root_site.record_root = True  # type: ignore[attr-defined]
                        root_site._raw_args = raw_args  # type: ignore[attr-defined]
                    engine.add(root_site)
                    roots_by_fn.setdefault(csym, []).append(root_site)
                continue
            leaf = str(getattr(call, "method_name", "") or "")
            site = Site(language="rust", file=fid, line=line, col=col, caller_symbol=csym, leaf=leaf,
                        raw=f"{getattr(call, 'receiver', '')}.{leaf}", inputs=("rustparser.call_args", "rust.use_paths"))
            rc_ = getattr(call, "recv_call", None)
            if isinstance(rc_, Mapping) and rc_.get("col"):
                site.recv_site = (fid, int(rc_.get("line") or line), int(rc_["col"]))
            elif getattr(call, "recv_binding", None):
                rb = call.recv_binding
                site.recv_site = (fid, int(rb[0]), int(rb[1]))
            else:
                site.recv_unknown = "receiver_not_traced"
            args: List[Arg] = []
            for a in raw_args:
                arg = _arg(a)
                if arg.kind in ("path", "closure", "ref"):
                    arg.target = handler_target(fid, call, csym, a)
                    if a.get("binding"):
                        arg.target = dict(arg.target, value_site=(fid, int(a["binding"][0]), int(a["binding"][1])))
                elif arg.kind in ("call", "method_call") and a.get("col"):
                    arg.target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression",
                                  "value_site": (fid, int(a.get("line") or line), int(a["col"]))}
                    if arg.kind == "call" and a.get("value") and leaf in ("nest", "merge", "service", "nest_service"):
                        st_fn, _r_fn, sym_fn, _p_fn = res.resolve(fid, call, str(a["value"]))
                        if st_fn == "RESOLVED_INTERNAL" and sym_fn:
                            fn_result_args.append((arg, str(sym_fn)))
                    if arg.kind == "call" and a.get("value"):
                        # FW-22: a layer / wrap value built by an external
                        # constructor, or a `from_fn(f)` middleware adapter
                        mw_ident = path_identity(fid, call, csym, str(a["value"]), int(a.get("line") or line))
                        if mw_ident in _MW_WRAPPERS and (a.get("args") or []):
                            arg.target["mw_wrapped"] = handler_target(fid, call, csym, a["args"][0])
                        elif mw_ident:
                            arg.target["mw_external"] = mw_ident
                args.append(arg)
            site.args = args
            if site.key not in engine.sites:  # a spec site of an outer `.route` keeps its key
                engine.add(site)
            # method-router specs: one ROUTE_HANDLER site per (method, handler)
            if leaf in ("route", "at") and len(raw_args) >= 2 and isinstance(raw_args[0], Mapping):
                exp = spec_expansions(fid, call, csym, raw_args[1])
                path_arg = _arg(raw_args[0])
                path_arg.index = 0
                if exp is None:
                    unk = Arg(index=1, kind="other", raw="method_router",
                              target={"status": ff.UNRESOLVED, "reason": "unsupported_form"})
                    exp_sites = [("", DYN, None, unk, col + 1)]
                else:
                    exp_sites = [(fw, m, h, None, c_) for fw, m, h, c_ in exp]
                for fw, method, h, pre, c_ in exp_sites:
                    harg = pre
                    if harg is None:
                        harg = _arg(h)
                        harg.index = 1
                        harg.target = handler_target(fid, call, csym, h)
                    spec_site = Site(language="rust", file=fid, line=line, col=c_ or col + 1, caller_symbol=csym,
                                     leaf=leaf, args=[path_arg, harg], method_override=method,
                                     raw=site.raw, inputs=site.inputs)
                    spec_site.recv_site = site.recv_site
                    spec_site.recv_unknown = site.recv_unknown
                    spec_site.registrar = None
                    spec_site._spec = True  # type: ignore[attr-defined]
                    engine.add(spec_site)
            if leaf in ("route",) and len(raw_args) == 1:
                # actix `Resource::route(web::get().to(h))`
                exp = spec_expansions(fid, call, csym, raw_args[0])
                for fw, method, h, c_ in exp or ():
                    harg = _arg(h)
                    harg.index = 1
                    harg.target = handler_target(fid, call, csym, h)
                    spec_site = Site(language="rust", file=fid, line=line, col=c_, caller_symbol=csym, leaf="route",
                                     args=[Arg(index=0, kind="string", value=""), harg], method_override=method,
                                     raw=site.raw, inputs=site.inputs)
                    spec_site.recv_site = site.recv_site
                    spec_site._spec = True  # type: ignore[attr-defined]
                    engine.add(spec_site)
            if leaf in ("map", "and_then", "then"):
                warp_candidates.append((fid, call, csym))

    # spec sites take their rule from the receiver's framework
    orig_rule_for = engine.rule_for

    def rule_for(site: Site, recv: Any) -> Optional[Rule]:
        if getattr(site, "_spec", False):
            if recv is None or not recv.vtype:
                return None
            fw = recv.framework
            return RULES.get(_SPEC_RULE.get(fw, ""))
        return orig_rule_for(site, recv)

    engine.rule_for = rule_for  # type: ignore[assignment]

    # Warp filter chains: `warp::path("a").and(warp::get()).and_then(h)`
    for fid, call, csym in warp_candidates:
        chain_paths: List[str] = []
        method: Optional[str] = None
        rooted = False
        cur = getattr(call, "recv_call", None)
        seen = 0
        while isinstance(cur, Mapping) and seen < 12:
            seen += 1
            node = by_key.get((fid, int(cur.get("line") or 0), int(cur.get("col") or 0)))
            if node is None:
                break
            if str(getattr(node, "kind", "")) == "call":
                ident = path_identity(fid, node, csym, str(getattr(node, "callee_path", "") or ""), int(node.line or 0))
                if ident in _WARP_PATH:
                    rooted = True
                    lit = next(iter(getattr(node, "args", None) or ()), None)
                    chain_paths.insert(0, str(lit.get("value")) if isinstance(lit, Mapping) and lit.get("kind") == "str" else DYN)
                elif ident in _WARP_METHODS:
                    rooted, method = True, method or _WARP_METHODS[ident]
                break
            for x in getattr(node, "args", None) or ():
                if isinstance(x, Mapping) and x.get("kind") == "call":
                    ident = path_identity(fid, node, csym, str(x.get("value") or ""), int(x.get("line") or 0))
                    if ident in _WARP_METHODS:
                        method = _WARP_METHODS[ident]
                    elif ident in _WARP_PATH:
                        lit = next(iter(x.get("args") or ()), None)
                        chain_paths.insert(0, str(lit.get("value")) if isinstance(lit, Mapping) and lit.get("kind") == "str" else DYN)
            cur = getattr(node, "recv_call", None)
        if not rooted:
            continue
        raw_args = list(getattr(call, "args", None) or ())
        if not raw_args:
            continue
        harg = _arg(raw_args[0])
        harg.index = 1
        harg.target = handler_target(fid, call, csym, raw_args[0])
        path = "/" + "/".join(p.strip("/") for p in chain_paths if p) if chain_paths else DYN
        site = Site(language="rust", file=fid, line=int(call.pos[0]), col=int(call.pos[1]), caller_symbol=csym,
                    leaf=str(call.method_name), registrar="warp.route", method_override=method or "*",
                    args=[Arg(index=0, kind="string", value=path), harg], static_root=True,
                    raw=f"{call.receiver}.{call.method_name}", inputs=("rustparser.call_args", "rust.use_paths"))
        engine.add(site)
    for arg, sym_fn in fn_result_args:
        built = roots_by_fn.get(sym_fn) or []
        if len(built) == 1:   # exactly one router is built there: it is what the call returns
            arg.target = dict(arg.target or {}, value_site=built[0].key)
    regs, diags = engine.run()
    if value_mounts_out is not None:
        value_mounts_out.extend(dict(m, kind="value_mount") for m in engine.value_mounts)
        for key, (pre, exact, chain) in sorted(engine.root_prefixes.items()):
            site = engine.sites[key]
            value_mounts_out.append({
                "kind": "openapi_root", "framework": "poem", "file": site.file, "line": site.line,
                "prefix": pre, "exact": exact, "chain": chain,
                "api_args": [dict(a) for a in getattr(site, "_raw_args", ()) if isinstance(a, Mapping)],
            })
    for r in regs:
        t = r.get("target") or {}
        t.pop("value_site", None)
        t.pop("mw_wrapped", None)
        t.pop("mw_external", None)
        if t.get("anonymous"):
            r.setdefault("attributes", {})["handler"] = {"anonymous": True}
        if r.get("framework") == "warp":
            route = (r.get("attributes") or {}).get("route") or {}
            route["path_note"] = "warp_filter_chain"
    return regs, diags


def _arg(a: Mapping[str, Any]) -> Arg:
    kind = str(a.get("kind") or "other")
    norm = {"str": "string"}.get(kind, kind)
    arg = Arg(index=int(a.get("index") or 0), kind=norm, value=a.get("value"), name=a.get("name"),
              partial=bool(a.get("truncated")))
    arg.raw = str(a.get("value") or a.get("name") or kind)
    return arg
