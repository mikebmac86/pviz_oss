# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/jvm_crossruntime.py
"""
JVM HTTP client sites (REMEDIATION_PLAN Phase 7, step 5) for the cross-runtime
engine (analyzer/framework/crossruntime.py).

Client proof = the TYPE of the receiver, by the language's own scoping (an
import of the client type, never a same-named type of the repository), or the
fully qualified identity of an annotation:

  Spring RestTemplate / RestOperations   `rest.getForObject(url, ..)`, `postForEntity`, `put`,
        `delete`, `patchForObject`, `headForHeaders`, `optionsForAllow`, `exchange(url, HttpMethod.X, ..)`
  Spring WebClient / RestClient          `web.get().uri(url)`, `web.method(HttpMethod.X).uri(url)`
  OkHttp                                 `new Request.Builder().url(url)[.post(body)].build()`
  java.net.http                          `HttpRequest.newBuilder().uri(URI.create(url))[.POST(..)].build()`,
        `HttpRequest.newBuilder(URI.create(url))`
  Retrofit                               `@GET("path")` .. `@HTTP(method = "X", path = "p")` on an interface method
  OpenFeign                              `@FeignClient(url = .., path = ..)` interface + Spring mapping annotations,
        `@RequestLine("GET /path")`
  Ktor client (Kotlin)                   `client.get(url)`, `post`, `put`, `delete`, `patch`, `head`, `options`,
        `client.request(url) { method = .. }` (method unknown) on an `io.ktor.client.HttpClient`

Kotlin has no receiver types in its call graph: the receiver is typed by its nearest visible binding (a
parameter, a property or primary-constructor property, a local `val`), declared or initialized by a constructor
call, as the Kotlin helper records it (`receiver_decl_type`); a name without a visible binding is a type when
an import names it.

URL: a string literal, a concatenation of literals and constants (javaparser folds it; any other operand
is `{?}`), `URI.create(<that>)`. A `{name}` URI-template variable is a path parameter.

Base: a path given to a client INSTANCE (`web.get().uri("/orders")`, a Retrofit or Feign method) is relative
to a base URL the instance was built with. The base is known only when the instance is a final field or an
unreassigned local initialized right there with a literal (`WebClient.create("http://..")`,
`WebClient.builder().baseUrl("http://..").build()`, `@FeignClient(url = "http://..")`). Otherwise the URL
is `{?}` + path: a PARTIAL key, which never joins as exact (the routes it could reach are listed as
candidates by the engine).

Method: the verb of the call, or of the builder chain the URL is part of. A chain that does not end in
`build()` in the same expression can be continued elsewhere, so a verb it does not show is unknown
(`*`, PARTIAL), never GET.

The caller symbol is the Java call graph's own (`<file>#<owner>.<member>`); for an annotated interface
method it is that method (its callers are in the call graph).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "jvm.crossruntime@1"
_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "head": "HEAD",
          "options": "OPTIONS"}
_SPRING_WEB = "org.springframework.web.client"
REST_TEMPLATE_TYPES = {f"{_SPRING_WEB}.RestTemplate", f"{_SPRING_WEB}.RestOperations",
                       "org.springframework.boot.test.web.client.TestRestTemplate"}
REST_TEMPLATE_METHODS: Dict[str, Optional[str]] = {
    "getForObject": "GET", "getForEntity": "GET", "headForHeaders": "HEAD", "postForObject": "POST",
    "postForEntity": "POST", "postForLocation": "POST", "put": "PUT", "patchForObject": "PATCH", "delete": "DELETE",
    "optionsForAllow": "OPTIONS", "exchange": None, "execute": None}
KTOR_CLIENT = "io.ktor.client.HttpClient"
WEB_CLIENT_TYPES = {"org.springframework.web.reactive.function.client.WebClient": "spring_webflux",
                    f"{_SPRING_WEB}.RestClient": "spring_web"}
OKHTTP_BUILDER = "okhttp3.Request.Builder"
JDK_REQUEST = "java.net.http.HttpRequest"
RETROFIT_PKG = "retrofit2.http"
RETROFIT_VERBS = {f"{RETROFIT_PKG}.{v}": v for v in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")}
RETROFIT_HTTP = f"{RETROFIT_PKG}.HTTP"
FEIGN_CLIENT = "org.springframework.cloud.openfeign.FeignClient"
# 2026-12-02: Spring 6 HTTP interface clients, Apache HttpClient 4 / 5 request objects, RestTemplateBuilder.rootUri
_EXCHANGE = "org.springframework.web.service.annotation"
HTTP_EXCHANGE = f"{_EXCHANGE}.HttpExchange"
EXCHANGE_VERBS = {f"{_EXCHANGE}.{v.title()}Exchange": v for v in ("GET", "POST", "PUT", "PATCH", "DELETE")}
APACHE_REQUESTS = {f"{pkg}.Http{v.title()}": v for pkg in ("org.apache.http.client.methods",
                                                          "org.apache.hc.client5.http.classic.methods")
                   for v in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")}
REST_TEMPLATE_BUILDER = "org.springframework.boot.web.client.RestTemplateBuilder"
FEIGN_REQUEST_LINE = "feign.RequestLine"
_SPRING_ANN = "org.springframework.web.bind.annotation"
SPRING_MAPPINGS = {f"{_SPRING_ANN}.GetMapping": "GET", f"{_SPRING_ANN}.PostMapping": "POST",
                   f"{_SPRING_ANN}.PutMapping": "PUT", f"{_SPRING_ANN}.DeleteMapping": "DELETE",
                   f"{_SPRING_ANN}.PatchMapping": "PATCH", f"{_SPRING_ANN}.RequestMapping": None}
# 2026-12-02: Spring Kafka / AMQP (analyzer/framework/queues.py)
KAFKA_LISTENER = "org.springframework.kafka.annotation.KafkaListener"
RABBIT_LISTENER = "org.springframework.amqp.rabbit.annotation.RabbitListener"
KAFKA_TEMPLATES = {"org.springframework.kafka.core.KafkaTemplate", "org.springframework.kafka.core.KafkaOperations"}
RABBIT_TEMPLATES = {"org.springframework.amqp.rabbit.core.RabbitTemplate",
                    "org.springframework.amqp.core.AmqpTemplate", "org.springframework.amqp.rabbit.core.RabbitOperations"}
KNOWN_ANNOTATIONS = set(RETROFIT_VERBS) | {RETROFIT_HTTP, FEIGN_CLIENT, FEIGN_REQUEST_LINE} | set(SPRING_MAPPINGS) \
    | {HTTP_EXCHANGE} | set(EXCHANGE_VERBS) | {KAFKA_LISTENER, RABBIT_LISTENER}
DYN = "{?}"

Pos = Tuple[int, int]


# ------------------------------------------------------------------------------------------- URLs
def url_of(arg: Optional[Mapping[str, Any]]) -> Tuple[Optional[str], str]:
    """(text with `{?}` for the unknown pieces, EXACT | PARTIAL | UNRESOLVED) of a URL argument."""
    if not isinstance(arg, Mapping):
        return None, ff.UNRESOLVED
    kind = arg.get("kind")
    if kind == "string" and arg.get("value") is not None:
        return str(arg["value"]), (ff.PARTIAL if arg.get("truncated") or arg.get("partial") else ff.EXACT)
    if kind in ("concat", "template") and arg.get("value") is not None:
        v = str(arg["value"])
        return v, (ff.PARTIAL if arg.get("partial") or DYN in v else ff.EXACT)
    if kind == "name" and arg.get("const_value") is not None:
        return str(arg["const_value"]), ff.EXACT
    if kind == "const_ref" and arg.get("value") is not None:
        return str(arg["value"]), ff.EXACT
    if kind == "call" and arg.get("name") == "create" and str(arg.get("scope") or "") in ("URI", "java.net.URI"):
        inner = [a for a in arg.get("args") or () if isinstance(a, Mapping)]
        return url_of(inner[0]) if inner else (None, ff.UNRESOLVED)
    return None, ff.UNRESOLVED


def _absolute(url: str) -> bool:
    return "://" in url.split("?", 1)[0] and not url.startswith(DYN)


def compose(base: Optional[str], base_status: str, path: Optional[str], path_status: str) -> Tuple[Optional[str], str]:
    """The URL of a path given to a client instance: `base` None = the instance's base is not known."""
    if path is None or path_status == ff.UNRESOLVED:
        return None, ff.UNRESOLVED
    if _absolute(path):
        return path, path_status
    if base is None or base_status == ff.UNRESOLVED or "${" in base or "#{" in base:
        return DYN + "/" + path.lstrip("/"), ff.PARTIAL
    st = ff.EXACT if base_status == ff.EXACT and path_status == ff.EXACT else ff.PARTIAL
    return base.rstrip("/") + "/" + path.lstrip("/"), st


