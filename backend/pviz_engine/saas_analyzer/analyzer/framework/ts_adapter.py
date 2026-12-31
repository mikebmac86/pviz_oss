# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_adapter.py
"""
TS/JS imperative route adapters (FW-13, campaign PVIZ-FRAMEWORK-20261020,
pass F02): Express, Koa + @koa/router / koa-router, Fastify, Hono, Elysia,
h3.

Registrar proof is value flow from an IMPORT of the package specifier:
an ESM import binding (default / named / namespace) or a CommonJS
`require('<spec>')` binding, followed through `const x = <call>` bindings,
fluent chains and scope callbacks to the receiver of the registering call.
Identifier visibility is lexical: the innermost declaration of the name
(lexical bindings, parameters, callback parameters) decides; a name bound
anywhere between the use and the import / module binding is not the
framework value. So a local object with a `.get()` method -- or `app` re-
declared as a parameter -- never proves a registrar (an unproven call on a
known registrar leaf in a file of a detected framework is a
`registrar_unproven` diagnostics row).

Handlers (FW-08) are resolved by the TS/JS call resolver itself
(`build_ts_js_call_graph` on synthetic value-reference records, arity
agnostic): `h`, `ns.h`, `Ctrl.h`, `this.h`. Inline arrow / function
callbacks are EXACT `<file>#<anonymous#N>` scope identities (flagged
`anonymous`: the call graph attributes the calls inside them to the
enclosing callable). `express.static(..)` and other package values are
EXTERNAL; anything computed is UNRESOLVED.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.imperative import Arg, Engine, Rule, Site
from analyzer_store import framework_facts as ff

ADAPTER = "ts.imperative@1"

_VERBS = ("get", "post", "put", "patch", "delete", "options", "head")


def _route_rules(fw: str, vtype: str, verbs: Sequence[str], *, handler: str = "last", returns: Optional[str] = None,
                 any_leaf: Optional[str] = None) -> Dict[str, Rule]:
    out: Dict[str, Rule] = {}
    for v in verbs:
        out[f"{vtype}.{v}"] = Rule(fw, "route", method=v.upper(), path_arg=0, handler=handler, returns=returns,
                                   rule=f"{fw}.{v}")
    if any_leaf:
        out[f"{vtype}.{any_leaf}"] = Rule(fw, "route", method="*", path_arg=0, handler=handler, returns=returns,
                                          rule=f"{fw}.{any_leaf}")
    return out


def _rules() -> Tuple[Dict[str, Rule], Dict[str, Rule]]:
    r: Dict[str, Rule] = {}
    c: Dict[str, Rule] = {}
    # Express
    c["express:default()"] = Rule("express", "root", returns="express.App", rule="express.app")
    for k in ("express:default.Router()", "express:Router()"):
        c[k] = Rule("express", "root", returns="express.Router", sub_router=True, rule="express.Router")
    for vt in ("express.App", "express.Router"):
        r.update(_route_rules("express", vt, _VERBS, any_leaf="all"))
        r[f"{vt}.use"] = Rule("express", "mount", prefix_arg=0, value_arg=-1, prefix_optional=True, rule="express.use",
                              mw_on_value=True, matcher_kind="prefix")
        r[f"{vt}.route"] = Rule("express", "builder", prefix_arg=0, returns="express.Route", rule="express.route")
    r.update(_route_rules("express", "express.Route", _VERBS, returns="same", any_leaf="all"))
    for v in _VERBS + ("all",):
        r[f"express.Route.{v}"] = Rule("express", "route", method=v.upper() if v != "all" else "*", handler="last",
                                       returns="same", rule=f"express.route.{v}")
    # Koa + routers
    c["new koa:default"] = Rule("koa", "root", returns="koa.App", rule="koa.app")
    for spec in ("@koa/router", "koa-router"):
        c[f"new {spec}:default"] = Rule("koa", "root", returns="koa.Router", sub_router=True, prefix_arg=0,
                                        prefix_field="prefix", rule="koa.Router")
    r.update(_route_rules("koa", "koa.Router", _VERBS + ("del",), any_leaf="all", returns="same"))
    r["koa.Router.del"] = Rule("koa", "route", method="DELETE", path_arg=0, returns="same", rule="koa.del")
    r["koa.Router.prefix"] = Rule("koa", "scope", prefix_arg=0, returns="same", rule="koa.prefix")
    r["koa.Router.use"] = Rule("koa", "mount", prefix_arg=0, value_arg=-1, prefix_optional=True, rule="koa.router.use",
                               mw_on_value=True, matcher_kind="prefix")
    r["koa.App.use"] = Rule("koa", "mount", value_arg=0, rule="koa.use", mw_on_value=True)
    # Fastify
    for k in ("fastify:default()", "fastify:fastify()", "fastify:Fastify()"):
        c[k] = Rule("fastify", "root", returns="fastify.App", rule="fastify.app")
    r.update(_route_rules("fastify", "fastify.App", _VERBS, any_leaf="all"))
    r["fastify.App.route"] = Rule("fastify", "route", object_fields=("method", "url", "handler"), rule="fastify.route")
    r["fastify.App.register"] = Rule("fastify", "scope", callback_arg=0, prefix_arg=1, prefix_field="prefix",
                                     rule="fastify.register")
    # FW-22 (pass F05): lifecycle hooks are ordered request / reply phases
    r["fastify.App.addHook"] = Rule("fastify", "middleware", phase_arg=0, mw_from=1, rule="fastify.addHook")
    # Hono
    c["new hono:Hono"] = Rule("hono", "root", returns="hono.App", rule="hono.app")
    r.update(_route_rules("hono", "hono.App", _VERBS, any_leaf="all", returns="same"))
    r["hono.App.on"] = Rule("hono", "route", method_arg=0, path_arg=1, returns="same", rule="hono.on")
    r["hono.App.route"] = Rule("hono", "mount", prefix_arg=0, value_arg=1, returns="same", rule="hono.route")
    r["hono.App.basePath"] = Rule("hono", "scope", prefix_arg=0, returns="hono.App", rule="hono.basePath")
    r["hono.App.use"] = Rule("hono", "middleware", matcher_arg=0, matcher_optional=True, matcher_kind="glob",
                             returns="same", rule="hono.use")
    # Elysia
    c["new elysia:Elysia"] = Rule("elysia", "root", returns="elysia.App", prefix_arg=0, prefix_field="prefix",
                                  rule="elysia.app")
    r.update(_route_rules("elysia", "elysia.App", _VERBS, handler="1", any_leaf="all", returns="same"))
    r["elysia.App.group"] = Rule("elysia", "scope", prefix_arg=0, callback_arg=-1, returns="same", rule="elysia.group")
    r["elysia.App.use"] = Rule("elysia", "mount", value_arg=0, returns="same", rule="elysia.use")
    # h3
    c["h3:createApp()"] = Rule("nitro_h3", "root", returns="h3.App", rule="h3.app")
    c["h3:createRouter()"] = Rule("nitro_h3", "root", returns="h3.Router", sub_router=True, rule="h3.router")
    r.update(_route_rules("nitro_h3", "h3.Router", _VERBS, handler="1", returns="same", any_leaf="use"))
    r["h3.App.use"] = Rule("nitro_h3", "mount", prefix_arg=0, value_arg=-1, prefix_optional=True, rule="h3.use",
                           mw_on_value=True, matcher_kind="prefix")
    return r, c


RULES, CONSTRUCTORS = _rules()

_REGISTRAR_LEAVES = {
    "express": _VERBS + ("all", "use", "route"),
    "koa": _VERBS + ("all",),
    "fastify": _VERBS + ("all", "route", "register"),
    "hono": _VERBS + ("all", "route"),
    "elysia": _VERBS + ("all", "group"),
    "nitro_h3": _VERBS,
}
_FW_PACKAGES = {
    "express": ("express",), "koa": ("koa", "@koa/router", "koa-router"), "fastify": ("fastify",),
    "hono": ("hono",), "elysia": ("elysia",), "nitro_h3": ("h3",),
}
# handler wrappers: the registered handler is the wrapped argument
_WRAPPERS = {("h3", "eventHandler"), ("h3", "defineEventHandler")}


class _FileScopes:
    """Lexical visibility for one file: innermost-binding lookups."""

    def __init__(self, bindings: Sequence[Mapping[str, Any]], decls: Sequence[Mapping[str, Any]]) -> None:
        self.scoped: Dict[str, List[Tuple[int, int]]] = {}
        for b in bindings or ():
            if isinstance(b, Mapping) and b.get("name") is not None and isinstance(b.get("scope_start"), int):
                self.scoped.setdefault(str(b["name"]), []).append((int(b["scope_start"]), int(b["scope_end"])))
        for d in decls or ():
            # owner-less nested function declarations shadow too
            if isinstance(d, Mapping) and not d.get("owner_class") and isinstance(d.get("scope_start"), int):
                self.scoped.setdefault(str(d.get("name")), []).append((int(d["scope_start"]), int(d["scope_end"])))

    def innermost(self, name: str, pos: int) -> Optional[Tuple[int, int]]:
        best: Optional[Tuple[int, int]] = None
        for s, e in self.scoped.get(name, ()):
            if s <= pos < e and (best is None or (e - s) < (best[1] - best[0])):
                best = (s, e)
        return best


def _arg_of(raw: Mapping[str, Any]) -> Arg:
    kind = str(raw.get("kind") or "other")
    a = Arg(index=int(raw.get("index") or 0), kind=kind, value=raw.get("value"), partial=bool(raw.get("partial")),
            name=raw.get("name"))
    if kind == "string" and raw.get("truncated"):
        a.partial = True
    obj = raw.get("object") if isinstance(raw.get("object"), Mapping) else None
    a.raw = (f"{obj.get('text')}.{raw.get('name')}" if obj and raw.get("name") else
             str(raw.get("name") or raw.get("value") or kind))
    for k, v in (raw.get("fields") or {}).items():
        if isinstance(v, Mapping):
            a.fields[str(k)] = _arg_of(v)
    a.args = [_arg_of(x) for x in raw.get("args") or () if isinstance(x, Mapping)]
    a.params = tuple(str(p) for p in raw.get("params") or ())
    rng = raw.get("range")
    if isinstance(rng, list) and len(rng) == 2:
        a.span = (int(rng[0]), int(rng[1]))
    return a


def ts_registrations(
    *,
    call_sites_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    const_literals_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    raw_imports_by_file: Mapping[str, Sequence[Any]],
    graph_inputs: Mapping[str, Any],
    detection: Any,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    from analyzer.ts.ts_js_call_graph import VALUE_REFERENCE_ARG_COUNT, build_ts_js_call_graph
    from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

    lex = graph_inputs.get("lexical_bindings_by_file") or {}
    decls = graph_inputs.get("decls_by_file") or {}
    resolved_imports = graph_inputs.get("resolved_imports_by_file") or {}
    exports = graph_inputs.get("export_evidence_by_file") or {}
    scopes = {f: _FileScopes(lex.get(f) or (), decls.get(f) or ()) for f in call_sites_by_file}

    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "npm"))

    # ---- import bindings (module scope) -----------------------------------------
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

    # module-scope assignments and require() bindings
    sites_raw: Dict[Tuple[str, int], Mapping[str, Any]] = {}
    module_assign: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
    scoped_assign: Dict[Tuple[str, str, Tuple[int, int]], List[Mapping[str, Any]]] = {}
    for f in sorted(call_sites_by_file):
        for rec in call_sites_by_file[f] or ():
            if not isinstance(rec, Mapping):
                continue
            sites_raw[(f, int(rec.get("site") or 0))] = rec
            asg = rec.get("assigned")
            if not isinstance(asg, Mapping):
                continue
            names = [str(asg["name"])] if asg.get("name") else list((asg.get("pattern") or {}).values())
            for nm in names:
                sc = scopes[f].innermost(nm, int(asg.get("decl_pos") or 0) + 1)
                if sc is None:
                    module_assign.setdefault((f, nm), []).append(rec)
                else:
                    scoped_assign.setdefault((f, nm, sc), []).append(rec)

    def require_spec(f: str, rec: Mapping[str, Any]) -> Optional[str]:
        callee = rec.get("callee") or {}
        args = rec.get("args") or []
        if callee.get("kind") == "ident" and callee.get("name") == "require" and not rec.get("new") and args \
                and args[0].get("kind") == "string" and scopes[f].innermost("require", int(rec.get("site") or 0)) is None:
            return str(args[0].get("value") or "")
        return None

    callback_args: Dict[str, Dict[Tuple[Any, ...], List[Tuple[Mapping[str, Any], Mapping[str, Any]]]]] = {}

    def _callback_args(f: str) -> Dict[Tuple[Any, ...], List[Tuple[Mapping[str, Any], Mapping[str, Any]]]]:
        idx = callback_args.get(f)
        if idx is None:
            idx = callback_args[f] = {}
            for rec in call_sites_by_file.get(f) or ():
                for a in rec.get("args") or ():
                    rng = a.get("range")
                    if a.get("kind") in ("arrow", "function") and isinstance(rng, list) and len(rng) == 2:
                        try:
                            idx.setdefault(tuple(rng), []).append((rec, a))
                        except TypeError:  # an unhashable bound never equals a scope's (int, int)
                            pass
        return idx

    def binding(f: str, name: str, pos: int) -> Optional[Tuple[str, Any]]:
        """("import", (spec, kind, imported, dst)) | ("site", rec) | ("param", (rec, arg)) | None."""
        sc = scopes[f].innermost(name, pos)
        if sc is not None:
            hits = scoped_assign.get((f, name, sc)) or []
            if len(hits) == 1 and str((hits[0].get("assigned") or {}).get("decl")) == "const":
                return "site", hits[0]
            # callback parameter of a call site argument?
            # Fork patch 0006: the arrow / function arguments of a file indexed once by their range (in call-site
            # order) instead of a scan of every call site per lookup, which is quadratic in a file's call sites.
            for rec, a in _callback_args(f).get(sc) or ():
                if name in (a.get("params") or ()):
                    return "param", (rec, a)
            return None
        hits = module_assign.get((f, name)) or []
        if len(hits) == 1:
            rec = hits[0]
            asg = rec.get("assigned") or {}
            spec = require_spec(f, rec)
            if spec is not None:
                pattern = asg.get("pattern") or {}
                imported = next((k for k, v in pattern.items() if v == name), None)
                dst = None
                for ri in resolved_imports.get(f) or ():
                    if getattr(ri, "spec", None) == spec and getattr(ri, "kind", "") == "require":
                        dst = getattr(ri, "dst_node_id", None)
                return "import", (spec, "named" if imported else "cjs", imported, dst)
            if str(asg.get("decl")) == "const":
                return "site", rec
            return None
        if name in imports.get(f, {}) and not hits:
            return "import", imports[f][name]
        return None

    # ---- registrar identity of constructor-shaped sites -----------------------
    def ctor_key(f: str, rec: Mapping[str, Any]) -> Optional[str]:
        callee = rec.get("callee") or {}
        pos = int(rec.get("site") or 0)
        new = bool(rec.get("new"))
        if callee.get("kind") == "ident":
            b = binding(f, str(callee.get("name") or ""), int(callee.get("pos") or pos))
            if b is None or b[0] != "import":
                return None
            spec, kind, imported, dst = b[1]
            if dst:
                return None
            nm = "default" if kind in ("default", "cjs", "namespace") else str(imported or callee.get("name"))
            return f"new {spec}:{nm}" if new else f"{spec}:{nm}()"
        if callee.get("kind") == "member":
            obj = rec.get("object") or {}
            if obj.get("kind") != "ident":
                return None
            b = binding(f, str(obj.get("name") or ""), int(obj.get("pos") or pos))
            if b is None or b[0] != "import" or b[1][3]:
                return None
            spec, kind, imported, _dst = b[1]
            base = "default" if kind in ("default", "cjs", "namespace") else str(imported)
            return f"new {spec}:{base}.{callee.get('name')}" if new else f"{spec}:{base}.{callee.get('name')}()"
        return None

    # ---- handler / value-reference resolution -------------------------------------
    synthetic: Dict[str, List[Dict[str, Any]]] = {}
    pending: Dict[Tuple[str, int, int], Dict[str, Any]] = {}

    def caller_of(rec: Mapping[str, Any]) -> Tuple[str, Optional[str], bool]:
        return str(rec.get("caller") or "<module>"), rec.get("owner_class"), bool(rec.get("is_static"))

    def want(f: str, rec: Mapping[str, Any], a: Mapping[str, Any], tag: Tuple[str, int, int]) -> None:
        cname, owner, is_static = caller_of(rec)
        kind = a.get("kind")
        r: Dict[str, Any] = {"caller_name": cname, "owner_class": owner, "caller_is_static": is_static,
                             "name": a.get("name"), "arg_count": VALUE_REFERENCE_ARG_COUNT,
                             "line": rec.get("line"), "pos": int(a.get("pos") or 0), "this_rebound": False}
        if kind == "ident":
            r["receiver_kind"] = "none"
        else:
            obj = a.get("object") or {}
            if obj.get("kind") == "this":
                r["receiver_kind"] = "this"
            elif obj.get("kind") == "ident":
                r["receiver_kind"], r["receiver_name"] = "simple_name", obj.get("name")
            else:
                return
        synthetic.setdefault(f, []).append(r)
        pending[tag] = r

    for (f, site_pos), rec in sorted(sites_raw.items()):
        for a in rec.get("args") or ():
            tag = (f, site_pos, int(a.get("index") or 0))
            if a.get("kind") in ("ident", "member") and a.get("name"):
                want(f, rec, a, tag)
            elif a.get("kind") == "call" and a.get("args"):
                inner = a["args"][0]
                if inner.get("kind") in ("ident", "member") and inner.get("name"):
                    want(f, rec, inner, tag + (1,))
            elif a.get("kind") == "object":
                for fk, fv in sorted((a.get("fields") or {}).items()):
                    if isinstance(fv, Mapping) and fv.get("kind") in ("ident", "member") and fv.get("name") and fv.get("pos"):
                        want(f, rec, fv, tag + (fk,))
    second: Dict[Tuple[str, int], List[Any]] = {}
    if synthetic:
        gi = dict(graph_inputs)
        for rc_ in build_ts_js_call_graph(calls_by_file=synthetic, **gi):
            second.setdefault((rc_.caller_file, rc_.line or 0, rc_.callee_name or "", rc_.receiver or ""), []).append(rc_)
    by_pos: Dict[Tuple[str, int], Any] = {}
    # map synthetic records back by (file, pos): rebuild via the same order
    for f, recs in synthetic.items():
        for r in recs:
            key = (f, int(r.get("line") or 0), str(r.get("name") or ""), str(r.get("receiver_name") or ""))
            hits = second.get(key) or []
            outcomes = {(h.status, h.callee_symbol, tuple(h.possible_callee_symbols or ())) for h in hits}
            # identical outcomes (the same reference requested twice, e.g. as a
            # nested call's argument) are one answer; differing ones are not
            by_pos[(f, int(r["pos"]))] = hits[0] if len(outcomes) == 1 else (None if not hits else "multi")

    def value_target(f: str, rec: Mapping[str, Any], a: Mapping[str, Any]) -> Dict[str, Any]:
        kind = a.get("kind")
        if kind in ("arrow", "function"):
            anon = a.get("anon")
            if anon:
                return {"status": ff.EXACT, "symbol": make_symbol_id(f, name=str(anon)), "reason": "ts_js_inline_callback",
                        "anonymous": True}
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form"}
        if kind == "ident":
            b = binding(f, str(a.get("name") or ""), int(a.get("pos") or 0))
            if b is not None and b[0] == "site":
                return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "value_site": (f, int(b[1].get("line") or 0), int(b[1].get("col") or 0))}
            if b is not None and b[0] == "import" and not b[1][3]:
                return {"status": ff.EXTERNAL, "external_symbol": f"{b[1][0]}:{b[1][2] or 'default'}", "reason": "ts_js_external_import_value"}
            if b is not None and b[0] == "param":
                return {"status": ff.UNRESOLVED, "reason": "parameter_value"}
            if b is not None and b[0] == "import" and b[1][3]:
                vs = exported_value_site(str(b[1][3]), b[1][1], b[1][2])
                if vs is not None:
                    return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "value_site": vs}
        if kind == "member":
            obj = a.get("object") or {}
            if obj.get("kind") == "ident":
                b = binding(f, str(obj.get("name") or ""), int(obj.get("pos") or 0))
                if b is not None and b[0] == "import" and not b[1][3]:
                    return {"status": ff.EXTERNAL, "external_symbol": f"{b[1][0]}:{b[1][2] or 'default'}.{a.get('name')}",
                            "reason": "ts_js_external_member_value"}
                if b is not None and b[0] == "site":
                    return {"status": ff.UNRESOLVED, "reason": "dynamic_expression",
                            "value_site": (f, int(b[1].get("line") or 0), int(b[1].get("col") or 0))}
        if kind in ("ident", "member"):
            rc = by_pos.get((f, int(a.get("pos") or 0)))
            if rc is None or rc == "multi":
                return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
            if rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol:
                return {"status": ff.EXACT, "symbol": rc.callee_symbol, "reason": rc.reason}
            if rc.status == "AMBIGUOUS" and len(set(rc.possible_callee_symbols or ())) >= 2:
                return {"status": ff.AMBIGUOUS, "candidates": sorted(set(rc.possible_callee_symbols)), "reason": rc.reason}
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "resolver_reason": rc.reason}
        if kind in ("call", "new"):
            obj = a.get("object") or {}
            callee_ident = None
            # `eventHandler(h)` (h3) / `express.static(..)` / `router.routes()`
            nested = {"callee": {"kind": "member" if obj else "ident", "name": a.get("name"),
                                 "pos": int(a.get("site") or 0)}, "object": obj, "site": a.get("site"), "new": kind == "new"}
            key = ctor_key(f, nested)
            if key is not None:
                spec = key.split(":", 1)[0].replace("new ", "")
                leaf = key.rsplit(":", 1)[1].rstrip("()").split(".")[-1]
                if (spec, leaf) in _WRAPPERS and a.get("args"):
                    inner = a["args"][0]
                    if inner.get("kind") in ("ident", "member"):
                        return value_target_nested(f, rec, inner)
                    return value_target(f, rec, inner)
                return {"status": ff.EXTERNAL, "external_symbol": key, "reason": "ts_js_external_handler_value"}
            if obj.get("kind") == "ident":
                b = binding(f, str(obj.get("name") or ""), int(obj.get("pos") or 0))
                if b is not None and b[0] == "site":
                    # `router.routes()`, `router.handler`: the router value itself
                    return {"status": ff.UNRESOLVED, "reason": "dynamic_expression",
                            "value_site": (f, int(b[1].get("line") or 0), int(b[1].get("col") or 0))}
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}

    def value_target_nested(f: str, rec: Mapping[str, Any], inner: Mapping[str, Any]) -> Dict[str, Any]:
        rc = by_pos.get((f, int(inner.get("pos") or 0)))
        if rc is not None and rc != "multi" and rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol:
            return {"status": ff.EXACT, "symbol": rc.callee_symbol, "reason": rc.reason}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}

    def exported_value_site(dst: str, kind: str, imported: Optional[str]) -> Optional[Tuple[str, int, int]]:
        ev = exports.get(dst) or {}
        local: Optional[str] = None
        if kind in ("default", "cjs"):
            d = ev.get("default") or {}
            if d.get("kind") == "local":
                local = str(d.get("name"))
        elif kind == "named" and imported:
            le = ev.get("local_exports") or {}
            if imported in le:
                local = str(le[imported])
            elif imported in (ev.get("declared_exports") or ()):
                local = imported
        if not local or dst not in call_sites_by_file:
            return None
        hits = module_assign.get((dst, local)) or []
        if len(hits) == 1 and str((hits[0].get("assigned") or {}).get("decl")) == "const":
            return (dst, int(hits[0].get("line") or 0), int(hits[0].get("col") or 0))
        return None

    # ---- normalized sites --------------------------------------------------------
    # Fork patch 0013: a file's module-scope assignments indexed once (in module_assign order) and the
    # answer kept per file. file_frameworks is asked for every call site (imperative.Engine
    # ._unproven_framework) and used to scan the module assignments of the whole repository each time:
    # quadratic in the repository's size (P8/P9: nodejs/node, test tree with 100k call sites).
    module_assign_by_file: Dict[str, List[Mapping[str, Any]]] = {}
    for (ff_, _nm), recs in module_assign.items():
        module_assign_by_file.setdefault(ff_, []).extend(recs)
    frameworks_of_file: Dict[str, set] = {}

    def file_frameworks(rel: str) -> set:
        """Frameworks whose package is imported (ESM or require) in `rel`."""
        hit = frameworks_of_file.get(rel)
        if hit is not None:
            return set(hit)
        specs = {v[0] for v in imports.get(rel, {}).values()}
        for rec in module_assign_by_file.get(rel, ()):
            sp = require_spec(rel, rec)
            if sp:
                specs.add(sp)
        out = set()
        for fw, pkgs in _FW_PACKAGES.items():
            if any(sp == p or sp.startswith(p + "/") for sp in specs for p in pkgs):
                out.add(fw)
        frameworks_of_file[rel] = out
        return set(out)

    engine = Engine(language="typescript_javascript", adapter=ADAPTER, rules=RULES, constructors=CONSTRUCTORS,
                    registrar_leaves=_REGISTRAR_LEAVES, detected=detected, file_frameworks=file_frameworks)
    key_of = {k: (k[0], int(v.get("line") or 0), int(v.get("col") or 0)) for k, v in sites_raw.items()}
    for (f, site_pos), rec in sorted(sites_raw.items()):
        callee = rec.get("callee") or {}
        leaf = str(callee.get("name") or "")
        cname, owner, is_static = caller_of(rec)
        qual = ts_js_member_name(owner, cname, is_static) if owner else cname
        args: List[Arg] = []
        for a in rec.get("args") or ():
            arg = _arg_of(a)
            if a.get("kind") == "ident" and a.get("name"):
                b = binding(f, str(a["name"]), int(a.get("pos") or 0))
                lits = [c for c in const_literals_by_file.get(f) or () if c.get("name") == a["name"]]
                if b is None and lits:
                    sc = scopes[f].innermost(str(a["name"]), int(a.get("pos") or 0))
                    for c in lits:
                        csc = (c.get("scope_start"), c.get("scope_end"))
                        if (sc is None and c.get("scope_start") is None) or (sc is not None and csc == sc):
                            arg.kind, arg.value = "const_ref", c.get("value")
                            break
            if arg.kind not in ("string", "const_ref", "template", "number", "bool", "null", "undefined", "concat", "object", "array"):
                arg.target = value_target(f, rec, a)
            elif arg.kind == "object":
                for fk, fa in list(arg.fields.items()):
                    raw_f = (a.get("fields") or {}).get(fk) or {}
                    if fa.kind in ("ident", "member", "arrow", "function", "call", "new"):
                        fa.target = value_target(f, rec, raw_f)
            arg.params = tuple(str(p) for p in a.get("params") or ())
            args.append(arg)
        site = Site(language="typescript_javascript", file=f, line=int(rec.get("line") or 0), col=int(rec.get("col") or 0),
                    caller_symbol=make_symbol_id(f, name=qual), leaf=leaf, args=args,
                    raw=f"{(rec.get('object') or {}).get('text')}.{leaf}" if rec.get("object") else leaf,
                    inputs=("ts.call_sites", "ts.import_bindings", "ts.call_graph"))
        site.registrar = ctor_key(f, rec)
        if site.registrar is not None and site.registrar not in CONSTRUCTORS:
            site.registrar = None if site.registrar not in RULES else site.registrar
        obj = rec.get("object") or {}
        if callee.get("kind") == "member":
            if obj.get("kind") in ("call", "new") and obj.get("site") is not None:
                k = (f, int(obj["site"]))
                site.recv_site = key_of.get(k)
            elif obj.get("kind") == "ident":
                b = binding(f, str(obj.get("name") or ""), int(obj.get("pos") or 0))
                if b is None:
                    site.recv_unknown = "unbound_receiver"
                elif b[0] == "site":
                    site.recv_site = key_of.get((f, int(b[1].get("site") or 0)))
                elif b[0] == "param":
                    prec, parg = b[1]
                    site.recv_param = (key_of.get((f, int(prec.get("site") or 0))), int(parg.get("index") or 0))
                elif b[0] == "import" and b[1][3]:
                    vs = exported_value_site(str(b[1][3]), b[1][1], b[1][2])
                    if vs is not None:
                        site.recv_site = vs
                    else:
                        site.recv_unknown = "imported_value_unresolved"
                else:
                    site.recv_unknown = "import_value"
            else:
                site.recv_unknown = "expression_receiver"
        engine.add(site)
    regs, diags = engine.run()
    for r in regs:
        t = r.get("target") or {}
        if t.get("anonymous"):
            r.setdefault("attributes", {})["handler"] = {"anonymous": True}
        t.pop("value_site", None)
    return regs, diags
