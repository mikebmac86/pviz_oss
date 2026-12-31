# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/csharp/aspnet.py
"""ASP.NET Core framework adapter for the C# bucket (fork patch 0047).

Source-only and bounded: nothing is executed; only constructs the Roslyn helper bound
semantically to ASP.NET Core / Microsoft.Extensions.DependencyInjection symbols become
registrations (EXACT registrars). The same shapes without a semantic binding (syntax mode, missing
references) are `registrar_unproven` diagnostics, never registrations.

  detection          aspnetcore: any bound attribute / API of Microsoft.AspNetCore.* or a web project
  ROUTE_HANDLER      attribute routing (0056: [Route] inherited from repository base controllers; actions
                     with no template anywhere are conventionally routed, path UNRESOLVED):
                     [Http{Get,Post,Put,Delete,Patch,Head,Options}] / [Route] on
                     actions of controllers ([ApiController], [Controller] or a ControllerBase /
                     Controller subclass), combined with the controller's [Route] prefix
                     ([controller] / [action] tokens substituted); minimal APIs Map{Get,Post,Put,
                     Delete,Patch} with a literal route and a method-group handler
  MIDDLEWARE         UseMiddleware<T>() with a repository type (order = position among the caller's
                     UseMiddleware calls)
  DI_PROVIDER        Add{Scoped,Transient,Singleton} / TryAdd* with generic type arguments
  RUNTIME_ENTRY      static Main methods; files with top-level statements (dotnet runtime)

Not modelled (documented): conventional routes (MapControllerRoute patterns), route-group prefixes that are not
string literals or come through reassigned variables / other methods (literal MapGroup chains
in the same member are composed since 0054), endpoint filters, inline lambda handlers (registered with an UNRESOLVED
target), factory-based DI registrations, configuration-file based wiring.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

ADAPTER = "aspnetcore@1"
LANG = "csharp"
MVC = "Microsoft.AspNetCore.Mvc."
HTTP_ATTRS = {f"{MVC}Http{v}Attribute": v.upper() for v in ("Get", "Post", "Put", "Delete", "Patch", "Head", "Options")}
ROUTE_ATTR = f"{MVC}RouteAttribute"
CONTROLLER_MARKERS = {f"{MVC}ApiControllerAttribute", f"{MVC}ControllerAttribute"}
CONTROLLER_BASES = {f"{MVC}ControllerBase", f"{MVC}Controller"}
MAP_PREFIX = "Microsoft.AspNetCore.Builder.EndpointRouteBuilderExtensions.Map"
MAP_VERBS = {"MapGet": "GET", "MapPost": "POST", "MapPut": "PUT", "MapDelete": "DELETE", "MapPatch": "PATCH"}
USE_MIDDLEWARE = "Microsoft.AspNetCore.Builder.UseMiddlewareExtensions.UseMiddleware"
DI_EXT = ("Microsoft.Extensions.DependencyInjection.ServiceCollectionServiceExtensions.",
          "Microsoft.Extensions.DependencyInjection.Extensions.ServiceCollectionDescriptorExtensions.")
DI_LIFETIME = {"AddScoped": "scoped", "AddTransient": "transient", "AddSingleton": "singleton",
               "TryAddScoped": "scoped", "TryAddTransient": "transient", "TryAddSingleton": "singleton"}
_STRING = re.compile(r'^@?"((?:[^"\\]|\\.|"")*)"$', re.S)


def _literal(arg: str) -> Optional[str]:
    """A C# string literal argument -> its value; interpolated / computed -> None."""
    m = _STRING.match(arg.strip())
    return m.group(1).replace('""', '"') if m else None


def _short(type_id: str) -> str:
    return type_id.split("<", 1)[0].rsplit(".", 1)[-1]


def _join(prefix: Optional[str], template: Optional[str]) -> str:
    t = (template or "").strip()
    if t.startswith("~/"):
        return "/" + t[2:].lstrip("/")
    if t.startswith("/"):
        return t
    parts = [p.strip("/") for p in (prefix or "", t) if p and p.strip("/")]
    return "/" + "/".join(parts)