def http_method_arg(arg: Optional[Mapping[str, Any]]) -> Optional[str]:
    """`HttpMethod.GET` (Spring / Ktor), a string literal -> the method; else None."""
    if not isinstance(arg, Mapping):
        return None
    if arg.get("kind") == "field_access" and str(arg.get("scope") or "").rsplit(".", 1)[-1] == "HttpMethod":
        m = str(arg.get("name") or "").upper()
        return m if m in xr._HTTP_METHODS else None
    if arg.get("kind") == "string" and str(arg.get("value") or "").upper() in xr._HTTP_METHODS:
        return str(arg["value"]).upper()
    return None


class _Sink:
    def __init__(self, language: str, inputs: Sequence[str]) -> None:
        self.language, self.inputs = language, tuple(inputs)
        self.rows: List[Dict[str, Any]] = []
        self.env: List[Dict[str, Any]] = []
        self.regs: List[Dict[str, Any]] = []   # 2026-12-02: queue consumers (@KafkaListener, @RabbitListener)

    def queue(self, *, file: str, line: int, col: Optional[int], caller: str, framework: str, broker: str,
              client: str, topic: Optional[str], status: str, rule: str, exchange: Optional[str] = None) -> None:
        """2026-12-02: a message producer (analyzer/framework/queues.py). A RabbitMQ send to a named exchange is
        PARTIAL: the queues it reaches depend on bindings."""
        from analyzer.framework.queues import queue_key

        if exchange not in (None, ""):
            raw = f"{exchange}/{topic if topic is not None else '{?}'}"
            key, kst, attrs = f"queue:amqp-exchange:{raw}", ff.PARTIAL, {"exchange": exchange}
        else:
            key, kst = queue_key(broker, topic, status)
            raw, attrs = topic, {}
        self.rows.append(xr.make_client_site(
            channel="queue", framework=framework, language=self.language, file=file, line=line, col=col,
            caller=caller, client=client, key=key, key_status=kst, raw=raw, attributes=attrs,
            rule=f"{ADAPTER}.{rule}", adapter=ADAPTER, inputs=self.inputs))

    def env_read(self, *, file: str, line: int, caller: str, arg: Optional[Mapping[str, Any]]) -> None:
        """`System.getenv("X")` with a literal (or constant) name."""
        from analyzer.framework.config_reads import make_env_read, valid_name

        name, st = url_of(arg)
        if st == ff.EXACT and valid_name(name):
            self.env.append(make_env_read(language=self.language, file=file, line=line, name=str(name),
                                          reader="java.lang.System.getenv", caller=caller, adapter=ADAPTER))

    def http(self, *, file: str, line: int, col: Optional[int], caller: str, framework: str, client: str,
             method: Optional[str], method_known: bool, url: Optional[str], status: str, rule: str) -> None:
        key, kst, attrs = xr.http_key(method if method_known else None, url, status)
        if not method_known:
            # an unknown method is not a GET: say so, and do not let the key join as exact
            attrs["method"], attrs["method_status"] = "*", ff.UNRESOLVED
            if kst == ff.EXACT:
                kst = ff.PARTIAL
            if key and kst != ff.UNRESOLVED:
                from analyzer.framework.imperative import route_join

                key = route_join("*", str(attrs.get("path") or "/"), False)
        self.rows.append(xr.make_client_site(
            channel="http", framework=framework, language=self.language, file=file, line=line, col=col,
            caller=caller, client=client, key=key, key_status=kst, raw=url, attributes=attrs,
            rule=f"{ADAPTER}.{rule}", adapter=ADAPTER, inputs=self.inputs))


# ------------------------------------------------------------------------------------------- calls
class _Call:
    """One call of a file, normalized over the Java and Kotlin parsers."""
    __slots__ = ("file", "pos", "name", "args", "caller", "recv_type", "static_type", "prev", "binding", "nargs")

    def __init__(self, *, file: str, pos: Pos, name: str, args: List[Mapping[str, Any]], caller: str,
                 recv_type: Optional[str] = None, static_type: Optional[str] = None, prev: Optional[Pos] = None,
                 binding: Optional[Pos] = None, nargs: Optional[int] = None) -> None:
        self.file, self.pos, self.name, self.args, self.caller = file, pos, name, args, caller
        self.recv_type = recv_type        # external fq type of the receiver VALUE (a variable, `new T()`)
        self.static_type = static_type    # external fq type the call is made ON (`T.m(..)`)
        self.prev = prev                  # pos of the call that is this call's receiver (`a().b()`)
        self.binding = binding            # pos of the call that initialized the receiver variable
        self.nargs = len(args) if nargs is None else nargs

    def arg(self, i: int) -> Optional[Mapping[str, Any]]:
        return next((a for a in self.args if int(a.get("index") or 0) == i), None)


