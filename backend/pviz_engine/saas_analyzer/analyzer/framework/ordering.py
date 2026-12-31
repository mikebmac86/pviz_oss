# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ordering.py
"""
Middleware / interceptor ordering engine (FW-22, campaign
PVIZ-FRAMEWORK-20261020, pass F05; FRAMEWORK_SEMANTIC_MODEL.md FP06 and
sec. 7 `order_chain`). Nothing here is framework-specific: the adapters
(imperative engine sites, Nest / Spring / Servlet declarative adapters)
attach two private facts to the records they emit, and this module turns
them into order indices, an effective chain per route and MIDDLEWARE_*
relations.

  MIDDLEWARE registration  `_mw` = {
      scope     scope key (the scope VALUE it is registered on: an
                application root / group / router / controller type /
                container-global key / a route for route-local middleware)
      body      the registering body (caller symbol / declaration id)
      seq       (file, line, col, arg index) source position
      relation  MIDDLEWARE_BEFORE | MIDDLEWARE_AFTER | MIDDLEWARE_WRAPS
      applies   subsequent | all | preceding (routes added after / all /
                before the registration on the same scope)
      stack     forward | reverse (reverse: the LAST registered runs first,
                Actix `.wrap`, Axum / Tower `.layer`)
      phase     (name, rank): frameworks with fixed phases (Nest middleware <
                guards < interceptors < pipes; Spring security < servlet
                filters < handler interceptors) order by rank first
      precedence  literal declared order (Spring `@Order(n)`) or None
      matcher   (pattern, status, kind) path matcher or None
      expands   scope key of a nested stack (Tower ServiceBuilder) or None }
  ROUTE_HANDLER registration `_mwctx` = {
      levels    [(scope key, entry)] outermost first; entry = (file, line,
                col, body) of the site that attached the next-inner level
                (or the route itself) to that scope; None = the route site
      unknown   True when an enclosing scope is not proven (unknown
                receiver / unmounted sub-router): chain status UNRESOLVED
      path / path_status  the composed route path (matchers) }

Order indices (FP06 verification): within one scope, middleware registered
in ONE body get 1-based source-order indices with order_status EXACT; when
a scope's middleware come from several bodies the per-body index is kept
but order_status is UNRESOLVED (no inter-procedural ordering is assumed).
A literal declared precedence (`@Order(n)`) orders by value (ties /
missing values UNRESOLVED).

Effective chain per route: for every level of the route (outer scope
first), the middleware of that scope that apply to it (`applies` vs. the
level's entry site: same body -> source order decides, EXACT; different
bodies -> applies_status UNRESOLVED), in stack order, then route-local
middleware in argument order; sorted by (phase rank, level, position). A
matcher applies EXACT only when both the pattern and the route path are
literal. The route gets `attributes.middleware_chain` (entries name the
middleware registration ids) and `middleware_chain_status`; every EXACT
middleware target -> EXACT route pair gives one relation
`src=<middleware target> dst=<route registration id>` with `order` (chain
position), `order_status` and `via` (the middleware registration).

Relations never become call edges or file edges (model sec. 5).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

RELATIONS = ("MIDDLEWARE_BEFORE", "MIDDLEWARE_AFTER", "MIDDLEWARE_WRAPS")
UNKNOWN_LEVEL = "<unknown>"

# Framework semantics table (data): framework -> (relation, applies, stack).
# Express `next()` chains run before the handler (BEFORE); Koa / Hono /
# Gin / Echo / Chi / Fiber / gorilla `next`-wrapping and Tower / Actix /
# Axum layers wrap it (WRAPS). Applicability: Express / Koa / Hono / Fiber /
# Gin / h3 stacks are positional (`subsequent`: a route registered before
# the `use` never passes through it); Echo `Use` / chi `Use` (must precede
# routes) / gorilla `Use` / Actix `wrap` / Ktor `install` / Fastify hooks
# apply to every route of the scope (`all`); Axum `layer` wraps only the
# routes ALREADY added (`preceding`). Actix `wrap` and Axum / Tower router
# layers run last-registered first (`reverse`); a ServiceBuilder runs its
# layers top to bottom.
SEMANTICS: Dict[str, Tuple[str, str, str]] = {
    "express": ("MIDDLEWARE_BEFORE", "subsequent", "forward"),
    "koa": ("MIDDLEWARE_WRAPS", "subsequent", "forward"),
    "hono": ("MIDDLEWARE_WRAPS", "subsequent", "forward"),
    "nitro_h3": ("MIDDLEWARE_BEFORE", "subsequent", "forward"),
    "fastify": ("MIDDLEWARE_BEFORE", "all", "forward"),
    "gin": ("MIDDLEWARE_WRAPS", "subsequent", "forward"),
    "echo": ("MIDDLEWARE_WRAPS", "all", "forward"),
    "chi": ("MIDDLEWARE_WRAPS", "all", "forward"),
    "fiber": ("MIDDLEWARE_WRAPS", "subsequent", "forward"),
    "gorilla_mux": ("MIDDLEWARE_WRAPS", "all", "forward"),
    "axum": ("MIDDLEWARE_WRAPS", "preceding", "reverse"),
    "tower": ("MIDDLEWARE_WRAPS", "all", "forward"),
    "actix_web": ("MIDDLEWARE_WRAPS", "all", "reverse"),
    "ktor": ("MIDDLEWARE_WRAPS", "all", "forward"),
    "nestjs": ("MIDDLEWARE_BEFORE", "all", "forward"),
    "servlet": ("MIDDLEWARE_WRAPS", "all", "forward"),
    "spring_web": ("MIDDLEWARE_WRAPS", "all", "forward"),
    "spring_security": ("MIDDLEWARE_BEFORE", "all", "forward"),
}

# Fastify hook names -> (phase rank, relation): request hooks run before the
# handler, reply hooks after it.
FASTIFY_HOOKS: Dict[str, Tuple[int, str]] = {
    "onRequest": (1, "MIDDLEWARE_BEFORE"), "preParsing": (2, "MIDDLEWARE_BEFORE"),
    "preValidation": (3, "MIDDLEWARE_BEFORE"), "preHandler": (4, "MIDDLEWARE_BEFORE"),
    "preSerialization": (5, "MIDDLEWARE_AFTER"), "onSend": (6, "MIDDLEWARE_AFTER"),
    "onResponse": (7, "MIDDLEWARE_AFTER"), "onError": (8, "MIDDLEWARE_AFTER"),
    "onTimeout": (9, "MIDDLEWARE_AFTER"), "onRequestAbort": (9, "MIDDLEWARE_AFTER"),
}
# NestJS request pipeline: middleware -> guards -> interceptors -> pipes ->
# handler; exception filters after (on error).
NEST_PHASES: Dict[str, Tuple[int, str]] = {
    "middleware": (0, "MIDDLEWARE_BEFORE"), "guard": (1, "MIDDLEWARE_BEFORE"),
    "interceptor": (2, "MIDDLEWARE_WRAPS"), "pipe": (3, "MIDDLEWARE_BEFORE"),
    "filter": (4, "MIDDLEWARE_AFTER"),
}
# Servlet container / Spring MVC pipeline: the Spring Security filter chain
# (default order -100, before ordinary filters) -> servlet filters ->
# DispatcherServlet handler interceptors -> handler.
JVM_PHASES: Dict[str, Tuple[int, str]] = {
    "security_filter_chain": (5, "MIDDLEWARE_BEFORE"), "servlet_filter": (10, "MIDDLEWARE_WRAPS"),
    "handler_interceptor": (20, "MIDDLEWARE_WRAPS"),
}


# Named phases of imperative registrars (rank: lower runs first).
PHASE_RANKS: Dict[str, int] = {"pre_router": -1, "default": 0}


def mw_facts(*, framework: str, scope: str, body: str, seq: Tuple[Any, ...], phase: Optional[Tuple[str, int]] = None,
             relation: Optional[str] = None, applies: Optional[str] = None, stack: Optional[str] = None,
             precedence: Optional[int] = None, precedence_status: Optional[str] = None,
             matcher: Optional[Tuple[Optional[str], str, str]] = None, expands: Optional[str] = None,
             route_local: Optional[str] = None, scope_kind: str = "scope",
             scope_site: Optional[Mapping[str, Any]] = None,
             precedence_scale: Optional[str] = None) -> Dict[str, Any]:
    """The private `_mw` fact of one MIDDLEWARE registration. `precedence_scale` names what a precedence value
    counts (Spring `@Order` values, web.xml document positions): values of two scales are not comparable."""
    rel, app, stk = SEMANTICS.get(framework, ("MIDDLEWARE_BEFORE", "all", "forward"))
    return {
        "scope": scope, "body": body, "seq": tuple(seq), "relation": relation or rel,
        "applies": applies or app, "stack": stack or stk, "phase": phase or ("default", 0),
        "precedence": precedence, "precedence_status": precedence_status, "precedence_scale": precedence_scale,
        "matcher": matcher, "expands": expands, "route_local": route_local, "scope_kind": scope_kind,
        "scope_site": dict(scope_site) if scope_site else None,
    }


# ---------------------------------------------------------------------------
# matchers
# ---------------------------------------------------------------------------

def _segs(p: str) -> List[str]:
    return [s for s in str(p or "").split("/") if s]


def matcher_applies(pattern: Optional[str], kind: str, path: Optional[str]) -> Optional[bool]:
    """True / False when decidable from literals, None otherwise.
    kinds: prefix (Express / Fiber / Koa mount prefix, segment-wise), glob
    (Hono `*` / `/api/*`), ant (Spring `**` / `*` / `?`), servlet (`/x/*`
    prefix, `*.ext` extension, `/` default, exact)."""
    if pattern is None or path is None:
        return None
    if kind == "prefix":
        ps, rs = _segs(pattern), _segs(path)
        return rs[:len(ps)] == ps
    if kind == "glob":
        if pattern in ("*", "/*", "/**"):
            return True
        rx = "^" + re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", ".*") + "$"
        return re.match(rx, path) is not None or (pattern.endswith("/*") and _segs(path) == _segs(pattern[:-2]))
    if kind == "ant":
        rx = ""
        i = 0
        p = pattern
        while i < len(p):
            if p.startswith("/**", i):
                rx += "(?:/.*)?"
                i += 3
            elif p.startswith("**", i):
                rx += ".*"
                i += 2
            elif p[i] == "*":
                rx += "[^/]*"
                i += 1
            elif p[i] == "?":
                rx += "[^/]"
                i += 1
            else:
                rx += re.escape(p[i])
                i += 1
        return re.match("^" + rx + "/?$", path) is not None
    if kind == "servlet":
        if pattern == "/" or pattern == "/*":
            return True
        if pattern.startswith("*."):
            return path.endswith(pattern[1:])
        if pattern.endswith("/*"):
            ps, rs = _segs(pattern[:-2]), _segs(path)
            return rs[:len(ps)] == ps
        return _segs(pattern) == _segs(path)
    return None


# ---------------------------------------------------------------------------
# compose
# ---------------------------------------------------------------------------

def _seq_key(seq: Sequence[Any]) -> Tuple[Any, ...]:
    return tuple(int(x) if isinstance(x, int) else str(x) for x in seq)


def _before(a: Sequence[Any], b: Sequence[Any]) -> bool:
    """Source order of two (file, line, col, ...) positions in one file."""
    return (int(a[1]), int(a[2]), int(a[3]) if len(a) > 3 and isinstance(a[3], int) else 0) < \
        (int(b[1]), int(b[2]), int(b[3]) if len(b) > 3 and isinstance(b[3], int) else 0)


def _ref_of(rec: Dict[str, Any], prefix: str, n: int) -> str:
    if not rec.get("_ref"):
        rec["_ref"] = f"<ref:{prefix}:{n}>"
    return str(rec["_ref"])


def strip_private(regs: Iterable[Dict[str, Any]]) -> None:
    for r in regs:
        r.pop("_mw", None)
        r.pop("_mwctx", None)
        r.pop("_mwlocal", None)


def compose(regs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Order indices + effective chains + MIDDLEWARE_* relations (in place
    on `regs`; returns the relations, naming records by `_ref` tokens that
    `framework_facts.build_artifact` resolves to final ids)."""
    try:
        return _compose(regs)
    finally:
        strip_private(regs)


