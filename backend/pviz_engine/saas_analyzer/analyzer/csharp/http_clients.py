# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/csharp/http_clients.py
"""C# HTTP client sites (REMEDIATION_PLAN Phase 7, step 5) for the cross-runtime engine
(analyzer/framework/crossruntime.py).

Client proof = the symbol Roslyn bound the call to, outside the repository:

  HttpClient            `client.GetAsync(url)`, `GetStringAsync`, `GetStreamAsync`, `GetByteArrayAsync`,
                        `PostAsync`, `PutAsync`, `PatchAsync`, `DeleteAsync` (System.Net.Http.HttpClient)
  System.Net.Http.Json  `GetFromJsonAsync`, `PostAsJsonAsync`, `PutAsJsonAsync`, `PatchAsJsonAsync`,
                        `DeleteFromJsonAsync` (HttpClientJsonExtensions)
  HttpRequestMessage    `new HttpRequestMessage(HttpMethod.Post, url)`: the request a `SendAsync` carries

and, for Refit (a package the analysis does not have, so its attributes are names as written), an interface
method with `[Get("/path")]` .. `[Options("/path")]` in a file with `using Refit;`. The same way (2026-12-02):
RestSharp `new RestRequest(resource[, Method.X])` in a file with `using RestSharp;` (the resource is relative to
the RestClient's base: an absolute one, or `new RestClient("<base>")` of the same file when that is the only one);
Flurl `"<url>".AppendPathSegment(..).GetJsonAsync()` .. in a file with `using Flurl.Http;`.

Base address (2026-12-02): a relative URL on an HttpClient joins when its base is written in the repository:
`<client>.BaseAddress = new Uri("..")` / `new HttpClient { BaseAddress = .. }` assigned to the same field in the
same class, or `services.AddHttpClient<T>(c => c.BaseAddress = ..)` for the typed client T.

A call the helper could not bind (no semantic model, a missing reference) is not a client site.

URL: the helper's reading of the argument (`arg_values`): a string constant, an interpolated string or a
concatenation with `{?}` for each piece that is not a constant, `new Uri(<that>)`. A relative URL is relative
to the client's `BaseAddress`, which is configuration: `{?}` + path, a PARTIAL key that never joins as exact.
The same for a Refit method: its host is given where the client is created.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

ADAPTER = "csharp.http_clients@1"
LANG = "csharp"
_INPUTS = ("csharpextract.calls", "csharpextract.arg_values", "roslyn.symbol")
HTTP_CLIENT = "System.Net.Http.HttpClient"
JSON_EXT = "System.Net.Http.Json.HttpClientJsonExtensions"
REQUEST_CTOR = "System.Net.Http.HttpRequestMessage.<init>"
ENV_READ = "System.Environment.GetEnvironmentVariable"
METHODS = {
    f"{HTTP_CLIENT}.GetAsync": "GET", f"{HTTP_CLIENT}.GetStringAsync": "GET", f"{HTTP_CLIENT}.GetStreamAsync": "GET",
    f"{HTTP_CLIENT}.GetByteArrayAsync": "GET", f"{HTTP_CLIENT}.PostAsync": "POST", f"{HTTP_CLIENT}.PutAsync": "PUT",
    f"{HTTP_CLIENT}.PatchAsync": "PATCH", f"{HTTP_CLIENT}.DeleteAsync": "DELETE",
    f"{JSON_EXT}.GetFromJsonAsync": "GET", f"{JSON_EXT}.GetFromJsonAsAsyncEnumerable": "GET",
    f"{JSON_EXT}.PostAsJsonAsync": "POST", f"{JSON_EXT}.PutAsJsonAsync": "PUT", f"{JSON_EXT}.PatchAsJsonAsync": "PATCH",
    f"{JSON_EXT}.DeleteFromJsonAsync": "DELETE",
}
REFIT_VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE", "Head": "HEAD",
               "Options": "OPTIONS"}
_HTTP_METHOD = re.compile(r"^(?:[\w.]+\.)?HttpMethod\.(Get|Post|Put|Patch|Delete|Head|Options)$")
_NEW_METHOD = re.compile(r'^new\s+(?:[\w.]+\.)?HttpMethod\s*\(\s*"([A-Za-z]+)"\s*\)$')
_STRING = re.compile(r'^@?"((?:[^"\\]|\\.)*)"$')
DYN = "{?}"


def _url(value: Optional[str]) -> Tuple[Optional[str], str]:
    from analyzer_store import framework_facts as ff

    if value is None:
        return None, ff.UNRESOLVED
    if "://" in value.split("?", 1)[0] and not value.startswith(DYN):
        return value, (ff.PARTIAL if DYN in value else ff.EXACT)
    if value.startswith(DYN):
        return value, ff.PARTIAL
    # relative to HttpClient.BaseAddress / the Refit host: not written at the call
    return DYN + "/" + value.lstrip("/"), ff.PARTIAL


_REST_METHOD = re.compile(r"^(?:[\w.]+\.)?Method\.(Get|Post|Put|Patch|Delete|Head|Options)$")
FLURL_VERBS = {"GetAsync": "GET", "GetJsonAsync": "GET", "GetStringAsync": "GET", "GetStreamAsync": "GET",
               "GetBytesAsync": "GET", "PostAsync": "POST", "PostJsonAsync": "POST", "PostUrlEncodedAsync": "POST",
               "PostStringAsync": "POST", "PutAsync": "PUT", "PutJsonAsync": "PUT", "PatchAsync": "PATCH",
               "PatchJsonAsync": "PATCH", "DeleteAsync": "DELETE"}


def csharp_http_clients(model: Any, ctx: Mapping[str, Any]) -> Dict[str, List[Any]]:
    from analyzer.framework import crossruntime as xr
    from analyzer.framework.imperative import route_join
    from analyzer_store import framework_facts as ff

    sites: List[Dict[str, Any]] = []
    env_reads: List[Dict[str, Any]] = []

    def caller_symbol(rel: str, caller: Optional[str]) -> str:
        return f"{rel}#{caller}" if caller and caller in model.method_file else f"{rel}#<file>"

    def _enclosing(rel_: str, line: int) -> Optional[Tuple[str, bool]]:
        """(method id, is a constructor) of the method whose lines hold `line`; None outside every method."""
        best = None
        for m in model.files[rel_].methods:
            lo, hi = int(m.get("line") or 0), int(m.get("end_line") or 0)
            if lo <= line <= hi and (best is None or lo >= best[0]):
                best = (lo, m)
        if best is None:
            return None
        m = best[1]
        owner_name = str(m.get("owner") or "").rsplit(".", 1)[-1]
        return str(m["id"]), (m.get("kind") == "constructor" or m.get("name") in (owner_name, ".ctor"))

    # base addresses: (owner type, client expression) -> (value, where it is set); typed clients: type -> value
    bases: Dict[Tuple[Optional[str], str], List[Tuple[Optional[str], Optional[Tuple[str, bool]]]]] = {}
    typed: Dict[str, List[Optional[str]]] = {}
    for _rel in model.files:
        for b in getattr(model.files[_rel], "base_addresses", None) or ():
            if b.get("typed_client"):
                t = str(b["typed_client"])
                typed.setdefault(t, []).append(b.get("value"))
                typed.setdefault(t.rsplit(".", 1)[-1], []).append(b.get("value"))
            else:
                bases.setdefault((b.get("owner"), str(b["target"])), []).append(
                    (b.get("value"), _enclosing(_rel, int(b.get("line") or 0))))
    method_owner = {m["id"]: m.get("owner") for f_ in model.files.values() for m in f_.methods}

    def base_of(caller: Optional[str], receiver: Optional[str]) -> Optional[str]:
        owner = method_owner.get(caller or "")
        if owner is None:
            return None
        r = str(receiver or "")
        r = r[5:] if r.startswith("this.") else r
        # 2026-12-03 (review): a base address set in ANOTHER method is this client's only when that method is a
        # constructor (a field set up there) or the assignment is outside any method (a field initializer). Keyed by
        # the expression text alone, `client.BaseAddress = ..` on a local of one method gave its base to a parameter
        # named `client` of another.
        vals = [v for v, where in bases.get((owner, r)) or () if where is None or where[0] == caller or where[1]]
        if not vals:
            vals = typed.get(owner) or typed.get(owner.rsplit(".", 1)[-1])
        vals = sorted(set(v for v in vals or () if v))
        return vals[0] if len(vals) == 1 and DYN not in vals[0] and "://" in vals[0] else None

    def emit(rel: str, line: int, caller: str, framework: str, client: str, method: Optional[str],
             value: Optional[str], rule: str, base: Optional[str] = None, rfc: bool = False) -> None:
        if value is not None and base and "://" not in value.split("?", 1)[0] and not value.startswith(DYN):
            if rfc and DYN not in value:
                # HttpClient resolves the request URI against BaseAddress as RFC 3986 does: `/orders` replaces the
                # base's path, and without a trailing slash the base's last segment is dropped (2026-12-03, review:
                # plain concatenation made `http://h/api/` + `/orders` the route `/api/orders`)
                from urllib.parse import urljoin
                value = urljoin(base, value)
            else:
                value = base.rstrip("/") + "/" + value.lstrip("/")
        url, st = _url(value)
        key, kst, attrs = xr.http_key(method, url, st)
        if method is None:
            # an unknown method is not a GET: say so, and do not let the key join as exact
            attrs["method"], attrs["method_status"] = "*", ff.UNRESOLVED
            if kst != ff.UNRESOLVED:
                kst, key = ff.PARTIAL, route_join("*", str(attrs.get("path") or "/"), False)
        sites.append(xr.make_client_site(
            channel="http", framework=framework, language=LANG, file=rel, line=line, caller=caller, client=client,
            key=key, key_status=kst, raw=url, attributes=attrs, rule=f"{ADAPTER}.{rule}", adapter=ADAPTER,
            inputs=_INPUTS))

    for rel in sorted(model.files):
        f = model.files[rel]
        for c in f.calls:
            ext = c.get("external") or ""
            values = list(c.get("arg_values") or [])
            args = list(c.get("args") or [])
            if ext == ENV_READ:
                # Phase 7: a read of an environment variable with a constant name
                from analyzer.framework.config_reads import make_env_read, valid_name

                if values and values[0] is not None and DYN not in values[0] and valid_name(values[0]):
                    env_reads.append(make_env_read(language=LANG, file=rel, line=c["line"], name=values[0], reader=ext,
                                                   caller=caller_symbol(rel, c["caller"]), adapter=ADAPTER))
                continue
            if ext in METHODS:
                emit(rel, c["line"], caller_symbol(rel, c["caller"]), "dotnet_http", ext, METHODS[ext],
                     values[0] if values else None, "http_client", base=base_of(c.get("caller"), c.get("receiver")),
                     rfc=True)
            elif ext == REQUEST_CTOR and len(args) >= 2:
                m = _HTTP_METHOD.match(args[0].strip())
                n = _NEW_METHOD.match(args[0].strip())
                method = m.group(1).upper() if m else (n.group(1).upper() if n else None)
                emit(rel, c["line"], caller_symbol(rel, c["caller"]), "dotnet_http", "System.Net.Http.HttpRequestMessage",
                     method, values[1] if len(values) > 1 else None, "request_message")
        usings = {str(i.get("name") or "") for i in f.imports}
        # ---- RestSharp: new RestRequest(resource[, Method.X]); the base: an absolute resource, or the file's one
        # `new RestClient("<base>")`
        if "RestSharp" in usings:
            clients = [c for c in f.calls if c.get("receiver_kind") == "new" and str(c["name"]).split(".")[-1] == "RestClient"]
            rbase = None
            if len(clients) == 1 and (clients[0].get("arg_values") or [None])[0]:
                rbase = clients[0]["arg_values"][0]
            for c in f.calls:
                if c.get("receiver_kind") != "new" or str(c["name"]).split(".")[-1] != "RestRequest":
                    continue
                values, args = list(c.get("arg_values") or []), list(c.get("args") or [])
                m = _REST_METHOD.match(args[1].strip()) if len(args) >= 2 else None
                # 2026-12-03 (review): a request built without a method is a GET only when the same method sends
                # nothing through a verb-specific call (`client.PostAsync(r)`, `ExecutePutAsync`); otherwise its
                # method is not stated here (it linked to the GET handler)
                senders = {str(o.get("name") or "").split(".")[-1] for o in f.calls if o.get("caller") == c.get("caller")}
                other_verb = any(s.replace("Execute", "").replace("Async", "") in ("Post", "Put", "Delete", "Patch",
                                                                                   "Head", "Options") for s in senders)
                method = m.group(1).upper() if m else ("GET" if len(args) <= 1 and not other_verb else None)
                emit(rel, c["line"], caller_symbol(rel, c["caller"]), "restsharp", "RestSharp.RestRequest", method,
                     values[0] if values else None, "restsharp",
                     base=rbase if rbase and DYN not in rbase and "://" in rbase else None)
        # ---- Flurl: "<url>".AppendPathSegment(..).<Verb>Async()
        if "Flurl.Http" in usings or "Flurl" in usings:
            for c in f.calls:
                if c.get("name") in FLURL_VERBS and c.get("receiver_url"):
                    emit(rel, c["line"], caller_symbol(rel, c["caller"]), "flurl", f"Flurl.Http.{c['name']}",
                         FLURL_VERBS[c["name"]], c["receiver_url"], "flurl")
        # ---- Refit: [Get("/path")] on an interface method, `using Refit;`
        if "Refit" not in usings:
            continue
        interfaces = {t["id"] for t in f.types if t["kind"] == "interface"}
        for md in f.methods:
            if md.get("owner") not in interfaces:
                continue
            for a in md.get("attributes") or ():
                name = str(a.get("name") or "").rsplit(".", 1)[-1]
                name = name[:-len("Attribute")] if name.endswith("Attribute") and name != "Attribute" else name
                if name not in REFIT_VERBS:
                    continue
                first = (a.get("args") or [None])[0]
                lit = _STRING.match(first.strip()) if isinstance(first, str) else None
                emit(rel, int(a.get("line") or md.get("line") or 0), caller_symbol(rel, md["id"]), "refit",
                     f"Refit.{name}Attribute", REFIT_VERBS[name], lit.group(1) if lit else None, "refit")
    return {"client_sites": sites, "config_reads": env_reads}