class _File:
    def __init__(self, calls: Sequence[_Call]) -> None:
        self.calls = sorted(calls, key=lambda c: c.pos)
        self.by_pos: Dict[Pos, _Call] = {c.pos: c for c in self.calls}
        self.next: Dict[Pos, List[_Call]] = {}
        for c in self.calls:
            if c.prev is not None:
                self.next.setdefault(c.prev, []).append(c)

    def back(self, c: _Call) -> List[_Call]:
        """The calls this call is chained on, nearest first."""
        out: List[_Call] = []
        seen = {c.pos}
        cur = c
        while cur.prev is not None and cur.prev in self.by_pos and cur.prev not in seen:
            cur = self.by_pos[cur.prev]
            seen.add(cur.pos)
            out.append(cur)
        return out

    def forward(self, c: _Call) -> List[_Call]:
        """The calls chained on this call, nearest first (a single continuation only)."""
        out: List[_Call] = []
        seen = {c.pos}
        cur = c
        while len(self.next.get(cur.pos) or ()) == 1:
            cur = self.next[cur.pos][0]
            if cur.pos in seen:
                break
            seen.add(cur.pos)
            out.append(cur)
        return out

    def root(self, c: _Call) -> _Call:
        b = self.back(c)
        return b[-1] if b else c


def _base_of(f: _File, binding: Optional[Pos], builder_types: Mapping[str, Any]) -> Tuple[Optional[str], str]:
    """Base URL of a client instance initialized by the call at `binding`:
    `T.create("<lit>")` or `T.builder().baseUrl("<lit>")..build()`."""
    if binding is None or binding not in f.by_pos:
        return None, ff.UNRESOLVED
    c = f.by_pos[binding]
    if c.name == "create" and c.static_type in builder_types:
        if c.nargs == 0:
            return None, ff.UNRESOLVED
        return url_of(c.arg(0))
    if c.name == "build":
        chain = f.back(c)
        if chain and chain[-1].static_type in builder_types and chain[-1].name == "builder":
            for b in chain:
                if b.name in ("baseUrl", "rootUri"):
                    return url_of(b.arg(0))
    return None, ff.UNRESOLVED


def scan_calls(files: Mapping[str, Sequence[_Call]], sink: _Sink) -> None:
    template_exchange_set = any(c.name == "setExchange" for rel in files for c in files[rel])
    for rel in sorted(files):
        f = _File(files[rel])
        for c in f.calls:
            # `val web = WebClient.create("..")` / `var web = WebClient.builder()..build()`: no type is written;
            # the factory called ON the client type gives it
            if c.recv_type is None and c.binding in f.by_pos:
                b = f.by_pos[c.binding]
                made_on = f.root(b).static_type
                if made_on in WEB_CLIENT_TYPES and b.name in ("create", "build"):
                    c.recv_type = made_on
        for c in f.calls:
            # ---- 2026-12-02: Spring Kafka / AMQP producers
            if c.recv_type in KAFKA_TEMPLATES and c.name == "send":
                t, st = url_of(c.arg(0))
                sink.queue(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="spring_kafka",
                           broker="kafka", client=f"{c.recv_type}#send", topic=t, status=st, rule="kafka_template")
                continue
            if c.recv_type in RABBIT_TEMPLATES and c.name in ("convertAndSend", "send"):
                n = c.nargs if c.nargs is not None else len(c.args)
                if n >= 3:
                    ex, exst = url_of(c.arg(0))
                    rk, rkst = url_of(c.arg(1))
                    sink.queue(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="spring_amqp",
                               broker="amqp", client=f"{c.recv_type}#{c.name}", topic=rk, status=rkst,
                               rule="rabbit_template", exchange=ex if exst == ff.EXACT else "{?}")
                elif n == 2:
                    # 2026-12-03 (review): `convertAndSend(routingKey, message)` goes to the template's exchange: the
                    # default one unless the repository configures an exchange on a template (`setExchange(..)`);
                    # then the queue it reaches is not stated by this call
                    rk, rkst = url_of(c.arg(0))
                    sink.queue(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="spring_amqp",
                               broker="amqp", client=f"{c.recv_type}#{c.name}", topic=rk, status=rkst,
                               rule="rabbit_template", exchange="{?}" if template_exchange_set else None)
                continue
            # ---- RestTemplate
            if c.recv_type in REST_TEMPLATE_TYPES and c.name in REST_TEMPLATE_METHODS:
                method = REST_TEMPLATE_METHODS[c.name]
                known = True
                if method is None:
                    method = http_method_arg(c.arg(1))
                    known = method is not None
                url, st = url_of(c.arg(0))
                base, bst = _base_of(f, c.binding, {})
                if base is None:
                    base, bst = _rest_template_root(f, c.binding)
                url, st = compose(base, bst, url, st)
                sink.http(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="spring_web",
                          client=f"{c.recv_type}#{c.name}", method=method, method_known=known, url=url, status=st,
                          rule="rest_template")
                continue
            # ---- Apache HttpClient 4 / 5: `new HttpGet(url)` (the request object names the method)
            if c.name in ("<init>",) or (c.static_type or "").endswith(".<init>"):
                t = (c.static_type or "")[:-len(".<init>")] if (c.static_type or "").endswith(".<init>") else None
                if t in APACHE_REQUESTS and c.nargs >= 1:
                    url, st = url_of(c.arg(0))
                    sink.http(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="apache_httpclient",
                              client=f"{t}#<init>", method=APACHE_REQUESTS[t], method_known=True, url=url, status=st,
                              rule="apache_httpclient")
                    continue
            # ---- Ktor client: <client>.<verb>(url) | <client>.request(url) { .. }
            if c.recv_type == KTOR_CLIENT and (c.name in _VERBS or c.name == "request"):
                first = c.arg(0)
                if first is not None and first.get("kind") == "lambda":
                    first = None      # `client.get { url(..) }`: the request is built in the block
                url, st = url_of(first)
                sink.http(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="ktor_client",
                          client=f"{KTOR_CLIENT}#{c.name}", method=_VERBS.get(c.name), method_known=c.name in _VERBS,
                          url=url, status=st, rule="ktor_client")
                continue
            # ---- WebClient / RestClient: <client>.<verb>().uri(url)  |  <client>.method(HttpMethod.X).uri(url)
            if c.name == "uri" and c.prev in f.by_pos:
                p = f.by_pos[c.prev]
                if p.recv_type in WEB_CLIENT_TYPES and (p.name in _VERBS or p.name == "method"):
                    method = _VERBS.get(p.name) or http_method_arg(p.arg(0))
                    url, st = url_of(c.arg(0))
                    base, bst = _base_of(f, p.binding, WEB_CLIENT_TYPES)
                    url, st = compose(base, bst, url, st)
                    sink.http(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller,
                              framework=WEB_CLIENT_TYPES[p.recv_type], client=f"{p.recv_type}#{p.name}",
                              method=method, method_known=method is not None, url=url, status=st, rule="web_client")
                    continue
            # ---- OkHttp: Request.Builder().url(url)
            if c.name == "url":
                root = f.root(c)
                if OKHTTP_BUILDER in (root.recv_type, c.recv_type) or (root is not c and root.static_type == OKHTTP_BUILDER) \
                        or _constructed(root, c, OKHTTP_BUILDER):
                    chain = f.back(c) + f.forward(c)
                    method = None
                    for x in chain:
                        if x.name in _VERBS and x.name != "options":
                            method = _VERBS[x.name]
                        elif x.name == "method":
                            method = http_method_arg(x.arg(0))
                            if method is None:
                                method = "?"
                    closed = bool(chain) and f.forward(c)[-1:] and f.forward(c)[-1].name == "build"
                    known = method not in (None, "?") or (method is None and bool(closed))
                    url, st = url_of(c.arg(0))
                    sink.http(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="okhttp",
                              client=f"{OKHTTP_BUILDER}#url", method=(method if method not in (None, "?") else "GET"),
                              method_known=known, url=url, status=st, rule="okhttp")
                    continue
            # ---- java.net.http: HttpRequest.newBuilder().uri(URI.create(url)) | HttpRequest.newBuilder(URI.create(url))
            jdk_site = None
            if c.name == "newBuilder" and c.static_type == JDK_REQUEST and c.nargs >= 1:
                jdk_site = c
            elif c.name == "uri":
                root = f.root(c)
                if root is not c and root.name == "newBuilder" and root.static_type == JDK_REQUEST:
                    jdk_site = c
            if jdk_site is not None:
                chain = f.back(c) + f.forward(c)
                method = None
                for x in chain:
                    if x.name in ("GET", "POST", "PUT", "DELETE", "HEAD"):
                        method = x.name
                    elif x.name == "method":
                        method = http_method_arg(x.arg(0)) or "?"
                fwd = f.forward(c)
                closed = bool(fwd) and fwd[-1].name == "build"
                known = method not in (None, "?") or (method is None and closed)
                url, st = url_of(c.arg(0))
                sink.http(file=rel, line=c.pos[0], col=c.pos[1], caller=c.caller, framework="java_net_http",
                          client=f"{JDK_REQUEST}#{c.name}", method=(method if method not in (None, "?") else "GET"),
                          method_known=known, url=url, status=st, rule="java_net_http")


