# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_crossruntime.py
"""
TS/JS cross-runtime clients and server functions (FW-27, campaign
PVIZ-FRAMEWORK-20261020, pass F07). Client sites feed the cross-runtime
engine (analyzer/framework/crossruntime.py); nothing here is a call record.

Client proof = the client API's import binding (ESM import or module-scope
`require`), not shadowed at the use site (the F05 rule); a same-named local
function / object never is a client.

  http          global `fetch(url, {method})` (not shadowed, not imported) or
                `fetch` imported from node-fetch / cross-fetch / undici;
                axios (`axios.get/post/..(url)`, `axios(config)`,
                `axios.request(config)`, and module-scope instances
                `const api = axios.create({baseURL: '<lit>'})` -> `api.get(..)`
                in the same module)
  tauri         `invoke('cmd', ..)` / `core.invoke(..)` imported from
                `@tauri-apps/api/core` | `@tauri-apps/api/tauri` |
                `@tauri-apps/api`; `plugin:<x>|<cmd>` keys are EXTERNAL
  electron_ipc  `ipcRenderer.invoke` (mode invoke) / `send | sendSync |
                postMessage` (mode send) and `<x>.webContents.send` (mode
                main_send) of an `electron` binding; scope = the file's npm app
  trpc          proxy roots `const t = createTRPCReact<..>() | createTRPCNext |
                createTRPCProxyClient | createTRPCClient(..)` (from @trpc/*) at
                module scope, used in the same module or through an import of
                that binding: `t.a.b.useQuery()` / `.query()` / `.mutate()` ..
                -> key `trpc:a.b`
  wasm          a call to a named import of an UNRESOLVED module specifier whose
                basename (`../pkg/<crate>.js`, `<crate>`; `-` -> `_`) is a crate
                of the scan root depending on wasm-bindgen -> `wasm:<crate>:<name>`
  server_action React server functions: a module whose first statement is
                `'use server'` (every exported function) or a function whose body
                starts with `'use server'` -> RPC_IMPLEMENTATION (protocol
                server_action, framework nextjs | solid by detection; mechanism
                file_convention / language_convention). Client sites = calls
                the TS/JS call graph RESOLVED_INTERNAL to such a function from a
                `'use client'` module (Next.js; a server component calls it
                in-process) or from any non-server module (SolidStart).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "ts.crossruntime@1"
LANG = "typescript_javascript"
_INPUTS = ("ts.call_sites", "ts.import_bindings", "ts.lexical_bindings")
FETCH_PACKAGES = ("node-fetch", "cross-fetch", "undici", "isomorphic-fetch")
# Phase 7: more HTTP client libraries with axios' call shapes. `<lib>.<verb>(url)` on the default import /
# namespace / require; `<lib>(url, {method})` for the callable ones; an instance made by `<lib>.<factory>({<base
# option>: '<lit>'})` at module scope, in this file or imported by name from another file of the repository.
VERB_LIBS = ("axios", "ky", "got", "superagent")
CALLABLE_LIBS = ("ky", "got")               # ky(url, {method}), got(url, {method})
INSTANCE_FACTORIES = {"axios": (("create",), "baseURL"), "ky": (("create", "extend"), "prefixUrl"),
                      "got": (("extend",), "prefixUrl")}
OFETCH_PACKAGES = ("ofetch",)               # import { ofetch, $fetch } from 'ofetch': fetch's call shape
AXIOS_METHODS = {"get": "GET", "delete": "DELETE", "head": "HEAD", "options": "OPTIONS", "post": "POST",
                 "put": "PUT", "patch": "PATCH"}
TAURI_PACKAGES = ("@tauri-apps/api/core", "@tauri-apps/api/tauri", "@tauri-apps/api")
ELECTRON_CLIENT = {"invoke": "invoke", "send": "send", "sendSync": "send", "postMessage": "send"}
TRPC_PACKAGES = ("@trpc/react-query", "@trpc/client", "@trpc/next", "@trpc/tanstack-react-query")
TRPC_ROOTS = {"createTRPCReact", "createTRPCNext", "createTRPCProxyClient", "createTRPCClient"}
TRPC_TERMINALS = {"useQuery", "useSuspenseQuery", "useInfiniteQuery", "useSuspenseInfiniteQuery", "useMutation",
                  "useSubscription", "query", "mutate", "subscribe"}
SERVER_FN_FRAMEWORKS = ("nextjs", "solid")
RTK_QUERY_PACKAGES = ("@reduxjs/toolkit/query", "@reduxjs/toolkit/query/react")
RTK_ENDPOINT_BUILDERS = ("query", "mutation", "infiniteQuery")


def _lit(a: Optional[Mapping[str, Any]]) -> Tuple[Optional[str], str]:
    if not isinstance(a, Mapping):
        return None, ff.UNRESOLVED
    if a.get("kind") == "string" and a.get("value") is not None and not a.get("truncated"):
        return str(a["value"]), ff.EXACT
    if a.get("kind") in ("template", "concat") and a.get("value") is not None:
        return str(a["value"]), ff.PARTIAL if a.get("partial") or a.get("truncated") else ff.EXACT
    return None, ff.UNRESOLVED


def _const_value(f: str, name: Optional[str], pos: Any, lits_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
                 resolver: Any) -> Optional[str]:
    """The string a `{?}` naming `name` at byte `pos` of `f` stands for, when that name is a `const` bound to a
    plain string literal: the innermost local binding of the name, else the file's own module-scope constant, else
    a named import whose source file declares it as a module-scope constant. Anything else (a `let`, a computed
    value, an environment read, a re-export) is None: the placeholder stays."""
    if not name or not isinstance(pos, int):
        return None
    lits = [c for c in lits_by_file.get(f) or () if c.get("name") == name]
    scope = resolver.scope(f)
    spans = [s for s in scope.locals.get(name, ()) if s[0] <= pos < s[1]]
    if spans:
        inner = min(spans, key=lambda s: s[1] - s[0])
        for c in lits:
            if (c.get("scope_start"), c.get("scope_end")) == inner:
                return str(c["value"])
        return None
    module_lits = [c for c in lits if c.get("scope_start") is None]
    if module_lits:
        return str(module_lits[0]["value"]) if len(module_lits) == 1 else None
    if name in scope.module_decls:
        return None                                    # declared here, but not as a string constant
    b = resolver.import_binding(f, name)
    if not b or b[1] != "named" or not b[3]:
        return None
    imported = str(b[2] or name)
    found = [c for c in lits_by_file.get(str(b[3])) or () if c.get("name") == imported and c.get("scope_start") is None]
    return str(found[0]["value"]) if len(found) == 1 else None


def _fill_arg(f: str, a: Any, lits_by_file: Mapping[str, Sequence[Mapping[str, Any]]], resolver: Any) -> Any:
    """A template / concatenation argument (or an object field of one) with every `{?}` that names a string constant
    replaced by its value. A placeholder that cannot be filled stays, and the argument stays partial."""
    if not isinstance(a, Mapping):
        return a
    if a.get("kind") == "object" and isinstance(a.get("fields"), Mapping):
        fields = {k: _fill_arg(f, v, lits_by_file, resolver) for k, v in a["fields"].items()}
        return {**a, "fields": fields} if any(fields[k] is not a["fields"][k] for k in fields) else a
    if a.get("kind") == "ident" and a.get("name"):
        # a bare name of a string constant: `fetch(ORDERS_URL)`, `{ url: ORDERS }`
        v = _const_value(f, str(a["name"]), a.get("pos"), lits_by_file, resolver)
        if v is None:
            return a
        return {**{k: x for k, x in a.items() if k not in ("name", "pos")}, "kind": "string", "value": v,
                "constant": str(a["name"])}
    if a.get("kind") == "arrow" and isinstance(a.get("returns"), Mapping):
        ret = _fill_arg(f, a["returns"], lits_by_file, resolver)
        return {**a, "returns": ret} if ret is not a["returns"] else a
    subs = a.get("subs")
    if a.get("kind") not in ("template", "concat") or not a.get("partial") or a.get("truncated") or not subs:
        return a
    pieces = str(a.get("value") or "").split("{?}")
    if len(pieces) != len(subs) + 1:
        return a
    out, filled, left = [pieces[0]], 0, 0
    for s, rest in zip(subs, pieces[1:]):
        v = _const_value(f, s.get("name") if isinstance(s, Mapping) else None,
                         s.get("pos") if isinstance(s, Mapping) else None, lits_by_file, resolver)
        if v is None:
            out.append("{?}")
            left += 1
        else:
            out.append(v)
            filled += 1
        out.append(rest)
    if not filled:
        return a
    new = {k: v for k, v in a.items() if k not in ("partial", "subs")}
    new["value"] = "".join(out)
    new["constants_filled"] = filled
    if left:
        new["partial"] = True
    return new


def _with_string_constants(sites: Mapping[str, Sequence[Mapping[str, Any]]],
                           lits_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
                           resolver: Any) -> Dict[str, List[Mapping[str, Any]]]:
    """2026-12-02 (REMEDIATION Phase 7, keys): `fetch(`${API_BASE}/orders`)` with `const API_BASE = "/api"` in the
    same file or imported from another was a partial key (`~/:id/orders`, candidates only); `fetch(ORDERS_URL)` was
    no key at all. The call-site records are
    copied with the constants filled in; the shared input is not changed."""
    out: Dict[str, List[Mapping[str, Any]]] = {}
    for f, recs in sites.items():
        rows: List[Mapping[str, Any]] = []
        for rec in recs or ():
            args = rec.get("args") if isinstance(rec, Mapping) else None
            if args:
                new_args = [_fill_arg(f, a, lits_by_file, resolver) for a in args]
                if any(x is not y for x, y in zip(new_args, args)):
                    rec = {**rec, "args": new_args}
            rows.append(rec)
        out[f] = rows
    return out


def _crate_ident(name: str) -> str:
    return name.replace("-", "_")


def _spec_crate(spec: str) -> Optional[str]:
    base = spec.rstrip("/").rsplit("/", 1)[-1]
    for ext in (".js", ".mjs", ".cjs"):
        if base.endswith(ext):
            base = base[:-len(ext)]
    if not base or base in (".", "..", "pkg", "index"):
        return None
    return _crate_ident(base)


_OPENAPI_MARKERS = ("openapi generator", "openapi-generator", "openapi-typescript-codegen", "@hey-api/openapi-ts",
                    "generated by orval", "do not edit the class manually")


def ts_crossruntime(
    *,
    detection: Any = None,
    scan_root: Optional[Path] = None,
    artifact_dir: Optional[Path] = None,
    call_sites_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    raw_imports_by_file: Optional[Mapping[str, Sequence[Any]]] = None,
    graph_inputs: Optional[Mapping[str, Any]] = None,
    module_globals_by_file: Optional[Mapping[str, Sequence[str]]] = None,
    const_literals_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    **_unused: Any,
) -> Dict[str, List[Any]]:
    from analyzer.framework.ts_values import TsValueResolver
    from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

    gi = dict(graph_inputs or {})
    resolver = TsValueResolver(graph_inputs=gi, raw_imports_by_file=raw_imports_by_file or {},
                               module_globals_by_file=module_globals_by_file or {})
    sites = _with_string_constants(call_sites_by_file or {}, const_literals_by_file or {}, resolver)

    def module_bound(f: str, name: str) -> bool:
        """`name` declared / bound at module scope of `f` (a local function,
        variable or class shadowing a global such as `fetch`)."""
        return name in resolver.scope(f).module_decls or name in resolver.module_globals.get(f, set()) \
            or name in resolver.classes.get(f, set())
    manifests = getattr(detection, "manifests", None)
    root = Path(scan_root) if scan_root else None
    clients: List[Dict[str, Any]] = []
    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []

    def detected(fw: str, f: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, f, "npm"))

    # ---- package bindings (ESM + module-scope require), the F05 rule ---------------------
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

    def pkg(f: str, name: Optional[str], pos: int) -> Optional[Tuple[str, Optional[str], str, Optional[str]]]:
        """(spec, imported name, binding kind, in-tree dst) of a module-scope
        import / require binding not shadowed at `pos`."""
        if not name or resolver.scope(f).local(str(name), int(pos)):
            return None
        b = resolver.import_binding(f, str(name))
        if b is not None:
            spec, kind, imported, dst = b
            return spec, (imported if kind == "named" else None), kind, dst
        r = requires.get(f, {}).get(str(name))
        if r is not None:
            return r[0], r[1], "require", None
        return None

    def caller_sym(f: str, rec: Mapping[str, Any]) -> str:
        cname, owner = rec.get("caller"), rec.get("owner_class")
        if owner and cname:
            return make_symbol_id(f, name=ts_js_member_name(str(owner), str(cname), bool(rec.get("is_static"))))
        return make_symbol_id(f, name=str(cname or "<module>"))

    def client(channel: str, framework: str, f: str, rec: Mapping[str, Any], client_id: str, key: Optional[str],
               key_status: str, raw: Optional[str] = None, attributes: Optional[Mapping[str, Any]] = None,
               scoped: bool = False, rule: str = "") -> None:
        scope, nested = xr.npm_scope_info(manifests, f) if scoped else (None, [])
        clients.append(xr.make_client_site(
            channel=channel, framework=framework, language=LANG, file=f, line=rec.get("line"), col=rec.get("col"),
            caller=caller_sym(f, rec), client=client_id, key=key, key_status=key_status, raw=raw,
            attributes=attributes, scope=scope, scope_excludes=nested, rule=rule or f"{ADAPTER}.{channel}",
            adapter=ADAPTER, inputs=_INPUTS))

    def http(f: str, rec: Mapping[str, Any], client_id: str, method: Optional[str], url_arg: Any,
             framework: str, base: Optional[str] = None, method_status: str = ff.EXACT) -> None:
        url, st = _lit(url_arg)
        if url is not None and base is not None and not url.startswith(("http://", "https://")):
            url = base.rstrip("/") + "/" + url.lstrip("/")
        key, kst, attrs = xr.http_key(method, url, st)
        if method_status != ff.EXACT and kst == ff.EXACT:
            kst = ff.PARTIAL
            attrs["method_status"] = method_status
        client("http", framework, f, rec, client_id, key, kst, raw=url if url is not None else str(
            (url_arg or {}).get("name") or (url_arg or {}).get("value") or (url_arg or {}).get("kind") or ""),
            attributes=attrs)

    # ---- wasm-pack crates of the scan root (Cargo manifests depending on wasm-bindgen) -------
    wasm_crates: Dict[str, str] = {}
    if manifests is not None:
        for m in manifests.for_ecosystem("cargo"):
            name = m.entries.get("package") if hasattr(m, "entries") else None
            if name and any(getattr(d, "coordinate", None) in ("wasm-bindgen", "wasm_bindgen") for d in m.deps):
                wasm_crates[_crate_ident(str(name))] = str(name)

    # ---- tRPC proxy roots (module-scope bindings) ---------------------------------------
    trpc_roots: Dict[Tuple[str, str], str] = {}
    axios_instances: Dict[Tuple[str, str], Optional[str]] = {}
    instance_lib: Dict[Tuple[str, str], str] = {}
    for f in sorted(sites):
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            asg = rec.get("assigned") or {}
            if rec.get("caller") or not asg.get("name"):
                continue
            if callee.get("kind") == "ident" and callee.get("name"):
                b = pkg(f, str(callee["name"]), int(callee.get("pos") or rec.get("site") or 0))
                if b is not None and b[0] in TRPC_PACKAGES and (b[1] or callee["name"]) in TRPC_ROOTS:
                    trpc_roots[(f, str(asg["name"]))] = f"{b[0]}:{b[1] or callee['name']}"
            obj = rec.get("object") or {}
            if callee.get("kind") == "member" and obj.get("kind") == "ident":
                b = pkg(f, str(obj.get("name")), int(obj.get("pos") or 0))
                if b is not None and b[1] is None and b[0] in INSTANCE_FACTORIES \
                        and callee.get("name") in INSTANCE_FACTORIES[b[0]][0]:
                    a0 = (rec.get("args") or [None])[0]
                    # an instance made without a readable base option has a base nobody wrote here
                    base: Optional[str] = "{?}" if b[0] != "axios" else None
                    if isinstance(a0, Mapping) and a0.get("kind") == "object":
                        opt = INSTANCE_FACTORIES[b[0]][1]
                        if opt in (a0.get("fields") or {}):
                            bv, bst = _lit((a0.get("fields") or {}).get(opt))
                            base = bv if bst == ff.EXACT else "{?}"
                        elif b[0] == "axios":
                            base = None
                    elif a0 is not None:
                        base = "{?}"
                    axios_instances[(f, str(asg["name"]))] = base
                    instance_lib[(f, str(asg["name"]))] = b[0]

    def http_instance(f: str, name: str, pos: int) -> Optional[Tuple[str, str]]:
        """(declaring file, name) of the client instance `name` stands for at `pos`: one made at module scope of
        this file, or one imported by name from the file of the repository that makes it."""
        if resolver.scope(f).local(name, pos):
            return None
        if (f, name) in axios_instances and resolver.import_binding(f, name) is None:
            return f, name
        b = resolver.import_binding(f, name)
        if b is not None and b[3] and b[1] == "named" and (str(b[3]), str(b[2] or name)) in axios_instances:
            return str(b[3]), str(b[2] or name)
        return None

    def fetch_options(opts: Any) -> Tuple[Optional[str], str]:
        """(method, status) of a fetch-style options argument."""
        if isinstance(opts, Mapping):
            if opts.get("kind") != "object":
                return None, ff.UNRESOLVED
            if "method" in (opts.get("fields") or {}):
                mv, ms = _lit((opts.get("fields") or {}).get("method"))
                return (str(mv).upper(), ff.EXACT) if ms == ff.EXACT and mv else (None, ff.UNRESOLVED)
        return "GET", ff.EXACT

    def trpc_root(f: str, name: str, pos: int) -> Optional[str]:
        if resolver.scope(f).local(name, pos):
            return None
        if (f, name) in trpc_roots:
            return trpc_roots[(f, name)]
        b = resolver.import_binding(f, name)
        if b is not None and b[3] and b[1] == "named":
            return trpc_roots.get((str(b[3]), str(b[2] or name)))
        return None

    # ---- RTK Query (2026-12-02, REMEDIATION Phase 7 step 5) -----------------------------------
    # `createApi({ baseQuery: fetchBaseQuery({ baseUrl }), endpoints: (build) => ({ getOrders: build.query({ query:
    # () => "/orders" }), addOrder: build.mutation({ query: (b) => ({ url: "/orders", method: "POST" }) }) }) })`:
    # every endpoint definition is a client site of the api's base. A base query other than fetchBaseQuery, or a
    # baseUrl that is not a literal, leaves the base unknown (the keys stay partial).
    rtk_apis: List[Tuple[str, int, int, str, Optional[str]]] = []      # (file, start, end, builder param, base)
    rtk_bases: Dict[Tuple[str, str], Optional[str]] = {}               # (file, module variable) -> base
    rtk_injected: Set[Tuple[str, int]] = set()

    def rtk_endpoints(f: str, endpoints: Any, base: Optional[str]) -> None:
        """Queue an `endpoints: (build) => ({ .. })` arrow: its `build.query(..)` / `build.mutation(..)` calls."""
        if isinstance(endpoints, Mapping) and endpoints.get("kind") == "arrow" and endpoints.get("params") \
                and endpoints.get("range"):
            s, e = endpoints["range"]
            rtk_apis.append((f, int(s), int(e), str(endpoints["params"][0]), base))

    def rtk_api_of(f: str, name: str, pos: int) -> Optional[Tuple[str, str]]:
        """(declaring file, name) of the RTK Query api `name` stands for at `pos` (as http_instance)."""
        if resolver.scope(f).local(name, pos):
            return None
        if (f, name) in rtk_bases and resolver.import_binding(f, name) is None:
            return f, name
        b = resolver.import_binding(f, name)
        if b is not None and b[3] and b[1] == "named" and (str(b[3]), str(b[2] or name)) in rtk_bases:
            return str(b[3]), str(b[2] or name)
        return None

    for f in sorted(sites):
        calls_by_site = {int(r.get("site") or -1): r for r in sites.get(f) or ()}
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            if callee.get("kind") != "ident" or not callee.get("name"):
                continue
            b_ = pkg(f, str(callee["name"]), int(callee.get("pos") or rec.get("site") or 0))
            if b_ is None or b_[0] not in RTK_QUERY_PACKAGES or (b_[1] or callee["name"]) != "createApi":
                continue
            cfg = (rec.get("args") or [None])[0]
            fields = (cfg or {}).get("fields") or {} if isinstance(cfg, Mapping) else {}
            endpoints = fields.get("endpoints")
            base: Optional[str] = "{?}"
            bq = fields.get("baseQuery")
            if isinstance(bq, Mapping) and bq.get("kind") == "call" and bq.get("name") == "fetchBaseQuery":
                fbq = calls_by_site.get(int(bq.get("site") or -1))
                opt = ((fbq or {}).get("args") or [None])[0]
                if isinstance(opt, Mapping) and opt.get("kind") == "object" and "baseUrl" in (opt.get("fields") or {}):
                    bv, bst = _lit((opt.get("fields") or {}).get("baseUrl"))
                    base = bv if bst == ff.EXACT and bv is not None else "{?}"
                elif fbq is not None:
                    base = ""                                   # fetchBaseQuery() without a baseUrl: the page's origin
            asg = rec.get("assigned") or {}
            if not rec.get("caller") and asg.get("name"):
                rtk_bases[(f, str(asg["name"]))] = base
            rtk_endpoints(f, endpoints, base)
    # `api.injectEndpoints({ endpoints: (build) => ({ .. }) })`, often in another file than `createApi`: more
    # endpoints on the same base query. `api` is a module-level createApi result of this file or one imported by
    # name; an injected api (`const more = api.injectEndpoints(..)`) can be injected into again.
    for _round in range(8):
        before = len(rtk_bases)
        for f in sorted(sites):
            for rec in sites.get(f) or ():
                callee, obj = rec.get("callee") or {}, rec.get("object") or {}
                if callee.get("kind") != "member" or callee.get("name") != "injectEndpoints" \
                        or obj.get("kind") != "ident" or (f, int(rec.get("site") or -1)) in rtk_injected:
                    continue
                api = rtk_api_of(f, str(obj.get("name")), int(obj.get("pos") or 0))
                if api is None:
                    continue
                rtk_injected.add((f, int(rec.get("site") or -1)))
                base = rtk_bases[api]
                cfg = (rec.get("args") or [None])[0]
                fields = (cfg or {}).get("fields") or {} if isinstance(cfg, Mapping) else {}
                asg = rec.get("assigned") or {}
                if not rec.get("caller") and asg.get("name"):
                    rtk_bases[(f, str(asg["name"]))] = base
                rtk_endpoints(f, fields.get("endpoints"), base)
        if len(rtk_bases) == before:
            break
    for f, s, e, builder, base in rtk_apis:
        for rec in sites.get(f) or ():
            callee, obj = rec.get("callee") or {}, rec.get("object") or {}
            site = int(rec.get("site") or -1)
            if callee.get("kind") != "member" or callee.get("name") not in RTK_ENDPOINT_BUILDERS \
                    or obj.get("kind") != "ident" or obj.get("name") != builder or not s <= site < e:
                continue
            spec = (rec.get("args") or [None])[0]
            q = ((spec or {}).get("fields") or {}).get("query") if isinstance(spec, Mapping) else None
            ret = q.get("returns") if isinstance(q, Mapping) and q.get("kind") == "arrow" else None
            method, mst, url_arg = "GET", ff.EXACT, ret
            if isinstance(ret, Mapping) and ret.get("kind") == "object":
                rf = ret.get("fields") or {}
                url_arg = rf.get("url")
                if "method" in rf:
                    mv, ms = _lit(rf.get("method"))
                    method, mst = (mv.upper(), ff.EXACT) if ms == ff.EXACT and mv else (None, ff.UNRESOLVED)
            http(f, rec, "@reduxjs/toolkit:createApi", method, url_arg, "rtk_query", base=base, method_status=mst)

    # ---- call sites -------------------------------------------------------------------------
    for f in sorted(sites):
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            obj = rec.get("object") or {}
            args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
            cname = str(callee.get("name") or "")
            pos = int(callee.get("pos") or rec.get("site") or 0)
            if callee.get("kind") == "ident" and cname:
                if cname == "fetch":
                    b = pkg(f, "fetch", pos)
                    unbound = b is None and not resolver.scope(f).local("fetch", pos) and not module_bound(f, "fetch") \
                        and resolver.import_binding(f, "fetch") is None and "fetch" not in requires.get(f, {})
                    if unbound or (b is not None and b[0] in FETCH_PACKAGES):
                        opts = args[1] if len(args) > 1 else None
                        method, mst = "GET", ff.EXACT
                        if isinstance(opts, Mapping):
                            if opts.get("kind") == "object":
                                mv, ms = _lit((opts.get("fields") or {}).get("method"))
                                if "method" in (opts.get("fields") or {}):
                                    method, mst = (mv, ff.EXACT) if ms == ff.EXACT else (None, ff.UNRESOLVED)
                            else:
                                method, mst = None, ff.UNRESOLVED
                        http(f, rec, "fetch" if b is None else f"{b[0]}:fetch", method, args[0] if args else None,
                             "fetch", method_status=mst)
                    continue
                b = pkg(f, cname, pos)
                if cname == "$fetch" and b is None and not resolver.scope(f).local(cname, pos) \
                        and not module_bound(f, cname) and resolver.import_binding(f, cname) is None \
                        and cname not in requires.get(f, {}):
                    # Nuxt / Nitro's global `$fetch` (ofetch): fetch's call shape
                    method, mst = fetch_options(args[1] if len(args) > 1 else None)
                    http(f, rec, "$fetch", method, args[0] if args else None, "ofetch", method_status=mst)
                    continue
                if b is None:
                    continue
                if b[0] in OFETCH_PACKAGES and (b[1] or cname) in ("ofetch", "$fetch") and b[2] == "named":
                    method, mst = fetch_options(args[1] if len(args) > 1 else None)
                    http(f, rec, f"{b[0]}:{b[1] or cname}", method, args[0] if args else None, "ofetch", method_status=mst)
                    continue
                if b[0] in CALLABLE_LIBS and b[1] is None and b[2] in ("default", "require", "namespace"):
                    method, mst = fetch_options(args[1] if len(args) > 1 else None)
                    http(f, rec, b[0], method, args[0] if args else None, b[0], method_status=mst)
                    continue
                if b[0] == "axios" and b[1] is None and b[2] in ("default", "require", "namespace"):
                    cfg = args[0] if args else None
                    if isinstance(cfg, Mapping) and cfg.get("kind") == "object":
                        fields = cfg.get("fields") or {}
                        mv, ms = _lit(fields.get("method")) if "method" in fields else ("GET", ff.EXACT)
                        http(f, rec, "axios", mv if ms == ff.EXACT else None, fields.get("url"), "axios",
                             method_status=ms)
                    elif cfg is not None:
                        http(f, rec, "axios", "GET", cfg, "axios")
                    continue
                if b[0] in TAURI_PACKAGES and (b[1] or cname) == "invoke" and b[2] == "named":
                    _tauri(client, f, rec, args, f"{b[0]}:invoke")
                    continue
                if b[2] == "named" and not b[3] and wasm_crates:
                    crate = _spec_crate(b[0])
                    if crate in wasm_crates:
                        name = str(b[1] or cname)
                        client("wasm", "wasm_bindgen", f, rec, f"{b[0]}:{name}", f"wasm:{crate}:{name}", ff.EXACT,
                               raw=f"{b[0]}#{name}", attributes={"crate": wasm_crates[crate], "export": name})
                continue
            if callee.get("kind") != "member":
                continue
            # ---- member callees: axios.<verb>, instance.<verb>, ipcRenderer.*, core.invoke, trpc chains
            if obj.get("kind") == "ident" and obj.get("name"):
                oname = str(obj["name"])
                opos = int(obj.get("pos") or 0)
                b = pkg(f, oname, opos)
                if b is not None and b[0] in VERB_LIBS and b[1] is None and cname in AXIOS_METHODS:
                    http(f, rec, f"{b[0]}:{cname}", AXIOS_METHODS[cname], args[0] if args else None, b[0])
                    continue
                if b is not None and b[0] == "axios" and b[1] is None and cname == "request" and args:
                    fields = (args[0].get("fields") or {}) if args[0].get("kind") == "object" else {}
                    mv, ms = _lit(fields.get("method")) if "method" in fields else ("GET", ff.EXACT)
                    http(f, rec, "axios:request", mv if ms == ff.EXACT else None, fields.get("url"), "axios",
                         method_status=ms)
                    continue
                inst = http_instance(f, oname, opos) if cname in AXIOS_METHODS else None
                if inst is not None:
                    base = axios_instances[inst]
                    lib = instance_lib.get(inst, "axios")
                    a0 = args[0] if args else None
                    if base == "{?}":
                        v, _st = _lit(a0)
                        a0 = {"kind": "template", "value": "{?}/" + (v or "{?}").lstrip("/"), "partial": True}
                    http(f, rec, f"{lib}.{INSTANCE_FACTORIES[lib][0][0]}:{cname}", AXIOS_METHODS[cname], a0, lib,
                         base=base if base != "{?}" else None)
                    continue
                if b is not None and b[0] in TAURI_PACKAGES and b[2] == "namespace" and cname == "invoke":
                    _tauri(client, f, rec, args, f"{b[0]}:invoke")
                    continue
                if b is not None and b[0] == "electron" and (b[1] or "") == "ipcRenderer" and cname in ELECTRON_CLIENT \
                        and detected("electron", f):
                    ch, st = _lit(args[0] if args else None)
                    mode = ELECTRON_CLIENT[cname]
                    client("electron_ipc", "electron", f, rec, f"electron:ipcRenderer.{cname}",
                           f"ipc:{mode}:{ch}" if st == ff.EXACT else None, st if ch is not None else ff.UNRESOLVED,
                           raw=ch, attributes={"mode": mode, "channel": ch}, scoped=True)
                    continue
                if b is not None and b[2] == "namespace" and not b[3] and wasm_crates:
                    crate = _spec_crate(b[0])
                    if crate in wasm_crates:
                        client("wasm", "wasm_bindgen", f, rec, f"{b[0]}:{cname}", f"wasm:{crate}:{cname}", ff.EXACT,
                               raw=f"{b[0]}#{cname}", attributes={"crate": wasm_crates[crate], "export": cname})
                        continue
            if cname == "send" and obj.get("kind") == "member" and obj.get("name") == "webContents" \
                    and detected("electron", f):
                ch, st = _lit(args[0] if args else None)
                client("electron_ipc", "electron", f, rec, "electron:WebContents.send",
                       f"ipc:main_send:{ch}" if st == ff.EXACT else None, st if ch is not None else ff.UNRESOLVED,
                       raw=ch, attributes={"mode": "main_send", "channel": ch}, scoped=True)
                continue
            if cname in TRPC_TERMINALS and obj.get("kind") == "member":
                path: List[str] = []
                cur: Any = obj
                while isinstance(cur, Mapping) and cur.get("kind") == "member" and cur.get("name") and len(path) < 12:
                    path.insert(0, str(cur["name"]))
                    cur = cur.get("object")
                if isinstance(cur, Mapping) and cur.get("kind") == "ident" and path:
                    rt = trpc_root(f, str(cur.get("name")), int(cur.get("pos") or 0))
                    if rt is not None:
                        client("trpc", "trpc", f, rec, f"{rt}.{cname}", "trpc:" + ".".join(path), ff.EXACT,
                               raw=".".join([str(cur.get("name"))] + path + [cname]),
                               attributes={"procedure": ".".join(path), "operation": cname})

    # ---- generated OpenAPI clients (2026-12-02) ----------------------------------------------
    # openapi-typescript-codegen / @hey-api: `__request(OpenAPI, { method: 'GET', url: '/api/orders/{id}' })`;
    # openapi-generator typescript-fetch: `this.request({ path: '/api/orders', method: 'GET' })`. Only in a file whose
    # header says it is generated by one of them; the generated method is the client site, its callers reach it
    # through the call graph. The base URL is the client's configuration.
    for f in sorted(sites):
        head = ""
        if root is not None:
            try:
                head = (root / f).read_text(encoding="utf-8", errors="replace")[:1500].lower()
            except OSError as _exc:
                swallowed("analyzer/framework/ts_crossruntime:ts_crossruntime", _exc)
                head = ""
        if not any(m in head for m in _OPENAPI_MARKERS):
            continue
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            if callee.get("name") not in ("__request", "request"):
                continue
            obj = next((a for a in rec.get("args") or () if a.get("kind") == "object"), None)
            fields = (obj or {}).get("fields") or {}
            m, u = fields.get("method") or {}, fields.get("url") or fields.get("path") or {}
            if m.get("kind") != "string" or u.get("kind") not in ("string", "template"):
                continue
            method = str(m.get("value") or "").upper()
            # 2026-12-03 (review): the base URL is the client's configuration, unknown here (see the Python extractor)
            http(f, rec, f"openapi:{callee.get('name')}", method if method in xr._HTTP_METHODS else None, u,
                 "openapi_client", base="{?}")

    # ---- React server functions ('use server') ---------------------------------------------
    s_regs, s_clients, s_diags = _server_functions(detection=detection, root=root, artifact_dir=artifact_dir, gi=gi)
    regs.extend(s_regs)
    clients.extend(s_clients)
    diags.extend(s_diags)
    return {"registrations": regs, "diagnostics": diags, "client_sites": clients}


def _tauri(client: Any, f: str, rec: Mapping[str, Any], args: Sequence[Mapping[str, Any]], client_id: str) -> None:
    cmd, st = _lit(args[0] if args else None)
    attrs: Dict[str, Any] = {"command": cmd}
    if st == ff.EXACT and cmd is not None and cmd.startswith("plugin:"):
        attrs.update(external=True, external_reason="tauri_plugin_command")
    client("tauri", "tauri", f, rec, client_id, f"tauri:{cmd}" if st == ff.EXACT else None,
           st if cmd is not None else ff.UNRESOLVED, raw=cmd, attributes=attrs, scoped=True)


def _read(root: Optional[Path], rel: str) -> Optional[bytes]:
    if root is None:
        return None
    p = root / rel
    try:
        p.resolve().relative_to(root.resolve())
        return p.read_bytes() if p.is_file() else None
    except Exception as _exc:
        swallowed("analyzer/framework/ts_crossruntime:_read", _exc)
        return None


def _server_functions(*, detection: Any, root: Optional[Path], artifact_dir: Optional[Path],
                      gi: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    from analyzer_store.call_graph_types import make_symbol_id

    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    clients: List[Dict[str, Any]] = []
    decls = gi.get("decls_by_file") or {}
    exports = gi.get("export_evidence_by_file") or {}
    directive: Dict[str, Optional[str]] = {}
    server_fns: Dict[str, Tuple[str, str]] = {}     # symbol -> (framework, file)

    def framework_of(f: str) -> Optional[str]:
        for fw in SERVER_FN_FRAMEWORKS:
            if detection is not None and detection.detected_for_file(fw, f, "npm"):
                return fw
        return None

    for f in sorted(decls):
        data = _read(root, f)
        if not data or b"use server" not in data and b"use client" not in data:
            continue
        d = xr.module_directive(data)
        directive[f] = d
        exported = set((exports.get(f) or {}).get("declared_exports") or ())
        for dec in decls.get(f) or ():
            if not isinstance(dec, Mapping) or dec.get("owner_class") or not dec.get("path"):
                continue
            path = str(dec["path"])
            if d == "server":
                if path not in exported:
                    continue
                mech, rule = "file_convention", "react.use_server.module"
            elif b"use server" in data and isinstance(dec.get("pos"), int) and xr.function_directive(data, int(dec["pos"])):
                mech, rule = "language_convention", "react.use_server.function"
            else:
                continue
            sym = make_symbol_id(f, name=path)
            fw = framework_of(f)
            if fw is None:
                diags.append(ff.registrar_unproven_row(
                    framework="react_server_functions", language=LANG, kind="RPC_IMPLEMENTATION",
                    site={"file": f, "caller_symbol": sym}, raw="'use server'", rule=f"{ADAPTER}.framework_not_detected"))
                continue
            server_fns[sym] = (fw, f)
            regs.append(ff.make_registration(
                framework=fw, language=LANG, kind="RPC_IMPLEMENTATION", mechanism=mech,
                site={"file": f, "caller_symbol": sym, "registrar": f"{fw}:'use server'"},
                target={"status": ff.EXACT, "symbol": sym, "reason": "ts_js_use_server_function"},
                adapter=ADAPTER, rule=rule, inputs=("ts.source_text", "ts.export_evidence", "ts.decls"),
                attributes={"rpc": {"protocol": "server_action", "join": f"fn:{sym}",
                                    "directive_scope": "module" if d == "server" else "function"}},
                registrar_leaf="use_server",
            ))
    if not server_fns or artifact_dir is None:
        return regs, clients, diags
    try:
        cg = json.loads((Path(artifact_dir) / "call_graph_ts_js.json").read_text(encoding="utf-8"))
    except Exception as _exc:
        swallowed("analyzer/framework/ts_crossruntime:_server_functions", _exc)
        return regs, clients, diags
    for c in cg.get("calls") or ():
        if not isinstance(c, Mapping) or c.get("status") != "RESOLVED_INTERNAL":
            continue
        callee = str(c.get("callee_symbol") or "")
        if callee not in server_fns:
            continue
        fw, sfile = server_fns[callee]
        cf = str(c.get("caller_file") or "")
        if cf not in directive:
            directive[cf] = xr.module_directive(_read(root, cf))
        d = directive[cf]
        # a server module (or a Next.js server component) calls in-process
        if cf == sfile or d == "server" or (fw == "nextjs" and d != "client"):
            continue
        clients.append(xr.make_client_site(
            channel="server_action", framework=fw, language=LANG, file=cf, line=c.get("line"),
            caller=str(c.get("caller_symbol") or ""), client=f"{fw}:server_function_call", key=f"fn:{callee}",
            key_status=ff.EXACT, raw=str(c.get("callee_name") or ""),
            attributes={"client_module": "use_client" if d == "client" else "component"},
            rule=f"{ADAPTER}.server_action_call", adapter=ADAPTER, inputs=("ts.call_graph", "ts.source_text")))
    return regs, clients, diags
