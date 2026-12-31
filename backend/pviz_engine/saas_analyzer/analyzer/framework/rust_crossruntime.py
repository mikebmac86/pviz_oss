# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rust_crossruntime.py
"""
Rust cross-runtime boundaries (FW-27, campaign PVIZ-FRAMEWORK-20261020,
pass F07). Registrar / client proof is `use` path resolution (the F02-F06
Rust rule) plus the crate's Cargo manifest.

Server side (RPC_IMPLEMENTATION registrations)
  server_fn     Leptos / Dioxus `#[server]` (`leptos::server`,
                `dioxus::prelude::server`, `server_fn::server`; a bare
                `#[server]` only when the file `use`s that crate and the Cargo
                scope detects leptos / dioxus): protocol server_fn, join
                `fn:<symbol>`, literal endpoint prefix / name when written
                (`#[server(AddTodo, "/api")]`, `endpoint = ".."`)
  wasm_bindgen  `#[wasm_bindgen]` free functions of a crate depending on
                wasm-bindgen: protocol wasm_bindgen, join
                `wasm:<crate ident>:<js name>` (`js_name = ..` honoured);
                liveness legacy_leaf (dead code already credits the leaf)

Client sites
  server_fn     calls the Rust call graph RESOLVED_INTERNAL to a server
                function from a UI component (`#[component]` fn, or a fn
                returning `Element` / `impl IntoView`): the call crosses from
                the client (wasm) build to the server
  http          `reqwest::get(url)` / `reqwest::blocking::get`; `.get / .post /
                .put / .patch / .delete / .head(url)` on `reqwest::Client::new()`
                (written in the chain, or the local binding the method's
                receiver names)
                Phase 7 (2026-12-02): http / hyper requests: `Request::get | post | put |
                patch | delete | head (url)`, and a `Request::builder()` chain's `.uri(url)`
                with the method of a `.method(..)` anywhere in the chain (GET by default)
  grpc          tonic clients: `<Svc>Client::connect | new | with_origin |
                with_interceptor(..)` of an `include_proto!` module (generated
                `<snake svc>_client` path), then `client.<snake method>(..)` on
                that local binding -> key `grpc:<proto pkg>.<Svc>/<Method>`
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "rust.crossruntime@1"
_INPUTS = ("rustparser.attributes", "rustparser.call_args", "rust.use_paths", "rust.call_graph")
SERVER_CRATES = ("leptos", "dioxus", "server_fn", "leptos_server", "dioxus_fullstack")
REQWEST_GET = {"reqwest::get", "reqwest::blocking::get"}
# Phase 7: ureq's request functions (`ureq::get(url).call()`): the verb is the function
UREQ_CALLS = {"ureq::get": "GET", "ureq::post": "POST", "ureq::put": "PUT", "ureq::patch": "PATCH",
              "ureq::delete": "DELETE", "ureq::head": "HEAD"}
REQWEST_CLIENTS = {"reqwest::Client::new", "reqwest::blocking::Client::new"}
REQWEST_METHODS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "head": "HEAD"}
TONIC_CTORS = ("connect", "new", "with_origin", "with_interceptor")
# Phase 7: the http crate's request constructors (hyper re-exports http::Request)
HTTP_REQUEST_TYPES = ("http::Request", "http::request::Request", "hyper::Request")
HTTP_REQUEST_CALLS = {f"{t}::{m}": m.upper() for t in HTTP_REQUEST_TYPES
                      for m in ("get", "post", "put", "patch", "delete", "head", "options")}
HTTP_REQUEST_BUILDERS = {f"{t}::builder" for t in HTTP_REQUEST_TYPES} | {"http::request::Builder::new"}
_JS_NAME = re.compile(r"\bjs_name\s*=\s*\"?([A-Za-z_$][\w$]*)\"?")
_ENDPOINT = re.compile(r"\bendpoint\s*=\s*\"([^\"]*)\"")
_PREFIX = re.compile(r"^\s*\(?\s*[A-Za-z_]\w*\s*,\s*\"([^\"]*)\"")


def _chain_of(call: Any, by_pos: Mapping[Tuple[int, int], Any],
              after: Mapping[Tuple[int, int], Sequence[Any]]) -> List[Any]:
    """The method-call chain `call` belongs to, head first: back through each receiver call (`recv_call`), then
    forward through the single call made on each result. Bounded, and a fork or a missing link ends it."""
    back: List[Any] = [call]
    cur = call
    for _ in range(32):
        rc = getattr(cur, "recv_call", None)
        if not isinstance(rc, Mapping) or not rc.get("line"):
            break
        prev = by_pos.get((int(rc["line"]), int(rc.get("col") or 0)))
        if prev is None or prev in back:
            break
        back.insert(0, prev)
        cur = prev
    cur = call
    for _ in range(32):
        nxt = after.get((int(cur.pos[0]), int(cur.pos[1]))) if getattr(cur, "pos", None) else None
        if not nxt or len(nxt) != 1 or nxt[0] in back:
            break
        back.append(nxt[0])
        cur = nxt[0]
    return back


def _crate_ident(name: str) -> str:
    return name.replace("-", "_")


def rust_crossruntime(
    *,
    parse_cache: Mapping[str, Any],
    calls: Sequence[Any] = (),
    detection: Any = None,
    scan_root: Optional[Path] = None,
    **_unused: Any,
) -> Dict[str, List[Any]]:
    from analyzer.framework.orm import snake
    from analyzer.framework.rust_adapter import _caller_symbol
    from analyzer.framework.rust_persistence import _Rust
    from analyzer_store.call_graph_types import make_symbol_id

    rs = _Rust(parse_cache=parse_cache, calls=calls, detection=detection, scan_root=scan_root)

    # Phase 7 (2026-12-02): string constants by crate-normalized path (a path declared twice, e.g. under two
    # cfg variants, is not one constant)
    consts: Dict[str, Optional[str]] = {}
    for cfid, cpf in parse_cache.items():
        mod = rs.mod_of.get(cfid) or ""
        for sc in getattr(cpf, "string_consts", None) or ():
            parts = [p for p in (mod, str(sc.get("module") or ""), str(sc["name"])) if p]
            k = "::".join(parts)
            consts[k] = None if k in consts else str(sc["value"])

    def const_value(fid: str, written: str) -> Optional[str]:
        w = written.replace(" ", "")
        mod = rs.mod_of.get(fid) or ""
        cands = ([f"{mod}::{w}" if mod else w] if "::" not in w else []) + [rs.full(fid, w)]
        for c in cands:
            if consts.get(c) is not None:
                return consts[c]
        return None

    def text_of(fid: str, a: Any, depth: int = 0) -> Tuple[Optional[str], str]:
        """(text, EXACT | PARTIAL | UNRESOLVED) of a URL argument (Phase 7): a string literal, a string constant
        (`BASE`, `config::BASE`, `crate::config::BASE`), `&x`, `x.to_string()`, and `format!` whose pieces are
        literals and constants (`{}`, `{0}`, `{BASE}`; a piece with a format spec is not read; an unknown value
        is `{?}`)."""
        if not isinstance(a, Mapping) or depth > 4:
            return None, ff.UNRESOLVED
        kind = a.get("kind")
        if kind == "str" and a.get("value") is not None:
            return str(a["value"]), ff.PARTIAL if a.get("truncated") else ff.EXACT
        if kind == "path" and a.get("value") and not a.get("binding"):
            v = const_value(fid, str(a["value"]))
            return (v, ff.EXACT) if v is not None else (None, ff.UNRESOLVED)
        if kind == "ref" and isinstance(a.get("recv"), Mapping):
            return text_of(fid, a["recv"], depth + 1)
        if kind == "method_call" and a.get("name") in ("to_string", "to_owned", "into") and not a.get("args") \
                and isinstance(a.get("recv"), Mapping):
            return text_of(fid, a["recv"], depth + 1)
        if kind == "macro" and str(a.get("value") or "") in ("format", "std::format", "::std::format",
                                                               "alloc::format"):
            inner = [x for x in a.get("args") or () if isinstance(x, Mapping)]
            if not inner or inner[0].get("kind") != "str" or inner[0].get("truncated"):
                return None, ff.UNRESOLVED
            fmt, values = str(inner[0].get("value") or ""), inner[1:]
            if any(x.get("kind") == "other" and "=" in str(x.get("value") or "") for x in values):
                return None, ff.UNRESOLVED          # named arguments (`name = expr`) are not read
            out: List[str] = []
            exact, nxt, i = True, 0, 0
            while i < len(fmt):
                ch = fmt[i]
                if fmt.startswith("{{", i) or fmt.startswith("}}", i):
                    out.append(ch)
                    i += 2
                    continue
                if ch != "{":
                    out.append(ch)
                    i += 1
                    continue
                j = fmt.find("}", i)
                if j < 0:
                    return None, ff.UNRESOLVED
                name, _, spec = fmt[i + 1:j].partition(":")
                if spec:
                    return None, ff.UNRESOLVED
                if name == "":
                    piece = values[nxt] if nxt < len(values) else None
                    nxt += 1
                    v, st = text_of(fid, piece, depth + 1) if piece is not None else (None, ff.UNRESOLVED)
                elif name.isdigit():
                    piece = values[int(name)] if int(name) < len(values) else None
                    v, st = text_of(fid, piece, depth + 1) if piece is not None else (None, ff.UNRESOLVED)
                else:
                    cv = const_value(fid, name)
                    v, st = (cv, ff.EXACT) if cv is not None else (None, ff.UNRESOLVED)
                if v is None or st != ff.EXACT:
                    out.append("{?}")
                    exact = False
                else:
                    out.append(v)
                i = j + 1
            return "".join(out), ff.EXACT if exact else ff.PARTIAL
        return None, ff.UNRESOLVED
    manifests = getattr(detection, "manifests", None) if detection is not None else None
    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    clients: List[Dict[str, Any]] = []

    def cargo_scope(fid: str) -> Optional[str]:
        return manifests.scope_for("cargo", fid) if manifests is not None else None

    def crate_deps(fid: str) -> List[str]:
        scope = cargo_scope(fid)
        if manifests is None or scope is None:
            return []
        return [str(d.coordinate) for d in manifests.visible_deps("cargo", scope)]

    def package(fid: str) -> Optional[str]:
        scope = cargo_scope(fid)
        for m in (manifests.for_ecosystem("cargo") if manifests is not None else ()):
            if m.scope == scope and m.entries.get("package"):
                return str(m.entries["package"])
        return None

    def uses_crate(fid: str, crate: str) -> bool:
        return any(p == crate or p.startswith(crate + "::") for p in rs.uses.get(fid, {}).values()) or \
            any(g == crate or g.startswith(crate + "::") for g in rs.globs.get(fid, ()))

    def attr_crate(fid: str, name: str, leaf: str, crates: Sequence[str]) -> Optional[str]:
        """The framework crate an attribute path expands to (use-proven)."""
        n = name.replace(" ", "")
        if n.rsplit("::", 1)[-1] != leaf:
            return None
        full = rs.full(fid, n)
        head = full.split("::", 1)[0]
        if "::" in full and head in crates:
            return head
        if n == leaf:
            hits = [c for c in crates if uses_crate(fid, c)]
            return hits[0] if hits else None
        return None

    # ------------------------------------------------------------------ server fns + wasm exports
    server_fns: Dict[str, str] = {}             # symbol -> framework
    components: Dict[str, bool] = {}            # fn symbol -> UI component
    for fid in sorted(rs.pc):
        pf = rs.pc[fid]
        deps = None
        for fn in getattr(pf, "functions", None) or ():
            sym = make_symbol_id(fid, name=str(fn.name))
            nested = bool(getattr(fn, "in_fn", False) or tuple(getattr(fn, "lexical_module_path", ()) or ()))
            rt = str(getattr(fn, "return_type", "") or "").replace(" ", "")
            for a in getattr(fn, "attrs", None) or ():
                name = str(getattr(a, "name", "") or "").replace(" ", "")
                toks = str(getattr(a, "tokens", "") or "")
                if name.rsplit("::", 1)[-1] == "component" and attr_crate(fid, name, "component", ("leptos", "dioxus")):
                    components[sym] = True
                if name.rsplit("::", 1)[-1] == "server":
                    crate = attr_crate(fid, name, "server", SERVER_CRATES)
                    fw = next((f for f in ("leptos", "dioxus")
                               if detection is not None and detection.detected_for_file(f, fid, "cargo")), None)
                    if crate is None or fw is None or nested:
                        diags.append(ff.registrar_unproven_row(
                            framework=fw or "server_fn", language="rust", kind="RPC_IMPLEMENTATION",
                            site={"file": fid, "caller_symbol": sym}, raw=f"#[{name}]",
                            rule=f"{ADAPTER}.server_attribute_unproven" if not nested else f"{ADAPTER}.nested_fn"))
                        continue
                    inner = toks.split("[", 1)[-1].rsplit("]", 1)[0]
                    inner = inner[inner.find("(") :] if "(" in inner else ""
                    rpc: Dict[str, Any] = {"protocol": "server_fn", "join": f"fn:{sym}", "crate_attribute": crate}
                    em, pm = _ENDPOINT.search(inner), _PREFIX.match(inner)
                    if em:
                        rpc["endpoint"] = em.group(1)
                    if pm:
                        rpc["prefix"] = pm.group(1)
                    server_fns[sym] = fw
                    regs.append(ff.make_registration(
                        framework=fw, language="rust", kind="RPC_IMPLEMENTATION", mechanism="attribute_macro",
                        site={"file": fid, "caller_symbol": sym, "registrar": f"{crate}::server"},
                        target={"status": ff.EXACT, "symbol": sym, "reason": "rust_attribute_item"},
                        adapter=ADAPTER, rule=f"{fw}.server_fn", inputs=_INPUTS, attributes={"rpc": rpc},
                        registrar_leaf="server"))
                if name.rsplit("::", 1)[-1] == "wasm_bindgen":
                    deps = crate_deps(fid) if deps is None else deps
                    crate = attr_crate(fid, name, "wasm_bindgen", ("wasm_bindgen",))
                    if crate is None or not any(d in ("wasm-bindgen", "wasm_bindgen") for d in deps) or nested:
                        diags.append(ff.registrar_unproven_row(
                            framework="wasm_bindgen", language="rust", kind="RPC_IMPLEMENTATION",
                            site={"file": fid, "caller_symbol": sym}, raw=f"#[{name}]",
                            rule=f"{ADAPTER}.wasm_bindgen_unproven"))
                        continue
                    pkg = package(fid)
                    jm = _JS_NAME.search(toks)
                    js = jm.group(1) if jm else str(fn.name)
                    if pkg is None:
                        continue
                    regs.append(ff.make_registration(
                        framework="wasm_bindgen", language="rust", kind="RPC_IMPLEMENTATION",
                        mechanism="attribute_macro",
                        site={"file": fid, "caller_symbol": sym, "registrar": "wasm_bindgen::prelude::wasm_bindgen"},
                        target={"status": ff.EXACT, "symbol": sym, "reason": "rust_attribute_item"},
                        adapter=ADAPTER, rule="wasm_bindgen.export", inputs=_INPUTS + ("cargo.manifest",),
                        attributes={"rpc": {"protocol": "wasm_bindgen", "join": f"wasm:{_crate_ident(pkg)}:{js}",
                                            "crate": pkg, "js_name": js}},
                        registrar_leaf="wasm_bindgen", liveness="legacy_leaf"))
            if sym not in components and (rt == "Element" or "IntoView" in rt):
                if any(detection is not None and detection.detected_for_file(f, fid, "cargo") for f in ("leptos", "dioxus")):
                    components[sym] = True
    for rc in calls or ():
        if getattr(rc, "status", None) != "RESOLVED_INTERNAL" or str(rc.callee_symbol or "") not in server_fns:
            continue
        caller = str(rc.caller_symbol or "")
        if caller in server_fns or not components.get(caller):
            continue
        fw = server_fns[str(rc.callee_symbol)]
        clients.append(xr.make_client_site(
            channel="server_fn", framework=fw, language="rust", file=str(rc.caller_file), line=int(rc.line or 0),
            caller=caller, client=f"{fw}:server_fn_call", key=f"fn:{rc.callee_symbol}", key_status=ff.EXACT,
            raw=str(rc.callee_name or ""), attributes={"client_kind": "component"},
            rule=f"{ADAPTER}.server_fn_call", adapter=ADAPTER, inputs=("rust.call_graph",)))

    # ------------------------------------------------------------------ reqwest + tonic clients
    env_reads: List[Dict[str, Any]] = []
    services = rs.tonic_services() if any(getattr(pf, "calls", None) for pf in rs.pc.values()) else {}
    tonic_ctors: Dict[str, Tuple[str, Dict[str, Any], Dict[str, Any]]] = {}
    for (gmod, sname), v in services.items():
        for c in TONIC_CTORS:
            tonic_ctors[f"{gmod}::{snake(sname)}_client::{sname}Client::{c}"] = v
    for fid in sorted(rs.pc):
        pf = rs.pc[fid]
        by_pos: Dict[Tuple[int, int], Any] = {}
        after: Dict[Tuple[int, int], List[Any]] = {}          # a call's position -> the calls made on its result
        for call in getattr(pf, "calls", None) or ():
            if getattr(call, "pos", None):
                by_pos[(int(call.pos[0]), int(call.pos[1]))] = call
            rc_ = getattr(call, "recv_call", None)
            if isinstance(rc_, Mapping) and rc_.get("line"):
                after.setdefault((int(rc_["line"]), int(rc_.get("col") or 0)), []).append(call)
        for call in getattr(pf, "calls", None) or ():
            kind = str(getattr(call, "kind", "") or "")
            if not getattr(call, "pos", None):
                continue
            line, col = int(call.pos[0]), int(call.pos[1])
            args = [a for a in getattr(call, "args", None) or () if isinstance(a, Mapping)]
            a0 = args[0] if args else None
            literal = str(a0["value"]) if isinstance(a0, Mapping) and a0.get("kind") == "str" else None
            url, ust = text_of(fid, a0)

            def emit(channel: str, framework: str, client: str, key: Optional[str], kst: str, raw: Optional[str],
                     attrs: Mapping[str, Any]) -> None:
                clients.append(xr.make_client_site(
                    channel=channel, framework=framework, language="rust", file=fid, line=line, col=col,
                    caller=_caller_symbol(fid, call), client=client, key=key, key_status=kst, raw=raw,
                    attributes=attrs, rule=f"{ADAPTER}.{channel}", adapter=ADAPTER, inputs=_INPUTS))

            if kind == "call":
                path = rs.full(fid, str(getattr(call, "callee_path", "") or ""))
                if path in ("std::env::var", "std::env::var_os") and literal is not None:
                    # Phase 7: a read of an environment variable with a literal name
                    from analyzer.framework.config_reads import make_env_read, valid_name

                    if valid_name(literal):
                        env_reads.append(make_env_read(language="rust", file=fid, line=line, name=literal, reader=path,
                                                       caller=_caller_symbol(fid, call), adapter=ADAPTER))
                    continue
                if path in REQWEST_GET:
                    key, kst, attrs = xr.http_key("GET", url, ust)
                    emit("http", "reqwest", path, key, kst, url, attrs)
                elif path in UREQ_CALLS:
                    key, kst, attrs = xr.http_key(UREQ_CALLS[path], url, ust)
                    emit("http", "ureq", path, key, kst, url, attrs)
                elif path in HTTP_REQUEST_CALLS:
                    key, kst, attrs = xr.http_key(HTTP_REQUEST_CALLS[path], url, ust)
                    emit("http", "hyper" if path.startswith("hyper::") else "http", path, key, kst, url, attrs)
                continue
            if kind != "method_call":
                continue
            mname = str(getattr(call, "method_name", "") or "")
            origin = None
            rcall = getattr(call, "recv_call", None)
            if isinstance(rcall, Mapping) and rcall.get("value"):
                origin = rs.full(fid, str(rcall["value"]))
            rb = getattr(call, "recv_binding", None)
            if origin is None and rb:
                bound = by_pos.get((int(rb[0]), int(rb[1])))
                if bound is not None and str(getattr(bound, "kind", "")) == "call":
                    origin = rs.full(fid, str(getattr(bound, "callee_path", "") or ""))
            if mname == "uri" and isinstance(rcall, Mapping):
                # a `Request::builder()` chain: walk back to its head, then read `.method(..)` on the whole chain
                chain = _chain_of(call, by_pos, after)
                head = chain[0]
                hpath = rs.full(fid, str(getattr(head, "callee_path", "") or ""))                     if str(getattr(head, "kind", "")) == "call" else None
                if hpath in HTTP_REQUEST_BUILDERS:
                    method, mst = "GET", ff.EXACT
                    for step in chain:
                        if str(getattr(step, "method_name", "") or "") != "method":
                            continue
                        m0 = next((a for a in getattr(step, "args", None) or () if isinstance(a, Mapping)), None)
                        mv = str((m0 or {}).get("value") or "")
                        if (m0 or {}).get("kind") == "str" and mv:
                            method, mst = mv.upper(), ff.EXACT
                        elif mv and mv.rsplit("::", 1)[-1].isupper():
                            method, mst = mv.rsplit("::", 1)[-1], ff.EXACT          # Method::DELETE
                        else:
                            method, mst = None, ff.UNRESOLVED
                    key, kst, attrs = xr.http_key(method, url, ust)
                    if mst != ff.EXACT and kst == ff.EXACT:
                        kst, attrs["method_status"] = ff.PARTIAL, mst
                    emit("http", "hyper" if hpath.startswith("hyper::") else "http", f"{hpath}.uri", key, kst, url,
                         attrs)
                    continue
            if origin is None:
                continue
            if origin in REQWEST_CLIENTS and mname in REQWEST_METHODS:
                key, kst, attrs = xr.http_key(REQWEST_METHODS[mname], url, ust)
                emit("http", "reqwest", f"{origin.rsplit('::', 1)[0]}::{mname}", key, kst, url, attrs)
            elif origin in tonic_ctors:
                _prel, p, s = tonic_ctors[origin]
                meth = next((m["name"] for m in s.get("methods") or () if snake(str(m.get("name"))) == mname), None)
                if meth is None:
                    continue
                full = f"{p['package']}.{s['name']}" if p.get("package") else s["name"]
                emit("grpc", "tonic", f"{origin.rsplit('::', 1)[0]}::{mname}", f"grpc:{full}/{meth}", ff.EXACT,
                     f"{getattr(call, 'receiver', '')}.{mname}", {"service": full, "method": meth})
    return {"registrations": regs, "diagnostics": diags, "client_sites": clients, "config_reads": env_reads}