def _rest_template_root(f: _File, binding: Optional[Pos]) -> Tuple[Optional[str], str]:
    """Base URL of a RestTemplate made by `<RestTemplateBuilder>.rootUri("..")..build()` (2026-12-02): the
    chain's root is a RestTemplateBuilder value (`new RestTemplateBuilder()` or a parameter / field of that
    type)."""
    if binding is None or binding not in f.by_pos:
        return None, ff.UNRESOLVED
    c = f.by_pos[binding]
    if c.name != "build":
        return None, ff.UNRESOLVED
    chain = f.back(c)
    root = chain[-1] if chain else c
    if root.recv_type != REST_TEMPLATE_BUILDER and root.static_type != REST_TEMPLATE_BUILDER + ".<init>":
        return None, ff.UNRESOLVED
    for b in chain:
        if b.name == "rootUri":
            return url_of(b.arg(0))
    return None, ff.UNRESOLVED


def _constructed(root: _Call, c: _Call, type_fq: str) -> bool:
    """`T().url(..)` (Kotlin): the chain's root is a call of the constructor of T."""
    return root is not c and root.static_type == type_fq + ".<init>"


# ------------------------------------------------------------------------------------------- annotations
def _member(ann: Mapping[str, Any], *names: str) -> Any:
    members = ann.get("members") or {}
    for n in names:
        if n in members:
            return members[n]
    return None


_KT_STRING_ARRAY = re.compile(r'^\[\s*"[^"$\\]*"(?:\s*,\s*"[^"$\\]*")*\s*,?\s*\]$')


def _array_items(m: Mapping[str, Any]) -> List[Any]:
    """The items of an array-valued annotation member. The Kotlin helper gives a collection literal as its text
    (`["a", "b"]`) without items (2026-12-03, review: a Kotlin `@KafkaListener(topics = ["orders"])` registered
    nothing); a literal of plain strings is read here."""
    items = m.get("items")
    if items:
        return list(items)
    text = str(m.get("value") or "").strip()
    if _KT_STRING_ARRAY.match(text):
        return [{"kind": "string", "value": s} for s in re.findall(r'"([^"$\\]*)"', text)]
    return []


def _ann_url(ann: Mapping[str, Any], *names: str) -> Tuple[Optional[str], str, bool]:
    """(text, status, present) of a string member of an annotation."""
    m = _member(ann, *names)
    if m is None:
        return None, ff.UNRESOLVED, False
    if isinstance(m, Mapping) and m.get("kind") == "array":
        items = [i for i in _array_items(m) if isinstance(i, Mapping)]
        if len(items) != 1:
            return None, ff.UNRESOLVED, True
        m = items[0]
    if isinstance(m, Mapping) and m.get("kind") in ("string", "const_ref", "template") and m.get("value") is not None:
        v = str(m["value"])
        return v, (ff.PARTIAL if m.get("partial") or DYN in v else ff.EXACT), True
    return None, ff.UNRESOLVED, True