def aspnet_adapter(model: Any, ctx: Mapping[str, Any]) -> Dict[str, List[Any]]:
    from analyzer.framework.imperative import route_join
    from analyzer_store import framework_facts as ff

    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    evidence: Dict[str, Dict[str, Any]] = {}

    def sym(mid: str) -> str:
        return f"{model.method_file[mid]}#{mid}"

    def site_symbol(rel: str, caller: Optional[str]) -> str:
        return f"{rel}#{caller}" if caller and caller in model.method_file else f"{rel}#<file>"

    def type_symbol(tid: str) -> Optional[str]:
        files = model.type_files.get(tid)
        return f"{files[0]}#{tid}" if files else None

    def note(kind: str, rel: str, detail: str) -> None:
        evidence.setdefault(f"{kind}:{detail}", {"kind": kind, "file": rel, "detail": detail})

    types_by_id: Dict[str, Dict[str, Any]] = {}   # attributes of every part of a (partial) type
    for fff_ in model.files.values():
        for t_ in fff_.types:
            types_by_id.setdefault(t_["id"], {"attributes": []})["attributes"].extend(t_["attributes"])

    # ------------------------------------------------------------------ controllers / attribute routes
    for rel in sorted(model.files):
        ff_file = model.files[rel]
        methods_by_owner: Dict[str, List[Dict[str, Any]]] = {}
        for m in ff_file.methods:
            if m["owner"]:
                methods_by_owner.setdefault(m["owner"], []).append(m)
        for t in ff_file.types:
            attr_names = {a["name"] for a in t["attributes"]}
            lineage_ext = {b for tt in model.lineage(t["id"]) for b in model.external_bases.get(tt, [])}
            is_controller = bool(attr_names & CONTROLLER_MARKERS) or bool(lineage_ext & CONTROLLER_BASES)
            unproven = (not is_controller and t["name"].endswith("Controller")
                        and any(a["name"] in ("ApiController", "Route", "Controller") for a in t["attributes"]))
            if unproven:
                diags.append(ff.registrar_unproven_row(framework="aspnetcore", language=LANG, kind="ROUTE_HANDLER",
                                                       site={"file": rel, "line": t["line"]}, raw=t["name"],
                                                       rule="aspnetcore.controller.unbound"))
            if not is_controller:
                continue
            note("controller", rel, t["id"])
            # 0056: [Route] is inherited from the nearest repository base controller that declares one
            route_attrs = []
            for tt in model.lineage(t["id"]):
                route_attrs = [a for a in types_by_id.get(tt, {}).get("attributes", []) if a["name"] == ROUTE_ATTR]
                if route_attrs:
                    break
            prefixes = [_literal(a["args"][0]) if a["args"] else "" for a in route_attrs]
            prefixes = [p for p in prefixes if p is not None] or [None]
            has_controller_template = bool(route_attrs)
            ctrl_token = t["name"][:-len("Controller")] if t["name"].endswith("Controller") else t["name"]
            for m in methods_by_owner.get(t["id"], []):
                if m["kind"] != "method" or m["visibility"] not in (None, "public"):
                    continue
                routes: List[Tuple[str, Optional[str], str]] = []
                for a in m["attributes"]:
                    verb = HTTP_ATTRS.get(a["name"])
                    if verb is not None or a["name"] == ROUTE_ATTR:
                        tmpl = _literal(a["args"][0]) if a["args"] else ""
                        routes.append((verb or "*", tmpl, a["name"].rsplit(".", 1)[-1]))
                for verb, tmpl, attr in routes:
                    for prefix in prefixes:
                        # 0056: no route template on the action or on any controller in its lineage: the
                        # action is conventionally routed (MapControllerRoute patterns), its path unknown here
                        conventional = not has_controller_template and not tmpl
                        exact = tmpl is not None and not conventional
                        if conventional:
                            path = "/{conventional}"
                        else:
                            path = _join(prefix, tmpl if tmpl is not None else "")
                            path = path.replace("[controller]", ctrl_token).replace("[action]", m["name"])
                        regs.append(ff.make_registration(
                            framework="aspnetcore", language=LANG, kind="ROUTE_HANDLER", mechanism="annotation",
                            site={"file": rel, "caller_symbol": sym(m["id"]), "registrar": f"aspnetcore:{attr}",
                                  "line": m["line"]},
                            target={"status": ff.EXACT, "symbol": sym(m["id"]), "target_kind": "callable"},
                            adapter=ADAPTER, rule="aspnetcore.attribute_route", inputs=("roslyn.attributes",),
                            attributes={"route": {"protocol": "http", "method": verb, "path": path,
                                                  "path_status": (ff.UNRESOLVED if conventional else
                                                                  ff.EXACT if exact else ff.PARTIAL),
                                                  "join": route_join(verb, path, exact),
                                                  "controller": t["id"]}},
                            registrar_leaf=attr,
                        ))

    # ------------------------------------------------------------------ minimal APIs, middleware, DI
    def resolve_method_group(text: str, caller: Optional[str]) -> Dict[str, Any]:
        t = text.strip()
        if "=>" in t or t.startswith("delegate") or t.startswith("async"):
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "target_kind": "callable"}
        name = t.rsplit(".", 1)[-1]
        owner_short = t.rsplit(".", 1)[0].rsplit(".", 1)[-1] if "." in t else None
        cands = []
        for owner, by_name in model.methods_by_owner.items():
            if name in by_name and (owner_short is None or _short(owner) == owner_short):
                cands.extend(by_name[name])
        if owner_short is None and caller and model.method_owner.get(caller):
            own = model.methods_by_owner.get(model.method_owner[caller], {}).get(name)
            if own:
                cands = list(own)
        cands = sorted(set(cands))
        if len(cands) == 1:
            return {"status": ff.EXACT, "symbol": sym(cands[0]), "target_kind": "callable"}
        if len(cands) > 1:
            return {"status": ff.AMBIGUOUS, "candidates": [sym(c) for c in cands], "target_kind": "callable"}
        return {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "target_kind": "callable"}

    for rel in sorted(model.files):
        mw_order: Dict[str, int] = {}
        for c in model.files[rel].calls:
            ext = c.get("external") or ""
            args, targs = c.get("args") or [], c.get("type_args") or []
            site = {"file": rel, "caller_symbol": site_symbol(rel, c["caller"]), "line": c["line"]}
            if ext.startswith("Microsoft.AspNetCore."):
                note("api", rel, ext.rsplit(".", 1)[0])
            verb = MAP_VERBS.get(c["name"])
            if verb and ext == MAP_PREFIX + c["name"][3:]:
                path = _literal(args[0]) if args else None
                # 0054: route-group prefixes (MapGroup) from the call context, outermost first. A group
                # prefix is prepended even when the route starts with "/"; an unknown one makes it PARTIAL.
                labels = [str(x) for x in c.get("context") or []]
                groups = [x.split(":", 1)[1] for x in labels if x.startswith("group_prefix:")]
                group_unknown = "group_prefix_unresolved" in labels
                if path is not None and groups:
                    path = "/" + "/".join(p for p in [g.strip("/") for g in groups] + [path.strip("/")] if p)
                target = resolve_method_group(args[1], c["caller"]) if len(args) > 1 else \
                    {"status": ff.UNRESOLVED, "reason": "unsupported_form", "target_kind": "callable"}
                regs.append(ff.make_registration(
                    framework="aspnetcore", language=LANG, kind="ROUTE_HANDLER", mechanism="imperative_call",
                    site={**site, "registrar": f"aspnetcore:{c['name']}"}, target=target,
                    adapter=ADAPTER, rule="aspnetcore.minimal_api", inputs=("roslyn.calls",),
                    attributes={"route": {"protocol": "http", "method": verb, "path": path if path is not None else "{?}",
                                          "path_status": (ff.UNRESOLVED if path is None else
                                                          ff.PARTIAL if group_unknown else ff.EXACT),
                                          "join": route_join(verb, path or "/{dyn}", path is not None and not group_unknown)},
                                "handler": "inline_lambda" if len(args) > 1 and "=>" in args[1] else "method_group"},
                    registrar_leaf=c["name"],
                ))
            elif c["name"] in MAP_VERBS and not ext and args:
                diags.append(ff.registrar_unproven_row(framework="aspnetcore", language=LANG, kind="ROUTE_HANDLER",
                                                       site=site, raw=c["name"], rule="aspnetcore.minimal_api.unbound"))
            elif ext == USE_MIDDLEWARE and targs:
                tid = targs[0]
                ts = type_symbol(tid)
                order = mw_order.get(site["caller_symbol"], 0)
                mw_order[site["caller_symbol"]] = order + 1
                regs.append(ff.make_registration(
                    framework="aspnetcore", language=LANG, kind="MIDDLEWARE", mechanism="imperative_call",
                    site={**site, "registrar": "aspnetcore:UseMiddleware"},
                    target={"status": ff.EXACT, "symbol": ts, "target_kind": "type"} if ts
                    else {"status": ff.EXTERNAL, "target_kind": "type", "external": tid},
                    adapter=ADAPTER, rule="aspnetcore.use_middleware", inputs=("roslyn.calls",),
                    attributes={"middleware_type": tid}, registrar_leaf="UseMiddleware",
                    order=order, order_status=ff.EXACT,
                ))
            elif c["name"] in DI_LIFETIME and ext.startswith(DI_EXT) and targs:
                impl = targs[-1]
                service = targs[0]
                ts = type_symbol(impl)
                regs.append(ff.make_registration(
                    framework="aspnetcore_di", language=LANG, kind="DI_PROVIDER", mechanism="imperative_call",
                    site={**site, "registrar": f"aspnetcore:{c['name']}"},
                    target={"status": ff.EXACT, "symbol": ts, "target_kind": "type"} if ts
                    else {"status": ff.EXTERNAL, "target_kind": "type", "external": impl},
                    adapter=ADAPTER, rule="aspnetcore.di_generic", inputs=("roslyn.calls",),
                    attributes={"di": {"lifetime": DI_LIFETIME[c["name"]], "service": service, "implementation": impl}},
                    registrar_leaf=c["name"],
                ))

    # ------------------------------------------------------------------ runtime entries
    for rel in sorted(model.files):
        fff = model.files[rel]
        for m in fff.methods:
            if m["name"] == "Main" and m["static"] and m["kind"] == "method":
                regs.append(ff.make_registration(
                    framework="dotnet_runtime", language=LANG, kind="RUNTIME_ENTRY", mechanism="language_convention",
                    site={"file": rel, "caller_symbol": sym(m["id"]), "registrar": "dotnet:static_main", "line": m["line"]},
                    target={"status": ff.EXACT, "symbol": sym(m["id"]), "target_kind": "callable"},
                    adapter=ADAPTER, rule="dotnet.static_main", inputs=("roslyn.methods",),
                    attributes={"entry": {"entry_kind": "main"}}, registrar_leaf="static_main",
                ))
        # 0054: from the helper's syntax tree; before 0054 a textual check plus file-level calls (which field
        # initializers also produce) made most block-namespace files entry points
        if fff.top_level_statements:
            regs.append(ff.make_registration(
                framework="dotnet_runtime", language=LANG, kind="RUNTIME_ENTRY", mechanism="language_convention",
                site={"file": rel, "caller_symbol": f"{rel}#<file>", "registrar": "dotnet:top_level_statements"},
                target={"status": ff.EXACT, "symbol": f"{rel}#<file>", "target_kind": "file"},
                adapter=ADAPTER, rule="dotnet.top_level_statements", inputs=("roslyn.calls",),
                attributes={"entry": {"entry_kind": "top_level_statements"}}, registrar_leaf="top_level_statements",
            ))

    detections = []
    if evidence:
        detections.append(ff.make_detection(framework="aspnetcore", family="csharp.web", language=LANG, scope=".",
                                            status=ff.EXACT, evidence=list(evidence.values())[:20]))
    return {"detections": detections, "registrations": regs, "diagnostics": diags}
