# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_runtime_hooks.py
"""
TS/JS ordering, lifecycle, events and schedules (campaign
PVIZ-FRAMEWORK-20261020, pass F05: FW-22 / FW-23 / FW-24), from the TS run's
own already-extracted facts (decorator facts, call-site facts, class
records, import bindings); identities through the TS/JS resolver
(TsValueResolver: synthetic value references, the F04 technique).

Registrar proof: an ESM import binding of the framework package (or a
module-scope CommonJS `require('<pkg>')` binding), not shadowed at the use
site. A same-named local function / decorator / object never registers.

FW-22 NestJS request pipeline (ordering engine `analyzer.framework.ordering`)
  `@UseGuards / @UseInterceptors / @UsePipes / @UseFilters` (from
  `@nestjs/common`) on a controller class (scope `decl:<class>`) or a
  handler method (scope `method:<method>`); `app.useGlobalGuards /
  Interceptors / Pipes / Filters(..)` and `app.use(mw)` on the value of
  `NestFactory.create(..)` (`@nestjs/core`) in the same body (scope
  `global:nestjs:<npm scope>`). Phases order the chain: middleware < guards <
  interceptors < pipes < handler; filters run after (on error). Arguments:
  a class (`AuthGuard`) or `new X()` -> the class TYPE (EXACT internal /
  EXTERNAL package class), anything else UNRESOLVED.

FW-23 lifecycle (LIFECYCLE_HOOK + FRAMEWORK_LIFECYCLE owner -> hook)
  contract methods declared by a class whose framework contract is
  import-proven: Angular (`implements OnInit ..` from `@angular/core`, or an
  `@Component / @Directive / @Injectable / @Pipe` class from `@angular/core`),
  Lit (`extends LitElement` from `lit` / `lit-element`), React / Preact class
  components (`extends Component / PureComponent / React.Component` from
  `react` / `preact`). Callback hooks: `useEffect / useLayoutEffect /
  useInsertionEffect` (react, preact/hooks), Vue `onMounted ..`, Svelte
  `onMount / onDestroy / beforeUpdate / afterUpdate`, Solid `onMount /
  onCleanup` -- the callback (inline arrow -> its `<anonymous#N>` id, a
  function reference -> the resolver's id) with the calling component as
  owner. Vue options-API objects are not modelled (pass note).

FW-24 events / schedules
  NestJS `@OnEvent('k')` (`@nestjs/event-emitter`) -> EVENT_SUBSCRIBER (bus
  nestjs_events; a wildcard key `a.*` is PARTIAL, never joined);
  `this.<member>.emit('k', ..)` where `<member>` is a constructor parameter
  property typed `EventEmitter2` imported from `@nestjs/event-emitter` /
  `eventemitter2` -> publisher. `@Cron / @Interval / @Timeout`
  (`@nestjs/schedule`) -> SCHEDULED_ENTRY.
  Electron `ipcMain.handle / handleOnce / on / once('ch', fn)` and renderer
  `ipcRenderer.on / once('ch', fn)` -> EVENT_SUBSCRIBER (bus electron_ipc);
  `ipcRenderer.invoke / send / sendSync / postMessage('ch')` and
  `<x>.webContents.send('ch')` -> publishers.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import ordering
from analyzer.framework.events import EventFacts, schedule_value
from analyzer_store import framework_facts as ff

ADAPTER = "ts.runtime_hooks@1"
LANG = "typescript_javascript"
_INPUTS = ("ts.decorator_facts", "ts.call_sites", "ts.import_bindings", "ts.call_graph")

NEST = "@nestjs/common"
NEST_CORE = "@nestjs/core"
NEST_EVENTS = "@nestjs/event-emitter"
NEST_SCHEDULE = "@nestjs/schedule"
NEST_USE = {"UseGuards": "guard", "UseInterceptors": "interceptor", "UsePipes": "pipe", "UseFilters": "filter"}
NEST_GLOBAL = {"useGlobalGuards": "guard", "useGlobalInterceptors": "interceptor", "useGlobalPipes": "pipe",
               "useGlobalFilters": "filter", "use": "middleware"}
NEST_SCHEDULES = {"Cron": "cron", "Interval": "interval", "Timeout": "timeout"}

# framework contracts: (framework, packages, supertype names) -> {method: (phase, rank)}
ANGULAR_HOOKS = {
    "ngOnChanges": ("changes", 1), "ngOnInit": ("init", 2), "ngDoCheck": ("check", 3),
    "ngAfterContentInit": ("after_content_init", 4), "ngAfterContentChecked": ("after_content_checked", 5),
    "ngAfterViewInit": ("after_view_init", 6), "ngAfterViewChecked": ("after_view_checked", 7),
    "ngOnDestroy": ("destroy", 9),
}
ANGULAR_INTERFACES = {"OnChanges", "OnInit", "DoCheck", "AfterContentInit", "AfterContentChecked",
                      "AfterViewInit", "AfterViewChecked", "OnDestroy"}
ANGULAR_CLASS_DECORATORS = {"Component", "Directive", "Injectable", "Pipe"}
LIT_HOOKS = {
    "connectedCallback": ("mount", 1), "willUpdate": ("before_update", 2), "shouldUpdate": ("should_update", 2),
    "render": ("render", 3), "firstUpdated": ("first_update", 4), "updated": ("update", 5),
    "attributeChangedCallback": ("attribute_changed", 2), "disconnectedCallback": ("unmount", 9),
}
REACT_CLASS_HOOKS = {
    "shouldComponentUpdate": ("should_update", 2), "render": ("render", 3),
    "getSnapshotBeforeUpdate": ("before_commit", 4), "componentDidMount": ("mount", 5),
    "componentDidUpdate": ("update", 6), "componentDidCatch": ("error", 7), "componentWillUnmount": ("unmount", 9),
}
_LIT_PACKAGES = ("lit", "lit-element")
_REACT_PACKAGES = (("react", "react"), ("preact", "preact"), ("preact/compat", "preact"))
# callback hooks: package -> {function: (framework, phase, rank)}
HOOK_FUNCTIONS: Dict[str, Dict[str, Tuple[str, str, int]]] = {
    "react": {"useEffect": ("react", "effect", 5), "useLayoutEffect": ("react", "layout_effect", 4),
              "useInsertionEffect": ("react", "insertion_effect", 3)},
    "preact/hooks": {"useEffect": ("preact", "effect", 5), "useLayoutEffect": ("preact", "layout_effect", 4)},
    "preact/compat": {"useEffect": ("preact", "effect", 5), "useLayoutEffect": ("preact", "layout_effect", 4)},
    "vue": {"onBeforeMount": ("vue", "before_mount", 1), "onMounted": ("vue", "mount", 2),
            "onBeforeUpdate": ("vue", "before_update", 3), "onUpdated": ("vue", "update", 4),
            "onActivated": ("vue", "activated", 5), "onDeactivated": ("vue", "deactivated", 6),
            "onErrorCaptured": ("vue", "error", 7), "onBeforeUnmount": ("vue", "before_unmount", 8),
            "onUnmounted": ("vue", "unmount", 9)},
    "svelte": {"onMount": ("svelte", "mount", 2), "beforeUpdate": ("svelte", "before_update", 3),
               "afterUpdate": ("svelte", "update", 4), "onDestroy": ("svelte", "unmount", 9)},
    "solid-js": {"onMount": ("solid", "mount", 2), "onCleanup": ("solid", "unmount", 9)},
}
ELECTRON_SUBSCRIBE = {("ipcMain", "handle"): "invoke", ("ipcMain", "handleOnce"): "invoke",
                      ("ipcMain", "on"): "send", ("ipcMain", "once"): "send",
                      ("ipcRenderer", "on"): "main_send", ("ipcRenderer", "once"): "main_send"}
ELECTRON_PUBLISH = {("ipcRenderer", "invoke"): "invoke", ("ipcRenderer", "send"): "send",
                    ("ipcRenderer", "sendSync"): "send", ("ipcRenderer", "postMessage"): "send"}
EMITTER_TYPES = {(NEST_EVENTS, "EventEmitter2"), ("eventemitter2", "EventEmitter2")}


def ts_runtime_hooks(
    *,
    detection: Any = None,
    decorator_facts_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
    call_sites_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    raw_imports_by_file: Optional[Mapping[str, Sequence[Any]]] = None,
    graph_inputs: Optional[Mapping[str, Any]] = None,
    **_unused: Any,
) -> Dict[str, List[Any]]:
    from analyzer.framework.ts_values import TsValueResolver
    from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

    from analyzer.ts.ts_js_call_graph import _build_file_index, _resolve_heritage_spec

    gi = dict(graph_inputs or {})
    decs = decorator_facts_by_file or {}
    fi = _build_file_index(
        calls_by_file={}, decls_by_file=gi.get("decls_by_file") or {}, classes_by_file=gi.get("classes_by_file") or {},
        resolved_imports_by_file=gi.get("resolved_imports_by_file") or {},
        class_records_by_file=gi.get("class_records_by_file"),
        lexical_bindings_by_file=gi.get("lexical_bindings_by_file"),
        export_evidence_by_file=gi.get("export_evidence_by_file"),
    )

    def class_target(f: str, name: str, pos: int) -> Optional[Dict[str, Any]]:
        """A class value (`AuthGuard`, `new RolesGuard()`) -> its TYPE id by
        the TS resolver's own class / heritage resolution (the F03 DI rule)."""
        state, hit, _how = _resolve_heritage_spec(fi, f, {"kind": "identifier", "name": name}, pos, type_position=False)
        if state == "resolved" and hit is not None:
            return {"status": ff.EXACT, "symbol": make_symbol_id(hit[0], name=hit[1]), "target_kind": "type",
                    "reason": "ts_js_class_value", "raw": name}
        return None
    sites = call_sites_by_file or {}
    resolver = TsValueResolver(graph_inputs=gi, raw_imports_by_file=raw_imports_by_file or {})
    manifests = getattr(detection, "manifests", None)
    ev = EventFacts(language=LANG, adapter=ADAPTER)
    regs: List[Dict[str, Any]] = ev.regs
    rels: List[Dict[str, Any]] = []

    def detected(fw: str, f: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, f, "npm"))

    def npm_scope(f: str) -> str:
        return (manifests.scope_for("npm", f) if manifests is not None else None) or "."

    # ---- package bindings (ESM + module-scope require) ---------------------------------
    requires: Dict[str, Dict[str, Tuple[str, Optional[str]]]] = {}
    for f in sorted(sites):
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            args = rec.get("args") or []
            asg = rec.get("assigned") or {}
            if callee.get("kind") == "ident" and callee.get("name") == "require" and args \
                    and args[0].get("kind") == "string" and asg and not rec.get("caller") \
                    and not resolver.scope(f).local("require", int(rec.get("site") or 0)):
                spec = str(args[0].get("value") or "")
                if asg.get("name"):
                    requires.setdefault(f, {})[str(asg["name"])] = (spec, None)
                for imported, local in (asg.get("pattern") or {}).items():
                    requires.setdefault(f, {})[str(local)] = (spec, str(imported))

    def pkg(f: str, name: Optional[str], pos: int) -> Optional[Tuple[str, Optional[str], str]]:
        """(package spec, imported name, binding kind) of a name bound to a
        package import at module scope and not shadowed at `pos`."""
        if not name or resolver.scope(f).local(str(name), int(pos)):
            return None
        b = resolver.import_binding(f, str(name))
        if b is not None:
            spec, kind, imported, dst = b
            if dst:
                return None
            return spec, (imported if kind == "named" else None), kind
        r = requires.get(f, {}).get(str(name))
        if r is not None:
            return r[0], r[1], "require"
        return None

    def proven_dec(f: str, d: Mapping[str, Any], spec: str) -> Optional[str]:
        """Exported name of a decorator bound to package `spec`."""
        if d.get("object"):
            b = pkg(f, str(d["object"]), int(d.get("site") or 0))
            return str(d.get("name")) if b is not None and b[0] == spec and b[2] == "namespace" else None
        b = pkg(f, str(d.get("name") or ""), int(d.get("site") or 0))
        if b is not None and b[0] == spec and b[2] == "named":
            return str(b[1] or d.get("name"))
        return None

    # ---- value requests (one resolver batch) -----------------------------------------------
    pending: List[Tuple[int, Any]] = []

    def want(f: str, a: Mapping[str, Any], line: Optional[int], caller: Optional[str] = None,
             owner: Optional[str] = None, is_static: bool = False) -> Optional[int]:
        kind = a.get("kind")
        if kind == "ident" and a.get("name"):
            return resolver.request(f, str(a["name"]), pos=int(a.get("pos") or 0), line=line, caller=caller,
                                    owner_class=owner, is_static=is_static)
        if kind in ("new", "call") and a.get("name") and not a.get("object"):
            return resolver.request(f, str(a["name"]), pos=int(a.get("site") or 0), line=line, caller=caller,
                                    owner_class=owner, is_static=is_static)
        if kind == "member" and a.get("name") and (a.get("object") or {}).get("kind") == "ident":
            return resolver.request(f, str(a["object"]["name"]), pos=int((a.get("object") or {}).get("pos") or 0),
                                    line=line, member=str(a["name"]), caller=caller, owner_class=owner,
                                    is_static=is_static)
        return None

    def target_now(f: str, a: Mapping[str, Any], ticket: Optional[int], *, type_wanted: bool = False) -> Dict[str, Any]:
        kind = a.get("kind")
        if kind in ("arrow", "function"):
            if a.get("anon"):
                return {"status": ff.EXACT, "symbol": make_symbol_id(f, name=str(a["anon"])),
                        "reason": "ts_js_inline_callback", "anonymous": True}
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": kind}
        if type_wanted and kind in ("ident", "new") and a.get("name") and not a.get("object"):
            ct = class_target(f, str(a["name"]), int(a.get("pos") or a.get("site") or 0))
            if ct is not None:
                return ct
        if ticket is None:
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(a.get("name") or kind)}
        t = dict(resolver.outcome(ticket))
        if kind == "call" and t.get("status") == ff.EXACT:
            # a factory call's result: the value is not the function itself
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": t.get("raw"),
                    "factory_symbol": t.get("symbol")}
        if type_wanted and t.get("status") == ff.EXTERNAL:
            t["target_kind"] = "type"
        return t

    def caller_sym(f: str, rec: Mapping[str, Any]) -> str:
        cname, owner = rec.get("caller"), rec.get("owner_class")
        if owner and cname:
            return make_symbol_id(f, name=ts_js_member_name(str(owner), str(cname), bool(rec.get("is_static"))))
        return make_symbol_id(f, name=str(cname or "<module>"))

    later: List[Any] = []   # closures run after every request is queued

    # =================================================================== decorators (Nest)
    for f in sorted(decs):
        payload = decs.get(f) or {}
        for cls in payload.get("classes") or ():
            cname = str(cls.get("name") or "")
            if not cname:
                continue
            owner_id = make_symbol_id(f, name=cname)

            def nest_mw(dec: Mapping[str, Any], phase: str, scope: str, scope_kind: str, body: str, f: str = f) -> None:
                if not detected("nestjs", f):
                    return
                for a in dec.get("args") or ():
                    tk = want(f, a, dec.get("line"))
                    later.append(("nest_mw", f, dec, a, tk, phase, scope, scope_kind, body))

            for d in cls.get("decorators") or ():
                n = proven_dec(f, d, NEST)
                if n in NEST_USE:
                    nest_mw(d, NEST_USE[n], f"decl:{owner_id}", "declared_type", owner_id)
            for m in cls.get("members") or ():
                if m.get("kind") != "method":
                    continue
                msym = make_symbol_id(f, name=ts_js_member_name(cname, str(m.get("name")), bool(m.get("static"))))
                for d in m.get("decorators") or ():
                    n = proven_dec(f, d, NEST)
                    if n in NEST_USE:
                        nest_mw(d, NEST_USE[n], f"method:{msym}", "method", msym)
                    ne = proven_dec(f, d, NEST_EVENTS)
                    if ne == "OnEvent" and detected("nestjs", f):
                        a0 = (d.get("args") or [None])[0]
                        key, kst = None, ff.UNRESOLVED
                        if isinstance(a0, Mapping) and a0.get("kind") == "string":
                            key = str(a0.get("value"))
                            kst = ff.PARTIAL if ("*" in key) else ff.EXACT
                        elif isinstance(a0, Mapping):
                            key, kst = "{?}", ff.PARTIAL
                        ev.subscriber(framework="nestjs", bus="nestjs_events", file=f, line=d.get("line"),
                                      caller=msym, registrar=f"{NEST_EVENTS}:OnEvent", mechanism="decorator",
                                      target={"status": ff.EXACT, "symbol": msym, "reason": "ts_js_decorated_method"},
                                      key_kind="string", key=key, key_status=kst, rule="nestjs.OnEvent",
                                      inputs=_INPUTS, registrar_leaf="OnEvent")
                    ns = proven_dec(f, d, NEST_SCHEDULE)
                    if ns in NEST_SCHEDULES and detected("nestjs", f):
                        args = [a for a in d.get("args") or () if isinstance(a, Mapping)]
                        lit = args[-1] if ns != "Cron" and args else (args[0] if args else None)
                        sched = schedule_value(NEST_SCHEDULES[ns], lit)
                        if ns != "Cron" and len(args) >= 2 and args[0].get("kind") == "string":
                            sched["name"] = args[0].get("value")
                        ev.scheduled(framework="nestjs", file=f, line=d.get("line"), caller=msym,
                                     registrar=f"{NEST_SCHEDULE}:{ns}", mechanism="decorator",
                                     target={"status": ff.EXACT, "symbol": msym, "reason": "ts_js_decorated_method"},
                                     schedule=sched, rule=f"nestjs.{ns}", inputs=_INPUTS, registrar_leaf=ns)
            # ---- injected EventEmitter2 members (publisher proof)
            emitters = set()
            for prm in cls.get("ctor_params") or ():
                spec = prm.get("type") or {}
                if prm.get("property") and isinstance(spec, Mapping) and spec.get("kind") == "identifier":
                    b = pkg(f, str(spec.get("name")), int(spec.get("pos") or 0))
                    if b is not None and (b[0], b[1] or "") in EMITTER_TYPES:
                        emitters.add(str(prm.get("name")))
            if emitters:
                later.append(("emitters", f, cname, frozenset(emitters)))

    # =================================================================== call sites
    for f in sorted(sites):
        nest_apps: Dict[Tuple[str, str], int] = {}
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            obj = rec.get("object") or {}
            asg = rec.get("assigned") or {}
            if callee.get("kind") == "member" and callee.get("name") == "create" and obj.get("kind") == "ident" \
                    and asg.get("name"):
                b = pkg(f, str(obj.get("name")), int(obj.get("pos") or 0))
                if b is not None and b[0] == NEST_CORE and (b[1] or obj.get("name")) == "NestFactory":
                    k = (str(rec.get("caller") or ""), str(asg["name"]))
                    nest_apps[k] = nest_apps.get(k, 0) + 1
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            obj = rec.get("object") or {}
            args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
            line = rec.get("line")
            csym = caller_sym(f, rec)
            cname = callee.get("name")
            # ---- Nest globals
            if callee.get("kind") == "member" and cname in NEST_GLOBAL and obj.get("kind") == "ident" \
                    and nest_apps.get((str(rec.get("caller") or ""), str(obj.get("name")))) == 1 \
                    and detected("nestjs", f):
                for a in args:
                    tk = want(f, a, line, rec.get("caller"), rec.get("owner_class"), bool(rec.get("is_static")))
                    later.append(("nest_global", f, rec, a, tk, NEST_GLOBAL[str(cname)], csym))
                continue
            # ---- callback hooks
            if callee.get("kind") == "ident" and cname:
                b = pkg(f, str(cname), int(callee.get("pos") or rec.get("site") or 0))
                spec = b[0] if b is not None else None
                hook = (HOOK_FUNCTIONS.get(spec or "") or {}).get(str(b[1] or cname)) if b is not None else None
                if hook is not None and args and detected(hook[0], f):
                    tk = want(f, args[0], line, rec.get("caller"), rec.get("owner_class"), bool(rec.get("is_static")))
                    later.append(("hook", f, rec, args[0], tk, hook, csym, f"{spec}:{b[1] or cname}"))
                    continue
            # ---- Electron
            if callee.get("kind") == "member" and obj.get("kind") == "ident":
                b = pkg(f, str(obj.get("name")), int(obj.get("pos") or 0))
                base = (b[1] or "") if b is not None and b[0] == "electron" else None
                if base and detected("electron", f):
                    key, kst = _channel(args[0] if args else None)
                    if (base, str(cname)) in ELECTRON_SUBSCRIBE and len(args) >= 2:
                        tk = want(f, args[1], line, rec.get("caller"), rec.get("owner_class"), bool(rec.get("is_static")))
                        later.append(("ipc_sub", f, rec, args[1], tk, key, kst, ELECTRON_SUBSCRIBE[(base, str(cname))],
                                      f"electron:{base}.{cname}", csym))
                    elif (base, str(cname)) in ELECTRON_PUBLISH:
                        ev.publisher(framework="electron", bus="electron_ipc", file=f, line=line, caller=csym,
                                     registrar=f"electron:{base}.{cname}", key_kind="channel", key=key, key_status=kst,
                                     rule=f"electron.{base}.{cname}", raw=key)
                    continue
            if callee.get("kind") == "member" and cname == "send" and obj.get("kind") == "member" \
                    and obj.get("name") == "webContents" and detected("electron", f):
                key, kst = _channel(args[0] if args else None)
                ev.publisher(framework="electron", bus="electron_ipc", file=f, line=line, caller=csym,
                             registrar="electron:WebContents.send", key_kind="channel", key=key, key_status=kst,
                             rule="electron.webContents.send", raw=key)
                continue

    # =================================================================== class contracts (lifecycle)
    class_records = gi.get("class_records_by_file") or {}
    for f in sorted(class_records):
        dec_by_class = {str(c.get("name")): c for c in (decs.get(f) or {}).get("classes") or ()}
        for cr in class_records.get(f) or ():
            if cr.get("kind"):
                continue
            cname = str(cr.get("name") or "")
            members = [str(m.get("name") if isinstance(m, Mapping) else m) for m in cr.get("members") or ()]
            contract: Optional[Tuple[str, Dict[str, Tuple[str, int]], str]] = None
            ext = cr.get("extends") or {}
            ext_name = ext.get("qualifier") if ext.get("kind") == "member" else ext.get("name")
            ext_leaf = ext.get("name") if ext.get("kind") == "member" else ext.get("name")
            eb = pkg(f, str(ext_name or ""), int(cr.get("pos") or 0)) if ext_name else None
            if eb is not None and eb[0] in _LIT_PACKAGES and (eb[1] or ext_leaf) == "LitElement" and detected("lit", f):
                contract = ("lit", LIT_HOOKS, f"{eb[0]}:LitElement")
            for spec, fw in _REACT_PACKAGES:
                if contract is None and eb is not None and eb[0] == spec and detected(fw, f):
                    leaf = str(ext_leaf if ext.get("kind") == "member" else (eb[1] or ext_leaf))
                    if leaf in ("Component", "PureComponent"):
                        contract = (fw, REACT_CLASS_HOOKS, f"{spec}:{leaf}")
            if contract is None and detected("angular", f):
                for imp in cr.get("implements") or ():
                    iname = imp.get("name") if isinstance(imp, Mapping) else None
                    ib = pkg(f, str(iname or ""), int(cr.get("pos") or 0)) if iname else None
                    if ib is not None and ib[0] == "@angular/core" and (ib[1] or iname) in ANGULAR_INTERFACES:
                        contract = ("angular", ANGULAR_HOOKS, "@angular/core:lifecycle_interface")
                        break
                if contract is None:
                    for d in (dec_by_class.get(cname) or {}).get("decorators") or ():
                        if proven_dec(f, d, "@angular/core") in ANGULAR_CLASS_DECORATORS:
                            contract = ("angular", ANGULAR_HOOKS, f"@angular/core:{d.get('name')}")
                            break
            if contract is None:
                continue
            fw, table, registrar = contract
            owner_id = make_symbol_id(f, name=cname)
            for mname in members:
                if mname not in table:
                    continue
                phase, rank = table[mname]
                sym = make_symbol_id(f, name=ts_js_member_name(cname, mname, False))
                regs.append(ff.make_registration(
                    framework=fw, language=LANG, kind="LIFECYCLE_HOOK", mechanism="type_contract",
                    site={"file": f, "caller_symbol": owner_id, "registrar": registrar},
                    target={"status": ff.EXACT, "symbol": sym, "reason": "ts_js_contract_method"},
                    adapter=ADAPTER, rule=f"{fw}.lifecycle_contract", inputs=("ts.class_records", "ts.import_bindings"),
                    attributes={"lifecycle": {"phase": phase, "rank": rank, "owner": owner_id, "contract": registrar}},
                    registrar_leaf=mname,
                ))
                rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": owner_id, "dst": sym, "status": ff.EXACT,
                             "framework": fw, "language": LANG, "order": rank, "order_status": ff.EXACT,
                             "attributes": {"phase": phase}})

    # =================================================================== deferred records (resolver answers)
    emit_members: Dict[Tuple[str, str], frozenset] = {}
    for item in later:
        kind = item[0]
        if kind == "nest_mw":
            _k, f, dec, a, tk, phase, scope, scope_kind, body = item
            t = target_now(f, a, tk, type_wanted=True)
            rank, relation = ordering.NEST_PHASES[phase]
            rec = ff.make_registration(
                framework="nestjs", language=LANG, kind="MIDDLEWARE", mechanism="decorator",
                site={"file": f, "line": dec.get("line"), "caller_symbol": body, "registrar": f"{NEST}:{dec.get('name')}"},
                target={k: v for k, v in t.items() if k != "anonymous"}, adapter=ADAPTER,
                rule=f"nestjs.{dec.get('name')}", inputs=_INPUTS,
                attributes={"middleware": {"registrar_rule": f"nestjs.{dec.get('name')}", "arg_index": a.get("index", 0)}},
                registrar_leaf=str(dec.get("name")),
            )
            rec["_mw"] = ordering.mw_facts(framework="nestjs", scope=scope, body=body,
                                           seq=(f, int(dec.get("line") or 0), 0, int(a.get("index") or 0)),
                                           phase=(phase, rank), relation=relation, scope_kind=scope_kind)
            regs.append(rec)
        elif kind == "nest_global":
            _k, f, rec0, a, tk, phase, csym = item
            t = target_now(f, a, tk, type_wanted=True)
            rank, relation = ordering.NEST_PHASES[phase]
            rec = ff.make_registration(
                framework="nestjs", language=LANG, kind="MIDDLEWARE", mechanism="imperative_call",
                site={"file": f, "line": rec0.get("line"), "col": rec0.get("col"), "caller_symbol": csym,
                      "registrar": f"{NEST_CORE}:INestApplication.{(rec0.get('callee') or {}).get('name')}"},
                target={k: v for k, v in t.items() if k != "anonymous"}, adapter=ADAPTER,
                rule=f"nestjs.{(rec0.get('callee') or {}).get('name')}", inputs=_INPUTS,
                attributes={"middleware": {"registrar_rule": f"nestjs.{(rec0.get('callee') or {}).get('name')}",
                                           "arg_index": a.get("index", 0)}},
                registrar_leaf=str((rec0.get("callee") or {}).get("name")),
            )
            rec["_mw"] = ordering.mw_facts(framework="nestjs", scope=f"global:nestjs:{npm_scope(f)}", body=csym,
                                           seq=(f, int(rec0.get("line") or 0), int(rec0.get("col") or 0),
                                                int(a.get("index") or 0)),
                                           phase=(phase, rank), relation=relation, scope_kind="global")
            regs.append(rec)
        elif kind == "hook":
            _k, f, rec0, a, tk, hook, csym, registrar = item
            fw, phase, rank = hook
            t = target_now(f, a, tk)
            r = ff.make_registration(
                framework=fw, language=LANG, kind="LIFECYCLE_HOOK", mechanism="imperative_call",
                site={"file": f, "line": rec0.get("line"), "col": rec0.get("col"), "caller_symbol": csym,
                      "registrar": registrar},
                target={k: v for k, v in t.items() if k != "anonymous"}, adapter=ADAPTER, rule=f"{fw}.hook_callback",
                inputs=_INPUTS, attributes={"lifecycle": {"phase": phase, "rank": rank, "owner": csym,
                                                          "contract": registrar}},
                registrar_leaf=registrar.rsplit(":", 1)[-1],
            )
            if t.get("anonymous"):
                r["attributes"]["handler"] = {"anonymous": True}
            regs.append(r)
            if t.get("status") == ff.EXACT:
                rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": csym, "dst": str(t["symbol"]), "status": ff.EXACT,
                             "framework": fw, "language": LANG, "order": rank, "order_status": ff.EXACT,
                             "attributes": {"phase": phase}})
        elif kind == "ipc_sub":
            _k, f, rec0, a, tk, key, kst, mode, registrar, csym = item
            t = target_now(f, a, tk)
            r = ev.subscriber(framework="electron", bus="electron_ipc", file=f, line=rec0.get("line"),
                              col=rec0.get("col"), caller=csym, registrar=registrar, mechanism="imperative_call",
                              target={k: v for k, v in t.items() if k != "anonymous"}, key_kind="channel", key=key,
                              key_status=kst, rule=registrar.replace(":", "."), inputs=_INPUTS,
                              extra={"mode": mode}, registrar_leaf=registrar.rsplit(".", 1)[-1])
            if t.get("anonymous"):
                r["attributes"]["handler"] = {"anonymous": True}
        elif kind == "emitters":
            _k, f, cname, names = item
            emit_members[(f, cname)] = names
    # ---- Nest publishers: this.<emitter member>.emit('k', ..)
    for f in sorted(sites):
        for rec in sites.get(f) or ():
            owner = rec.get("owner_class")
            names = emit_members.get((f, str(owner))) if owner else None
            if not names:
                continue
            callee, obj = rec.get("callee") or {}, rec.get("object") or {}
            if callee.get("kind") != "member" or callee.get("name") not in ("emit", "emitAsync"):
                continue
            if obj.get("kind") != "member" or (obj.get("object") or {}).get("kind") != "this" or obj.get("name") not in names:
                continue
            args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
            key, kst = _channel(args[0] if args else None)
            ev.publisher(framework="nestjs", bus="nestjs_events", file=f, line=rec.get("line"), caller=caller_sym(f, rec),
                         registrar=f"{NEST_EVENTS}:EventEmitter2.{callee.get('name')}", key_kind="string", key=key,
                         key_status=kst, rule="nestjs.EventEmitter2.emit", raw=key)
    out = ev.finish()
    out["relations"] = out.get("relations", []) + rels
    return out


def _channel(a: Optional[Mapping[str, Any]]) -> Tuple[Optional[str], str]:
    if not isinstance(a, Mapping):
        return None, ff.UNRESOLVED
    if a.get("kind") == "string" and a.get("value") is not None and not a.get("truncated"):
        return str(a["value"]), ff.EXACT
    if a.get("kind") in ("template", "concat") and a.get("value"):
        return str(a["value"]), ff.PARTIAL
    return "{?}", ff.PARTIAL
