# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_unique.py
"""
TS/JS unique-semantics adapters (FW-28, campaign PVIZ-FRAMEWORK-20261020,
pass F08): Redux Toolkit, TanStack Query, AdonisJS, Vite, Strapi content
types. Facts come from the TS run's own call-site facts, import bindings,
class records and default-export values; identities through the TS/JS
resolver (TsValueResolver). Registrar proof is an import binding of the
framework package (ESM, not shadowed at the use site) plus detection.

Redux Toolkit (FP11, bus `redux`, key = action type)
  `createSlice({name, reducers: {k: fn}})` -> one EVENT_SUBSCRIBER per
  reducer key (key `<name>/<k>`; a non-literal slice name is PARTIAL `{?}`
  and never joins); targets: an object method / arrow (its scope id,
  anonymous), a function reference (resolver), `{reducer, prepare}` ->
  reducer. `extraReducers: builder => builder.addCase(T, fn)` with T a
  thunk lifecycle member (`thunk.fulfilled`), a slice action creator or a
  literal type -> subscriber of that key. `createAsyncThunk('type', fn)`
  -> EVENT_SUBSCRIBER (role thunk_payload_creator) of `type`.
  Publishers: `dispatch(<creator>(..))` (callee named `dispatch`, plain or
  member) where <creator> is a GENERATED action creator proven by
  identity: `slice.actions.k` (member chain), a name destructured from
  `<slice>.actions` in its defining module (`export const {k} =
  slice.actions`, bounded module-text scan) reached through the import
  binding, or a createAsyncThunk value -> EVENT_PUBLISHES on the key
  (GENERATED action creators are thereby bound to their reducers).
  Not modelled: listener middleware, RTK Query endpoints, `addMatcher`,
  dispatch identity itself (name-shaped), reducers built dynamically.

TanStack Query (FP11 shape, bus `tanstack_query`, key = query key)
  `useQuery / useSuspenseQuery / useInfiniteQuery / queryOptions /
  <client>.fetchQuery / prefetchQuery / ensureQueryData({queryKey,
  queryFn})` and v4 positional `useQuery([..], fn)` -> EVENT_SUBSCRIBER
  (target = queryFn); `useMutation({mutationFn, mutationKey?})` ->
  subscriber of the mutation key (UNRESOLVED key when absent). The key is
  the rendered array (`["todo",{?}]`): any non-literal element makes it
  PARTIAL (never joined). `<client>.invalidateQueries / refetchQueries /
  removeQueries / resetQueries({queryKey})` and `setQueryData(key, ..)` on
  a client proven by `useQueryClient()` / `new QueryClient()` ->
  publishers. Exact-key join only: TanStack's prefix matching is not
  modelled (an invalidation of `["todos"]` does not reach `["todos",{?}]`).

AdonisJS (FP03 / FP05)
  `router.<verb>(path, handler)` on the default import of
  `@adonisjs/core/services/router` (v6); `router.group(() => ..)
  .prefix(p)` composes the prefix of every route registered inside the
  callback. Handlers: `[Controller, 'method']` where Controller is an
  imported class or a lazy `() => import('#controllers/x')` binding --
  the subpath import is resolved ONLY by an exact `package.json` `imports`
  map entry (`"#controllers/*": "./app/controllers/*.js"`, `.js` mapped to
  the analyzed `.ts`); the method must be a member of the module's default
  class (else UNRESOLVED string_target_unmatched); `'#controllers/x.method'`
  strings the same way; an inline closure is its anonymous scope. v5
  `Route` IoC strings (`'UsersController.index'`) are UNRESOLVED
  string_target_unmatched. Not modelled: resource routes, named routes,
  middleware stacks, ace commands.

Vite (FP02, STRUCTURAL)
  Each `index.html` of a Vite-detected npm scope (plus literal `.html`
  entries of `build.rollupOptions.input` in the default-exported
  `defineConfig`) -> its `<script type="module" src>` entries ->
  RUNTIME_ENTRY entry_kind html_entry, target = the analyzed FILE (EXACT)
  or UNRESOLVED string_target_unmatched. Plugins / hooks,
  `import.meta.glob`, aliases and a non-default `root` are not modelled.

Strapi content types (FP15)
  `src/api/<api>/content-types/<ct>/schema.json` -> ORM_ENTITY (symbol =
  the schema file, table = collectionName, fields = attribute names) and
  `type: "relation"` attributes -> ORM_RELATION to the `api::<api>.<ct>`
  target schema (EXACT when that schema exists, else UNRESOLVED).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.events import EventFacts
from analyzer_store import framework_facts as ff

ADAPTER = "ts.unique@1"
LANG = "typescript_javascript"
_INPUTS = ("ts.call_sites", "ts.import_bindings", "ts.call_graph")
RTK = ("@reduxjs/toolkit", "@reduxjs/toolkit/react")
TANSTACK = ("@tanstack/react-query", "@tanstack/vue-query", "@tanstack/solid-query", "@tanstack/svelte-query",
            "@tanstack/angular-query-experimental", "@tanstack/query-core", "react-query")
Q_SUBSCRIBE = {"useQuery", "useSuspenseQuery", "useInfiniteQuery", "useSuspenseInfiniteQuery", "queryOptions",
               "infiniteQueryOptions", "createQuery", "injectQuery"}
Q_CLIENT_SUBSCRIBE = {"fetchQuery", "prefetchQuery", "ensureQueryData", "fetchInfiniteQuery", "prefetchInfiniteQuery"}
Q_PUBLISH = {"invalidateQueries", "refetchQueries", "removeQueries", "resetQueries", "setQueryData", "cancelQueries"}
ADONIS_ROUTER = ("@adonisjs/core/services/router",)
ADONIS_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "any": "*"}
_JS_SUFFIX = (".js", ".mjs", ".cjs", ".jsx")
_TS_FOR_JS = {".js": (".ts", ".tsx", ".js"), ".mjs": (".mts", ".mjs"), ".cjs": (".cts", ".cjs"), ".jsx": (".tsx", ".jsx")}


def _render_key(a: Optional[Mapping[str, Any]]) -> Tuple[Optional[str], str]:
    """Query key array / literal -> (rendered key, status)."""
    if not isinstance(a, Mapping):
        return None, ff.UNRESOLVED
    if a.get("kind") == "array":
        parts: List[str] = []
        exact = True
        for it in a.get("items") or ():
            if it.get("kind") == "string" and not it.get("truncated"):
                parts.append(json.dumps(str(it.get("value")), ensure_ascii=False))
            elif it.get("kind") in ("number", "bool"):
                parts.append(str(it.get("value")))
            else:
                parts.append("{?}")
                exact = False
        if a.get("args_total") or len(a.get("items") or ()) >= 6:
            exact = False
        return "[" + ",".join(parts) + "]", ff.EXACT if exact else ff.PARTIAL
    if a.get("kind") == "string":
        return json.dumps(str(a.get("value")), ensure_ascii=False), ff.EXACT
    return "{?}", ff.PARTIAL


def ts_unique(*, detection: Any = None, scan_root: Any = None,
              call_sites_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
              raw_imports_by_file: Optional[Mapping[str, Sequence[Any]]] = None,
              graph_inputs: Optional[Mapping[str, Any]] = None, f04: Optional[Mapping[str, Any]] = None,
              known_files: Sequence[str] = (), **_unused: Any) -> Dict[str, List[Any]]:
    from analyzer.framework.imperative import DYN, join_path, route_join
    from analyzer.framework.ts_values import TsValueResolver
    from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

    root = Path(scan_root) if scan_root else None
    gi = dict(graph_inputs or {})
    sites = call_sites_by_file or {}
    f4 = dict(f04 or {})
    resolver = TsValueResolver(graph_inputs=gi, raw_imports_by_file=raw_imports_by_file or {},
                               module_globals_by_file=f4.get("module_globals_by_file"))
    manifests = getattr(detection, "manifests", None)
    # one EventFacts: subscriber `_ref` tokens are numbered per instance
    ev_redux = ev_query = EventFacts(language=LANG, adapter=ADAPTER)
    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    decls: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    known = set(known_files or ()) | set(f4.get("files") or ())

    def detected(fw: str, f: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, f, "npm"))

    def pkg(f: str, name: Optional[str], pos: int) -> Optional[Tuple[str, Optional[str], str]]:
        if not name or resolver.scope(f).local(str(name), int(pos)):
            return None
        b = resolver.import_binding(f, str(name))
        if b is None or b[3]:
            return None
        return b[0], (b[2] if b[1] == "named" else None), b[1]

    def caller_sym(f: str, rec: Mapping[str, Any]) -> str:
        cname, owner = rec.get("caller"), rec.get("owner_class")
        if owner and cname:
            return make_symbol_id(f, name=ts_js_member_name(str(owner), str(cname), bool(rec.get("is_static"))))
        return make_symbol_id(f, name=str(cname or "<module>"))

    later: List[Tuple[Any, ...]] = []

    def want(f: str, a: Mapping[str, Any], rec: Mapping[str, Any]) -> Optional[int]:
        if a.get("kind") == "ident" and a.get("name"):
            return resolver.request(f, str(a["name"]), pos=int(a.get("pos") or 0), line=rec.get("line"),
                                    caller=rec.get("caller"), owner_class=rec.get("owner_class"),
                                    is_static=bool(rec.get("is_static")))
        if a.get("kind") == "member" and a.get("name") and (a.get("object") or {}).get("kind") == "ident":
            return resolver.request(f, str(a["object"]["name"]), pos=int(a["object"].get("pos") or 0),
                                    line=rec.get("line"), member=str(a["name"]), caller=rec.get("caller"),
                                    owner_class=rec.get("owner_class"), is_static=bool(rec.get("is_static")))
        return None

    def target_of(f: str, a: Optional[Mapping[str, Any]], ticket: Optional[int]) -> Dict[str, Any]:
        if not isinstance(a, Mapping):
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": "missing"}
        if a.get("kind") == "reducer_prepare_object":
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": "reducer_prepare_object"}
        if a.get("kind") in ("arrow", "function"):
            if a.get("anon"):
                return {"status": ff.EXACT, "symbol": make_symbol_id(f, name=str(a["anon"])),
                        "reason": "ts_js_inline_callback", "anonymous": True}
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": str(a.get("kind"))}
        if ticket is None:
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(a.get("name") or a.get("kind"))}
        return dict(resolver.outcome(ticket))

    # ======================================================================= Redux Toolkit
    slices: Dict[Tuple[str, str], Tuple[Optional[str], str]] = {}   # (file, slice var) -> (name, status)
    thunks: Dict[Tuple[str, str], Tuple[Optional[str], str]] = {}   # (file, thunk var) -> (type, status)
    for f in sorted(sites):
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            if callee.get("kind") != "ident" or callee.get("name") not in ("createSlice", "createAsyncThunk"):
                continue
            b = pkg(f, str(callee.get("name")), int(callee.get("pos") or rec.get("site") or 0))
            if b is None or b[0] not in RTK or (b[1] or callee.get("name")) not in ("createSlice", "createAsyncThunk"):
                continue
            if not detected("redux_toolkit", f):
                diags.append(ff.registrar_unproven_row(
                    framework="redux_toolkit", language=LANG, kind="EVENT_SUBSCRIBER",
                    site={"file": f, "line": rec.get("line")}, raw=str(callee.get("name")),
                    rule=f"{ADAPTER}.framework_not_detected"))
                continue
            args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
            asg = (rec.get("assigned") or {}).get("name")
            csym = caller_sym(f, rec)
            if callee.get("name") == "createAsyncThunk":
                key, kst = (str(args[0].get("value")), ff.EXACT) if args and args[0].get("kind") == "string" \
                    else ("{?}", ff.PARTIAL)
                if asg:
                    thunks[(f, str(asg))] = (key, kst)
                fn = args[1] if len(args) > 1 else None
                later.append(("redux_sub", f, rec, fn, want(f, fn, rec) if fn else None, key, kst, csym,
                              "@reduxjs/toolkit:createAsyncThunk", {"role": "thunk_payload_creator",
                                                                   **({"thunk": asg} if asg else {})}))
                continue
            opts = args[0] if args and args[0].get("kind") == "object" else {}
            fields = opts.get("fields") or {}
            nm = fields.get("name") or {}
            sname, sst = (str(nm.get("value")), ff.EXACT) if nm.get("kind") == "string" else (None, ff.PARTIAL)
            if asg:
                slices[(f, str(asg))] = (sname, sst)
            red = fields.get("reducers") or {}
            if red.get("kind") != "object":
                if red:
                    diags.append({"framework": "redux_toolkit", "language": LANG, "kind": "EVENT_SUBSCRIBER",
                                  "status": ff.UNRESOLVED, "reason": "unsupported_form",
                                  "site": {"file": f, "line": rec.get("line"), "caller_symbol": csym},
                                  "raw": "reducers", "rule": "redux_toolkit.createSlice"})
                red = {}
            for k, v in sorted((red.get("fields") or {}).items()):
                if isinstance(v, Mapping) and v.get("kind") == "object":
                    # `{reducer, prepare}`: the reducer member (the call-site facts keep the fields of an object
                    # nested this deep since 2026-12-02; before, this was always unsupported_form)
                    v = (v.get("fields") or {}).get("reducer") or {"kind": "reducer_prepare_object"}
                key = f"{sname}/{k}" if sst == ff.EXACT else f"{{?}}/{k}"
                later.append(("redux_sub", f, rec, v, want(f, v, rec), key, sst, csym, "@reduxjs/toolkit:createSlice",
                              {"slice": sname, "reducer": k, **({"slice_var": asg} if asg else {})}))
            xr = fields.get("extraReducers") or {}
            if xr.get("kind") in ("arrow", "function") and xr.get("anon"):
                later.append(("redux_extra", f, rec, xr, csym))

    def slice_action_key(f: str, a: Mapping[str, Any]) -> Optional[Tuple[str, str]]:
        """`slice.actions.k` / `k` (destructured from slice.actions, maybe
        imported) / a thunk value -> (key, status)."""
        kind = a.get("kind")
        if kind == "member" and (a.get("object") or {}).get("kind") == "member" \
                and (a["object"].get("name") == "actions") and ((a["object"].get("object") or {}).get("kind") == "ident"):
            sv = str(a["object"]["object"].get("name"))
            hit = local_or_imported(f, sv, int(a["object"]["object"].get("pos") or 0), slices)
            if hit:
                (sname, sst), _src = hit
                return (f"{sname}/{a['name']}", ff.EXACT) if sst == ff.EXACT else (f"{{?}}/{a['name']}", ff.PARTIAL)
            return None
        if kind == "ident" and a.get("name"):
            name = str(a["name"])
            pos = int(a.get("pos") or 0)
            th = local_or_imported(f, name, pos, thunks)
            if th:
                return th[0]
            src = def_file(f, name, pos)
            if src is None:
                return None
            sf, sname_local = src
            for sv, actions in destructured(sf).items():
                if sname_local in actions:
                    sl = slices.get((sf, sv))
                    if sl:
                        return (f"{sl[0]}/{actions[sname_local]}", ff.EXACT) if sl[1] == ff.EXACT else \
                            (f"{{?}}/{actions[sname_local]}", ff.PARTIAL)
        return None

    def def_file(f: str, name: str, pos: int) -> Optional[Tuple[str, str]]:
        """(defining file, local name there) of a module-scope / imported name."""
        if resolver.scope(f).local(name, pos):
            return None
        b = resolver.import_binding(f, name)
        if b is None:
            return f, name
        spec, kind, imported, dst = b
        if not dst or kind != "named":
            return None
        return str(dst), str(imported or name)

    def local_or_imported(f: str, name: str, pos: int, table: Mapping[Tuple[str, str], Any]) -> Optional[Tuple[Any, str]]:
        src = def_file(f, name, pos)
        if src is None:
            return None
        hit = table.get(src)
        return (hit, src[0]) if hit is not None else None

    dcache: Dict[str, Dict[str, Dict[str, str]]] = {}

    def destructured(sf: str) -> Dict[str, Dict[str, str]]:
        """slice var -> {local name: reducer key} of `const {a, b: c} =
        <slice>.actions` in module `sf` (bounded module-text scan)."""
        if sf not in dcache:
            out: Dict[str, Dict[str, str]] = {}
            text = _read(root, sf)
            for m in re.finditer(r"\b(?:const|let|var)\s*\{([^{}]*)\}\s*=\s*([A-Za-z_$][\w$]*)\s*\.\s*actions\b", text):
                for part in m.group(1).split(","):
                    k, _c, v = part.partition(":")
                    k, v = k.strip(), (v.strip() or k.strip())
                    if re.fullmatch(r"[A-Za-z_$][\w$]*", k) and re.fullmatch(r"[A-Za-z_$][\w$]*", v):
                        out.setdefault(m.group(2), {})[v] = k
            dcache[sf] = out
        return dcache[sf]

    # ======================================================================= TanStack Query + publishers
    for f in sorted(sites):
        clients: set = set()
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            asg = (rec.get("assigned") or {}).get("name")
            if callee.get("kind") == "ident" and callee.get("name") in ("useQueryClient", "QueryClient") and asg:
                b = pkg(f, str(callee.get("name")), int(callee.get("pos") or 0))
                if b is not None and b[0] in TANSTACK:
                    clients.add((str(rec.get("caller") or ""), str(asg)))
        for rec in sites.get(f) or ():
            callee = rec.get("callee") or {}
            obj = rec.get("object") or {}
            args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
            csym = caller_sym(f, rec)
            cname = str(callee.get("name") or "")
            # ---- query subscribers
            proven_fn = None
            if callee.get("kind") == "ident" and (cname in Q_SUBSCRIBE or cname == "useMutation"):
                b = pkg(f, cname, int(callee.get("pos") or 0))
                if b is not None and b[0] in TANSTACK and (b[1] or cname) == cname:
                    proven_fn = cname
            elif callee.get("kind") == "member" and cname in (Q_CLIENT_SUBSCRIBE | Q_PUBLISH) \
                    and obj.get("kind") == "ident" and _client_bound(clients, str(rec.get("caller") or ""),
                                                                      str(obj.get("name"))):
                proven_fn = f"QueryClient.{cname}"
            if proven_fn is not None:
                if not detected("tanstack_query", f):
                    diags.append(ff.registrar_unproven_row(
                        framework="tanstack_query", language=LANG, kind="EVENT_SUBSCRIBER",
                        site={"file": f, "line": rec.get("line")}, raw=proven_fn,
                        rule=f"{ADAPTER}.framework_not_detected"))
                    continue
                if cname in Q_PUBLISH:
                    a0 = args[0] if args else None
                    ka = (a0.get("fields") or {}).get("queryKey") if isinstance(a0, Mapping) and a0.get("kind") == "object" else a0
                    key, kst = _render_key(ka) if ka is not None else (None, ff.UNRESOLVED)
                    ev_query.publisher(framework="tanstack_query", bus="tanstack_query", file=f, line=rec.get("line"),
                                       caller=csym, registrar=f"@tanstack/query-core:QueryClient.{cname}",
                                       key_kind="query_key", key=key, key_status=kst, rule=f"tanstack_query.{cname}",
                                       raw=key)
                    continue
                mutation = cname == "useMutation"
                if args and args[0].get("kind") == "object":
                    flds = args[0].get("fields") or {}
                    ka = flds.get("mutationKey" if mutation else "queryKey")
                    fn = flds.get("mutationFn" if mutation else "queryFn")
                else:
                    ka = args[0] if args and not mutation else None
                    fn = args[1] if len(args) > 1 and not mutation else (args[0] if mutation and args else None)
                key, kst = _render_key(ka) if ka is not None else (None, ff.UNRESOLVED)
                if fn is None:
                    diags.append({"framework": "tanstack_query", "language": LANG, "kind": "EVENT_SUBSCRIBER",
                                  "status": ff.UNRESOLVED, "reason": "unsupported_form",
                                  "site": {"file": f, "line": rec.get("line"), "caller_symbol": csym},
                                  "raw": f"{proven_fn} without {'mutationFn' if mutation else 'queryFn'}",
                                  "rule": f"tanstack_query.{cname}", "key": key})
                    continue
                later.append(("query_sub", f, rec, fn, want(f, fn, rec), key, kst, csym, proven_fn,
                              "mutation_key" if mutation else "query_key"))
                continue
            # ---- redux publishers: dispatch(<creator>(..))
            if cname == "dispatch" and args and args[0].get("kind") == "call" and args[0].get("name"):
                inner = args[0]
                io = inner.get("object") or {}
                if io:
                    a = {"kind": "member", "name": inner.get("name"), "object": io}
                else:
                    a = {"kind": "ident", "name": inner.get("name"), "pos": inner.get("site")}
                hit = slice_action_key(f, a)
                if hit is None:
                    continue
                key, kst = hit
                if not detected("redux_toolkit", f):
                    continue
                ev_redux.publisher(framework="redux_toolkit", bus="redux", file=f, line=rec.get("line"), caller=csym,
                                   registrar="redux:dispatch(generated_action_creator)", key_kind="action_type",
                                   key=key, key_status=kst, rule="redux_toolkit.dispatch", raw=key)

    # ======================================================================= AdonisJS routes
    pkg_imports = _subpath_imports(root, manifests)
    class_records = gi.get("class_records_by_file") or {}
    dexports = f4.get("default_exports_by_file") or {}

    def subpath_file(f: str, spec: str) -> Optional[str]:
        """`#controllers/x` -> analyzed file id, through an EXACT entry of the
        file's npm scope `imports` map only (no conventions, no guessing)."""
        scope = (manifests.scope_for("npm", f) if manifests is not None else None) or "."
        tab = pkg_imports.get(scope) or {}
        target = tab.get(spec)
        if target is None:
            for k, v in sorted(tab.items()):
                if k.count("*") == 1 and v.count("*") == 1:
                    pre, suf = k.split("*")
                    if spec.startswith(pre) and spec.endswith(suf) and len(spec) >= len(pre) + len(suf):
                        target = v.replace("*", spec[len(pre):len(spec) - len(suf)])
                        break
        if target is None or not target.startswith("./"):
            return None
        rel = _norm(("" if scope == "." else scope + "/") + target[2:])
        stem, dot, ext = rel.rpartition(".")
        cands = [rel]
        if dot and "." + ext in _TS_FOR_JS:
            cands = [stem + e for e in _TS_FOR_JS["." + ext]]
        return next((c for c in cands if c in known), None)

    def class_method(file: str, cls: Optional[str], method: str, raw: str) -> Dict[str, Any]:
        if cls is None:
            de = dexports.get(file) or {}
            cls = str(de.get("name")) if de.get("kind") == "class" and de.get("name") else None
        rec = next((c for c in class_records.get(file) or () if cls and c.get("name") == cls), None)
        members = {str(m.get("name") if isinstance(m, Mapping) else m) for m in (rec or {}).get("members") or ()}
        if rec is None:
            return {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": raw,
                    "note": "controller_class_not_found"}
        if method not in members:
            return {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": raw,
                    "note": "controller_method_not_found"}
        return {"status": ff.EXACT, "symbol": make_symbol_id(file, name=ts_js_member_name(cls, method, False)),
                "reason": "adonisjs_controller_method"}

    def adonis_handler(f: str, rec: Mapping[str, Any], h: Optional[Mapping[str, Any]], lazy: Mapping[str, str]) -> Dict[str, Any]:
        if not isinstance(h, Mapping):
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": "missing"}
        if h.get("kind") in ("arrow", "function"):
            return target_of(f, h, None)
        if h.get("kind") == "string":
            v = str(h.get("value") or "")
            spec, _d, method = v.rpartition(".")
            if v.startswith("#") and spec:
                file = subpath_file(f, spec)
                return class_method(file, None, method, v) if file else \
                    {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": v}
            return {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": v, "note": "ioc_string"}
        if h.get("kind") != "array":
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(h.get("name") or h.get("kind"))}
        items = list(h.get("items") or ())
        c0 = items[0] if items else {}
        m1 = items[1] if len(items) > 1 else {"kind": "string", "value": "handle"}
        if c0.get("kind") != "ident" or m1.get("kind") != "string":
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": "handler_tuple"}
        cname, method = str(c0.get("name")), str(m1.get("value"))
        pos = int(c0.get("pos") or 0)
        if cname in lazy and not resolver.scope(f).local(cname, pos):
            file = subpath_file(f, lazy[cname]) if lazy[cname].startswith("#") else None
            if file is None:
                return {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": f"{lazy[cname]}.{method}",
                        "note": "lazy_import_unmapped"}
            return class_method(file, None, method, f"{lazy[cname]}.{method}")
        b = resolver.import_binding(f, cname)
        if b is not None and not resolver.scope(f).local(cname, pos):
            spec, kind, imported, dst = b
            file = str(dst) if dst else (subpath_file(f, spec) if spec.startswith("#") else None)
            if file is None:
                if spec.startswith((".", "#", "@/", "~")):
                    return {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": f"{spec}.{method}"}
                return {"status": ff.EXTERNAL, "external_symbol": f"{spec}:{imported or 'default'}.{method}",
                        "reason": "ts_js_external_import_value"}
            return class_method(file, None if kind == "default" else str(imported or cname), method, f"{spec}.{method}")
        if any(c.get("name") == cname for c in class_records.get(f) or ()):
            return class_method(f, cname, method, f"{cname}.{method}")
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": cname}
    for f in sorted(sites):
        recs = list(sites.get(f) or ())
        lazy: Dict[str, str] = {}
        for rec in recs:
            callee = rec.get("callee") or {}
            args = rec.get("args") or []
            if callee.get("kind") == "other" and callee.get("text") == "import" and rec.get("caller") \
                    and rec.get("path") == rec.get("caller") and args and args[0].get("kind") == "string":
                lazy[str(rec["caller"])] = str(args[0].get("value"))
        groups: Dict[str, Tuple[int, List[Tuple[str, str]]]] = {}   # anon path -> (group site, prefixes)
        by_site = {int(r.get("site") or -1): r for r in recs}
        for rec in recs:
            callee = rec.get("callee") or {}
            obj = rec.get("object") or {}
            if callee.get("kind") == "member" and callee.get("name") == "group" and obj.get("kind") == "ident":
                b = pkg(f, str(obj.get("name")), int(obj.get("pos") or 0))
                a0 = next(iter(rec.get("args") or ()), None)
                if b is not None and b[0] in ADONIS_ROUTER and isinstance(a0, Mapping) and a0.get("anon"):
                    groups[str(a0["anon"])] = (int(rec.get("site") or 0), [])
        for rec in recs:
            callee = rec.get("callee") or {}
            obj = rec.get("object") or {}
            if callee.get("kind") == "member" and callee.get("name") == "prefix" and obj.get("kind") == "call":
                for anon, (gsite, prefixes) in groups.items():
                    if int(obj.get("site") or -2) == gsite:
                        a0 = next(iter(rec.get("args") or ()), None)
                        prefixes.append((str(a0.get("value")), ff.EXACT) if isinstance(a0, Mapping)
                                        and a0.get("kind") == "string" else (DYN, ff.PARTIAL))
        for rec in recs:
            callee = rec.get("callee") or {}
            obj = rec.get("object") or {}
            verb = ADONIS_VERBS.get(str(callee.get("name") or ""))
            if callee.get("kind") != "member" or verb is None or obj.get("kind") != "ident":
                continue
            b = pkg(f, str(obj.get("name")), int(obj.get("pos") or 0))
            if b is None or b[0] not in ADONIS_ROUTER:
                continue
            csym = caller_sym(f, rec)
            if not detected("adonisjs", f):
                diags.append(ff.registrar_unproven_row(
                    framework="adonisjs", language=LANG, kind="ROUTE_HANDLER",
                    site={"file": f, "line": rec.get("line"), "caller_symbol": csym},
                    raw=f"{obj.get('name')}.{callee.get('name')}", rule=f"{ADAPTER}.framework_not_detected"))
                continue
            args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
            a0 = args[0] if args else None
            local, lst = (str(a0.get("value")), ff.EXACT) if a0 and a0.get("kind") == "string" else (DYN, ff.PARTIAL)
            pieces: List[str] = []
            exact = lst == ff.EXACT
            path_s = str(rec.get("path") or "")
            # enclosing groups, outermost first
            encl = sorted((a for a in groups if path_s == a or path_s.startswith(a + ".")), key=len)
            group_prefixes = []
            for anon in encl:
                for ptxt, pst in groups[anon][1]:
                    pieces.append(ptxt)
                    group_prefixes.append(ptxt)
                    exact = exact and pst == ff.EXACT
            full = join_path(*(pieces + [local]))
            route = {"protocol": "http", "method": verb, "path": full,
                     "path_status": ff.EXACT if exact else ff.PARTIAL, "local_path": local}
            if group_prefixes:
                route["group_prefixes"] = group_prefixes
            route["join"] = route_join(verb, full, exact)
            h = args[1] if len(args) > 1 else None
            tgt = adonis_handler(f, rec, h, lazy)
            r = ff.make_registration(
                framework="adonisjs", language=LANG, kind="ROUTE_HANDLER", mechanism="imperative_call",
                site={"file": f, "line": rec.get("line"), "col": rec.get("col"), "caller_symbol": csym,
                      "registrar": f"@adonisjs/core:Router.{callee.get('name')}"},
                target={k: v for k, v in tgt.items() if k != "anonymous"}, adapter=ADAPTER,
                rule=f"adonisjs.router.{callee.get('name')}", inputs=_INPUTS + ("package.json#imports",),
                attributes={"route": route}, registrar_leaf=str(callee.get("name")))
            if tgt.get("anonymous"):
                r["attributes"]["handler"] = {"anonymous": True}
            regs.append(r)

    # ======================================================================= deferred (resolver answers)
    for item in later:
        kind = item[0]
        if kind == "redux_sub":
            _k, f, rec, a, tk, key, kst, csym, registrar, extra = item
            t = target_of(f, a, tk)
            r = ev_redux.subscriber(framework="redux_toolkit", bus="redux", file=f, line=rec.get("line"),
                                    col=rec.get("col"), caller=csym, registrar=registrar, mechanism="dsl_call",
                                    target={k: v for k, v in t.items() if k != "anonymous"}, key_kind="action_type",
                                    key=key, key_status=kst, rule=registrar.replace("@reduxjs/toolkit:", "redux_toolkit."),
                                    inputs=_INPUTS, extra=extra, registrar_leaf=registrar.rsplit(":", 1)[-1])
            if t.get("anonymous"):
                r["attributes"]["handler"] = {"anonymous": True}
        elif kind == "redux_extra":
            _k, f, rec, xr, csym = item
            anon = str(xr["anon"])
            params = list(xr.get("params") or ())
            bname = params[0] if params else None
            by_site = {int(r.get("site") or -1): r for r in sites.get(f) or ()}

            def on_builder(o: Mapping[str, Any], depth: int = 0) -> bool:
                # `builder.addCase(..)`, or a chain `builder.addCase(..).addCase(..)`: the builder returns itself
                if o.get("kind") == "ident":
                    return o.get("name") == bname
                if o.get("kind") == "call" and o.get("name") in ("addCase", "addMatcher", "addDefaultCase") \
                        and depth < 64:
                    inner = by_site.get(int(o.get("site") or -1))
                    return inner is not None and on_builder(inner.get("object") or {}, depth + 1)
                return False

            for r2 in sites.get(f) or ():
                c2, o2 = r2.get("callee") or {}, r2.get("object") or {}
                if str(r2.get("path") or "") != anon or c2.get("name") != "addCase" or not on_builder(o2):
                    continue
                args = [a for a in r2.get("args") or () if isinstance(a, Mapping)]
                if len(args) < 2:
                    continue
                a0 = args[0]
                key, kst = None, ff.UNRESOLVED
                if a0.get("kind") == "string":
                    key, kst = str(a0.get("value")), ff.EXACT
                elif a0.get("kind") == "member" and a0.get("name") in ("pending", "fulfilled", "rejected") \
                        and (a0.get("object") or {}).get("kind") == "ident":
                    th = local_or_imported(f, str(a0["object"]["name"]), int(a0["object"].get("pos") or 0), thunks)
                    if th:
                        (tkey, tst), _s = th
                        key, kst = f"{tkey}/{a0['name']}", tst
                else:
                    hit = slice_action_key(f, a0)
                    if hit:
                        key, kst = hit
                if key is None:
                    key, kst = "{?}", ff.PARTIAL
                tk = want(f, args[1], r2)
                t = target_of(f, args[1], tk)
                r = ev_redux.subscriber(framework="redux_toolkit", bus="redux", file=f, line=r2.get("line"),
                                        col=r2.get("col"), caller=csym, registrar="@reduxjs/toolkit:builder.addCase",
                                        mechanism="dsl_call", target={k: v for k, v in t.items() if k != "anonymous"},
                                        key_kind="action_type", key=key, key_status=kst,
                                        rule="redux_toolkit.extraReducers.addCase", inputs=_INPUTS,
                                        extra={"role": "extra_reducer"}, registrar_leaf="addCase")
                if t.get("anonymous"):
                    r["attributes"]["handler"] = {"anonymous": True}
        elif kind == "query_sub":
            _k, f, rec, a, tk, key, kst, csym, registrar, key_kind = item
            t = target_of(f, a, tk)
            if t.get("status") == ff.EXACT and isinstance(a, Mapping) and a.get("kind") == "call":
                t = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": t.get("raw")}
            r = ev_query.subscriber(framework="tanstack_query", bus="tanstack_query", file=f, line=rec.get("line"),
                                    col=rec.get("col"), caller=csym, registrar=f"tanstack_query:{registrar}",
                                    mechanism="dsl_call", target={k: v for k, v in t.items() if k != "anonymous"},
                                    key_kind=key_kind, key=key, key_status=kst if key is not None else ff.UNRESOLVED,
                                    rule=f"tanstack_query.{registrar}", inputs=_INPUTS,
                                    extra={"key_match": "exact_only"}, registrar_leaf=registrar.rsplit(".", 1)[-1])
            if t.get("anonymous"):
                r["attributes"]["handler"] = {"anonymous": True}

    # ======================================================================= Vite html entries
    if manifests is not None and root is not None:
        dex = f4.get("default_exports_by_file") or {}
        for m in manifests.for_ecosystem("npm"):
            scope = m.scope
            probe = m.file
            if not detected("vite", probe):
                continue
            base = "" if scope == "." else scope + "/"
            htmls = {base + "index.html"} if (root / (base + "index.html")).is_file() else set()
            for cfg in ("vite.config.ts", "vite.config.js", "vite.config.mjs", "vite.config.mts"):
                val = (dex.get(base + cfg) or {}).get("value") or {}
                inp = (((((val.get("fields") or {}).get("build") or {}).get("fields") or {}).get("rollupOptions") or {})
                       .get("fields") or {}).get("input") if isinstance(val, Mapping) else None
                cands = []
                if isinstance(inp, Mapping):
                    if inp.get("kind") == "string":
                        cands = [inp]
                    elif inp.get("kind") == "object":
                        cands = list((inp.get("fields") or {}).values())
                    elif inp.get("kind") == "array":
                        cands = list(inp.get("items") or ())
                for c in cands:
                    if isinstance(c, Mapping) and c.get("kind") == "string" and str(c.get("value")).endswith(".html"):
                        htmls.add(_norm(base + str(c.get("value")).lstrip("./")))
            for h in sorted(htmls):
                text = _read(root, h)
                for sm in re.finditer(r"<script\b([^>]*)>", text):
                    attrs = sm.group(1)
                    if not re.search(r"""\btype\s*=\s*["']module["']""", attrs):
                        continue
                    src = re.search(r"""\bsrc\s*=\s*["']([^"']+)["']""", attrs)
                    if not src or re.match(r"^[a-z]+:", src.group(1)):
                        continue
                    raw = src.group(1)
                    cand = _norm(base + raw.lstrip("/")) if raw.startswith("/") else \
                        _norm(str(PurePosixPath(h).parent / raw))
                    tgt = ({"status": ff.EXACT, "symbol": cand, "target_kind": "file", "raw": raw} if cand in known else
                           {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "target_kind": "file", "raw": raw})
                    regs.append(ff.make_registration(
                        framework="vite", language=LANG, kind="RUNTIME_ENTRY", mechanism="config_file",
                        site={"file": h, "line": text.count("\n", 0, sm.start()) + 1, "registrar": "vite:html_entry"},
                        target=tgt, adapter=ADAPTER, rule="vite.html_module_script", inputs=("html.script_src",),
                        attributes={"entry": {"entry_kind": "html_entry", "runtime": "vite", "html": h}},
                        registrar_leaf="html_entry"))

    # ======================================================================= Strapi content types
    if root is not None and known:
        from analyzer.framework.orm import OrmFacts

        orm = OrmFacts(language=LANG, adapter=ADAPTER)
        schemas: Dict[str, Tuple[str, Dict[str, Any]]] = {}
        for m in (manifests.for_ecosystem("npm") if manifests is not None else ()):
            if not detected("strapi", m.file):
                continue
            base = "" if m.scope == "." else m.scope + "/"
            api_dir = root / (base + "src/api")
            if not api_dir.is_dir():
                continue
            for p in sorted(api_dir.glob("*/content-types/*/schema.json")):
                rel = f"{base}src/api/{p.parent.parent.parent.name}/content-types/{p.parent.name}/schema.json"
                try:
                    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                except Exception as _exc:
                    swallowed("analyzer/framework/ts_unique:ts_unique", _exc)
                    continue
                if isinstance(data, dict):
                    schemas[f"api::{p.parent.parent.parent.name}.{p.parent.name}"] = (rel, data)
        for uid, (rel, data) in sorted(schemas.items()):
            attrs = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
            table = data.get("collectionName")
            orm.entity(framework="strapi", symbol=rel, file=rel, line=None, marker="content-types/schema.json",
                       rule="strapi.content_type", table=str(table) if table else None,
                       table_status=ff.EXACT if table else ff.UNRESOLVED, table_source="collectionName",
                       entity_kind="content_type", fields=sorted(attrs),
                       extra={"uid": uid, "kind": data.get("kind"), "target_kind": "file"})
            for fname, a in sorted(attrs.items()):
                if not isinstance(a, dict) or a.get("type") != "relation":
                    continue
                tuid = str(a.get("target") or "")
                hit = schemas.get(tuid)
                card = {"oneToOne": "one_to_one", "oneToMany": "one_to_many", "manyToOne": "many_to_one",
                        "manyToMany": "many_to_many"}.get(str(a.get("relation")), a.get("relation"))
                tgt = {"status": ff.EXACT, "symbol": hit[0]} if hit else \
                    {"status": ff.EXTERNAL if tuid.startswith(("plugin::", "admin::")) else ff.UNRESOLVED,
                     "raw": tuid, "reason": "string_target_unmatched"}
                orm.relation(framework="strapi", src=rel, field=str(fname), file=rel, line=None, rule="strapi.relation",
                             target=tgt, cardinality=card, owning_side=not a.get("mappedBy"),
                             extra={k: a[k] for k in ("inversedBy", "mappedBy") if a.get(k)})
        o = orm.finish()
        regs.extend(o["registrations"])
        rels.extend(o["relations"])
        decls.extend(o["declarations"])
        diags.extend(o["diagnostics"])

    out_e = ev_redux.finish()
    return {"registrations": regs + out_e["registrations"], "relations": rels + out_e["relations"],
            "declarations": decls, "diagnostics": diags + out_e["diagnostics"]}


def _client_bound(clients: set, caller: str, name: str) -> bool:
    """`name` was bound to a proven QueryClient in `caller` or in an enclosing
    durable callable (`Todos` for a `Todos.reset` arrow)."""
    return any(n == name and (c == caller or (c and caller.startswith(c + "."))) for c, n in clients)


def _norm(p: str) -> str:
    parts: List[str] = []
    for seg in PurePosixPath(p).parts:
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return "/".join(parts)


def _read(root: Optional[Path], rel: str) -> str:
    if root is None:
        return ""
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except Exception as _exc:
        swallowed("analyzer/framework/ts_unique:_read", _exc)
        return ""


def _subpath_imports(root: Optional[Path], manifests: Any) -> Dict[str, Dict[str, str]]:
    """npm scope -> package.json `imports` map (string targets only)."""
    out: Dict[str, Dict[str, str]] = {}
    if root is None or manifests is None:
        return out
    for m in manifests.for_ecosystem("npm"):
        try:
            data = json.loads((root / m.file).read_text(encoding="utf-8", errors="replace"))
        except Exception as _exc:
            swallowed("analyzer/framework/ts_unique:_subpath_imports", _exc)
            continue
        imp = data.get("imports") if isinstance(data, dict) else None
        if not isinstance(imp, dict):
            continue
        tab: Dict[str, str] = {}
        for k, v in imp.items():
            if isinstance(v, dict):
                v = v.get("import") or v.get("default") or v.get("node")
            if isinstance(k, str) and isinstance(v, str):
                tab[k] = v
        out[m.scope] = tab
    return out