def _compose(regs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    mws = [r for r in regs if r.get("kind") == "MIDDLEWARE" and isinstance(r.get("_mw"), Mapping)]
    routes = [r for r in regs if r.get("kind") == "ROUTE_HANDLER" and isinstance(r.get("_mwctx"), Mapping)]
    if not mws:
        for r in routes:
            ctx = r["_mwctx"]
            if ctx.get("annotate_empty"):
                r.setdefault("attributes", {})["middleware_chain"] = []
                r["attributes"]["middleware_chain_status"] = ff.UNRESOLVED if ctx.get("unknown") else ff.EXACT
        return []
    for i, r in enumerate(sorted(mws, key=lambda x: _seq_key(x["_mw"]["seq"]))):
        _ref_of(r, "mw", i)
    # ---- order indices per scope ------------------------------------------------
    by_scope: Dict[str, List[Dict[str, Any]]] = {}
    for r in mws:
        by_scope.setdefault(str(r["_mw"]["scope"]), []).append(r)
    for scope, rows in by_scope.items():
        bodies = sorted({str(r["_mw"]["body"]) for r in rows})
        prec = [r for r in rows if r["_mw"].get("precedence") is not None]
        if prec:
            vals = [r["_mw"]["precedence"] for r in prec]
            # precedences of two scales in one scope (web.xml positions beside `@Order` values): no order between
            # them is proven, so none of the scope's indices is EXACT
            one_scale = len({r["_mw"].get("precedence_scale") for r in prec}) == 1
            ordered = sorted(rows, key=lambda r: (r["_mw"].get("precedence") is None,
                                                  r["_mw"].get("precedence") or 0, _seq_key(r["_mw"]["seq"])))
            for i, r in enumerate(ordered, 1):
                exact = (one_scale and r["_mw"].get("precedence") is not None and vals.count(r["_mw"]["precedence"]) == 1
                         and r["_mw"].get("precedence_status", ff.EXACT) == ff.EXACT)
                r["order"], r["order_status"] = i, ff.EXACT if exact else ff.UNRESOLVED
            continue
        for b in bodies:
            mine = sorted((r for r in rows if str(r["_mw"]["body"]) == b), key=lambda r: _seq_key(r["_mw"]["seq"]))
            for i, r in enumerate(mine, 1):
                r["order"] = i
                r["order_status"] = ff.EXACT if (len(bodies) == 1 and scope != UNKNOWN_LEVEL
                                                 and r["_mw"].get("precedence_status") != ff.UNRESOLVED) \
                    else ff.UNRESOLVED
    for r in mws:
        m = r["_mw"]
        a = r.setdefault("attributes", {}).setdefault("middleware", {})
        a.update({"phase": m["phase"][0], "relation": m["relation"], "applies": m["applies"], "stack": m["stack"],
                  "scope_kind": m["scope_kind"]})
        if m.get("scope_site"):
            a["scope_site"] = m["scope_site"]
        if m.get("matcher"):
            pat, st, kind = m["matcher"]
            a.update({"matcher": pat, "matcher_status": st, "matcher_kind": kind})
        if m.get("precedence") is not None:
            a["precedence"] = m["precedence"]
        if m["scope"].startswith("<ref:"):
            a["scope"] = m["scope"]       # resolved to the ROUTE_SCOPE id by build_artifact (or dropped)
        elif not m["scope"].startswith(("root:", "body:", "<local:", UNKNOWN_LEVEL)):
            a["scope"] = m["scope"]
    # ---- effective chains --------------------------------------------------------
    rels: List[Dict[str, Any]] = []
    expand_cache: Dict[str, List[Dict[str, Any]]] = {}

    def stack_of(scope: str) -> List[Dict[str, Any]]:
        rows = sorted(by_scope.get(scope, ()), key=lambda r: (r.get("order") or 0, _seq_key(r["_mw"]["seq"])))
        if rows and rows[0]["_mw"]["stack"] == "reverse":
            rows = list(reversed(rows))
        return rows

    def expanded(r: Dict[str, Any], depth: int = 0) -> List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]]:
        exp = r["_mw"].get("expands")
        if not exp or depth > 4:
            return [(r, None)]
        out: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []
        for inner in stack_of(exp):
            for x, _p in expanded(inner, depth + 1):
                out.append((x, r))
        return out or [(r, None)]

    for ri, route in enumerate(sorted(routes, key=lambda x: _seq_key((x.get("site") or {}).get("file") or "",))):
        ctx = route["_mwctx"]
        site = route.get("site") or {}
        rseq = (site.get("file"), int(site.get("line") or 0), int(site.get("col") or 0), 0, site.get("caller_symbol"))
        path = ((route.get("attributes") or {}).get("route") or {}).get("path")
        path_exact = ((route.get("attributes") or {}).get("route") or {}).get("path_status") == ff.EXACT
        entries: List[Tuple[Tuple[int, int, int, int], Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]]]] = []
        unknown = bool(ctx.get("unknown"))
        levels = list(ctx.get("levels") or ())
        for li, (key, entry) in enumerate(levels):
            if key == UNKNOWN_LEVEL:
                unknown = True
                continue
            ent = tuple(entry) if entry else rseq
            for pos, mw in enumerate(stack_of(str(key))):
                m = mw["_mw"]
                if m.get("route_local"):
                    continue
                applies_status = ff.EXACT
                ok = True
                if m["applies"] in ("subsequent", "preceding"):
                    same = str(m["seq"][0]) == str(ent[0]) and str(m["body"]) == str(ent[4] if len(ent) > 4 else "")
                    if same:
                        before = _before(m["seq"], ent)
                        ok = before if m["applies"] == "subsequent" else not before
                    else:
                        applies_status = ff.UNRESOLVED
                if not ok:
                    continue
                if m.get("matcher"):
                    pat, st, kind = m["matcher"]
                    hit = matcher_applies(pat, kind, path) if st == ff.EXACT and path_exact else None
                    if hit is False:
                        continue
                    if hit is None:
                        applies_status = ff.UNRESOLVED
                for x, via_stack in expanded(mw):
                    entries.append(((m["phase"][1], li, pos, len(entries)), x, {"applies_status": applies_status}, via_stack))
        rref = None
        local = sorted((r for r in mws if r["_mw"].get("route_local") and r["_mw"]["route_local"] == route.get("_mwlocal")),
                       key=lambda r: _seq_key(r["_mw"]["seq"]))
        for pos, mw in enumerate(local):
            entries.append(((mw["_mw"]["phase"][1], len(levels), pos, len(entries)), mw, {"applies_status": ff.EXACT}, None))
        entries.sort(key=lambda e: e[0])
        chain: List[Dict[str, Any]] = []
        all_exact = not unknown
        for n, (_k, mw, info, via_stack) in enumerate(entries, 1):
            t = mw.get("target") or {}
            # an EXTERNAL middleware is a proven (external) identity: the chain
            # stays exact; AMBIGUOUS / UNRESOLVED members make it PARTIAL
            entry_status = ff.EXACT if (mw.get("status") in (ff.EXACT, ff.EXTERNAL) and mw.get("order_status") == ff.EXACT
                                        and info["applies_status"] == ff.EXACT) else ff.PARTIAL
            if entry_status != ff.EXACT:
                all_exact = False
            row: Dict[str, Any] = {"position": n, "middleware": mw["_ref"], "status": mw.get("status"),
                                   "relation": mw["_mw"]["relation"], "phase": mw["_mw"]["phase"][0],
                                   "order_status": mw.get("order_status"), "applies_status": info["applies_status"]}
            if t.get("symbol"):
                row["target"] = t["symbol"]
            elif t.get("external_symbol"):
                row["external_symbol"] = t["external_symbol"]
            elif t.get("candidates"):
                row["candidates"] = list(t["candidates"])
            else:
                row["raw"] = t.get("raw")
            if mw["_mw"].get("route_local"):
                row["route_local"] = True
            if via_stack is not None:
                row["via_stack"] = via_stack["_ref"]
            chain.append(row)
            if mw.get("status") == ff.EXACT and route.get("status") == ff.EXACT and t.get("symbol"):
                rref = rref or _ref_of(route, "route", ri)
                rel: Dict[str, Any] = {
                    "kind": mw["_mw"]["relation"], "src": str(t["symbol"]), "dst": rref, "status": ff.EXACT,
                    "via": mw["_ref"], "framework": mw.get("framework"), "language": mw.get("language"),
                    "order": n, "order_status": entry_status if entry_status == ff.EXACT else ff.UNRESOLVED,
                    "attributes": {"phase": mw["_mw"]["phase"][0]},
                }
                rels.append(rel)
        if chain or ctx.get("annotate_empty") or levels:
            attrs = route.setdefault("attributes", {})
            attrs["middleware_chain"] = chain
            attrs["middleware_chain_status"] = (ff.UNRESOLVED if unknown and not chain else
                                                ff.EXACT if all_exact else ff.PARTIAL)
    return rels

