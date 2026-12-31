# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/php/http_clients.py
"""PHP HTTP client sites (REMEDIATION_PLAN Phase 7, step 5) for the cross-runtime engine
(analyzer/framework/crossruntime.py).

Client proof = the class of the receiver as the PHP helper typed it (a parameter or property type, a
`new` in the same function, the class of a static call, the class a call chain starts on), when that class is
a client library's and the repository declares no class of that name:

  Guzzle        `$client->get($url)`, `post`, `put`, `patch`, `delete`, `head`, `options`, their `*Async`
                forms, `$client->request('GET', $url)` on GuzzleHttp\\Client / ClientInterface
  Laravel       `Http::get($url)` .. `Http::delete($url)`, also at the end of a chain that starts on the facade
                (`Http::withToken($t)->acceptJson()->post($url)`), and the same methods on an injected
                Illuminate\\Http\\Client\\Factory / PendingRequest
  Symfony       `$client->request('GET', $url)` on Symfony\\Contracts\\HttpClient\\HttpClientInterface

URL: the helper's reading of the argument (`arg_values`): a string literal, an interpolated string or a `.`
concatenation with `{?}` for each piece that is not a literal. A relative URL is relative to the client's
configured base (`base_uri`, `baseUrl(..)`): `{?}` + path, a PARTIAL key that never joins as exact.
More clients (2026-12-02): Guzzle's `base_uri` option (`$this->x = new Client(['base_uri' => '..'])`, or a
local, then relative paths on that property / local in the same class / function); PSR-7 request objects (a
`new Request('POST', '..')` of Guzzle PSR-7, Nyholm or Laminas, or `createRequest('POST', '..')` on a
PSR-17 factory: the request a PSR-18 `sendRequest` sends); curl (`curl_init('..')`, or `curl_init()` with a
`CURLOPT_URL` option, in a function with one handle; the method from `CURLOPT_CUSTOMREQUEST` / `CURLOPT_POST`).
A constant (Phase 7, 2026-12-02) is the helper's token `{const:<candidates>}`: the value of the first candidate
the repository declares once (class constants, namespace `const`, `define`), read the same way; anything else is
`{?}`.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

ADAPTER = "php.http_clients@1"
LANG = "php"
_INPUTS = ("phpextract.calls", "phpextract.arg_values", "phpextract.receiver_type")
GUZZLE = {"GuzzleHttp\\Client": "guzzle", "GuzzleHttp\\ClientInterface": "guzzle"}
LARAVEL = {"Illuminate\\Support\\Facades\\Http": "laravel_http", "Illuminate\\Http\\Client\\Factory": "laravel_http",
           "Illuminate\\Http\\Client\\PendingRequest": "laravel_http"}
SYMFONY = {"Symfony\\Contracts\\HttpClient\\HttpClientInterface": "symfony_http_client"}
VERB_CLIENTS = {**GUZZLE, **LARAVEL}
REQUEST_CLIENTS = {**GUZZLE, **SYMFONY}
VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "head": "HEAD",
         "options": "OPTIONS"}
_METHOD_LITERAL = re.compile(r"""^['"]([A-Za-z]+)['"]$""")
DYN = "{?}"


def _url(value: Optional[str]) -> Tuple[Optional[str], str]:
    from analyzer_store import framework_facts as ff

    if value is None:
        return None, ff.UNRESOLVED
    if "://" in value.split("?", 1)[0] and not value.startswith(DYN):
        return value, (ff.PARTIAL if DYN in value else ff.EXACT)
    if value.startswith(DYN):
        return value, ff.PARTIAL
    return DYN + "/" + value.lstrip("/"), ff.PARTIAL      # relative to the client's configured base


_TOKEN = re.compile(r"\{const:([^{}]*)\}")


def _constants(model: Any) -> Dict[str, Optional[str]]:
    out: Dict[str, Optional[str]] = {}
    seen: set = set()
    for rel in sorted(model.files):
        for k in getattr(model.files[rel], "string_consts", None) or ():
            name = str(k.get("name") or "").lstrip("\\")
            out[name] = None if name in seen else k.get("text")
            seen.add(name)
    return out


def _resolve(text: Optional[str], consts: Mapping[str, Optional[str]], depth: int = 0) -> Optional[str]:
    if text is None or "{const:" not in text:
        return text

    def one(m: "re.Match[str]") -> str:
        for cand in m.group(1).split(";"):
            if cand in consts:
                v = consts[cand]
                return (_resolve(v, consts, depth + 1) if depth < 8 else None) or DYN
        return DYN

    return _TOKEN.sub(one, text).replace("{const:", DYN + "{")


PSR7_REQUESTS = {"GuzzleHttp\\Psr7\\Request", "Nyholm\\Psr7\\Request", "Laminas\\Diactoros\\Request"}
_FACTORY = re.compile(r"(RequestFactoryInterface|Psr17Factory|HttpFactory|RequestFactory)$")