def scan_annotations(owners: Mapping[Tuple[str, str], Mapping[str, Any]], sink: _Sink) -> None:
    """owners: (file, owner fq) -> {"type": [(fq, ann)], "methods": [(symbol, line, [(fq, ann)])],
    "interface": bool}."""
    from analyzer.framework.jvm_declarative import _methods_of

    for (rel, _owner) in sorted(owners):
        slot = owners[(rel, _owner)]
        feign = next((a for fq, a in slot.get("type") or () if fq == FEIGN_CLIENT), None)
        base: Optional[str] = None
        bst = ff.UNRESOLVED
        prefix = ""
        if feign is not None:
            u, ust, present = _ann_url(feign, "url")
            if present and u:
                base, bst = (u if "://" in u else "http://" + u), ust
            pth, pst, ppresent = _ann_url(feign, "path")
            if ppresent:
                if pth is None:
                    prefix = DYN
                else:
                    prefix = pth
            for fq, a in slot.get("type") or ():
                if fq == f"{_SPRING_ANN}.RequestMapping":
                    v, _vst, vp = _ann_url(a, "value", "path")
                    if vp:
                        prefix = prefix.rstrip("/") + "/" + (v if v is not None else DYN).lstrip("/")
        exchange = next((a for fq, a in slot.get("type") or () if fq == HTTP_EXCHANGE), None)
        ex_base: Optional[str] = None
        ex_bst, ex_prefix = ff.UNRESOLVED, ""
        if exchange is not None:
            u, ust, present = _ann_url(exchange, "url", "value")
            if present and u is not None:
                if "://" in u:
                    ex_base, ex_bst = u, ust
                else:
                    ex_prefix = u
            elif present:
                ex_prefix = DYN
        for symbol, line, anns in slot.get("methods") or ():
            for fq, a in anns:
                if fq in (KAFKA_LISTENER, RABBIT_LISTENER):
                    # 2026-12-02: `@KafkaListener(topics = {"a", "b"})`, `@RabbitListener(queues = "q")`: the method
                    # consumes each named topic / queue (analyzer/framework/queues.py)
                    from analyzer.framework.queues import consumer_registration

                    kafka = fq == KAFKA_LISTENER
                    m = _member(a, "topics", "value") if kafka else _member(a, "queues", "value")
                    items = _array_items(m) if isinstance(m, Mapping) and m.get("kind") == "array" else [m]
                    for it in items:
                        # 2026-12-03 (review): a property placeholder (`"${app.topic}"`, `"#{..}"`) is not the
                        # topic's name: it was registered as an exact topic of that literal text
                        if isinstance(it, Mapping) and it.get("kind") in ("string", "const_ref") \
                                and it.get("value") is not None and not it.get("partial") \
                                and "${" not in str(it["value"]) and "#{" not in str(it["value"]):
                            sink.regs.append(consumer_registration(
                                framework="spring_kafka" if kafka else "spring_amqp", language=sink.language,
                                file=rel, line=int(line or 0), caller=symbol, registrar=fq, handler=symbol,
                                broker="kafka" if kafka else "amqp", topic=str(it["value"]),
                                rule="jvm.listener_annotation", inputs=sink.inputs))
                    continue
                if fq in EXCHANGE_VERBS or fq == HTTP_EXCHANGE:
                    # Spring 6 HTTP interface (`@GetExchange("/x")`, the interface's `@HttpExchange` prefix / url);
                    # the base URL is the proxy factory's, set where the client is built: unknown here
                    method = EXCHANGE_VERBS.get(fq)
                    if method is None:
                        mm = _member(a, "method")
                        method = str(mm.get("value")).upper() if isinstance(mm, Mapping) and mm.get("kind") == "string" \
                            and str(mm.get("value") or "").upper() in xr._HTTP_METHODS else None
                    path, pst, present = _ann_url(a, "url", "value")
                    if not present:
                        path, pst = "", ff.EXACT
                    if path is None:
                        url, st = None, ff.UNRESOLVED
                    elif "://" in path:
                        url, st = path, pst
                    else:
                        full = (ex_prefix.rstrip("/") + "/" + path.lstrip("/")) if ex_prefix else path
                        url, st = compose(ex_base, ex_bst, full or "/", ff.PARTIAL if DYN in full else pst)
                    sink.http(file=rel, line=int(line or 0), col=None, caller=symbol, framework="spring_http_interface",
                              client=fq, method=method, method_known=method is not None, url=url, status=st,
                              rule="http_exchange")
                    continue
                if fq in RETROFIT_VERBS or fq == RETROFIT_HTTP:
                    if fq == RETROFIT_HTTP:
                        mm = _member(a, "method")
                        method = http_method_arg(mm) if isinstance(mm, Mapping) else None
                        path, pst, present = _ann_url(a, "path")
                    else:
                        method = RETROFIT_VERBS[fq]
                        path, pst, present = _ann_url(a, "value")
                    if not present or path is None or path == "":
                        url, st = None, ff.UNRESOLVED     # `@GET` with a `@Url` parameter
                    else:
                        url, st = compose(None, ff.UNRESOLVED, path, pst)
                    sink.http(file=rel, line=int(line or 0), col=None, caller=symbol, framework="retrofit", client=fq,
                              method=method, method_known=method is not None, url=url, status=st, rule="retrofit")
                elif fq == FEIGN_REQUEST_LINE:
                    text, tst, present = _ann_url(a, "value")
                    verb, _, path = (text or "").strip().partition(" ")
                    method = verb.upper() if verb.upper() in xr._HTTP_METHODS else None
                    url, st = compose(base, bst, path.strip() or None, tst) if text else (None, ff.UNRESOLVED)
                    sink.http(file=rel, line=int(line or 0), col=None, caller=symbol, framework="openfeign", client=fq,
                              method=method, method_known=method is not None, url=url, status=st, rule="feign")
                elif fq in SPRING_MAPPINGS and feign is not None:
                    method = SPRING_MAPPINGS[fq]
                    if method is None:
                        ms = _methods_of(_member(a, "method"))
                        method = ms[0] if len(ms) == 1 and ms[0] in xr._HTTP_METHODS else None
                    path, pst, present = _ann_url(a, "value", "path")
                    if not present:
                        path, pst = "", ff.EXACT
                    if path is None:
                        url, st = None, ff.UNRESOLVED
                    else:
                        full = (prefix.rstrip("/") + "/" + path.lstrip("/")) if prefix else path
                        url, st = compose(base, bst, full or "/", ff.PARTIAL if DYN in full else pst)
                    sink.http(file=rel, line=int(line or 0), col=None, caller=symbol, framework="openfeign",
                              client=FEIGN_CLIENT, method=method, method_known=method is not None, url=url, status=st,
                              rule="feign")


