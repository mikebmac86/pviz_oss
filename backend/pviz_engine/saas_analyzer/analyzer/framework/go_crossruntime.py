# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/go_crossruntime.py
"""
Go cross-runtime client sites (FW-27, campaign PVIZ-FRAMEWORK-20261020,
pass F07). Client proof = the Go call graph's own identity of the call: an
EXTERNAL net/http symbol, or a RESOLVED_INTERNAL method of a protobuf-
generated client type. A same-named method of a local type never is one.

  http  `net/http.Get | Head | Post | PostForm(url, ..)`, `(*net/http.Client).
        Get | Head | Post | PostForm`, `net/http.NewRequest(method, url, ..)`,
        `net/http.NewRequestWithContext(ctx, method, url, ..)` with literal
        arguments (goextract call args); key = the shared route join
        (crossruntime.http_key)
  grpc  `c.M(..)` resolved to `<file>#<svc>Client.M` (the generated client
        struct `greeterClient` or interface `GreeterClient`) in a file whose
        generator header is protobuf (protoc-gen-go-grpc), or EXTERNAL
        `(<pkg>.<Svc>Client).M` with <pkg> the go_package of an ingested
        .proto (generated code outside the module); the .proto service of
        that go_package + method -> key `grpc:<proto pkg>.<Svc>/<M>`. A
        method the .proto service does not declare is not a client site.

URLs (Phase 7, 2026-12-02): a string literal; a string constant of the file
(goextract `const_ref`, also a const folded from `+` of others); a `+` of
literals and constants (`concat`, `{?}` for an unknown operand: PARTIAL);
`fmt.Sprintf(format, ..)` with a literal format whose verbs are %s / %v / %d
(an argument that is not a literal or constant is `{?}`); a string constant
of another package of the repository (`config.Base`, also as an operand of
`+`: goextract `parts`; goextract
`string_consts` of the files of that import path, found through go.mod).

resty (2026-12-02): `client.R().SetHeader(..).Get(url)`, `r := client.R(); r.Post(url)`, `resty.New().R().Get(url)`
and `s.http.R().Get(url)` with `http *resty.Client`, also `Execute(method, url)`. The helper does not load the
dependency's types, so the calls are unresolved; the receiver is proven by goextract's receiver-binding chain:
it starts at a resty constructor (`resty.New()`, `NewWithClient`, ..; the qualifier an import of resty) or a
field of a repository struct whose declared type is `*resty.Client` / `*resty.Request`, and every step is
`R()` / `NewRequest()` (a Request) or a setter (`Set*`, `Enable*`, ..., which return their receiver). A client's
base URL (`SetBaseURL`) is not followed: a relative URL is `{?}` + path (PARTIAL).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Sequence

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "go.crossruntime@1"
_INPUTS = ("goextract.call_args", "go.call_graph", "go.external_symbol", "idl.proto")
HTTP_URL_FUNCS = {"net/http.Get": "GET", "net/http.Head": "HEAD", "net/http.Post": "POST",
                  "net/http.PostForm": "POST", "(*net/http.Client).Get": "GET", "(*net/http.Client).Head": "HEAD",
                  "(*net/http.Client).Post": "POST", "(*net/http.Client).PostForm": "POST"}
HTTP_REQUEST_FUNCS = {"net/http.NewRequest": 0, "net/http.NewRequestWithContext": 1}
RESTY_PATHS = ("github.com/go-resty/resty/v2", "github.com/go-resty/resty", "resty.dev/v3", "gopkg.in/resty.v1")
RESTY_CTORS = {"New", "NewWithClient", "NewWithLocalAddr", "NewWithTransportSettings"}
RESTY_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE", "Head": "HEAD",
               "Options": "OPTIONS"}
_RESTY_SETTER = re.compile(r"^(Set|Enable|Disable|Add|With|Force|Expect)[A-Z]\w*$")
_EXT_CLIENT = re.compile(r"^\(\*?(?P<pkg>.+)\.(?P<type>\w+)\)\.(?P<m>\w+)$")


def _lit(a: Optional[Mapping[str, Any]]) -> tuple:
    if isinstance(a, Mapping) and a.get("kind") == "string" and a.get("value") is not None:
        return str(a["value"]), ff.EXACT
    return None, ff.UNRESOLVED


_FMT_VERB = re.compile(r"%(%|[-+# 0]*[0-9]*(?:\.[0-9]+)?[A-Za-z])")


def _go_mod_path(text: str) -> Optional[str]:
    m = re.search(r"^\s*module\s+(\S+)", text, re.M)
    return m.group(1).strip('"') if m else None


class _Urls:
    """The text of a Go URL argument (Phase 7): literals, constants, `+`, fmt.Sprintf, other packages' constants."""

    def __init__(self, g: Any) -> None:
        self.g = g
        self.pkg_consts: Dict[str, Dict[str, Optional[str]]] = {}
        mods: Dict[str, Optional[tuple]] = {}

        def module_of(d: str) -> Optional[tuple]:
            if d in mods:
                return mods[d]
            found = None
            gm = Path(g.root) / d / "go.mod"
            try:
                if gm.is_file():
                    mp = _go_mod_path(gm.read_text(encoding="utf-8", errors="replace"))
                    found = (d, mp) if mp else None
            except OSError as _exc:
                swallowed("analyzer/framework/go_crossruntime:module_of", _exc)
                found = None
            if found is None and d not in ("", "."):
                parent = str(PurePosixPath(d).parent)
                found = module_of("" if parent == "." else parent)
            mods[d] = found
            return found

        for rel, gp in g.facts.files.items():
            consts = getattr(gp, "string_consts", None)
            if not consts or rel.endswith("_test.go"):
                continue
            d = str(PurePosixPath(rel).parent)
            d = "" if d == "." else d
            mod = module_of(d)
            if mod is None:
                continue
            sub = d[len(mod[0]):].strip("/") if mod[0] else d
            key = mod[1] + ("/" + sub if sub else "")
            into = self.pkg_consts.setdefault(key, {})
            for name, value in consts.items():
                # declared in two files of the package (build-tag variants): not one constant
                into[name] = None if name in into else str(value)

    def text(self, rel: str, a: Optional[Mapping[str, Any]], depth: int = 0) -> tuple:
        """(text, EXACT | PARTIAL | UNRESOLVED); `{?}` stands for an unknown piece."""
        if not isinstance(a, Mapping):
            return None, ff.UNRESOLVED
        kind = a.get("kind")
        if kind in ("string", "const_ref") and a.get("value") is not None:
            return str(a["value"]), ff.PARTIAL if a.get("truncated") else ff.EXACT
        if kind == "concat" and a.get("parts"):
            texts, exact = [], True
            for part in a["parts"]:
                v, st = self.text(rel, part, depth + 1) if isinstance(part, Mapping) else (None, ff.UNRESOLVED)
                if v is None or st != ff.EXACT:
                    texts.append("{?}")
                    exact = False
                else:
                    texts.append(v)
            return "".join(texts), ff.EXACT if exact else ff.PARTIAL
        if kind == "concat" and a.get("value") is not None:
            v = str(a["value"])
            return v, ff.PARTIAL if a.get("partial") or a.get("truncated") or "{?}" in v else ff.EXACT
        if kind == "selector" and not a.get("local") and not a.get("receiver_expr"):
            spec = self.g.facts.imports.get(rel, {}).get(str(a.get("qualifier") or ""))
            v = self.pkg_consts.get(spec or "", {}).get(str(a.get("name") or ""))
            if v is not None:
                return v, ff.EXACT
            return None, ff.UNRESOLVED
        if kind == "call" and depth == 0 and a.get("name") == "Sprintf" and not a.get("receiver_expr") \
                and self.g.facts.imports.get(rel, {}).get(str(a.get("qualifier") or "")) == "fmt":
            inner = sorted((x for x in a.get("args") or () if isinstance(x, Mapping)),
                           key=lambda x: int(x.get("index") or 0))
            if not inner or int(inner[0].get("index") or 0) != 0 or inner[0].get("kind") != "string" \
                    or inner[0].get("truncated") or a.get("args_total"):
                return None, ff.UNRESOLVED
            fmt_text, values = str(inner[0].get("value") or ""), inner[1:]
            out, pos, exact, used = [], 0, True, 0
            for m in _FMT_VERB.finditer(fmt_text):
                out.append(fmt_text[pos:m.start()])
                pos = m.end()
                if m.group(1) == "%":
                    out.append("%")
                    continue
                if m.group(1) not in ("s", "v", "d") or used >= len(values):
                    return None, ff.UNRESOLVED
                v, st = self.text(rel, values[used], depth + 1)
                used += 1
                if v is None or st != ff.EXACT:
                    out.append("{?}")
                    exact = False
                else:
                    out.append(v)
            out.append(fmt_text[pos:])
            if used != len(values):
                return None, ff.UNRESOLVED
            return "".join(out), ff.EXACT if exact else ff.PARTIAL
        return None, ff.UNRESOLVED