def php_http_clients(model: Any, ctx: Mapping[str, Any]) -> Dict[str, List[Any]]:
    from analyzer.framework import crossruntime as xr
    from analyzer.framework.imperative import route_join
    from analyzer_store import framework_facts as ff

    sites: List[Dict[str, Any]] = []
    env_reads: List[Dict[str, Any]] = []
    consts = _constants(model)
    # Guzzle base_uri: (owner class, property) and (caller, $local) -> value
    base_uris: Dict[Tuple[str, str], List[Optional[str]]] = {}
    for _rel in model.files:
        for b in getattr(model.files[_rel], "base_uris", None) or ():
            if str(b.get("class") or "").lstrip("\\") not in GUZZLE:
                continue
            t = str(b["target"])
            key = (str(b.get("caller") or ""), t) if t.startswith("$") else (str(b.get("owner") or ""), t)
            base_uris.setdefault(key, []).append(_resolve(b.get("value"), consts))

    def guzzle_base(c: Mapping[str, Any]) -> Optional[str]:
        r = str(c.get("receiver") or "")
        caller = str(c.get("caller") or "")
        if r.startswith("$this->"):
            key = (caller.split("::", 1)[0], r[len("$this->"):])
        elif r.startswith("$"):
            key = (caller, r)
        else:
            return None
        vals = sorted({v for v in base_uris.get(key) or () if v})
        return vals[0] if len(vals) == 1 and DYN not in vals[0] and "://" in vals[0] else None

    def site(rel: str, c: Mapping[str, Any], framework: str, client: str, method: Optional[str],
             value: Optional[str], rule: str) -> None:
        url, st = _url(value)
        key, kst, attrs = xr.http_key(method, url, st)
        if method is None:
            attrs["method"], attrs["method_status"] = "*", ff.UNRESOLVED
            if kst != ff.UNRESOLVED:
                kst, key = ff.PARTIAL, route_join("*", str(attrs.get("path") or "/"), False)
        caller = c.get("caller")
        sites.append(xr.make_client_site(
            channel="http", framework=framework, language=LANG, file=rel, line=c["line"],
            caller=f"{rel}#{caller}" if caller and caller in model.method_file else f"{rel}#<file>",
            client=client, key=key, key_status=kst, raw=url, attributes=attrs, rule=f"{ADAPTER}.{rule}",
            adapter=ADAPTER, inputs=_INPUTS))

    def literal_method(text: Optional[str]) -> Optional[str]:
        m = _METHOD_LITERAL.match(str(text or "").strip())
        return m.group(1).upper() if m and m.group(1).upper() in xr._HTTP_METHODS else None

    for rel in sorted(model.files):
        calls = model.files[rel].calls
        # ---- PSR-7 requests and PSR-17 factories
        for c in calls:
            values = [_resolve(v, consts) for v in c.get("arg_values") or []]
            args = list(c.get("args") or [])
            rt = str(c.get("receiver_type") or "").lstrip("\\")
            if c.get("name") == "__construct" and rt in PSR7_REQUESTS and rt not in model.type_files and len(values) >= 2:
                site(rel, c, "psr7", rt, literal_method(args[0] if args else None), values[1], "psr7_request")
            elif c.get("name") == "createRequest" and _FACTORY.search(rt) and rt not in model.type_files and len(values) >= 2:
                site(rel, c, "psr17", f"{rt}::createRequest", literal_method(args[0] if args else None), values[1],
                     "psr17_request")
        # ---- curl: one handle per function
        by_caller: Dict[Any, List[Mapping[str, Any]]] = {}
        for c in calls:
            if c.get("receiver_kind") == "function" and c.get("name") in ("curl_init", "curl_setopt",
                                                                          "curl_setopt_array"):
                by_caller.setdefault(c.get("caller"), []).append(c)
        for caller, cs in by_caller.items():
            inits = [c for c in cs if c["name"] == "curl_init"]
            if len(inits) != 1 or any(str(x).lstrip("\\") in model.functions for x in inits[0].get("candidates") or ()):
                continue
            init = inits[0]
            url = _resolve((init.get("arg_values") or [None])[0], consts) if init.get("arg_values") else None
            # 2026-12-03 (review): curl sends a GET only when no option says otherwise. POSTFIELDS implies POST,
            # PUT / UPLOAD a PUT, NOBODY a HEAD, CUSTOMREQUEST names the method; options given as an array
            # (curl_setopt_array) are read from its text. Before, only CUSTOMREQUEST and POST of curl_setopt
            # were read and everything else linked as a GET.
            method: Optional[str] = "GET"
            custom = False
            for o in cs:
                oa = list(o.get("args") or [])
                if o["name"] == "curl_setopt_array":
                    text = oa[1] if len(oa) >= 2 else ""
                    m_custom = re.search(r"CURLOPT_CUSTOMREQUEST\s*=>\s*(['\"])([A-Za-z]+)\1", text)
                    if "CURLOPT_CUSTOMREQUEST" in text:
                        method, custom = (m_custom.group(2).upper() if m_custom else None), True
                    elif not custom and re.search(r"CURLOPT_(POSTFIELDS|POST)\b", text):
                        method = "POST"
                    elif not custom and re.search(r"CURLOPT_(PUT|UPLOAD)\b", text):
                        method = "PUT"
                    elif not custom and "CURLOPT_NOBODY" in text:
                        method = "HEAD"
                    elif not custom and not text.strip().startswith("["):
                        method = None           # options held in a variable: not readable here
                    continue
                if o["name"] != "curl_setopt":
                    continue
                opt = oa[1].strip().lstrip("\\") if len(oa) >= 2 else ""
                on = len(oa) >= 3 and oa[2].strip().lower() in ("true", "1")
                if opt == "CURLOPT_URL" and len(o.get("arg_values") or []) >= 3:
                    url = _resolve(o["arg_values"][2], consts)
                elif opt == "CURLOPT_CUSTOMREQUEST":
                    method, custom = literal_method(oa[2] if len(oa) >= 3 else None), True
                elif custom:
                    continue
                elif opt == "CURLOPT_POSTFIELDS" or (opt == "CURLOPT_POST" and on):
                    method = "POST"
                elif opt in ("CURLOPT_PUT", "CURLOPT_UPLOAD") and on:
                    method = "PUT"
                elif opt == "CURLOPT_NOBODY" and on:
                    method = "HEAD"
            site(rel, init, "curl", "curl_init", method, url, "curl")

    def external(type_id: Optional[str]) -> Optional[str]:
        t = str(type_id or "").lstrip("\\")
        return t if t and t not in model.type_files else None

    for rel in sorted(model.files):
        for c in model.files[rel].calls:
            name = str(c.get("name") or "")
            if c.get("receiver_kind") == "function" and name in ("getenv", "env"):
                # Phase 7: a read of an environment variable with a literal name (`env()` is Laravel's helper);
                # a function of the repository with that name is not it
                from analyzer.framework.config_reads import make_env_read, valid_name

                vals = list(c.get("arg_values") or [])
                declared = any(str(x) in model.functions for x in (c.get("candidates") or ()))
                if not declared and vals and vals[0] is not None and DYN not in vals[0] and valid_name(vals[0]):
                    who = c.get("caller")
                    env_reads.append(make_env_read(
                        language=LANG, file=rel, line=c["line"], name=vals[0], reader=name,
                        caller=f"{rel}#{who}" if who and who in model.method_file else f"{rel}#<file>", adapter=ADAPTER))
                continue
            base = name[:-len("Async")] if name.endswith("Async") else name
            if base not in VERBS and base != "request":
                continue
            recv = external(c.get("receiver_type")) or external(c.get("chain_root"))
            values = [_resolve(v, consts) for v in c.get("arg_values") or []]
            args = list(c.get("args") or [])
            base_uri = guzzle_base(c) if (external(c.get("receiver_type")) in GUZZLE) else None
            if base_uri and values:
                i = 0 if base in VERBS else 1
                if len(values) > i and values[i] is not None and "://" not in values[i].split("?", 1)[0] \
                        and not values[i].startswith(DYN):
                    # 2026-12-03 (review): Guzzle resolves the URI against base_uri as RFC 3986 does (an absolute
                    # path replaces the base's path); concatenation made `/orders` under `http://h/api/` `/api/orders`
                    from urllib.parse import urljoin
                    values[i] = (urljoin(base_uri, values[i]) if DYN not in base_uri and DYN not in values[i]
                                 else base_uri.rstrip("/") + "/" + values[i].lstrip("/"))
            method: Optional[str]
            if base in VERBS and recv in VERB_CLIENTS:
                framework, method, value = VERB_CLIENTS[recv], VERBS[base], (values[0] if values else None)
            elif base == "request" and recv in REQUEST_CLIENTS:
                m = _METHOD_LITERAL.match(args[0].strip()) if args else None
                method = m.group(1).upper() if m and m.group(1).upper() in xr._HTTP_METHODS else None
                framework, value = REQUEST_CLIENTS[recv], (values[1] if len(values) > 1 else None)
            else:
                continue
            url, st = _url(value)
            key, kst, attrs = xr.http_key(method, url, st)
            if method is None:
                # an unknown method is not a GET: say so, and do not let the key join as exact
                attrs["method"], attrs["method_status"] = "*", ff.UNRESOLVED
                if kst != ff.UNRESOLVED:
                    kst, key = ff.PARTIAL, route_join("*", str(attrs.get("path") or "/"), False)
            caller = c.get("caller")
            sites.append(xr.make_client_site(
                channel="http", framework=framework, language=LANG, file=rel, line=c["line"],
                caller=f"{rel}#{caller}" if caller and caller in model.method_file else f"{rel}#<file>",
                client=f"{recv}::{name}", key=key, key_status=kst, raw=url, attributes=attrs,
                rule=f"{ADAPTER}.{framework}", adapter=ADAPTER, inputs=_INPUTS))
    return {"client_sites": sites, "config_reads": env_reads}
