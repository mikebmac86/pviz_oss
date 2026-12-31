# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rust_declarative.py
"""
Rust attribute-macro routes (FW-16, campaign PVIZ-FRAMEWORK-20261020,
pass F03): Actix Web `#[get("/p")]` / `#[route("/p", method = "GET", ..)]`,
Rocket `#[get("/p/<id>")]`, poem-openapi `#[OpenApi(prefix_path = "/v1")]
impl Api { #[oai(path = "/p", method = "get")] .. }` -- on FREE functions
(the normal form, which the legacy `runtime_hook_policy` leaf table never
saw: it reads impl-method ownership records only) and on impl methods.

Registrar proof is attribute-path resolution through the file's own `use`
aliases (`use actix_web::{get, web}` -> `get` = `actix_web::get`;
`#[rocket::get]`), the same expansion the imperative Rust adapter uses for
calls; Rocket's crate-wide `#[macro_use] extern crate rocket;` in the crate
root is accepted as the macro import of a crate whose manifest scope detects
Rocket. A bare `#[get]` with no such proof (a local proc-macro, another
crate's attribute) is a `registrar_unproven` diagnostics row, never a route.
poem-openapi `#[oai]` is a helper attribute: it is proven by its impl's
`#[OpenApi]` attribute.

Targets are the call-graph ids of the declaration itself (`<file>#f`,
`<file>#Type.m`); an item inside an inline module / fn body is UNRESOLVED
`unsupported_form` (its id is not reconstructed here).

Prefix composition:
  Actix    the route path is relative to the scope the fn is mounted in:
           each `.service(f)` of the imperative engine (App / `web::scope`)
           gives one composed key; a fn never mounted gets `{?}` + path
           (PARTIAL, mount_status UNRESOLVED).
  Rocket   pass F08 (FW-28): `.mount("/base", routes![a, m::b])` on a
           `rocket::build()` / `rocket::custom(..)` value (helper chain links
           / `let` binding) is read by a bounded token scan of the call
           (rust_tokens; the macro is never expanded): each listed path is
           resolved by the Rust resolver and its route composes under the
           mount prefix (one key per mount; a non-literal prefix is `{?}`).
           A route fn listed in no proven mount keeps `{?}` + path (PARTIAL,
           mount_note rocket_route_mount_unproven); an unresolvable listed
           path is a `string_target_unmatched` row. `#[launch]` fns are
           RUNTIME_ENTRY (entry_kind app, rocket). Fairings, catchers and
           request guards are not modelled.
  poem     `prefix_path` of `#[OpenApi]` (rustparser emits no impl
           attributes: read by a bounded scan of the file text for the
           `use`-proven alias, `rust.source_text`) + `#[oai(path)]`, under the mount
           prefix of the `OpenApiService::new(Api, ..)` value when the
           imperative engine proves exactly one mount; otherwise `{?}`.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.declarative import DYN, DeclRoute, DeclScope, compose_declared
from analyzer_store import framework_facts as ff

ADAPTER = "rust.declarative@1"

_ACTIX_VERBS = ("get", "post", "put", "delete", "patch", "head", "options", "trace", "connect")
_ROCKET_VERBS = ("get", "post", "put", "delete", "patch", "head", "options")
REGISTRARS: Dict[str, Tuple[str, Optional[str]]] = {}
for _v in _ACTIX_VERBS:
    REGISTRARS[f"actix_web::{_v}"] = ("actix_web", _v.upper())
REGISTRARS["actix_web::route"] = ("actix_web", None)
for _v in _ROCKET_VERBS:
    REGISTRARS[f"rocket::{_v}"] = ("rocket", _v.upper())
REGISTRARS["rocket::route"] = ("rocket", None)
OPENAPI = "poem_openapi::OpenApi"
_LEGACY_LEAVES = frozenset({"get", "post", "put", "delete", "patch", "route"})
_MACRO_USE_ROCKET = re.compile(r"^\s*#\s*\[\s*macro_use\s*\]\s*(?:pub\s+)?extern\s+crate\s+rocket\s*;", re.M)
_STR = re.compile(r'^"((?:[^"\\]|\\.)*)"$')


def _split_top(text: str) -> List[str]:
    out: List[str] = []
    depth = 0
    cur: List[str] = []
    in_str = False
    prev = ""
    for ch in text:
        if in_str:
            cur.append(ch)
            if ch == '"' and prev != "\\":
                in_str = False
        elif ch == '"':
            in_str = True
            cur.append(ch)
        elif ch in "([{":
            depth += 1
            cur.append(ch)
        elif ch in ")]}":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        prev = ch
    if "".join(cur).strip():
        out.append("".join(cur).strip())
    return out


def parse_attr_tokens(tokens: Optional[str]) -> Tuple[List[str], List[Tuple[str, str]]]:
    """`# [get ("/p" , method = "GET")]` -> (positional values, [(key,
    value)]). Values keep their quotes (a quoted value is a literal)."""
    t = str(tokens or "").strip()
    i, j = t.find("("), t.rfind(")")
    if i < 0 or j <= i:
        return [], []
    pos: List[str] = []
    kv: List[Tuple[str, str]] = []
    for part in _split_top(t[i + 1:j]):
        k, eq, v = part.partition("=")
        if eq and not k.strip().startswith('"') and re.match(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*$", k):
            kv.append((k.strip(), v.strip()))
        else:
            pos.append(part.strip())
    return pos, kv


def _lit(value: Optional[str]) -> Tuple[Optional[str], str]:
    if value is None:
        return None, ff.UNRESOLVED
    m = _STR.match(value.strip())
    if m:
        return m.group(1), ff.EXACT
    return DYN, ff.PARTIAL


def _route_path(text: Optional[str], status: str) -> Tuple[str, str]:
    if text is None:
        return "", ff.UNRESOLVED
    return text.split("?", 1)[0], status


def rust_declarative(
    *,
    parse_cache: Mapping[str, Any],
    calls: Sequence[Any] = (),
    detection: Any = None,
    value_mounts: Sequence[Mapping[str, Any]] = (),
) -> Dict[str, List[Any]]:
    from analyzer.framework.rust_adapter import _Resolver
    from analyzer.rust.rust_call_graph import _resolve_module
    from analyzer_store.call_graph_types import make_symbol_id

    res = _Resolver(parse_cache)

    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "cargo"))

    def crate_scope(fid: str) -> Optional[str]:
        """Cargo manifest scope of a file (crate identity for the crate-wide
        `#[macro_use]` import; rustparser `crate_name` may be empty)."""
        man = getattr(detection, "manifests", None) if detection is not None else None
        try:
            return man.scope_for("cargo", fid) if man is not None else None
        except Exception:
            return None

    # crates (manifest scopes) whose root declares `#[macro_use] extern crate rocket;`
    rocket_macro_crates: set = set()
    for fid, parsed in parse_cache.items():
        if not getattr(parsed, "ok", False) or not (getattr(parsed, "is_main", False) or getattr(parsed, "is_lib", False)):
            continue
        path = getattr(parsed, "file_path", None)
        try:
            text = Path(str(path)).read_text(encoding="utf-8", errors="replace") if path else ""
        except Exception as _exc:
            swallowed("analyzer/framework/rust_declarative:rust_declarative", _exc)
            text = ""
        text = re.sub(r"//[^\n]*", "", text)
        scope = crate_scope(fid)
        if scope is not None and _MACRO_USE_ROCKET.search(text):
            rocket_macro_crates.add(scope)

    def attr_identity(fid: str, name: str) -> Optional[str]:
        own = res.file_symbols.get(fid)
        if own is None or not name:
            return None
        n = name.replace(" ", "")
        head, sep, rest = n.partition("::")
        if head in own.use_alias_to_path:
            full = own.use_alias_to_path[head] + (sep + rest if sep else "")
        elif sep:
            full = n
        else:
            if crate_scope(fid) in rocket_macro_crates and (f"rocket::{n}" in REGISTRARS or n in _ROCKET_MACROS):
                return f"rocket::{n}"
            return None
        first = full.split("::", 1)[0]
        if first in ("crate", "self", "super") or first == own.crate_name:
            return None
        return full

    def type_file(fid: str, path: str) -> Optional[str]:
        own = res.file_symbols.get(fid)
        if own is None or not path:
            return None
        segs = path.replace(" ", "").split("::")
        if len(segs) == 1 and segs[0] in own.type_names:
            return fid
        head = segs[0]
        full = own.use_alias_to_path.get(head)
        if full is None and len(segs) == 1:
            return None
        full_path = (full + ("::" + "::".join(segs[1:]) if len(segs) > 1 else "")) if full else "::".join(segs)
        mod_part, _, leaf = full_path.rpartition("::")
        hit = _resolve_module(mod_part, own.crate_name, res.module_index) if mod_part else None
        if hit and leaf in res.file_symbols.get(hit, own).type_names:
            return hit
        return None

    texts: Dict[str, str] = {}

    def openapi_attr(fid: str, tname: str) -> Optional[Any]:
        """The `#[OpenApi(..)]` attribute of `impl <tname>` (rustparser emits
        no impl attributes): the attribute path must resolve through the
        file's `use` aliases to poem_openapi::OpenApi; found by a bounded
        scan of the file text (comments stripped) for `#[<alias>..] impl
        <tname>`. None when not proven."""
        own = res.file_symbols.get(fid)
        if own is None:
            return None
        aliases = sorted(a for a, full in own.use_alias_to_path.items() if full == OPENAPI)
        if not aliases:
            return None
        if fid not in texts:
            path = getattr(parse_cache[fid], "file_path", None)
            try:
                raw = Path(str(path)).read_text(encoding="utf-8", errors="replace") if path else ""
            except Exception as _exc:
                swallowed("analyzer/framework/rust_declarative:openapi_attr", _exc)
                raw = ""
            texts[fid] = re.sub(r"//[^\n]*", "", raw)
        for alias in aliases:
            m = re.search(r"#\s*\[\s*" + re.escape(alias) + r"\s*(\((?:[^()]|\([^()]*\))*\))?\s*\]\s*(?:#\s*\[[^\]]*\]\s*)*"
                          r"impl\s+" + re.escape(tname) + r"\b", texts[fid])
            if m:
                return type("_Attr", (), {"name": alias, "tokens": f"#[{alias}{m.group(1) or ''}]"})()
        return None

    mounts_by_symbol: Dict[str, List[Mapping[str, Any]]] = {}
    openapi_roots: List[Mapping[str, Any]] = []
    for m in value_mounts or ():
        if m.get("kind") == "value_mount":
            mounts_by_symbol.setdefault(str(m.get("symbol")), []).append(m)
        elif m.get("kind") == "openapi_root":
            openapi_roots.append(m)

    routes: List[DeclRoute] = []
    diags: List[Dict[str, Any]] = []
    extra_regs: List[Dict[str, Any]] = []
    # pass F08 (FW-28): Rocket `.mount(prefix, routes![..])` + `#[launch]`
    rocket_mounted_crates: set = set()
    for rm in _rocket_mounts(parse_cache, res, detected, attr_identity, diags, extra_regs):
        mounts_by_symbol.setdefault(str(rm["symbol"]), []).append(rm)
        rocket_mounted_crates.add(crate_scope(str(rm["file"])))
    inputs = ("rustparser.attributes", "rust.use_paths")

    def handle(fid: str, attrs: Sequence[Any], target: Dict[str, Any], line: Optional[int], *,
               owner: Optional[str] = None) -> None:
        for a in attrs or ():
            name = str(getattr(a, "name", "") or "")
            ident = attr_identity(fid, name)
            spec = REGISTRARS.get(ident or "")
            if spec is None:
                if name.rsplit("::", 1)[-1] in _LEGACY_LEAVES and not ident:
                    for fw in ("actix_web", "rocket"):
                        if detected(fw, fid):
                            diags.append(ff.registrar_unproven_row(
                                framework=fw, language="rust", kind="ROUTE_HANDLER",
                                site={"file": fid, "line": line, "caller_symbol": target.get("symbol")},
                                raw=f"#[{name}]", rule=f"{ADAPTER}.attribute_unproven"))
                            break
                continue
            fw, verb = spec
            if not detected(fw, fid):
                diags.append(ff.registrar_unproven_row(
                    framework=fw, language="rust", kind="ROUTE_HANDLER",
                    site={"file": fid, "line": line, "caller_symbol": target.get("symbol")},
                    raw=f"#[{name}]", rule=f"{ADAPTER}.framework_not_detected"))
                continue
            pos, kv = parse_attr_tokens(getattr(a, "tokens", None))
            methods: List[str] = []
            if verb:
                methods = [verb]
            elif fw == "actix_web":
                for k, v in kv:
                    if k == "method":
                        mt, st = _lit(v)
                        methods.append(mt.upper() if st == ff.EXACT and mt else DYN)
            elif fw == "rocket" and pos:
                head = pos.pop(0)
                methods = [head.upper()] if head.isalpha() else [DYN]
            path_val = pos[0] if pos else next((v for k, v in kv if k in ("uri", "path")), None)
            ptext, pst = _route_path(*_lit(path_val))
            sym = str(target.get("symbol") or "")
            mounts = mounts_by_symbol.get(sym, []) if target.get("status") == ff.EXACT else []
            mounts = [m for m in mounts if m.get("framework") == fw]
            base = dict(framework=fw, language="rust", mechanism="attribute_macro", file=fid, line=line,
                        target=dict(target), registrar=ident, methods=tuple(methods or ["*"]),
                        paths=[(ptext, pst)], rule=f"{fw}.attribute.{(verb or 'route').lower()}", inputs=inputs,
                        adapter=ADAPTER, caller_symbol=sym or None)
            if fw in ("actix_web", "rocket") and mounts:
                for m in sorted(mounts, key=lambda x: (str(x.get("file")), int(x.get("line") or 0),
                                                       int(x.get("col") or 0))):
                    routes.append(DeclRoute(outer=(tuple(m.get("prefix") or ()), bool(m.get("exact")),
                                                   tuple(m.get("chain") or ())), **base))
            else:
                note = "actix_service_unproven" if fw == "actix_web" else (
                    "rocket_route_mount_unproven" if crate_scope(fid) in rocket_mounted_crates
                    else "rocket_routes_macro_not_expanded")
                routes.append(DeclRoute(scope_unknown=note, **base))

    for fid in sorted(parse_cache):
        parsed = parse_cache[fid]
        if not getattr(parsed, "ok", False):
            continue
        for fn in getattr(parsed, "functions", None) or ():
            attrs = getattr(fn, "attrs", None) or ()
            if not attrs:
                continue
            name = str(getattr(fn, "name", "") or "")
            if getattr(fn, "in_fn", False) or tuple(getattr(fn, "lexical_module_path", ()) or ()):
                target = {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": name}
            else:
                target = {"status": ff.EXACT, "symbol": make_symbol_id(fid, name=name), "reason": "rust_attribute_item"}
            line = getattr(getattr(fn, "span", None), "line_start", None)
            handle(fid, attrs, target, line)
        for impl in getattr(parsed, "impls", None) or ():
            tname = str(getattr(impl, "target", "") or "").split("<", 1)[0].strip()
            nested = getattr(impl, "in_fn", False) or tuple(getattr(impl, "lexical_module_path", ()) or ())
            has_oai = any(str(getattr(a, "name", "")) == "oai" for m in getattr(impl, "methods_rich", None) or ()
                          for a in getattr(m, "attrs", None) or ())
            openapi = openapi_attr(fid, tname) if has_oai and getattr(impl, "trait_name", None) is None else None
            if openapi is not None:
                if not detected("poem", fid):
                    diags.append(ff.registrar_unproven_row(
                        framework="poem", language="rust", kind="ROUTE_HANDLER",
                        site={"file": fid, "line": None}, raw=f"#[OpenApi] impl {tname}",
                        rule=f"{ADAPTER}.framework_not_detected"))
                    continue
                _pos, kv = parse_attr_tokens(getattr(openapi, "tokens", None))
                prefix = next((_lit(v) for k, v in kv if k == "prefix_path"), None)
                type_id = make_symbol_id(fid, name=tname)
                roots = []
                for r in openapi_roots:
                    arg0 = next((x for x in r.get("api_args") or () if int(x.get("index") or 0) == 0), None)
                    if isinstance(arg0, Mapping) and arg0.get("kind") == "path" and type_file(str(r.get("file")), str(arg0.get("value") or "")) == fid \
                            and str(arg0.get("value") or "").rsplit("::", 1)[-1] == tname:
                        roots.append(r)
                scope = DeclScope(framework="poem", language="rust", mechanism="attribute_macro", file=fid, line=None,
                                  symbol=type_id, registrar=OPENAPI,
                                  prefixes=[(prefix[0] or "", prefix[1])] if prefix else [],
                                  rule="poem_openapi.OpenApi", inputs=inputs + ("rust.source_text",), adapter=ADAPTER)
                for m in getattr(impl, "methods_rich", None) or ():
                    oai = next((a for a in getattr(m, "attrs", None) or () if str(getattr(a, "name", "")) == "oai"), None)
                    if oai is None:
                        continue
                    _p, okv = parse_attr_tokens(getattr(oai, "tokens", None))
                    ptext, pst = _route_path(*_lit(next((v for k, v in okv if k == "path"), None)))
                    meths = [(_lit(v)[0] or DYN).upper() if _lit(v)[1] == ff.EXACT else DYN for k, v in okv if k == "method"]
                    mname = str(getattr(m, "name", "") or "")
                    target = ({"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": mname} if nested else
                              {"status": ff.EXACT, "symbol": make_symbol_id(fid, qualifier_chain=[tname], name=mname),
                               "reason": "rust_attribute_impl_method"})
                    base = dict(framework="poem", language="rust", mechanism="attribute_macro", file=fid,
                                line=getattr(getattr(m, "span", None), "line_start", None), target=target,
                                registrar="poem_openapi::oai", methods=tuple(meths or ["*"]), paths=[(ptext, pst)],
                                rule="poem_openapi.oai", inputs=inputs, adapter=ADAPTER, scope=scope)
                    if len(roots) == 1:
                        r0 = roots[0]
                        routes.append(DeclRoute(outer=(tuple(r0.get("prefix") or ()), bool(r0.get("exact")),
                                                       tuple(r0.get("chain") or ())), **base))
                    else:
                        routes.append(DeclRoute(scope_unknown="openapi_service_mount_unproven" if not roots
                                                else "openapi_service_mounted_more_than_once", **base))
                continue
            for m in getattr(impl, "methods_rich", None) or ():
                attrs = getattr(m, "attrs", None) or ()
                if not attrs:
                    continue
                mname = str(getattr(m, "name", "") or "")
                target = ({"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": mname} if nested else
                          {"status": ff.EXACT, "symbol": make_symbol_id(fid, qualifier_chain=[tname], name=mname),
                           "reason": "rust_attribute_impl_method"})
                handle(fid, attrs, target, getattr(getattr(m, "span", None), "line_start", None), owner=tname)
    return {"registrations": compose_declared(routes) + extra_regs, "diagnostics": diags}


_ROCKET_MACROS = frozenset({"launch", "routes"})   # crate-wide `#[macro_use]` names (pass F08)
_ROCKET_ROOTS = {"rocket::build", "rocket::custom", "rocket::Rocket::build", "rocket::Rocket::custom"}
_ROCKET_CHAIN = {"mount", "attach", "manage", "register", "configure"}


def _rocket_mounts(parse_cache: Mapping[str, Any], res: Any, detected: Any, attr_identity: Any,
                   diags: List[Dict[str, Any]], regs_out: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Pass F08 (FW-28): Rocket mounts (bounded token scan of `routes![..]`)
    -> [{framework, symbol, prefix, exact, chain, file, line, col}], and
    `#[launch]` RUNTIME_ENTRY records into `regs_out`."""
    from analyzer.framework import rust_tokens as rt
    from analyzer.framework.rust_adapter import _caller_symbol
    from analyzer_store.call_graph_types import make_symbol_id

    out: List[Dict[str, Any]] = []
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        if not getattr(pf, "ok", False) or not detected("rocket", fid):
            continue
        for fn in getattr(pf, "functions", None) or ():
            if getattr(fn, "in_fn", False) or tuple(getattr(fn, "lexical_module_path", ()) or ()):
                continue
            for a in getattr(fn, "attrs", None) or ():
                if attr_identity(fid, str(getattr(a, "name", "") or "")) not in ("rocket::launch",):
                    continue
                sym = make_symbol_id(fid, name=str(fn.name))
                regs_out.append(ff.make_registration(
                    framework="rocket", language="rust", kind="RUNTIME_ENTRY", mechanism="attribute_macro",
                    site={"file": fid, "caller_symbol": sym, "registrar": "rocket::launch"},
                    target={"status": ff.EXACT, "symbol": sym, "reason": "rust_attribute_item"},
                    adapter=ADAPTER, rule="rocket.launch", inputs=("rustparser.attributes", "rust.use_paths"),
                    attributes={"entry": {"entry_kind": "app", "runtime": "rocket"}}, registrar_leaf="launch"))
        sites: Dict[Tuple[int, int], Any] = {}
        for call in getattr(pf, "calls", None) or ():
            if getattr(call, "pos", None):
                sites[(int(call.pos[0]), int(call.pos[1]))] = call

        def rooted(call: Any) -> bool:
            cur = call
            for _ in range(64):
                rc, rb = getattr(cur, "recv_call", None), getattr(cur, "recv_binding", None)
                if isinstance(rc, Mapping):
                    nxt = sites.get((int(rc.get("line") or 0), int(rc.get("col") or 0)))
                elif isinstance(rb, (list, tuple)) and len(rb) == 2:
                    nxt = sites.get((int(rb[0]), int(rb[1])))
                else:
                    return False
                if nxt is None:
                    return False
                if str(getattr(nxt, "kind", "")) == "call":
                    path = str(getattr(nxt, "callee_path", "") or "").replace(" ", "")
                    st, _r, _s, _p = res.resolve(fid, nxt, path)
                    return st == "EXTERNAL" and res.expand(fid, path) in _ROCKET_ROOTS
                if str(getattr(nxt, "method_name", "")) not in _ROCKET_CHAIN:
                    return False
                cur = nxt
            return False

        text = None
        for call in getattr(pf, "calls", None) or ():
            if str(getattr(call, "kind", "")) != "method_call" or str(getattr(call, "method_name", "")) != "mount" \
                    or not getattr(call, "pos", None):
                continue
            args = list(getattr(call, "args", None) or ())
            a1 = next((x for x in args if isinstance(x, Mapping) and int(x.get("index") or 0) == 1), None)
            if not isinstance(a1, Mapping) or a1.get("kind") != "macro" or not rooted(call):
                continue
            mac = str(a1.get("value") or "").replace(" ", "")
            if mac != "rocket::routes" and attr_identity(fid, mac) != "rocket::routes":
                continue
            if text is None:
                path = getattr(pf, "file_path", None)
                try:
                    raw = Path(str(path)).read_text(encoding="utf-8", errors="replace") if path else ""
                except Exception as _exc:
                    swallowed("analyzer/framework/rust_declarative:_rocket_mounts", _exc)
                    raw = ""
                text = rt.strip_comments(raw)
                offs = rt.line_offsets(text)
            line, col = int(call.pos[0]), int(call.pos[1])
            targs = rt.call_args_at(text, offs, line, col, "mount")
            csym = _caller_symbol(fid, call)
            if not targs or len(targs) < 2:
                diags.append({"framework": "rocket", "language": "rust", "kind": "ROUTE_SCOPE", "status": ff.UNRESOLVED,
                              "reason": "unsupported_form", "site": {"file": fid, "line": line, "caller_symbol": csym},
                              "raw": "mount", "rule": "rocket.mount.token_scan"})
                continue
            a0 = next((x for x in args if isinstance(x, Mapping) and int(x.get("index") or 0) == 0), None)
            if isinstance(a0, Mapping) and a0.get("kind") == "str" and a0.get("value") is not None:
                prefix, exact = str(a0["value"]), True
            else:
                prefix, exact = DYN, False
            mtext, moff = targs[1]
            mm = re.match(r"(?:rocket\s*::\s*)?routes", mtext)
            grp = rt.macro_body(text, moff + mm.end()) if mm else None
            if grp is None:
                continue
            for ptxt, _o in rt.split_top(text[grp[0] + 1:grp[1]]):
                p = rt.plain_path(ptxt)
                st, reason, sym, possible = res.resolve(fid, call, p) if p else ("UNRESOLVED", "rust_non_path_callee", None, [])
                if st == "RESOLVED_INTERNAL" and sym:
                    out.append({"framework": "rocket", "kind": "value_mount", "symbol": sym, "prefix": (prefix,),
                                "exact": exact, "chain": (), "file": fid, "line": line, "col": col,
                                "mounted_by": csym})
                else:
                    diags.append({"framework": "rocket", "language": "rust", "kind": "ROUTE_HANDLER",
                                  "status": ff.AMBIGUOUS if st == "AMBIGUOUS" and len(possible) >= 2 else ff.UNRESOLVED,
                                  "reason": "string_target_ambiguous" if st == "AMBIGUOUS" else "string_target_unmatched",
                                  "site": {"file": fid, "line": line, "caller_symbol": csym}, "raw": ptxt[:120],
                                  "rule": "rocket.routes_macro", "resolver_reason": reason,
                                  **({"candidates": sorted(possible)} if st == "AMBIGUOUS" and possible else {})})
    return out