def _method(a: Optional[Mapping[str, Any]]) -> tuple:
    """The method argument of `http.NewRequest`: a string literal or a net/http constant (`http.MethodPost`)."""
    from analyzer.framework.go_adapter import _NET_HTTP_METHOD_CONSTANTS

    if isinstance(a, Mapping) and a.get("kind") == "selector" and not a.get("local"):
        m = _NET_HTTP_METHOD_CONSTANTS.get(f"{a.get('qualifier')}.{a.get('name')}")
        if m:
            return m, ff.EXACT
    return _lit(a)


def go_crossruntime(*, idx: Any, bp: Any, repo_root: Path, module_path: Optional[str] = None, calls: Sequence[Any] = (),
                    iface: Optional[Mapping[str, Any]] = None, detection: Any = None,
                    **_unused: Any) -> Dict[str, List[Any]]:
    from analyzer.framework.go_adapter import _caller_symbol
    from analyzer.framework.go_persistence import _Go, _dir

    g = _Go(idx=idx, bp=bp, repo_root=repo_root, module_path=module_path, calls=calls, iface=iface,
            detection=detection)
    urls = _Urls(g)

    def resty_import(rel: str, q: Any) -> bool:
        return g.facts.imports.get(rel, {}).get(str(q or "")) in RESTY_PATHS

    def resty_field(rel: str, tname: str, field: str) -> Optional[str]:
        hits = g.types.get((_dir(rel), tname)) or []
        if len(hits) != 1:
            return None
        frel, td = hits[0]
        ftype = next((str(f.get("type") or "") for f in td.get("fields") or ()
                      if isinstance(f, Mapping) and f.get("name") == field), "")
        # rendered `*{resty.Client}` (goextract braces a qualified type name)
        q, _, n = ftype.lstrip("*").strip("{}").partition(".")
        return n if n in ("Client", "Request") and resty_import(frel, q) else None

    def resty_type(rel: str, b: Mapping[str, Any]) -> Optional[str]:
        """"Client" / "Request" of a receiver-binding record, or None."""
        if b.get("bind_kind") == "producer":
            ok = resty_import(rel, b.get("producer_qualifier")) and b.get("producer_func") in RESTY_CTORS
            return "Client" if ok else None
        ch = b.get("chain") if b.get("bind_kind") == "static_chain" else None
        if not isinstance(ch, Mapping):
            return None
        t: Optional[str] = None
        local: Optional[str] = None
        if ch.get("base") == "result" and resty_import(rel, ch.get("qualifier")) and ch.get("name") in RESTY_CTORS:
            t = "Client"
        elif ch.get("base") == "typed" and not ch.get("qualifier") and ch.get("name"):
            local = str(ch["name"])
        else:
            return None
        for step in ch.get("steps") or ():
            kind, _, rest = str(step).partition(".")
            if local is not None:
                if kind != "f":
                    return None
                t, local = resty_field(rel, local, rest), None
                if t is None:
                    return None
                continue
            if kind != "m":
                return None
            m = rest.split(".", 1)[0]
            if t == "Client" and m in ("R", "NewRequest"):
                t = "Request"
            elif t in ("Client", "Request") and _RESTY_SETTER.match(m):
                pass
            else:
                return None
        return t if local is None else None

    clients: List[Dict[str, Any]] = []
    env_reads: List[Dict[str, Any]] = []

    def site(rel: str, rec: Mapping[str, Any], channel: str, framework: str, client: str, key: Optional[str],
             kst: str, raw: Optional[str], attrs: Mapping[str, Any]) -> None:
        csym, _named = _caller_symbol(rel, rec)
        clients.append(xr.make_client_site(
            channel=channel, framework=framework, language="go", file=rel, line=int(rec.get("line") or 0),
            col=int(rec.get("col") or 0), caller=csym, client=client, key=key, key_status=kst, raw=raw,
            attributes=attrs, rule=f"{ADAPTER}.{channel}", adapter=ADAPTER, inputs=_INPUTS))

    def proto_method(go_pkg: Optional[str], svc: str, method: str, gen_file: Optional[str] = None) -> Optional[str]:
        if not go_pkg and not gen_file:
            return None
        hits = g.idl_service(go_pkg, svc, gen_file)
        if len(hits) != 1:
            return None
        _prel, p, s = hits[0]
        if method not in [m.get("name") for m in s.get("methods") or ()]:
            return None
        full = f"{p['package']}.{s['name']}" if p.get("package") else s["name"]
        return f"grpc:{full}/{method}"

    def client_type_service(type_name: str) -> Optional[str]:
        if not type_name.endswith("Client") or len(type_name) <= len("Client"):
            return None
        base = type_name[:-len("Client")]
        return base[0].upper() + base[1:]

    for rel in sorted(g.facts.files):
        gp = g.facts.files[rel]
        binds: Dict[tuple, Mapping[str, Any]] = {}
        if any(spec in RESTY_PATHS for spec in g.facts.imports.get(rel, {}).values()):
            for b in getattr(gp, "receiver_binds", None) or ():
                if isinstance(b, Mapping):
                    binds[(b.get("caller_name"), int(b.get("line") or 0), b.get("qualifier"), b.get("method"))] = b
        for rec in getattr(gp, "calls", None) or ():
            if not isinstance(rec, Mapping) or not rec.get("name"):
                continue
            name = str(rec.get("name"))
            if binds and rec.get("kind") == "method_call" and (name in RESTY_VERBS or name == "Execute"):
                b = binds.get((rec.get("caller_name"), int(rec.get("line") or 0), rec.get("qualifier"), name))
                if b is not None and resty_type(rel, b) == "Request":
                    args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
                    first = next((a for a in args if int(a.get("index") or 0) == 0), None)
                    if name == "Execute":
                        method, mst = _method(first)
                        url, st = urls.text(rel, next((a for a in args if int(a.get("index") or 0) == 1), None))
                        method = method.upper() if method and mst == ff.EXACT else None
                    else:
                        method = RESTY_VERBS[name]
                        url, st = urls.text(rel, first)
                    if url is not None and st != ff.UNRESOLVED and "://" not in url.split("?", 1)[0] \
                            and not url.startswith("{?}"):
                        url, st = "{?}/" + url.lstrip("/"), ff.PARTIAL      # relative to an unknown base URL
                    key, kst, attrs = xr.http_key(method, url, st)
                    if method is None:
                        attrs["method"], attrs["method_status"] = "*", ff.UNRESOLVED
                        if kst == ff.EXACT:
                            kst = ff.PARTIAL
                    site(rel, rec, "http", "resty", f"resty.Request.{name}", key, kst, url, attrs)
                    continue
            rc = g.resolved(rel, rec)
            if rc is None:
                continue
            args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
            ext = str(getattr(rc, "external_symbol", "") or "") if rc.status == "EXTERNAL" else ""
            if ext in ("os.Getenv", "os.LookupEnv"):
                # Phase 7: a read of an environment variable with a literal name
                from analyzer.framework.config_reads import make_env_read, valid_name

                name, st = _lit(next((a for a in args if int(a.get("index") or 0) == 0), None))
                if st == ff.EXACT and valid_name(name):
                    csym, _named = _caller_symbol(rel, rec)
                    env_reads.append(make_env_read(language="go", file=rel, line=int(rec.get("line") or 0),
                                                   name=str(name), reader=ext, caller=csym, adapter=ADAPTER))
                continue
            if ext in HTTP_URL_FUNCS:
                url, st = urls.text(rel, next((a for a in args if int(a.get("index") or 0) == 0), None))
                key, kst, attrs = xr.http_key(HTTP_URL_FUNCS[ext], url, st)
                site(rel, rec, "http", "net_http", ext, key, kst, url, attrs)
                continue
            if ext in HTTP_REQUEST_FUNCS:
                i = HTTP_REQUEST_FUNCS[ext]
                method, mst = _method(next((a for a in args if int(a.get("index") or 0) == i), None))
                url, st = urls.text(rel, next((a for a in args if int(a.get("index") or 0) == i + 1), None))
                key, kst, attrs = xr.http_key(method if mst == ff.EXACT else None, url, st)
                if mst != ff.EXACT:
                    # an unknown method is not a GET: say so, and do not let the key join as exact
                    attrs["method"], attrs["method_status"] = "*", ff.UNRESOLVED
                    if kst == ff.EXACT:
                        kst = ff.PARTIAL
                site(rel, rec, "http", "net_http", ext, key, kst, url, attrs)
                continue
            # ---- generated gRPC clients
            key = None
            if rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol and rec.get("kind") == "method_call":
                f, _, q = str(rc.callee_symbol).partition("#")
                tname, _, mname = q.rpartition(".")
                h = g.header(f)
                svc = client_type_service(tname)
                if h is not None and h.get("generator_family") == "protobuf" and svc and mname:
                    key = proto_method(g.dir_spec(_dir(f)), svc, mname, f)
            elif ext:
                m = _EXT_CLIENT.match(ext)
                svc = client_type_service(m.group("type")) if m else None
                if m and svc:
                    key = proto_method(m.group("pkg"), svc, m.group("m"))
            if key:
                fw = "grpc_go"
                site(rel, rec, "grpc", fw, str(rc.callee_symbol or ext), key, ff.EXACT,
                     f"{rec.get('qualifier') or ''}.{rec.get('name')}".lstrip("."),
                     {"service": key[5:].split("/", 1)[0], "method": key.rsplit("/", 1)[-1]})
    return {"client_sites": clients, "config_reads": env_reads}
