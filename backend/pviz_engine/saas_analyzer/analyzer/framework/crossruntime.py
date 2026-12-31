# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/crossruntime.py
"""
Cross-runtime engine (FW-27, campaign PVIZ-FRAMEWORK-20261020, pass F07;
FRAMEWORK_SEMANTIC_MODEL.md FP18 CROSS_RUNTIME_CALL).

A cross-runtime call crosses a process / runtime / language boundary through
a KEY (an HTTP route, a Tauri command name, an Electron IPC channel, a tRPC
procedure path, a protobuf method, a server-function identity, a wasm export
name). It is never a language call and never a file dependency: client sites
and server endpoints meet here, in the export step, after every language run
has written its framework facts.

Inputs
  client sites   per-language `client_sites` rows of framework_facts_<lang>.json
                 (written by the language adapters ts_crossruntime /
                 go_crossruntime / rust_crossruntime / python_crossruntime).
                 A client site is proven like a registrar: the client API is an
                 import-resolved / external-symbol / use-path identity (a local
                 `fetch`, `invoke`, `requests` or `trpc` object never is).
  server side    the registrations every adapter already emits:
                   http          ROUTE_HANDLER / FILE_ROUTE `route.join` (no `~`)
                   tauri         COMMAND_ENTRY channel tauri_invoke (`tauri:<name>`)
                   electron_ipc  EVENT_SUBSCRIBER bus electron_ipc (`ipc:<mode>:<ch>`)
                   trpc          RPC_IMPLEMENTATION protocol trpc (`trpc:<path>`)
                   grpc          RPC_IMPLEMENTATION protocol grpc (`grpc:<pkg.Svc>/<M>`)
                   server_action / server_fn
                                 RPC_IMPLEMENTATION protocol server_action /
                                 server_fn (`fn:<exact symbol id>`)
                   wasm          RPC_IMPLEMENTATION protocol wasm_bindgen
                                 (`wasm:<crate>:<js name>`)
                   queue         EVENT_SUBSCRIBER bus queue (`queue:<broker>:<topic>`: Kafka,
                                 AMQP queues, Redis / NATS channels; analyzer/framework/queues.py)
                   job           any registration with `attributes.job.keys`
                                 (`job:<system>:<name>`: Celery tasks, Sidekiq / ActiveJob jobs,
                                 BullMQ processors)

Queues fan out (2026-12-02): a message published to a topic with N consumers
reaches all N, so a queue client with N live consumers gives N EXACT rows (one
per consumer, `attributes.fanout` = N), not one AMBIGUOUS row.

Join (one row per client site, `framework_crossruntime.json` calls):
  key_status UNRESOLVED       -> UNRESOLVED dynamic_expression
  key_status PARTIAL          -> UNRESOLVED partial_key (never joins; for http
                                 the routes its wholly-dynamic segments would
                                 match are listed as `pattern_candidates`)
  external target            -> EXTERNAL (absolute URL to a non-loopback host,
                                 a Tauri plugin command)
  0 server endpoints         -> UNRESOLVED no_server_registration (or
                                 server_unregistered: the only matching Tauri
                                 command is not in any generate_handler! list;
                                 mode_mismatch: an Electron channel served only
                                 by the other IPC mode)
  1 server endpoint          -> EXACT + one CROSS_RUNTIME_CALL relation
                                 (src = the client's caller symbol, dst = the
                                 server registration id)
  >= 2 server endpoints      -> AMBIGUOUS (candidates = registration ids)

HTTP: an endpoint registered for every method (`http:*:<path>`) serves every
client method. Scoped channels (tauri, electron_ipc): only endpoints whose
file lies inside the client's app scope (its npm manifest directory, minus the
nested npm scopes of other apps) are candidates -- the same channel in two
unrelated apps never joins across them.

Deterministic: rows / relations canonically sorted, ids carry no line
numbers (`xr:<channel>:<caller>:<key>#<ordinal>`).
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

SCHEMA_VERSION = "framework_crossruntime@v1"
ARTIFACT_NAME = "framework_crossruntime.json"
CHANNELS = ("http", "tauri", "electron_ipc", "trpc", "grpc", "server_action", "server_fn", "wasm", "queue", "job")
FANOUT_CHANNELS = frozenset({"queue"})
SCOPED_CHANNELS = frozenset({"tauri", "electron_ipc"})
REASONS = ("dynamic_expression", "partial_key", "no_server_registration", "server_unregistered", "mode_mismatch",
           "external_url", "tauri_plugin_command")
_LOOPBACK = re.compile(r"^(localhost|127(?:\.\d+){3}|0\.0\.0\.0|\[::1\]|::1)(?::\d+)?$", re.I)
_URL = re.compile(r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*)://(?P<host>[^/?#]*)(?P<rest>.*)$")
_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
_MAX_PATTERN_CANDIDATES = 10


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------------------- client keys
def http_key(method: Optional[str], url: Optional[str], url_status: str) -> Tuple[Optional[str], str, Dict[str, Any]]:
    """(join key, key_status, attributes) of an HTTP client call. `url` may
    carry `{?}` for dynamic pieces (url_status PARTIAL). The key uses the
    route join of the server side (imperative.route_join: same method /
    path / parameter canonicalization), so `/users/42` meets `/users/{id}`."""
    from analyzer.framework.imperative import route_join

    m = (method or "GET").upper() if (method or "GET").upper() in _HTTP_METHODS else "*"
    attrs: Dict[str, Any] = {"method": m}
    if url is None or url_status == ff.UNRESOLVED:
        return None, ff.UNRESOLVED, attrs
    u = str(url)
    mm = _URL.match(u)
    if mm:
        host = mm.group("host")
        attrs["host"] = host
        if "{?}" in host:
            attrs["host_status"] = ff.PARTIAL
        elif not _LOOPBACK.match(host):
            attrs["external"] = True
        u = mm.group("rest") or "/"
    elif u.startswith("{?}"):
        # `${base}/users`: the base (host / prefix) is unknown
        attrs["base"] = "dynamic"
    # strip the query / fragment (a `{?}` dynamic marker is not a query)
    path = u.replace("{?}", "\x00").split("?", 1)[0].split("#", 1)[0].replace("\x00", "{?}") or "/"
    if not path.startswith("/") and not path.startswith("{?}"):
        path = "/" + path
    attrs["path"] = path
    exact = url_status == ff.EXACT and "{?}" not in u and attrs.get("host_status") != ff.PARTIAL
    # a wholly dynamic segment canonicalizes like a route parameter (`:id`)
    key = route_join(m, path, exact)
    return key, (ff.EXACT if exact else ff.PARTIAL), attrs


def make_client_site(*, channel: str, framework: str, language: str, file: str, line: Optional[int],
                     caller: str, client: str, key: Optional[str], key_status: str,
                     col: Optional[int] = None, raw: Optional[str] = None,
                     attributes: Optional[Mapping[str, Any]] = None, scope: Optional[str] = None,
                     scope_excludes: Sequence[str] = (), rule: str = "", adapter: str = "",
                     inputs: Sequence[str] = ()) -> Dict[str, Any]:
    """One client site (pass F07). `client` = the proven client API identity
    (`fetch`, `axios:get`, `net/http.Get`, `@tauri-apps/api/core:invoke`, ..)."""
    if channel not in CHANNELS:
        raise ValueError(f"channel {channel!r}")
    if key_status not in ff.ATTRIBUTE_STATUSES:
        raise ValueError(f"key_status {key_status!r}")
    site = {"file": file, "line": line, "caller_symbol": caller, "client": client}
    if col is not None:
        site["col"] = col
    rec: Dict[str, Any] = {
        "channel": channel, "framework": framework, "language": language,
        "site": {k: v for k, v in site.items() if v not in (None, "")},
        "key": key if key_status != ff.UNRESOLVED else None, "key_status": key_status,
        "attributes": {k: v for k, v in dict(attributes or {}).items() if v is not None},
        "provenance": {"adapter": adapter, "rule": rule, "inputs": sorted(set(inputs))},
    }
    if raw is not None:
        rec["raw"] = str(raw)[:200]
    if scope is not None:
        rec["scope"] = scope
        if scope_excludes:
            rec["scope_excludes"] = sorted(set(scope_excludes))
    return rec


def finalize_client_sites(rows: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        r = {k: v for k, v in dict(r).items() if k != "id"}
        out.setdefault(_canonical(r), r)

    def key(r: Mapping[str, Any]) -> Tuple[Any, ...]:
        s = r.get("site") or {}
        return (str(s.get("file") or ""), int(s.get("line") or 0), int(s.get("col") or 0), str(r.get("channel")),
                _canonical(r))
    return sorted(out.values(), key=key)


# ---------------------------------------------------------------------------------------- endpoints
def _in_scope(file: str, scope: Optional[str], excludes: Sequence[str]) -> bool:
    if scope is None:
        return True

    def under(d: str) -> bool:
        return d in (".", "") or file == d or file.startswith(d.rstrip("/") + "/")
    return under(scope) and not any(under(x) for x in excludes if x not in (".", ""))


def server_endpoints(artifacts: Mapping[str, Mapping[str, Any]]) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    """(channel, key) -> endpoint rows {registration, language, framework,
    file, handler?, handler_status, registered?, mode?}."""
    out: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    def add(channel: str, key: str, reg: Mapping[str, Any], **extra: Any) -> None:
        tgt = reg.get("target") or {}
        row = {"registration": reg.get("id"), "language": reg.get("language"), "framework": reg.get("framework"),
               "file": (reg.get("site") or {}).get("file") or str(tgt.get("symbol") or "").split("#", 1)[0],
               "handler_status": reg.get("status")}
        if tgt.get("symbol"):
            row["handler"] = tgt["symbol"]
        row.update({k: v for k, v in extra.items() if v is not None})
        out.setdefault((channel, key), []).append(row)

    for lang in sorted(artifacts):
        for reg in artifacts[lang].get("registrations") or ():
            if not isinstance(reg, Mapping):
                continue
            kind = reg.get("kind")
            attrs = reg.get("attributes") or {}
            route = attrs.get("route") if isinstance(attrs.get("route"), Mapping) else None
            if kind in ("ROUTE_HANDLER", "FILE_ROUTE") and route and route.get("join"):
                j = str(route["join"])
                if j.startswith("http:") and "~" not in j:
                    add("http", j, reg)
            cmd = attrs.get("command") if isinstance(attrs.get("command"), Mapping) else None
            if kind == "COMMAND_ENTRY" and cmd and cmd.get("channel") == "tauri_invoke" and cmd.get("key"):
                add("tauri", str(cmd["key"]), reg, registered=bool(cmd.get("registered", True)))
            ev = attrs.get("event") if isinstance(attrs.get("event"), Mapping) else None
            if kind == "EVENT_SUBSCRIBER" and ev and ev.get("bus") == "electron_ipc" and ev.get("key_status") == ff.EXACT \
                    and ev.get("mode"):
                add("electron_ipc", f"ipc:{ev['mode']}:{ev.get('key')}", reg, mode=ev.get("mode"))
            if kind == "EVENT_SUBSCRIBER" and ev and ev.get("bus") == "queue" and ev.get("key_status") == ff.EXACT \
                    and ev.get("key"):
                add("queue", str(ev["key"]), reg)
            job = attrs.get("job") if isinstance(attrs.get("job"), Mapping) else None
            if job:
                for jk in job.get("keys") or ():
                    add("job", str(jk), reg)
            rpc = attrs.get("rpc") if isinstance(attrs.get("rpc"), Mapping) else None
            if kind == "RPC_IMPLEMENTATION" and rpc:
                proto = rpc.get("protocol")
                if proto == "trpc" and rpc.get("join"):
                    add("trpc", str(rpc["join"]), reg)
                elif proto == "grpc" and rpc.get("service") and rpc.get("method"):
                    add("grpc", f"grpc:{rpc['service']}/{rpc['method']}", reg)
                elif proto in ("server_action", "server_fn", "wasm_bindgen") and rpc.get("join"):
                    add({"server_action": "server_action", "server_fn": "server_fn",
                         "wasm_bindgen": "wasm"}[str(proto)], str(rpc["join"]), reg)
    for k in out:
        out[k].sort(key=lambda r: (str(r["registration"]), _canonical(r)))
    return out


def _http_pattern_candidates(site: Mapping[str, Any],
                             endpoints: Mapping[Tuple[str, str], List[Dict[str, Any]]]) -> List[str]:
    """Routes a PARTIAL http key would match if each wholly-dynamic segment
    (canonicalized to `:id`) were a route parameter. Listed for the agent;
    never a join."""
    key = str(site.get("key") or "")
    head = key.split(":", 2)
    if len(head) != 3:
        return []
    if (site.get("attributes") or {}).get("base") == "dynamic":
        return _unknown_base_candidates(site, endpoints)
    out: List[str] = []
    for m in ((head[1], "*") if head[1] != "*" else ("*",)):
        out.extend(r["registration"] for r in endpoints.get(("http", f"http:{m}:{head[2].lstrip('~')}")) or ())
    return sorted(set(out))[:_MAX_PATTERN_CANDIDATES]


def _unknown_base_candidates(site: Mapping[str, Any],
                             endpoints: Mapping[Tuple[str, str], List[Dict[str, Any]]]) -> List[str]:
    """Routes a client URL with an unknown base could reach (`${API}/orders`, a path given to a client
    instance whose base URL is configuration). The base may be a host alone or a host and a path prefix, so
    a route is a candidate when its path IS the client's path or ENDS with it at a segment boundary, for the
    client's method. The path must name at least one literal segment (`${API}/${x}` matches every route and
    says nothing). Listed for the reader, routes with the same path first; never a join."""
    from analyzer.framework.imperative import route_join

    attrs = site.get("attributes") or {}
    path = str(attrs.get("path") or "")
    if not path.startswith("{?}"):
        return []
    suffix = path[len("{?}"):]
    segs = [s for s in suffix.split("/") if s]
    if not suffix.startswith("/") or not segs or any("{?}" in s and s != "{?}" for s in segs) \
            or all(s == "{?}" or (s.startswith("{") and s.endswith("}")) or s.startswith(":") for s in segs):
        return []
    method = str(attrs.get("method") or "*")
    want = route_join(method, suffix, True).split(":", 2)
    if len(want) != 3:
        return []
    same: List[str] = []
    longer: List[str] = []
    for (ch, k), rows in endpoints.items():
        if ch != "http":
            continue
        got = k.split(":", 2)
        if len(got) != 3 or not (method == "*" or got[1] in (want[1], "*")):
            continue
        if got[2] == want[2]:
            same.extend(str(r["registration"]) for r in rows)
        elif got[2].endswith(want[2]):
            longer.extend(str(r["registration"]) for r in rows)
    return (sorted(set(same)) + sorted(set(longer) - set(same)))[:_MAX_PATTERN_CANDIDATES]


def _candidates(site: Mapping[str, Any], endpoints: Mapping[Tuple[str, str], List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    ch, key = str(site.get("channel")), str(site.get("key") or "")
    rows = list(endpoints.get((ch, key)) or ())
    if ch == "http":
        head = key.split(":", 2)
        if len(head) == 3 and head[1] != "*":
            rows += endpoints.get(("http", f"http:*:{head[2]}")) or []
    if ch in SCOPED_CHANNELS:
        rows = [r for r in rows if _in_scope(str(r.get("file") or ""), site.get("scope"), site.get("scope_excludes") or ())]
    seen, out = set(), []
    for r in rows:
        if r["registration"] not in seen:
            seen.add(r["registration"])
            out.append(r)
    return out


def _join_one(site: Mapping[str, Any], endpoints: Mapping[Tuple[str, str], List[Dict[str, Any]]]) -> Dict[str, Any]:
    s = site.get("site") or {}
    attrs = site.get("attributes") or {}
    row: Dict[str, Any] = {
        "channel": site.get("channel"), "key": site.get("key"), "key_status": site.get("key_status"),
        "client": {"language": site.get("language"), "framework": site.get("framework"), "file": s.get("file"),
                   "line": s.get("line"), "col": s.get("col"), "caller_symbol": s.get("caller_symbol"),
                   "client": s.get("client")},
    }
    row["client"] = {k: v for k, v in row["client"].items() if v is not None}
    if attrs:
        row["attributes"] = dict(attrs)
    if site.get("raw") is not None:
        row["raw"] = site["raw"]
    ks = site.get("key_status")
    if ks == ff.UNRESOLVED or not site.get("key"):
        row.update(status=ff.UNRESOLVED, reason="dynamic_expression")
        return row
    if attrs.get("external"):
        row.update(status=ff.EXTERNAL, reason=str(attrs.get("external_reason") or "external_url"))
        return row
    if ks == ff.PARTIAL:
        row.update(status=ff.UNRESOLVED, reason="partial_key")
        if site.get("channel") == "http":
            pc = _http_pattern_candidates(site, endpoints)
            if pc:
                row["pattern_candidates"] = pc
        return row
    cands = _candidates(site, endpoints)
    live = [c for c in cands if c.get("registered", True)]
    if not live:
        reason = "server_unregistered" if cands else "no_server_registration"
        if not cands and site.get("channel") == "electron_ipc":
            ch = str(site["key"]).split(":", 2)[-1]
            other = [r for (c, k), rs in endpoints.items() if c == "electron_ipc" and k.split(":", 2)[-1] == ch
                     for r in rs if _in_scope(str(r.get("file") or ""), site.get("scope"), site.get("scope_excludes") or ())]
            if other:
                reason = "mode_mismatch"
                row["other_mode_registrations"] = sorted({r["registration"] for r in other})
        row.update(status=ff.UNRESOLVED, reason=reason)
        if cands:
            row["unregistered"] = [c["registration"] for c in cands]
        return row
    if len(live) > 1 and site.get("channel") in FANOUT_CHANNELS:
        row["status"] = ff.EXACT
        row["_fanout"] = [{k: c.get(k) for k in ("registration", "language", "framework", "file", "handler",
                                                  "handler_status") if c.get(k) is not None} for c in live]
        return row
    if len(live) == 1:
        c = live[0]
        row["status"] = ff.EXACT
        row["server"] = {k: c.get(k) for k in ("registration", "language", "framework", "file", "handler",
                                                "handler_status") if c.get(k) is not None}
        return row
    row.update(status=ff.AMBIGUOUS, candidates=sorted(c["registration"] for c in live),
               candidate_languages=sorted({str(c.get("language")) for c in live}))
    return row


def build_crossruntime(artifacts: Mapping[str, Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """The canonical `framework_crossruntime.json` payload, or None when no
    language published client sites (nothing crosses a runtime)."""
    sites: List[Mapping[str, Any]] = []
    for lang in sorted(artifacts):
        sites.extend(s for s in artifacts[lang].get("client_sites") or () if isinstance(s, Mapping))
    if not sites:
        return None
    endpoints = server_endpoints(artifacts)
    rows = []
    for s in finalize_client_sites(sites):
        r = _join_one(s, endpoints)
        fan = r.pop("_fanout", None)
        if not fan:
            rows.append(r)
            continue
        for sv in fan:   # one delivery per consumer
            rows.append({**r, "server": sv, "attributes": {**(r.get("attributes") or {}), "fanout": len(fan)}})
    counters: Dict[Tuple[str, str, str], int] = {}
    for r in rows:
        caller = str((r.get("client") or {}).get("caller_symbol") or (r.get("client") or {}).get("file") or "")
        anchor = str(r.get("key") or r.get("raw") or "?")
        k = (str(r["channel"]), caller, anchor)
        counters[k] = counters.get(k, 0) + 1
        r["id"] = f"xr:{r['channel']}:{caller}:{anchor}#{counters[k]}"
    rows.sort(key=lambda r: str(r["id"]))
    rels: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for r in rows:
        if r["status"] != ff.EXACT:
            continue
        cl, sv = r["client"], r["server"]
        src = str(cl.get("caller_symbol") or "")
        if not src:
            continue
        k = (src, str(sv["registration"]), str(r["key"]))
        rel = rels.setdefault(k, {
            "kind": "CROSS_RUNTIME_CALL", "src": src, "dst": sv["registration"], "status": ff.EXACT,
            "framework": cl.get("framework"), "language": cl.get("language"),
            "attributes": {"channel": r["channel"], "key": r["key"], "server_language": sv.get("language"),
                           "server_framework": sv.get("framework"), "handler": sv.get("handler"),
                           "handler_status": sv.get("handler_status"), "calls": []},
        })
        rel["attributes"]["calls"].append(r["id"])
    relations = []
    for k in sorted(rels):
        rel = rels[k]
        rel["attributes"] = {a: v for a, v in rel["attributes"].items() if v is not None}
        relations.append(rel)
    by_status = {s: 0 for s in ff.TARGET_STATUSES}
    by_channel: Dict[str, Dict[str, int]] = {}
    for r in rows:
        by_status[r["status"]] += 1
        slot = by_channel.setdefault(str(r["channel"]), {s: 0 for s in ff.TARGET_STATUSES})
        slot[r["status"]] += 1
    file_edges = file_edges_of(rows)
    return {
        **({"file_edges": file_edges} if file_edges else {}),
        "schema_version": SCHEMA_VERSION,
        "languages": sorted(artifacts),
        "summary": {"calls_total": len(rows), "calls_by_status": by_status,
                    "calls_by_channel": {k: by_channel[k] for k in sorted(by_channel)},
                    "relations_total": len(relations),
                    "cross_language_relations": sum(1 for r in relations
                                                    if r["attributes"].get("server_language") != r.get("language"))},
        "calls": rows,
        "relations": relations,
    }


_MAX_EDGE_KEYS = 5


def file_edges_of(rows: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """File-level view of the PROVEN joins (REMEDIATION_PLAN Phase 7, decision 3): one row per (client file,
    file of the server handler), with the channels, the number of client calls and the first keys.

    These are NOT edges of the module graph: a client and its server are not a code cycle, and a route file
    is not a hub because many clients call it. They are for impact questions (the blast-radius slice follows
    them: a change to a handler reaches the files that call it across the boundary). A call whose client and
    handler are in the same file adds nothing and is left out."""
    acc: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        if r.get("status") != ff.EXACT:
            continue
        cl, sv = r.get("client") or {}, r.get("server") or {}
        src = str(cl.get("file") or "")
        dst = str(sv.get("handler") or "").split("#", 1)[0] or str(sv.get("file") or "")
        if not src or not dst or src == dst:
            continue
        e = acc.setdefault((src, dst), {"src": src, "dst": dst, "kind": "cross_runtime", "structural": False,
                                        "channels": set(), "calls": 0, "keys": set(),
                                        "src_language": cl.get("language"), "dst_language": sv.get("language")})
        e["channels"].add(str(r.get("channel")))
        e["calls"] += 1
        e["keys"].add(str(r.get("key")))
    out: List[Dict[str, Any]] = []
    for k in sorted(acc):
        e = acc[k]
        keys = sorted(e["keys"])
        e["channels"] = sorted(e["channels"])
        e["keys"] = keys[:_MAX_EDGE_KEYS]
        if len(keys) > _MAX_EDGE_KEYS:
            e["keys_total"] = len(keys)
        out.append({a: v for a, v in e.items() if v is not None})
    return out


def canonical_bytes(payload: Mapping[str, Any]) -> bytes:
    return ff.canonical_bytes(payload)


# ---------------------------------------------------------------------------------------- shared helpers
def npm_scope_info(manifests: Any, rel_file: str) -> Tuple[str, List[str]]:
    """(app scope, nested npm scopes of other apps) of a TS/JS client file."""
    scope = (manifests.scope_for("npm", rel_file) if manifests is not None else None) or "."
    nested: List[str] = []
    if manifests is not None:
        for s in manifests.scopes("npm"):
            if s != scope and (scope in (".", "") or s.startswith(scope.rstrip("/") + "/")):
                nested.append(s)
    return scope, sorted(set(nested))


_DIRECTIVE = re.compile(rb"\A(?:\xef\xbb\xbf)?(?:\s+|//[^\n]*\n|/\*.*?\*/)*(['\"])use (server|client)\1", re.S)


def module_directive(data: Optional[bytes]) -> Optional[str]:
    """'server' / 'client' when the module's first statement is the React
    `'use server'` / `'use client'` directive."""
    if not data:
        return None
    m = _DIRECTIVE.match(data)
    return m.group(2).decode() if m else None


_FN_DIRECTIVE = re.compile(rb"\A[^{};]*?\{\s*(['\"])use server\1")


def function_directive(data: bytes, pos: int) -> bool:
    """True when the function declared at byte offset `pos` starts its body
    with the `'use server'` directive."""
    return bool(_FN_DIRECTIVE.match(data[pos:pos + 600]))