# ------------------------------------------------------------------------------------------- Java
def _java(parse_cache: Mapping[str, Any], sink: _Sink) -> None:
    from analyzer.framework.jvm_declarative import make_caller
    from analyzer.java import java_call_graph as jcg
    from analyzer_store.call_graph_types import make_symbol_id

    idx = jcg._build_index(parse_cache)
    constants = _JavaConstants(jcg, idx, parse_cache)

    def external_type(fid: str, owner: str, written: Optional[str]) -> Optional[str]:
        """fq of a written type name when it names a type OUTSIDE the repository."""
        if not written:
            return None
        w = jcg._strip_type_args(str(written)).strip()
        if not w:
            return None
        state, fq, _d = jcg._resolve_type_name(idx, fid, owner, w)
        if state == jcg._SUPER_INTERNAL and fq:
            return None
        first, _, rest = w.partition(".")
        imported = idx.file_type_imports.get(fid, {}).get(first)
        if imported and imported.rpartition(".")[0] not in idx.internal_packages:
            return f"{imported}.{rest}" if rest else imported
        if rest and w.split(".")[0].islower() and w not in idx.type_files:
            return w
        return None

    def ann_fq(fid: str, ann: Mapping[str, Any]) -> Optional[str]:
        if ann.get("fq"):
            return str(ann["fq"])
        name = str(ann.get("name") or "")
        if "." in name and name.split(".")[0].islower():
            return name
        first, _, rest = name.partition(".")
        imp = idx.file_type_imports.get(fid, {}).get(first)
        if imp:
            return f"{imp}.{rest}" if rest else imp
        pkg = idx.file_pkg.get(fid, "")
        if (f"{pkg}.{name}" if pkg else name) in idx.type_file_by_fq:
            return None       # a type of the file's own package beats an on-demand import
        cands = sorted({f"{p}.{name}" for p in idx.file_wildcard_imports.get(fid, ()) if f"{p}.{name}" in KNOWN_ANNOTATIONS})
        return cands[0] if len(cands) == 1 else None

    files: Dict[str, List[_Call]] = {}
    owners: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        for rec in getattr(pf, "method_calls", None) or ():
            if not isinstance(rec, Mapping) or not rec.get("pos") or not rec.get("name"):
                continue
            owner = str(rec.get("caller_owner_fq") or "")
            recv_type = static_type = None
            if rec.get("receiver_decl_type"):
                recv_type = external_type(fid, owner, rec.get("receiver_decl_type"))
            elif rec.get("recv_new"):
                recv_type = external_type(fid, owner, rec.get("recv_new"))
            elif rec.get("receiver_kind") == "simple_name" and not rec.get("receiver_decl"):
                static_type = external_type(fid, owner, rec.get("receiver_name"))
            elif rec.get("name") == "<init>" and rec.get("receiver_kind") == "new" and rec.get("receiver_name"):
                t = external_type(fid, owner, rec.get("receiver_name"))
                static_type = f"{t}.<init>" if t else None
            rc = rec.get("recv_call") if isinstance(rec.get("recv_call"), Mapping) else None
            rb = rec.get("receiver_binding")
            if rec.get("name") == "getenv" and rec.get("receiver_kind") == "simple_name" \
                    and rec.get("receiver_name") == "System" and not rec.get("receiver_decl") \
                    and "System" not in idx.file_type_imports.get(fid, {}) \
                    and (f"{idx.file_pkg.get(fid, '')}.System".lstrip(".")) not in idx.type_file_by_fq:
                a = [x for x in rec.get("args") or () if isinstance(x, Mapping)]
                sink.env_read(file=fid, line=int(rec["pos"][0]), caller=make_caller(jcg, idx, fid, rec),
                              arg=a[0] if a else None)
            files.setdefault(fid, []).append(_Call(
                file=fid, pos=(int(rec["pos"][0]), int(rec["pos"][1])), name=str(rec["name"]),
                args=[constants.fold(fid, owner, a) for a in rec.get("args") or () if isinstance(a, Mapping)],
                caller=make_caller(jcg, idx, fid, rec),
                recv_type=recv_type, static_type=static_type,
                prev=(int(rc["line"]), int(rc["col"])) if rc and rc.get("line") is not None else None,
                binding=(int(rb[0]), int(rb[1])) if isinstance(rb, (list, tuple)) and len(rb) == 2 else None,
                nargs=int(rec.get("arg_count") or 0)))
        for fact in getattr(pf, "annotation_facts", None) or ():
            if not isinstance(fact, Mapping):
                continue
            anns = [(fq, a) for a in fact.get("annotations") or () if isinstance(a, Mapping)
                    for fq in (ann_fq(fid, a),) if fq in KNOWN_ANNOTATIONS]
            if not anns:
                continue
            owner = str(fact.get("owner_fq") or "")
            slot = owners.setdefault((fid, owner), {"type": [], "methods": []})
            if fact.get("target_kind") == "type":
                slot["type"] = anns
            elif fact.get("target_kind") == "method":
                namer = idx.namers.get(fid)
                name = str(fact.get("name") or "")
                member = namer.member(owner, name, fact.get("param_types")) if namer is not None else name
                slot["methods"].append((make_symbol_id(fid, name=f"{owner}.{member}"), fact.get("line"), anns))
    scan_calls(files, sink)
    scan_annotations(owners, sink)


_JAVA_FMT = re.compile(r"%(%|n|[-#+ 0,(]*[0-9]*(?:\.[0-9]+)?[A-Za-z])")


class _JavaConstants:
    """Phase 7 (2026-12-02): a Java URL argument with its constants read. The helper folds constants of the
    caller's own type (`const_value`, also `+` chains since 2026-12-02); this reads the rest: a constant of
    another type of the repository (`Urls.ORDERS`, `com.acme.Urls.ORDERS`), a static import (`ORDERS` after
    `import static com.acme.Urls.ORDERS` or `..Urls.*`), the operands of a `+` (`parts`) and
    `String.format(fmt, ..)` with %s / %d. The result is a `string` (all known) or `concat` (`{?}` pieces,
    partial) argument; anything else is returned unchanged."""

    def __init__(self, jcg: Any, idx: Any, parse_cache: Mapping[str, Any]) -> None:
        self.jcg, self.idx = jcg, idx
        self.table: Dict[str, Optional[Tuple[str, str, Mapping[str, Any]]]] = {}
        for fid in sorted(parse_cache):
            for k in getattr(parse_cache[fid], "string_consts", None) or ():
                if not isinstance(k, Mapping) or not isinstance(k.get("init"), Mapping):
                    continue
                key = f"{k.get('owner_fq')}.{k.get('name')}"
                self.table[key] = None if key in self.table else (fid, str(k.get("owner_fq") or ""), k["init"])

    def _type(self, fid: str, owner: str, written: str) -> Optional[str]:
        w = written.replace(" ", "")
        if w in self.idx.type_file_by_fq:
            return w
        try:
            state, fq, _d = self.jcg._resolve_type_name(self.idx, fid, owner, w)
        except Exception:
            return None
        return fq if fq and fq in self.idx.type_file_by_fq else None

    def _member(self, key: Optional[str], depth: int) -> Tuple[Optional[str], str]:
        hit = self.table.get(key or "")
        if not hit:
            return None, ff.UNRESOLVED
        fid, owner, init = hit
        return self.text(fid, owner, init, depth + 1)

    def text(self, fid: str, owner: str, a: Optional[Mapping[str, Any]], depth: int = 0) -> Tuple[Optional[str], str]:
        if not isinstance(a, Mapping) or depth > 8:
            return None, ff.UNRESOLVED
        kind = a.get("kind")
        if kind == "string" and a.get("value") is not None:
            return str(a["value"]), ff.PARTIAL if a.get("truncated") else ff.EXACT
        if kind == "name":
            if a.get("const_value") is not None:
                return str(a["const_value"]), ff.EXACT
            name = str(a.get("name") or "")
            if a.get("decl") in ("field",) and owner:
                return self._member(f"{owner}.{name}", depth)          # a constant of the caller's own type
            if a.get("decl"):
                return None, ff.UNRESOLVED                              # a local or parameter
            target = self.idx.file_static_imports.get(fid, {}).get(name)
            if target:
                return self._member(f"{target}.{name}", depth)
            hits = [f"{w}.{name}" for w in self.idx.file_static_wildcards.get(fid, ())
                    if self.table.get(f"{w}.{name}")]
            return self._member(hits[0], depth) if len(hits) == 1 else (None, ff.UNRESOLVED)
        if kind == "field_access" and a.get("scope"):
            t = self._type(fid, owner, str(a["scope"]))
            return self._member(f"{t}.{a.get('name')}", depth) if t else (None, ff.UNRESOLVED)
        if isinstance(a.get("parts"), list) and a["parts"]:
            texts, exact = [], True
            for part in a["parts"]:
                v, st = self.text(fid, owner, part, depth + 1) if isinstance(part, Mapping) else (None, ff.UNRESOLVED)
                if v is None or st != ff.EXACT:
                    texts.append(DYN)
                    exact = False
                else:
                    texts.append(v)
            return "".join(texts), ff.EXACT if exact else ff.PARTIAL
        if kind == "concat" and a.get("value") is not None:
            v = str(a["value"])
            return v, ff.PARTIAL if a.get("partial") or DYN in v else ff.EXACT
        if kind == "call" and a.get("name") == "format" and str(a.get("scope") or "") in ("String", "java.lang.String") \
                and str(a.get("scope")) not in self.idx.file_type_imports.get(fid, {}):
            inner = sorted((x for x in a.get("args") or () if isinstance(x, Mapping)), key=lambda x: int(x.get("index") or 0))
            if not inner or inner[0].get("kind") != "string" or inner[0].get("truncated"):
                return None, ff.UNRESOLVED
            fmt, values = str(inner[0].get("value") or ""), inner[1:]
            out, pos, exact, used = [], 0, True, 0
            for m in _JAVA_FMT.finditer(fmt):
                out.append(fmt[pos:m.start()])
                pos = m.end()
                if m.group(1) == "%":
                    out.append("%")
                    continue
                if m.group(1) not in ("s", "d") or used >= len(values):
                    return None, ff.UNRESOLVED
                v, st = self.text(fid, owner, values[used], depth + 1)
                used += 1
                if v is None or st != ff.EXACT:
                    out.append(DYN)
                    exact = False
                else:
                    out.append(v)
            out.append(fmt[pos:])
            if used != len(values):
                return None, ff.UNRESOLVED
            return "".join(out), ff.EXACT if exact else ff.PARTIAL
        return None, ff.UNRESOLVED

    def fold(self, fid: str, owner: str, a: Mapping[str, Any]) -> Mapping[str, Any]:
        if a.get("kind") == "string":
            return a
        v, st = self.text(fid, owner, a)
        if v is None or st == ff.UNRESOLVED:
            return a
        if st == ff.EXACT:
            return {"index": a.get("index"), "kind": "string", "value": v}
        return {"index": a.get("index"), "kind": "concat", "value": v, "partial": True}


