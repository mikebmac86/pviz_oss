# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ruby_crossruntime.py
"""
Ruby HTTP client sites (REMEDIATION_PLAN Phase 7, step 5) for the cross-runtime
engine (analyzer/framework/crossruntime.py).

Client proof = the CONSTANT the call is made on, when the repository declares
no class or module of that name:

  Net::HTTP     `Net::HTTP.get(uri)`, `get_response(uri)` (GET), `post(uri, data)`, `post_form(uri, params)`
  Faraday       `Faraday.get(url)` .. `Faraday.delete(url)`
  HTTParty      `HTTParty.get(url)` ..
  RestClient    `RestClient.get(url)` .., `RestClient::Request.execute(method: :get, url: "..")`
  Typhoeus, Excon, HTTP (http.rb)   `<Const>.get(url)` ..

or the value a local was made from, by the Ruby helper's receiver-binding evidence (one producer, agreed on
every path):

  `conn = Faraday.new(url: "http://..")` then `conn.get("/path")`: the path is relative to that base
  `http = Net::HTTP.new(host, port)` / `Net::HTTP.start(..)` then `http.get("/path")`: the host is a value,
  so the base is unknown

or a class that `include HTTParty` (a direct statement of its body): `get("/path")` in its class methods,
`self.class.get("/path")` in its instance methods, `TheClass.get("/path")` anywhere; the base is the literal
of its `base_uri` statement.

URL: what the Ruby helper could read of the argument: a string literal, an interpolated string or a `+`
concatenation with `{?}` for each piece that is not a literal, `URI("..")` / `URI.parse("..")` of one of
those. A path whose base is not known is `{?}` + path: a PARTIAL key, which never joins as exact.

Constants (Phase 7, 2026-12-02): the helper writes a constant read as `{const:<path>}` and lists the constant
assignments of each file (`string_consts`: owner, name, value text). A token reads as the value of the constant
Ruby's lexical lookup finds first (`BASE` in `class A::B` is `A::B::BASE`, then `A::BASE`, then `BASE`;
`::BASE` only the top level); a constant assigned more than once in the repository, or to something that is not
a URL text, or not found, is `{?}`.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "ruby.crossruntime@1"
_INPUTS = ("rubyextract.calls", "rubyextract.http", "rubyextract.receiver_binds")
VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "head": "HEAD",
         "options": "OPTIONS"}
CONST_CLIENTS = {"Faraday": "faraday", "HTTParty": "httparty", "RestClient": "rest_client", "Typhoeus": "typhoeus",
                 "Excon": "excon", "HTTP": "http_rb"}
NET_HTTP = "Net::HTTP"
NET_HTTP_CALLS = {"get": "GET", "get_response": "GET", "post": "POST", "post_form": "POST"}
NET_HTTP_INSTANCE = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "head": "HEAD"}
REST_CLIENT_REQUEST = "RestClient::Request"
DYN = "{?}"


def _const(name: Any) -> str:
    return str(name or "").lstrip(":")


def _absolute(url: str) -> bool:
    return "://" in url.split("?", 1)[0] and not url.startswith(DYN)


def _compose(base: Optional[str], path: Optional[str]) -> Tuple[Optional[str], str]:
    if path is None or path.startswith(":"):
        return None, ff.UNRESOLVED
    if _absolute(path):
        url = path
    elif base:
        url = base.rstrip("/") + "/" + path.lstrip("/")
    else:
        url = path if path.startswith(DYN) else DYN + "/" + path.lstrip("/")
    return url, (ff.PARTIAL if DYN in url else ff.EXACT)


_TOKEN = re.compile(r"\{const:([^{}]*)\}")


class _Consts:
    """The repository's constants that hold URL text: fq name -> (text, owner it was written in)."""

    def __init__(self) -> None:
        self.table: Dict[str, Optional[Tuple[Optional[str], str]]] = {}

    def add(self, owner: str, name: str, text: Optional[str]) -> None:
        fq = f"{owner}::{name}" if owner else name
        self.table[fq] = None if fq in self.table else (text, owner)

    def lookup(self, path: str, owner: str) -> Optional[Tuple[Optional[str], str]]:
        if path.startswith("::"):
            return self.table.get(path[2:])
        parts = [p for p in owner.split("::") if p]
        for i in range(len(parts), -1, -1):
            prefix = "::".join(parts[:i])
            fq = f"{prefix}::{path}" if prefix else path
            if fq in self.table:
                return self.table[fq]
        return None

    def resolve(self, text: Optional[str], owner: str, depth: int = 0) -> Optional[str]:
        if text is None or "{const:" not in text:
            return text

        def one(m: "re.Match[str]") -> str:
            hit = self.lookup(m.group(1), owner) if depth < 8 else None
            if not hit or hit[0] is None:
                return DYN
            return self.resolve(hit[0], hit[1], depth + 1) or DYN

        # a token cut by the helper's text limit is unknown too
        return _TOKEN.sub(one, text).replace("{const:", DYN + "{")