# ------------------------------------------------------------------------------------------- Kotlin
_KT_HTTP_METHOD = re.compile(r"^(?:[\w.]+\.)?HttpMethod\.(\w+)$")
_KT_QUALIFIED = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")


class _KotlinConstants:
    """Phase 7 (2026-12-02): a Kotlin URL argument with its constants read. The helper folds same-file top-level
    `const val`s (also in templates and `+` since 2026-12-02); this reads the rest through the helper's list of
    every `const val` (`string_consts`): a member of the caller's class or companion (`PATH`), of an object or a
    companion written qualified (`Urls.ORDERS`, `Client.PATH`), an imported constant, a top-level one of the
    same package or a star import, and the pieces of a template or `+` (`parts`)."""

    def __init__(self, parse_cache: Mapping[str, Any]) -> None:
        self.table: Dict[str, Optional[Tuple[str, Mapping[str, Any]]]] = {}
        for fid in sorted(parse_cache):
            raw = getattr(parse_cache[fid], "raw", None) or {}
            for k in (raw.get("string_consts") if isinstance(raw, Mapping) else None) or ():
                if not isinstance(k, Mapping) or not isinstance(k.get("init"), Mapping):
                    continue
                key = f"{k.get('owner')}.{k.get('name')}".lstrip(".")
                self.table[key] = None if key in self.table else (fid, k["init"])

    def _member(self, keys: Sequence[str], ctx: Mapping[str, Any], depth: int) -> Tuple[Optional[str], str]:
        for key in keys:
            if key in self.table:
                hit = self.table[key]
                if hit is None:
                    return None, ff.UNRESOLVED
                return self.text(ctx, hit[1], depth + 1)
        return None, ff.UNRESOLVED

    def text(self, ctx: Mapping[str, Any], a: Optional[Mapping[str, Any]], depth: int = 0) -> Tuple[Optional[str], str]:
        if not isinstance(a, Mapping) or depth > 8:
            return None, ff.UNRESOLVED
        kind = a.get("kind")
        if kind in ("string", "const_ref") and a.get("value") is not None:
            return str(a["value"]), ff.EXACT
        if isinstance(a.get("parts"), list) and a["parts"]:
            texts, exact = [], True
            for part in a["parts"]:
                v, st = self.text(ctx, part, depth + 1) if isinstance(part, Mapping) else (None, ff.UNRESOLVED)
                if v is None or st != ff.EXACT:
                    texts.append(DYN)
                    exact = False
                else:
                    texts.append(v)
            return "".join(texts), ff.EXACT if exact else ff.PARTIAL
        pkg, explicit, stars = ctx["pkg"], ctx["explicit"], ctx["stars"]
        if kind == "name" and a.get("name") and not a.get("local"):
            n = str(a["name"])
            keys: List[str] = []
            cls = str(ctx.get("cls") or "")
            while cls:
                keys += [f"{cls}.Companion.{n}", f"{cls}.{n}"]
                cls = cls.rpartition(".")[0] if "." in cls and cls.rpartition(".")[0] != pkg else ""
            if n in explicit:
                keys.append(explicit[n])
            keys.append(f"{pkg}.{n}" if pkg else n)
            keys += [f"{s}.{n}" for s in stars]
            return self._member(keys, ctx, depth)
        if kind == "other" and _KT_QUALIFIED.match(str(a.get("value") or "")):
            head, _, rest = str(a["value"]).partition(".")
            bases = [explicit[head]] if head in explicit else []
            bases += [f"{pkg}.{head}" if pkg else head, head] + [f"{s}.{head}" for s in stars]
            keys = [k for b in bases for k in (f"{b}.{rest}", f"{b}.Companion.{rest}")]
            return self._member(keys, ctx, depth)
        if kind == "template" and a.get("value") is not None:
            return str(a["value"]), ff.PARTIAL
        return None, ff.UNRESOLVED

    def fold(self, ctx: Mapping[str, Any], a: Mapping[str, Any]) -> Mapping[str, Any]:
        if a.get("kind") == "string":
            return a
        v, st = self.text(ctx, a)
        if v is None or st == ff.UNRESOLVED:
            return a
        if st == ff.EXACT:
            return {"index": a.get("index"), "kind": "string", "value": v, "arg_name": a.get("arg_name")}
        return {"index": a.get("index"), "kind": "template", "value": v, "partial": True, "arg_name": a.get("arg_name")}


def _kotlin(parse_cache: Mapping[str, Any], sink: _Sink) -> None:
    from analyzer_store.call_graph_types import make_symbol_id
    from analyzer_store.kotlin_symbol_identity import caller_symbol_name, function_symbol_name, overloaded_groups

    internal_types: Dict[str, str] = {}
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        for c in list(getattr(pf, "classes", None) or ()) + list(getattr(pf, "objects", None) or ()) \
                + list(getattr(pf, "interfaces", None) or ()):
            fq = str(getattr(c, "fq_name", "") or "")
            if fq:
                internal_types.setdefault(fq, fid)
    internal_pkgs = {str(getattr(pf, "package_name", "") or "") for pf in parse_cache.values()}
    constants = _KotlinConstants(parse_cache)

    files: Dict[str, List[_Call]] = {}
    owners: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        raw = getattr(pf, "raw", None) or {}
        if not isinstance(raw, Mapping):
            continue
        pkg = str(getattr(pf, "package_name", "") or "")
        explicit: Dict[str, str] = {}
        stars: List[str] = []
        for imp in getattr(pf, "imports", None) or ():
            path = str(getattr(imp, "path", "") or "")
            if getattr(imp, "is_wildcard", False):
                stars.append(path[:-2] if path.endswith(".*") else path)
            elif path:
                explicit[str(getattr(imp, "alias", None) or path.rsplit(".", 1)[-1])] = path
        functions = list(getattr(pf, "functions", None) or ())
        overloaded = overloaded_groups(functions)

        def external_type(written: Optional[str], explicit: Mapping[str, str] = explicit) -> Optional[str]:
            """fq of a written type name when an import names a type OUTSIDE the repository."""
            w = str(written or "").split("<", 1)[0].rstrip("?").strip()
            if not w:
                return None
            first, _, rest = w.partition(".")
            if first in explicit:
                fq = explicit[first] + (f".{rest}" if rest else "")
                if fq in internal_types or fq.rpartition(".")[0] in internal_pkgs:
                    return None
                return fq
            if "." in w and w.split(".")[0].islower() and w not in internal_types:
                return w      # written fully qualified
            return None

        for rec in raw.get("call_sites") or ():
            if not isinstance(rec, Mapping) or not rec.get("pos") or not rec.get("name") or not rec.get("caller_function_fq"):
                continue
            name = str(rec["name"])
            recv_type = static_type = None
            if rec.get("receiver_kind") == "simple_name":
                if rec.get("receiver_decl"):
                    recv_type = external_type(rec.get("receiver_decl_type"))
                else:
                    t = external_type(rec.get("receiver_name"))
                    if t:
                        # `Request.Builder()`: a nested type's constructor; `WebClient.create(..)`: a call ON the type
                        static_type = f"{t}.{name}.<init>" if name[:1].isupper() else t
            elif rec.get("receiver_kind") in (None, "none") and name[:1].isupper():
                t = external_type(name)
                if t:
                    static_type = f"{t}.<init>"      # `HttpGet(url)`: a constructor of an imported type
            args: List[Mapping[str, Any]] = []
            for a in rec.get("args") or ():
                if not isinstance(a, Mapping):
                    continue
                m = _KT_HTTP_METHOD.match(str(a.get("value") or "")) if a.get("kind") == "other" else None
                if m:
                    a = {"index": a.get("index"), "kind": "field_access", "scope": "HttpMethod", "name": m.group(1)}
                else:
                    a = constants.fold({"pkg": pkg, "explicit": explicit, "stars": stars,
                                        "cls": rec.get("caller_class_fq")}, a)
                args.append(a)
            rp, rb = rec.get("receiver_pos"), rec.get("receiver_binding")
            csym = make_symbol_id(fid, name=caller_symbol_name(
                caller_fq=str(rec["caller_function_fq"]), caller_class_fq=rec.get("caller_class_fq"),
                caller_receiver_type=rec.get("caller_receiver_type"), caller_signature=rec.get("caller_signature"),
                package=pkg, overloaded=overloaded))
            if name == "getenv" and rec.get("receiver_kind") == "simple_name" and rec.get("receiver_name") == "System" \
                    and not rec.get("receiver_decl") and "System" not in explicit \
                    and (f"{pkg}.System".lstrip(".")) not in internal_types:
                sink.env_read(file=fid, line=int(rec["pos"][0]), caller=csym, arg=args[0] if args else None)
            files.setdefault(fid, []).append(_Call(
                file=fid, pos=(int(rec["pos"][0]), int(rec["pos"][1])), name=name, args=args, caller=csym,
                recv_type=recv_type, static_type=static_type,
                prev=(int(rp[0]), int(rp[1])) if isinstance(rp, (list, tuple)) and len(rp) == 2 else None,
                binding=(int(rb[0]), int(rb[1])) if isinstance(rb, (list, tuple)) and len(rb) == 2 else None))

        def ann_fq(ann: Mapping[str, Any], explicit: Mapping[str, str] = explicit, stars: Sequence[str] = tuple(stars),
                   pkg: str = pkg) -> Optional[str]:
            if ann.get("fq"):
                return str(ann["fq"])
            name = str(ann.get("name") or "")
            if "." in name and name.split(".")[0].islower():
                return name
            if name in explicit:
                return explicit[name]
            if (f"{pkg}.{name}" if pkg else name) in internal_types:
                return None       # a type of the file's own package beats a star import
            cands = sorted({f"{p}.{name}" for p in stars if f"{p}.{name}" in KNOWN_ANNOTATIONS})
            return cands[0] if len(cands) == 1 else None

        fns_by_fq: Dict[str, List[Any]] = {}
        for fn in functions:
            fns_by_fq.setdefault(str(getattr(fn, "fq_name", "") or ""), []).append(fn)
        for fact in raw.get("annotation_facts") or ():
            if not isinstance(fact, Mapping):
                continue
            anns = [(fq, a) for a in fact.get("annotations") or () if isinstance(a, Mapping)
                    for fq in (ann_fq(a),) if fq in KNOWN_ANNOTATIONS]
            if not anns:
                continue
            tk = fact.get("target_kind")
            owner = str(fact.get("owner_fq") or "")
            if tk == "type":
                owners.setdefault((fid, owner), {"type": [], "methods": []})["type"] = anns
            elif tk == "function":
                fq = str(fact.get("name") or "")
                syms = sorted({f"{fid}#{n}" for n in (function_symbol_name(fn, pkg, overloaded) for fn in fns_by_fq.get(fq, []))
                               if n})
                if len(syms) == 1:
                    owners.setdefault((fid, owner), {"type": [], "methods": []})["methods"].append(
                        (syms[0], fact.get("line"), anns))
    scan_calls(files, sink)
    scan_annotations(owners, sink)


def jvm_crossruntime(*, language: str, parse_cache: Mapping[str, Any], calls: Sequence[Any] = (),
                     detection: Any = None, **_unused: Any) -> Dict[str, List[Any]]:
    if language == "java":
        sink = _Sink("java", ("javaparser.call_args", "javaparser.annotation_facts", "java.imports"))
        _java(parse_cache, sink)
        return {"client_sites": sink.rows, "config_reads": sink.env, "registrations": sink.regs}
    if language == "kotlin":
        sink = _Sink("kotlin", ("kotlinparser.call_sites", "kotlinparser.annotation_facts", "kotlin.imports"))
        _kotlin(parse_cache, sink)
        return {"client_sites": sink.rows, "config_reads": sink.env, "registrations": sink.regs}
    return {"client_sites": []}