def ruby_crossruntime(*, parsed_files: Mapping[str, Any]) -> Dict[str, List[Any]]:
    from analyzer_store.call_graph_types import make_symbol_id

    declared: set = set()
    httparty: Dict[str, Dict[str, Any]] = {}
    consts = _Consts()
    start_blocks: Dict[str, List[Mapping[str, Any]]] = {}     # Net::HTTP.start blocks (2026-12-02)
    for fid in sorted(parsed_files):
        pf = parsed_files[fid]
        for d in getattr(pf, "declarations", None) or ():
            fq = _const(getattr(d, "fq_name", None) or getattr(d, "name", None))
            if fq and getattr(d, "kind", None) in ("class", "module"):
                declared.add(fq)
        dsl = getattr(getattr(pf, "rails", None), "dsl", None) or {}
        for o in (dsl.get("http_clients") if isinstance(dsl, Mapping) else None) or ():
            if isinstance(o, Mapping) and o.get("httparty") and o.get("owner"):
                slot = httparty.setdefault(_const(o["owner"]), {"bases": [], "declared": False})
                if o.get("base_uri_declared"):
                    slot["declared"] = True
                    slot["bases"].append((o.get("base_uri"), _const(o["owner"])))
        for blk in (dsl.get("http_start_blocks") if isinstance(dsl, Mapping) else None) or ():
            if isinstance(blk, Mapping) and blk.get("param"):
                start_blocks.setdefault(fid, []).append(blk)
        for k in (dsl.get("string_consts") if isinstance(dsl, Mapping) else None) or ():
            if isinstance(k, Mapping) and k.get("name"):
                consts.add(str(k.get("owner") or ""), str(k["name"]), k.get("text"))

    def httparty_base(owner: str) -> Tuple[Optional[str], bool]:
        """(base, an absolute URL is required): a class with one literal `base_uri`; with a `base_uri` that
        is not readable (or several) the base is unknown; without any, the path must be a whole URL."""
        slot = httparty[owner]
        if not slot["declared"]:
            return None, False
        bases = [consts.resolve(b, o) for b, o in slot["bases"]]
        if len(bases) == 1 and isinstance(bases[0], str) and DYN not in bases[0]:
            b = bases[0]
            return (b if "://" in b else "http://" + b), False
        return None, False

    sites: List[Dict[str, Any]] = []
    env_reads: List[Dict[str, Any]] = []

    def emit(fid: str, call: Any, caller: str, framework: str, client: str, method: Optional[str],
             url: Optional[str], status: str) -> None:
        key, kst, attrs = xr.http_key(method, url, status)
        if method is None:
            from analyzer.framework.imperative import route_join

            attrs["method"], attrs["method_status"] = "*", ff.UNRESOLVED
            if kst != ff.UNRESOLVED:
                kst, key = ff.PARTIAL, route_join("*", str(attrs.get("path") or "/"), False)
        loc = getattr(call, "loc", None)
        sites.append(xr.make_client_site(
            channel="http", framework=framework, language="ruby", file=fid, line=int(getattr(loc, "line", 0) or 0),
            col=getattr(loc, "col", None), caller=caller, client=client, key=key, key_status=kst, raw=url,
            attributes=attrs, rule=f"{ADAPTER}.{framework}", adapter=ADAPTER, inputs=_INPUTS))

    def scan(fid: str, caller: str, calls: Sequence[Any], binds: Sequence[Any], owner: str, context: str) -> None:
        def args_of(c: Any) -> Tuple[List[Optional[str]], Dict[str, str]]:
            h = getattr(c, "http", None) or {}
            return ([consts.resolve(a, owner) for a in h.get("args") or []],
                    {k: consts.resolve(v, owner) for k, v in dict(h.get("kw") or {}).items()})

        producers: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
        for b in binds or ():
            rn, m = str(getattr(b, "receiver_name", "") or ""), str(getattr(b, "method", "") or "")
            producers.setdefault((rn, m), []).append(
                (_const(getattr(b, "producer_receiver", None)), str(getattr(b, "producer_method", "") or "")))
        faraday_new = [c for c in calls if _const(getattr(c, "receiver", None)) == "Faraday"
                       and getattr(c, "method", None) == "new" and getattr(c, "receiver_kind", None) == "constant"]

        for c in calls:
            if getattr(c, "env", None) and "ENV" not in declared:
                # Phase 7: `ENV["X"]` / `ENV.fetch("X")`
                from analyzer.framework.config_reads import make_env_read

                env_reads.append(make_env_read(
                    language="ruby", file=fid, line=int(getattr(getattr(c, "loc", None), "line", 0) or 0),
                    name=str(c.env), reader="ENV", caller=caller, adapter=ADAPTER))
                continue
            name = str(getattr(c, "method", "") or "")
            kind = getattr(c, "receiver_kind", None)
            recv = _const(getattr(c, "receiver", None))
            args, kw = args_of(c)
            first = args[0] if args else None
            if kind == "constant" and recv not in declared:
                if recv in CONST_CLIENTS and name in VERBS:
                    url, st = _compose(None, first)
                    emit(fid, c, caller, CONST_CLIENTS[recv], f"{recv}.{name}", VERBS[name], url, st)
                elif recv == NET_HTTP and name in NET_HTTP_CALLS:
                    url, st = _compose(None, first)
                    emit(fid, c, caller, "net_http", f"{recv}.{name}", NET_HTTP_CALLS[name], url, st)
                elif recv == REST_CLIENT_REQUEST and name == "execute":
                    m = str(kw.get("method") or "").lstrip(":").upper()
                    url, st = _compose(None, kw.get("url"))
                    emit(fid, c, caller, "rest_client", f"{recv}.{name}", m if m in xr._HTTP_METHODS else None, url, st)
                continue
            if kind == "constant" and recv in httparty and name in VERBS:
                base, _ = httparty_base(recv)
                url, st = _compose(base, first)
                emit(fid, c, caller, "httparty", f"{recv}.{name}", VERBS[name], url, st)
                continue
            if name in VERBS and owner in httparty and (
                    (kind is None and context == "singleton" and getattr(c, "call_form", None) == "bare_call")
                    or (recv == "self.class" and context == "instance")
                    or (kind == "self" and context == "singleton")) and not getattr(c, "self_rebound", False):
                base, _ = httparty_base(owner)
                url, st = _compose(base, first)
                emit(fid, c, caller, "httparty", f"{owner}.{name}", VERBS[name], url, st)
                continue
            line = int(getattr(getattr(c, "loc", None), "line", 0) or 0)
            blk = next((b for b in start_blocks.get(fid, ()) if kind == "local" and b["param"] == recv
                        and int(b.get("start_line") or 0) <= line <= int(b.get("end_line") or 0)), None)
            if blk is not None and NET_HTTP not in declared and name in NET_HTTP_INSTANCE:
                # `Net::HTTP.start(host, port) { |http| http.get(path) }`: the block's instance
                host = consts.resolve(blk.get("host"), owner)
                base = None
                if host and DYN not in host and not host.startswith(":"):
                    base = host if "://" in host else ("https" if blk.get("ssl") else "http") + "://" + host
                    if blk.get("port") and "://" not in host:
                        base += f":{blk['port']}"
                url, st = _compose(base, first)
                emit(fid, c, caller, "net_http", f"{NET_HTTP}#{name}", NET_HTTP_INSTANCE[name], url, st)
                continue
            if kind == "local":
                made = set(producers.get((recv, name)) or ())
                if made == {("Faraday", "new")} and "Faraday" not in declared and name in VERBS:
                    base = None
                    if len(faraday_new) == 1:
                        fa, fk = args_of(faraday_new[0])
                        base = fk.get("url") or (fa[0] if fa else None)
                    url, st = _compose(base, first)
                    emit(fid, c, caller, "faraday", f"Faraday::Connection#{name}", VERBS[name], url, st)
                elif made and made <= {(NET_HTTP, "new"), (NET_HTTP, "start")} and NET_HTTP not in declared \
                        and name in NET_HTTP_INSTANCE:
                    url, st = _compose(None, first)
                    emit(fid, c, caller, "net_http", f"{NET_HTTP}#{name}", NET_HTTP_INSTANCE[name], url, st)

    for fid in sorted(parsed_files):
        pf = parsed_files[fid]
        if not getattr(pf, "ok", False):
            continue
        for m in getattr(pf, "methods", None) or ():
            fq = str(getattr(m, "fq_name", "") or "")
            if not fq:
                continue
            scan(fid, f"{fid}#{fq}", list(getattr(m, "calls", None) or ()), list(getattr(m, "receiver_binds", None) or ()),
                 _const(getattr(m, "owner", None)), str(getattr(m, "owner_context", "") or ""))
        scan(fid, make_symbol_id(fid, name="<file>"), list(getattr(pf, "calls", None) or ()),
             list(getattr(pf, "receiver_binds", None) or ()), "", "toplevel")
    return {"client_sites": sites, "config_reads": env_reads}
