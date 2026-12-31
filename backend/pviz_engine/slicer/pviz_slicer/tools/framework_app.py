# SPDX-License-Identifier: AGPL-3.0-only
"""
Application-level framework surfaces (FW-29, campaign PVIZ-FRAMEWORK-20261020,
pass F09).

  framework-detail   one registration / route / symbol: the registration row,
                     registrar and site, scope chain, middleware chain in order,
                     DI dependencies of the handler's owner, lifecycle hooks,
                     framework relations in / out, declarations, diagnostics
  framework-path     entry -> registration -> handler -> bounded reach (call
                     graph + framework hops) -> persistence / RPC / event /
                     external dependencies -> affected tests
  affected-tests     changed symbol(s) or file -> the tests that reach them
                     (reverse call graph + reverse framework hops + exact
                     import bindings of test files), each with its hop chain
  blast-radius --overlay framework
                     the plain file-graph blast radius, byte-for-byte the
                     same, plus a separate `framework_overlay` block

Inputs are the bundle (call_graph.edges = RESOLVED_INTERNAL calls, `edges`,
`nodes`), the framework population sidecar (framework.population; the bundle's
bounded lists otherwise, rows_complete false) and the call-diagnostics sidecar
(EXTERNAL / AMBIGUOUS / UNRESOLVED sites, for dependency and honesty counts).

Framework hops are never calls. Every hop names its kind: `call` (with the
call-graph reason), REGISTERS, CROSS_RUNTIME_CALL, EVENT_PUBLISHES,
GENERATED_BINDING, ORM_ACCESS, COMPONENT_USES, MIDDLEWARE_* or import_binding.
Only EXACT relations and EXACT registration targets are traversed; AMBIGUOUS
registrations contribute their candidates as `possible` paths, UNRESOLVED /
EXTERNAL ones end the path with their raw text and reason.
"""
from __future__ import annotations

import re
from collections import Counter, deque
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from ..loader import BundleGraph
from ._ranking import bounded_markers, bounded_section, ranked_section
from ._symbol_query import match_basis, split_symbol_id
from ._test_paths import is_test_path
from .call_diagnostics import load_diagnostic_population
from .framework import (
    DECLARATION_KINDS,
    INVENTORY_KINDS,
    _reg_row,
    _section,
    load_framework_population,
)

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "ANY", "ALL", "TRACE", "CONNECT")
_ROUTE_QUERY = re.compile(r"^\s*(?:(" + "|".join(HTTP_METHODS) + r")\s+)?(/\S*)\s*$", re.IGNORECASE)
# registration kinds a runtime / framework dispatches without a user call chain
_DISPATCHED_MECHANISMS = ("annotation", "decorator", "attribute_macro", "file_convention", "config_file",
                          "idl", "generated", "type_contract", "language_convention")
_ENTRY_KINDS = ("RUNTIME_ENTRY", "COMMAND_ENTRY", "SCHEDULED_ENTRY")
_PATH_KINDS = ("ROUTE_HANDLER", "FILE_ROUTE", "RPC_IMPLEMENTATION", "RUNTIME_ENTRY", "COMMAND_ENTRY",
               "SCHEDULED_ENTRY", "EVENT_SUBSCRIBER", "ECS_SYSTEM", "LIFECYCLE_HOOK", "ROUTE_SCOPE",
               "MIDDLEWARE", "DI_PROVIDER")
_PERSISTENCE_DECLS = ("ORM_ENTITY", "MAPPED_STATEMENT")


def _symbol_file(sym: Any) -> str:
    text = str(sym or "")
    if text.startswith("fw:") or text.startswith("xr:") or "#" not in text:
        return ""
    return split_symbol_id(text)[0]


def _owner(sym: str) -> Optional[str]:
    """`<file>#Owner` of `<file>#Owner.member` / `<file>#Owner::member`."""
    file_part, qual = split_symbol_id(sym)
    if not file_part:
        return None
    dot, colons = qual.rfind("."), qual.rfind("::")
    if max(dot, colons) <= 0:
        return None
    head = qual.rsplit("::", 1)[0] if colons > dot else qual.rsplit(".", 1)[0]
    return f"{file_part}#{head}"


def is_test_symbol(sym: Any) -> bool:
    f = _symbol_file(sym)
    return bool(f) and is_test_path(f)


def _norm_reg(reg: Mapping[str, Any], *, from_population: bool) -> Dict[str, Any]:
    if from_population:
        site = reg.get("site") or {}
        target = reg.get("target") or {}
        return {
            "id": reg.get("id"), "kind": reg.get("kind"), "framework": reg.get("framework"),
            "language": reg.get("language"), "status": reg.get("status"), "mechanism": reg.get("mechanism"),
            "target": target.get("symbol"), "candidates": list(target.get("candidates") or ()),
            "raw": target.get("raw"), "reason": target.get("reason"),
            "external_symbol": target.get("external_symbol"), "site_file": site.get("file"),
            "site_line": site.get("line"), "caller": site.get("caller_symbol"),
            "registrar": site.get("registrar"), "registrar_status": site.get("registrar_status"),
            "scope_chain": list(reg.get("scope_chain") or ()), "attributes": dict(reg.get("attributes") or {}),
            "liveness": reg.get("liveness"), "row": _reg_row(dict(reg)),
        }
    row = dict(reg)
    return {
        "id": row.get("id"), "kind": row.get("kind"), "framework": row.get("framework"),
        "language": row.get("language"), "status": row.get("status"), "mechanism": row.get("mechanism"),
        "target": row.get("target"), "candidates": list(row.get("candidates") or ()), "raw": row.get("raw"),
        "reason": row.get("reason"), "external_symbol": None, "site_file": row.get("site_file"),
        "site_line": row.get("site_line"), "caller": None, "registrar": None, "registrar_status": None,
        "scope_chain": [], "attributes": {}, "liveness": None, "row": row,
    }


class AppIndex:
    """Joined view of call graph, framework population and call diagnostics."""

    def __init__(self, graph: BundleGraph) -> None:
        self.graph = graph
        sec = _section(graph)
        population, info = load_framework_population(graph)
        self.framework_source = {"rows_source": "sidecar" if population is not None else "bundle",
                                 "population": info}
        regs: List[Dict[str, Any]] = []
        if population is not None:
            regs = [_norm_reg(r, from_population=True) for r in population.get("registrations") or ()
                    if isinstance(r, Mapping)]
            rels = [dict(r) for r in population.get("relations") or () if isinstance(r, Mapping)]
            decls = [dict(d) for d in population.get("declarations") or () if isinstance(d, Mapping)]
            diags = [dict(d) for d in population.get("diagnostics") or () if isinstance(d, Mapping)]
            xr = (population.get("cross_runtime") or {}) if isinstance(population.get("cross_runtime"), Mapping) else {}
            self.xr_calls = [self._xr_from_population(c) for c in xr.get("calls") or () if isinstance(c, Mapping)]
            complete = True
        else:
            inv = sec.get("inventories") or {}
            complete = not sec.get("relations_truncated")
            for key, kind in INVENTORY_KINDS.items():
                if kind in DECLARATION_KINDS or kind == "CROSS_RUNTIME_CALL":
                    continue
                complete = complete and not inv.get(f"{key}_truncated")
                regs.extend(_norm_reg({**r, "kind": kind}, from_population=False)
                            for r in inv.get(key) or () if isinstance(r, Mapping))
            rels = [dict(r) for r in sec.get("relations") or () if isinstance(r, Mapping)]
            decls = []
            for key, kind in INVENTORY_KINDS.items():
                if kind in DECLARATION_KINDS:
                    complete = complete and not inv.get(f"{key}_truncated")
                    decls.extend({"kind": kind, "symbol": r.get("symbol") or r.get("target"),
                                  "framework": r.get("framework"), "language": r.get("language"),
                                  "status": r.get("status"), "attributes": dict(r)}
                                 for r in inv.get(key) or () if isinstance(r, Mapping))
            diags = [dict(d) for d in sec.get("diagnostics") or () if isinstance(d, Mapping)]
            xs = sec.get("cross_runtime") or {}
            self.xr_calls = [dict(c) for c in xs.get("calls") or () if isinstance(c, Mapping)]
        self.framework_complete = complete
        self.framework_source["rows_complete"] = complete
        self.regs: Dict[str, Dict[str, Any]] = {}
        for r in regs:
            if r.get("id"):
                self.regs[str(r["id"])] = r
        self.rels = [r for r in rels if r.get("kind") != "CROSS_RUNTIME_CALL"]
        self.decls = decls
        self.diags = diags

        self.regs_by_target: Dict[str, List[str]] = {}
        self.regs_by_candidate: Dict[str, List[str]] = {}
        self.regs_by_caller: Dict[str, List[str]] = {}
        for rid in sorted(self.regs):
            r = self.regs[rid]
            if r.get("status") == "EXACT" and r.get("target"):
                self.regs_by_target.setdefault(str(r["target"]), []).append(rid)
            if r.get("status") == "AMBIGUOUS":
                for c in r.get("candidates") or ():
                    self.regs_by_candidate.setdefault(str(c), []).append(rid)
            if r.get("caller"):
                self.regs_by_caller.setdefault(str(r["caller"]), []).append(rid)
        self.rel_out: Dict[str, List[Dict[str, Any]]] = {}
        self.rel_in: Dict[str, List[Dict[str, Any]]] = {}
        for r in sorted(self.rels, key=lambda x: (str(x.get("kind")), str(x.get("src")), str(x.get("dst")),
                                                  str(x.get("via") or ""))):
            if r.get("status") not in (None, "EXACT"):
                continue
            self.rel_out.setdefault(str(r.get("src")), []).append(r)
            self.rel_in.setdefault(str(r.get("dst")), []).append(r)
        # EVENT_PUBLISHES: subscriber registration id -> publishing relations
        self.publishers_of_sub: Dict[str, List[Dict[str, Any]]] = {}
        for r in self.rels:
            if r.get("kind") == "EVENT_PUBLISHES":
                for sub in (r.get("attributes") or {}).get("subscriber") or ():
                    self.publishers_of_sub.setdefault(str(sub), []).append(r)
        self.xr_by_server: Dict[str, List[Dict[str, Any]]] = {}
        self.xr_by_caller: Dict[str, List[Dict[str, Any]]] = {}
        for c in self.xr_calls:
            if c.get("server_registration"):
                self.xr_by_server.setdefault(str(c["server_registration"]), []).append(c)
            if c.get("caller"):
                self.xr_by_caller.setdefault(str(c["caller"]), []).append(c)
        self.decls_by_symbol: Dict[str, List[Dict[str, Any]]] = {}
        self.entities: Set[str] = set()
        self.injections_by_owner: Dict[str, List[Dict[str, Any]]] = {}
        for d in self.decls:
            sym = str(d.get("symbol") or "")
            if sym:
                self.decls_by_symbol.setdefault(sym, []).append(d)
            if d.get("kind") in _PERSISTENCE_DECLS and sym:
                self.entities.add(sym)
            if d.get("kind") == "DI_INJECTION_POINT":
                owner = str((d.get("attributes") or {}).get("owner") or _owner(sym) or "")
                if owner:
                    self.injections_by_owner.setdefault(owner, []).append(d)
        self.lifecycle_by_owner: Dict[str, List[str]] = {}
        for rid, r in sorted(self.regs.items()):
            lc = (r.get("attributes") or {}).get("lifecycle")
            if r.get("kind") == "LIFECYCLE_HOOK" and isinstance(lc, Mapping) and lc.get("owner"):
                self.lifecycle_by_owner.setdefault(str(lc["owner"]), []).append(rid)

        cg = getattr(graph, "call_graph", None) or {}
        self.calls_out: Dict[str, List[Tuple[str, str]]] = {}
        self.calls_in: Dict[str, List[Tuple[str, str]]] = {}
        self.call_lines: Dict[Tuple[str, str], Set[int]] = {}
        for e in cg.get("edges") or ():
            if not isinstance(e, Mapping):
                continue
            a, b = str(e.get("caller_symbol") or ""), str(e.get("callee_symbol") or "")
            if a and b:
                self.calls_out.setdefault(a, []).append((b, str(e.get("reason") or "call")))
                self.calls_in.setdefault(b, []).append((a, str(e.get("reason") or "call")))
                self.call_lines.setdefault((a, b), set()).update(
                    int(x) for x in (e.get("lines") if "lines" in e else e.get("sample_lines")) or () if isinstance(x, int))
        for m in (self.calls_out, self.calls_in):
            for k in m:
                m[k] = sorted(set(m[k]))
        summary = cg.get("summary") or {}
        self.call_graph_complete = not summary.get("truncated")
        diag_pop, diag_info = load_diagnostic_population(cg, getattr(graph, "bundle_path", None))
        self.call_diag_source = {"rows_source": "sidecar" if diag_pop is not None else "bundle_sample",
                                 "population": diag_info}
        self.site_rows: Dict[str, List[Dict[str, Any]]] = {}
        if diag_pop is not None:
            for status, rows in sorted(diag_pop.items()):
                for r in rows:
                    self.site_rows.setdefault(str(r.get("caller_symbol") or ""), []).append(dict(r, status=status))
        else:
            # CR01: the bundle builder writes `<status>_sample` (builders_call_graph.py); the plural spelling
            # read here never matched, so a bundle without its sidecar lost every possible_call hop.
            # The lists are `external` / `unresolved` / `ambiguous`; earlier engine versions wrote `<status>_sample`.
            for status, key in (("EXTERNAL", "external"), ("UNRESOLVED", "unresolved"), ("AMBIGUOUS", "ambiguous"),
                                ("DYNAMIC", "dynamic")):
                diag = cg.get("diagnostics") or {}
                for r in diag.get(key) or diag.get(key + "_sample") or ():
                    if isinstance(r, Mapping):
                        self.site_rows.setdefault(str(r.get("caller_symbol") or ""), []).append(dict(r, status=status))

        # AMBIGUOUS call sites with a finite possible-callee set: `possible_call`
        # hops (never counted as resolved calls)
        self.possible_out: Dict[str, List[Tuple[str, Optional[int]]]] = {}
        self.possible_in: Dict[str, List[Tuple[str, Optional[int]]]] = {}
        for caller, rows in self.site_rows.items():
            for row in rows:
                if row.get("status") != "AMBIGUOUS":
                    continue
                for cand in row.get("possible_callee_symbols") or row.get("candidates") or ():
                    line = row.get("line") if isinstance(row.get("line"), int) else None
                    self.possible_out.setdefault(caller, []).append((str(cand), line))
                    self.possible_in.setdefault(str(cand), []).append((caller, line))
        for m2 in (self.possible_out, self.possible_in):
            for k in m2:
                m2[k] = sorted(set(m2[k]), key=lambda t: (t[0], t[1] or 0))
        # 2026-12-02 (M18): candidate edges (`call_graph.candidate_edges`: the one method of the repository with the
        # called name, on a receiver of unknown type). Weaker than possible_call; a slice follows them only when asked.
        self.candidate_in: Dict[str, List[str]] = {}
        for e in cg.get("candidate_edges") or ():
            if isinstance(e, Mapping) and e.get("caller_symbol") and e.get("callee_symbol"):
                self.candidate_in.setdefault(str(e["callee_symbol"]), []).append(str(e["caller_symbol"]))
        for k in self.candidate_in:
            self.candidate_in[k] = sorted(set(self.candidate_in[k]))

        # file -> node id (Go nodes are packages listing member files)
        self.file_to_node: Dict[str, str] = {}
        self.test_files_by_language: Counter = Counter()
        self.files_by_language: Counter = Counter()
        for nid, node in sorted((getattr(graph, "nodes", None) or {}).items()):
            raw = getattr(node, "_raw", None) or {}
            lang = str(getattr(node, "language", "") or raw.get("language") or "")
            files = {str(getattr(node, "file", "") or "")}
            lf = getattr(node, "language_facts", None) or {}
            for payload in lf.values() if isinstance(lf, Mapping) else ():
                if isinstance(payload, Mapping):
                    for key in ("member_files", "test_member_files"):
                        files.update(str(x) for x in payload.get(key) or ())
            if not any(files):
                files = {nid}
            for f in sorted(x for x in files if x):
                self.file_to_node.setdefault(f, nid)
                self.files_by_language[lang] += 1
                if is_test_path(f):
                    self.test_files_by_language[lang] += 1
        # file edges from test files carrying imported symbol names
        self.test_imports: Dict[str, List[Tuple[str, Optional[Tuple[str, ...]]]]] = {}
        for e in getattr(graph, "edges", None) or ():
            src = str(getattr(e, "src", "") or "")
            dst = str(getattr(e, "dst", "") or "")
            raw = getattr(e, "_raw", None) or {}
            if not src or not dst or not is_test_path(src):
                continue
            names: Optional[Set[str]] = None
            for reason in raw.get("reasons") or ():
                if isinstance(reason, Mapping) and isinstance(reason.get("symbols"), list):
                    names = (names or set()) | {str(s) for s in reason["symbols"]}
            ev = raw.get("evidence") if isinstance(raw.get("evidence"), Mapping) else {}
            for b in ev.get("python_import_bindings") or ():
                if isinstance(b, Mapping) and b.get("imported"):
                    names = (names or set()) | {str(b["imported"]).rsplit(".", 1)[-1]}
            self.test_imports.setdefault(dst, []).append((src, tuple(sorted(names)) if names is not None else None))
        for dst, pairs in self.test_imports.items():
            named = {src for src, names in pairs if names is not None}
            merged: Dict[str, Optional[Set[str]]] = {}
            for src, names in pairs:
                if names is None and src in named:
                    continue
                cur = merged.get(src)
                merged[src] = None if names is None else set(names) | (cur or set())
            self.test_imports[dst] = [(src, tuple(sorted(merged[src])) if merged[src] is not None else None)
                                      for src in sorted(merged)]

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _xr_from_population(c: Mapping[str, Any]) -> Dict[str, Any]:
        cl = c.get("client") or {}
        sv = c.get("server") or {}
        return {k: v for k, v in {
            "id": c.get("id"), "channel": c.get("channel"), "status": c.get("status"), "key": c.get("key"),
            "key_status": c.get("key_status"), "caller": cl.get("caller_symbol"), "client_file": cl.get("file"),
            "client_line": cl.get("line"), "client_framework": cl.get("framework"),
            "server_registration": sv.get("registration"), "handler": sv.get("handler"),
            "server_framework": sv.get("framework"), "reason": c.get("reason"), "raw": c.get("raw"),
        }.items() if v is not None}

    def node_of(self, sym: str) -> Optional[str]:
        f = _symbol_file(sym)
        return self.file_to_node.get(f) if f else None

    def reg_files(self, rid: str) -> List[str]:
        r = self.regs.get(rid) or {}
        return sorted({x for x in (r.get("site_file"), _symbol_file(r.get("target"))) if x})

    def entity_of(self, sym: str) -> Optional[str]:
        """The ORM entity declaring `sym` (the entity itself or one of its members)."""
        cur: Optional[str] = sym
        for _ in range(4):
            if not cur:
                return None
            if cur in self.entities:
                return cur
            cur = _owner(cur)
        return None

    # ------------------------------------------------------------------ resolution
    def resolve_target(self, target: str, *, match: str = "exact",
                       kinds: Optional[Sequence[str]] = None) -> Tuple[str, List[str], List[str]]:
        """(how, registration ids, symbols without registrations)."""
        text = str(target or "").strip()
        if text in self.regs:
            return "id", [text], []
        m = _ROUTE_QUERY.match(text)
        if m and "#" not in text:
            method = (m.group(1) or "").upper()
            path = m.group(2)
            hits = []
            for rid, r in sorted(self.regs.items()):
                row = r.get("row") or {}
                rpath = row.get("path")
                if rpath is None and isinstance((r.get("attributes") or {}).get("route"), Mapping):
                    rpath = r["attributes"]["route"].get("path")
                # the literal path, or the normalized join key (http:<METHOD>:<path>,
                # parameters as :name) -- '/users/:id' finds Flask '/users/<int:id>'
                join = str(row.get("join") or "")
                jpath = join.split(":", 2)[2] if join.count(":") >= 2 and not join.startswith("~") else None
                if rpath != path and jpath != path:
                    continue
                rmethod = str(row.get("method") or "").upper()
                if method and rmethod and rmethod not in (method, "ANY", "ALL", "*"):
                    continue
                hits.append(rid)
            return "route", hits, []
        hits: List[str] = []
        for rid, r in sorted(self.regs.items()):
            if kinds and r.get("kind") not in kinds:
                continue
            cands = [r.get("target")] + list(r.get("candidates") or ())
            if any(c and match_basis(str(c), text, match=match, file_prefixed=True) for c in cands):
                hits.append(rid)
        if hits:
            return "symbol", hits, []
        known = set(self.calls_out) | set(self.calls_in) | set(self.rel_out) | set(self.rel_in) | set(self.decls_by_symbol)
        syms = sorted(s for s in known if s and "#" in s and match_basis(s, text, match=match, file_prefixed=True))
        if not syms and "#" in text and split_symbol_id(text)[0] in self.file_to_node:
            # a full id in an analyzed file without call / framework facts
            syms = [text]
        return "symbol", [], syms

    # ------------------------------------------------------------------ forward reach
    def anonymous_fallback(self, handler: str, line: Any) -> List[Tuple[str, Dict[str, Any]]]:
        """An anonymous handler (lambda / closure / arrow) without call facts
        of its own: some call graphs attribute the body's calls to the
        enclosing symbol. Only calls of the enclosing symbol on the
        registration line are taken (status PARTIAL)."""
        if not isinstance(line, int) or not re.search(r"\.<(lambda|anonymous|closure)#\d+>$", handler):
            return []
        if self.calls_out.get(handler) or self.site_rows.get(handler) or self.possible_out.get(handler):
            return []
        enclosing = _owner(handler)
        if not enclosing:
            return []
        out: List[Tuple[str, Dict[str, Any]]] = []
        for callee, reason in self.calls_out.get(enclosing, ()):
            if line in self.call_lines.get((enclosing, callee), ()):
                out.append((callee, {"hop": "enclosing_scope_line", "reason": reason, "status": "PARTIAL",
                                     "enclosing": enclosing}))
        for cand, ln in self.possible_out.get(enclosing, ()):
            if ln == line:
                out.append((cand, {"hop": "enclosing_scope_line", "reason": "possible_call", "status": "AMBIGUOUS",
                                   "enclosing": enclosing}))
        return out

    def forward(self, starts: Sequence[str], *, depth: int, max_nodes: int,
                extra: Optional[Mapping[str, Sequence[Tuple[str, Dict[str, Any]]]]] = None) -> Dict[str, Any]:
        seen: Dict[str, Dict[str, Any]] = {}
        q: deque = deque()
        for s in sorted(set(starts)):
            seen[s] = {"symbol": s, "depth": 0}
            q.append(s)
        truncated = False
        while q:
            cur = q.popleft()
            d = seen[cur]["depth"]
            if d >= depth:
                continue
            nxt: List[Tuple[str, Dict[str, Any]]] = list((extra or {}).get(cur, ()))
            for callee, reason in self.calls_out.get(cur, ()):
                nxt.append((callee, {"hop": "call", "reason": reason}))
            for cand, _line in self.possible_out.get(cur, ()):
                nxt.append((cand, {"hop": "possible_call", "status": "AMBIGUOUS"}))
            for c in self.xr_by_caller.get(cur, ()):
                if c.get("status") == "EXACT" and c.get("handler"):
                    nxt.append((str(c["handler"]), {"hop": "CROSS_RUNTIME_CALL", "key": c.get("key"),
                                                    "channel": c.get("channel")}))
            for r in self.rel_out.get(cur, ()):
                if r.get("kind") == "EVENT_PUBLISHES":
                    for sub in (r.get("attributes") or {}).get("subscriber") or ():
                        tgt = (self.regs.get(str(sub)) or {}).get("target")
                        if tgt and (self.regs.get(str(sub)) or {}).get("status") == "EXACT":
                            nxt.append((str(tgt), {"hop": "EVENT_PUBLISHES", "key": r.get("dst"), "via": sub}))
                elif r.get("kind") == "COMPONENT_USES":
                    nxt.append((str(r.get("dst")), {"hop": "COMPONENT_USES"}))
            for n, via in nxt:
                if n in seen:
                    continue
                if len(seen) >= max_nodes:
                    truncated = True
                    continue
                seen[n] = {"symbol": n, "depth": d + 1, "from": cur, **via}
                q.append(n)
        return {"nodes": seen, "truncated": truncated}

    def dependencies(self, reached: Iterable[str], *, max_rows: int) -> Dict[str, Any]:
        reached = sorted(set(reached))
        persistence: Dict[str, Dict[str, Any]] = {}

        def add_entity(ent: str, basis: str, via: str) -> None:
            slot = persistence.setdefault(ent, {"entity": ent, "basis": set(), "via": set()})
            slot["basis"].add(basis)
            slot["via"].add(via)

        rpc_served: List[Dict[str, Any]] = []
        rpc_calls: List[Dict[str, Any]] = []
        events: List[Dict[str, Any]] = []
        ecs: List[Dict[str, Any]] = []
        external: Counter = Counter()
        incomplete: Counter = Counter()
        for s in reached:
            ent = self.entity_of(s)
            if ent:
                add_entity(ent, "entity_member", s)
            for src in (s, _owner(s)):
                for r in self.rel_out.get(str(src or ""), ()):
                    kind = r.get("kind")
                    dst = str(r.get("dst") or "")
                    if kind == "GENERATED_BINDING" and dst in self.entities:
                        add_entity(dst, "generated_binding" if src == s else "generated_binding_owner", s)
                    elif kind == "ORM_ACCESS" and src == s:
                        add_entity(dst, "orm_access", s)
                    elif kind == "RPC_IMPLEMENTS" and src == s:
                        rpc_served.append({"implementation": s, "idl_method": dst, "framework": r.get("framework")})
                    elif kind == "EVENT_PUBLISHES" and src == s:
                        events.append({"publisher": s, "key": dst, "framework": r.get("framework"),
                                       "subscribers": list((r.get("attributes") or {}).get("subscriber") or ())})
                    elif kind == "ECS_ACCESS" and src == s:
                        ecs.append({"system": s, "type": dst, "mode": (r.get("attributes") or {}).get("mode")})
            for c in self.xr_by_caller.get(s, ()):
                rpc_calls.append({k: c.get(k) for k in ("caller", "channel", "key", "key_status", "status",
                                                        "handler", "server_registration", "reason") if c.get(k)})
            for row in self.site_rows.get(s, ()):
                if row.get("status") == "EXTERNAL":
                    external[str(row.get("external_symbol") or row.get("callee_name") or "?")] += 1
                else:
                    incomplete[str(row.get("status"))] += 1
        ents = []
        for ent in sorted(persistence):
            slot = persistence[ent]
            decl = next(iter(self.decls_by_symbol.get(ent) or ()), {})
            attrs = decl.get("attributes") or {}
            related = sorted({str(r.get("dst")) for r in self.rel_out.get(ent, ()) if r.get("kind") == "ORM_RELATION"})
            ents.append({k: v for k, v in {
                "entity": ent, "kind": decl.get("kind"), "framework": decl.get("framework"),
                "table": attrs.get("table"), "table_status": attrs.get("table_status"),
                "basis": sorted(slot["basis"]), "via": sorted(slot["via"]), "related_entities": related,
            }.items() if v not in (None, [])})
        return {
            **bounded_section("persistence", ents, max_rows),
            **bounded_section("rpc_served", sorted(rpc_served, key=lambda r: (r["implementation"], r["idl_method"])), max_rows),
            **bounded_section("outgoing_runtime_calls", sorted(rpc_calls, key=lambda r: (str(r.get("caller")), str(r.get("key")))), max_rows),
            **bounded_section("events_published", sorted(events, key=lambda r: (r["publisher"], str(r["key"]))), max_rows),
            **bounded_section("ecs_access", sorted(ecs, key=lambda r: (r["system"], str(r["type"]))), max_rows),
            **ranked_section("external_calls", external, max_rows),
            **ranked_section("incomplete_call_sites", incomplete),
        }

    # ------------------------------------------------------------------ reverse reach (tests)
    def affected_tests(self, seeds: Sequence[str], *, depth: int, max_nodes: int,
                       include_candidates: bool = False) -> Dict[str, Any]:
        """Tests reaching any seed (symbol or registration id), walking backwards
        over calls and framework hops. A node is a test when its file is a
        test path (shared slicer classifier, PVIZ-230 / PVIZ-261)."""
        parent: Dict[str, Tuple[Optional[str], Dict[str, Any], int]] = {}
        q: deque = deque()
        for s in sorted(set(seeds)):
            parent[s] = (None, {"hop": "seed"}, 0)
            q.append(s)
        truncated = False
        # 2026-12-03 (review): candidate hops are followed in a second pass, from everything the first pass reached.
        # In one pass a test reachable through proven calls was claimed first by a shorter candidate hop and reported
        # as `candidate`, and candidate-only nodes used up the node budget of the proven reach.
        follow_candidates = False
        while q or (include_candidates and not follow_candidates):
            if not q:
                follow_candidates = True
                q.extend(sorted(parent, key=lambda n: (parent[n][2], n)))
                continue
            cur = q.popleft()
            d = parent[cur][2]
            if d >= depth:
                continue
            preds: List[Tuple[str, Dict[str, Any]]] = []
            if cur.startswith("fw:"):
                for c in self.xr_by_server.get(cur, ()):
                    if c.get("status") == "EXACT" and c.get("caller"):
                        preds.append((str(c["caller"]), {"hop": "CROSS_RUNTIME_CALL", "key": c.get("key")}))
                for r in self.publishers_of_sub.get(cur, ()):
                    preds.append((str(r.get("src")), {"hop": "EVENT_PUBLISHES", "key": r.get("dst")}))
            else:
                for caller, reason in self.calls_in.get(cur, ()):
                    preds.append((caller, {"hop": "call", "reason": reason}))
                for caller, _line in self.possible_in.get(cur, ()):
                    preds.append((caller, {"hop": "possible_call", "status": "AMBIGUOUS"}))
                if follow_candidates:
                    for caller in self.candidate_in.get(cur, ()):
                        preds.append((caller, {"hop": "candidate_call", "status": "CANDIDATE"}))
                for rid in self.regs_by_target.get(cur, ()):
                    preds.append((rid, {"hop": "REGISTERS"}))
                for r in self.rel_in.get(cur, ()):
                    if r.get("kind") in ("GENERATED_BINDING", "ORM_ACCESS"):
                        preds.append((str(r.get("src")), {"hop": str(r.get("kind"))}))
                for r in self.rel_out.get(cur, ()):
                    if str(r.get("kind")).startswith("MIDDLEWARE_") and str(r.get("dst")).startswith("fw:"):
                        preds.append((str(r.get("dst")), {"hop": str(r.get("kind"))}))
                if cur in self.entities:
                    # a changed entity affects every caller of its members
                    for member in sorted(k for k in self.calls_in if k != cur and self.entity_of(k) == cur):
                        preds.append((member, {"hop": "entity_member"}))
            for p, via in preds:
                if p in parent:
                    continue
                if len(parent) >= max_nodes:
                    truncated = True
                    continue
                parent[p] = (cur, via, d + 1)
                q.append(p)

        def chain(n: str) -> List[Dict[str, Any]]:
            out = []
            cur: Optional[str] = n
            while cur is not None:
                prev, via, _ = parent[cur]
                out.append({"node": cur, **{k: v for k, v in via.items() if v is not None}})
                cur = prev
            return out

        tests: List[Dict[str, Any]] = []
        for n in sorted(parent):
            if not n.startswith("fw:") and is_test_symbol(n) and parent[n][0] is not None:
                ch = chain(n)
                hops = {h.get("hop") for h in ch}
                tests.append({"test": n, "test_file": _symbol_file(n),
                              "basis": "candidate" if "candidate_call" in hops else "possible" if "possible_call" in hops
                              else ("call_graph" if hops <= {"call", "seed"} else "framework_relation"),
                              "depth": parent[n][2], "seed": ch[-1]["node"], "chain": ch})
            elif not n.startswith("fw:") and is_test_symbol(n):
                tests.append({"test": n, "test_file": _symbol_file(n), "basis": "seed_is_test", "depth": 0,
                              "seed": n, "chain": chain(n)})
        # exact import bindings of test files (symbol-level, for test bodies the
        # call graph does not see, e.g. JS callbacks passed to test()/it())
        imports: List[Dict[str, Any]] = []
        file_level: List[Dict[str, Any]] = []
        # a test file already mapped symbol-by-symbol through the call graph
        # gets no extra import-binding row
        seen_pairs: Set[Tuple[str, str]] = {(r["test_file"], n) for r in tests for n in parent}
        for n in sorted(parent):
            f = _symbol_file(n)
            if not f or is_test_path(f):
                continue
            node = self.file_to_node.get(f, f)
            _, qual = split_symbol_id(n)
            top = re.split(r"\.|::", qual, maxsplit=1)[0]
            for src, names in self.test_imports.get(node, ()):
                if names is not None and top in names:
                    if (src, n) in seen_pairs:
                        continue
                    seen_pairs.add((src, n))
                    ch = chain(n)
                    # a symbol reached only through a candidate hop keeps that label on its import rows
                    via_candidate = any(h.get("hop") == "candidate_call" for h in ch)
                    imports.append({"test_file": src, "imports": f"{f}#{top}", "reaches": n,
                                    "basis": "candidate" if via_candidate
                                    else "import_binding" if top == qual else "import_binding_owner",
                                    "depth": parent[n][2] + 1, "seed": ch[-1]["node"], "chain": ch})
                elif names is None and parent[n][2] == 0 and (src, f) not in seen_pairs:
                    seen_pairs.add((src, f))
                    file_level.append({"test_file": src, "imports_file": f, "basis": "file_import", "seed": n})
        # unresolved / ambiguous call sites inside test files: such tests MAY
        # also be affected (not provable from the call graph)
        unproven: Counter = Counter()
        for caller, rows in self.site_rows.items():
            if is_test_symbol(caller):
                for row in rows:
                    if row.get("status") in ("UNRESOLVED", "AMBIGUOUS", "DYNAMIC"):  # a run-time callee is unproven too
                        unproven[_symbol_file(caller)] += 1
        return {"tests": tests, "import_bindings": imports, "file_level": file_level, "truncated": truncated,
                "visited": len(parent), "unproven_test_sites": unproven}


def _test_visibility(index: AppIndex) -> Dict[str, Any]:
    langs = sorted(k for k in index.files_by_language if k)
    out = {lang: {"files": index.files_by_language[lang], "test_files": index.test_files_by_language[lang]}
           for lang in langs}
    warnings = [f"no test-path files of language {lang} are in the bundle: its tests cannot be mapped "
                "(see guide.framework_notes.test_sources)" for lang in langs if not index.test_files_by_language[lang]]
    return {"by_language": out, "warnings": warnings}


def _test_rows(result: Dict[str, Any], max_rows: int, *, primary: Optional[Set[str]] = None) -> Dict[str, Any]:
    """`primary`: the seeds a test must reach to count as exercising the
    entry / handler itself; tests reaching only other seeds (the downstream
    reach of a path) are listed under `reach_tests`."""
    rows = [dict(r, scope="handler" if primary is None or r.get("seed") in primary else "reach")
            for r in result["tests"]]
    imps = [dict(r, scope="handler" if primary is None or r.get("seed") in primary else "reach")
            for r in result["import_bindings"]]
    tests = sorted((r for r in rows if r["scope"] == "handler"), key=lambda r: (r["depth"], r["test"]))
    imports = sorted((r for r in imps if r["scope"] == "handler"), key=lambda r: (r["depth"], r["test_file"], r["reaches"]))
    reach = sorted((r for r in rows + imps if r["scope"] == "reach"),
                   key=lambda r: (r["depth"], r.get("test") or r["test_file"], str(r.get("reaches"))))
    files = sorted(result["file_level"], key=lambda r: (r["test_file"], r["imports_file"]))
    test_files = sorted({r["test_file"] for r in tests} | {r["test_file"] for r in imports})
    reach_files = sorted({r["test_file"] for r in reach} - set(test_files))
    return {
        **bounded_section("reach_tests", reach, max_rows),
        **bounded_section("reach_test_files", reach_files, max_rows),
        **bounded_section("tests", tests, max_rows),
        **bounded_section("test_import_bindings", imports, max_rows),
        **bounded_section("test_files", test_files, max_rows),
        **bounded_section("file_level_test_importers", files, max_rows),
        **ranked_section("tests_with_unproven_call_sites", result["unproven_test_sites"], max_rows),
        "reverse_reach_truncated": result["truncated"],
    }


def _sources(index: AppIndex) -> Dict[str, Any]:
    return {"framework": index.framework_source, "call_graph_complete": index.call_graph_complete,
            "call_diagnostics": index.call_diag_source}


def _registration_block(index: AppIndex, rid: str) -> Dict[str, Any]:
    r = index.regs[rid]
    row = dict(r.get("row") or {})
    attrs = r.get("attributes") or {}
    block = {"id": rid, "kind": r.get("kind"), "framework": r.get("framework"), "language": r.get("language"),
             "status": r.get("status"), "mechanism": r.get("mechanism"),
             "registrar": r.get("registrar"), "registrar_status": r.get("registrar_status"),
             "site": {k: v for k, v in {"file": r.get("site_file"), "line": r.get("site_line"),
                                         "caller": r.get("caller")}.items() if v is not None},
             "scope_chain": r.get("scope_chain") or [], "row": row}
    for k in ("route", "lifecycle", "event", "schedule", "command", "rpc", "entry", "middleware", "ecs"):
        if isinstance(attrs.get(k), Mapping):
            block[k] = attrs[k]
    if isinstance(attrs.get("middleware_chain"), list):
        block["middleware_chain"] = row.get("middleware_chain") or []
        block["middleware_chain_status"] = attrs.get("middleware_chain_status")
    out = {k: v for k, v in block.items() if v not in (None, {}, [])}
    out["scope_chain"] = r.get("scope_chain") or []
    return out


def _handler_block(r: Mapping[str, Any]) -> Dict[str, Any]:
    st = r.get("status")
    if st == "EXACT":
        return {"status": st, "symbol": r.get("target")}
    if st == "AMBIGUOUS":
        return {"status": st, "candidates": list(r.get("candidates") or ()), "note": "possible targets only"}
    return {k: v for k, v in {"status": st, "raw": r.get("raw"), "reason": r.get("reason"),
                               "external_symbol": r.get("external_symbol")}.items() if v is not None}


def _entry_block(index: AppIndex, rid: str, *, depth: int) -> Dict[str, Any]:
    r = index.regs[rid]
    if r.get("kind") in _ENTRY_KINDS:
        return {"kind": "runtime_entry", "registration": rid, "symbol": r.get("target"),
                "runtime": ((r.get("attributes") or {}).get("entry") or {}).get("runtime") or r.get("framework")}
    caller = r.get("caller")
    if r.get("mechanism") in _DISPATCHED_MECHANISMS or not caller:
        return {"kind": "framework_dispatch", "registrar": r.get("registrar"), "mechanism": r.get("mechanism"),
                "note": "the framework/runtime discovers and invokes this target; no user call chain leads to it"}
    # imperative: walk back from the registering body to a registered entry
    entry_targets = {str(x.get("target")): xid for xid, x in index.regs.items()
                     if x.get("status") == "EXACT" and x.get("target") and xid != rid}
    parent: Dict[str, Optional[str]] = {str(caller): None}
    q: deque = deque([(str(caller), 0)])
    found: Optional[str] = None
    while q:
        cur, d = q.popleft()
        if cur in entry_targets:
            found = cur
            break
        if d >= depth:
            continue
        preds = [c for c, _ in index.calls_in.get(cur, ())]
        enclosing = _owner(cur) if ".<closure#" in cur or ".<anonymous#" in cur else None
        if enclosing:
            preds.append(enclosing)
        for p in preds:
            if p not in parent:
                parent[p] = cur
                q.append((p, d + 1))
    if found is None:
        # no registered entry: report the call-graph roots above the registering
        # body; a language `main` or a module scope is named as such
        roots = sorted(n for n in parent if not index.calls_in.get(n) and not (
            (".<closure#" in n or ".<anonymous#" in n) and _owner(n)))
        conv = []
        for n in roots:
            leaf = re.split(r"\.|::|#", n)[-1]
            if leaf in ("main", "<module>"):
                ch, c = [], n
                while c is not None:
                    ch.append(c)
                    c = parent[c]
                conv.append({"symbol": n, "entry_kind": "language_main" if leaf == "main" else "module_scope",
                             "basis": "language_entry_convention", "chain_to_registering_body": ch})
        if conv:
            return {"kind": "language_entry", "status": "PARTIAL", "entries": conv,
                    "note": "reached by a language entry convention (main / module scope), not a registered entry"}
        return {"kind": "registering_body", "caller": caller, "status": "UNRESOLVED",
                "reason": "registering_body_not_reached_from_a_registered_entry",
                "call_graph_roots": roots}
    chain = []
    cur2: Optional[str] = found
    while cur2 is not None:
        chain.append(cur2)
        cur2 = parent[cur2]
    ent = index.regs[entry_targets[found]]
    return {"kind": "registered_entry", "registration": entry_targets[found], "registration_kind": ent.get("kind"),
            "framework": ent.get("framework"), "symbol": found, "chain_to_registering_body": chain}


def build_framework_detail_slice(graph: BundleGraph, *, target: str, match: str = "exact",
                                 max_rows: int = 50, index: Optional[AppIndex] = None) -> Dict[str, Any]:
    idx = index or AppIndex(graph)
    how, rids, syms = idx.resolve_target(target, match=match)
    details = []
    for rid in rids:
        r = idx.regs[rid]
        handler = r.get("target") if r.get("status") == "EXACT" else None
        owner = _owner(str(handler)) if handler else None
        di = []
        for d in list(idx.injections_by_owner.get(str(owner or ""), ())) + list(idx.injections_by_owner.get(str(handler or ""), ())):
            a = d.get("attributes") or {}
            di.append({k: v for k, v in {"injection_point": d.get("symbol"), "framework": d.get("framework"),
                                         "site_kind": a.get("site_kind"), "type": a.get("type"),
                                         "type_raw": a.get("type_raw"), "resolution": a.get("resolution"),
                                         "status": d.get("status")}.items() if v is not None})
        lifecycle = [idx.regs[x]["row"] for x in idx.lifecycle_by_owner.get(str(owner or ""), ())]
        rel_rows = []
        for key in (rid, handler, owner):
            if not key:
                continue
            for direction, table in (("out", idx.rel_out), ("in", idx.rel_in)):
                for rel in table.get(str(key), ()):
                    rel_rows.append({"direction": direction, "endpoint": key, **{k: rel.get(k) for k in (
                        "kind", "framework", "src", "dst", "via", "order", "order_status", "attributes") if rel.get(k) is not None}})
        rel_rows = sorted({repr(sorted(x.items())): x for x in rel_rows}.values(),
                          key=lambda x: (x["direction"], str(x.get("kind")), str(x.get("src")), str(x.get("dst"))))
        decls = [d for key in (handler, owner) if key for d in idx.decls_by_symbol.get(str(key), ())]
        diags = [d for d in idx.diags if (d.get("site") or {}).get("file") == r.get("site_file")
                 and (d.get("site") or {}).get("line") == r.get("site_line")]
        xr_in = [c for c in idx.xr_by_server.get(rid, ())]
        details.append({
            "registration": _registration_block(idx, rid),
            "handler": _handler_block(r),
            **bounded_section("di_dependencies", sorted(di, key=lambda x: str(x.get("injection_point"))), max_rows),
            **bounded_section("lifecycle_hooks", lifecycle, max_rows),
            **bounded_section("relations", rel_rows, max_rows),
            **bounded_section("declarations", decls, max_rows),
            **bounded_section("incoming_runtime_calls", xr_in, max_rows),
            **bounded_section("site_diagnostics", diags, max_rows),
        })
    symbol_rows = []
    for s in syms:
        owner = _owner(s)
        symbol_rows.append({
            "symbol": s,
            "relations_out": [{k: rel.get(k) for k in ("kind", "framework", "dst", "via") if rel.get(k)} for rel in idx.rel_out.get(s, ())],
            "relations_in": [{k: rel.get(k) for k in ("kind", "framework", "src", "via") if rel.get(k)} for rel in idx.rel_in.get(s, ())],
            "declarations": idx.decls_by_symbol.get(s, []),
            "di_dependencies": [d.get("symbol") for d in idx.injections_by_owner.get(str(owner or ""), ())],
            "registered_by_site": idx.regs_by_caller.get(s, []),
            "possible_registrations": idx.regs_by_candidate.get(s, []),
        })
    return {
        "schema": "pviz.slice.framework_detail.v1",
        "query": {"target": target, "match": match, "resolved_as": how},
        "found": bool(details or symbol_rows),
        **_sources(idx),
        **bounded_section("registrations", details, max_rows),
        **bounded_section("symbols", symbol_rows, max_rows),
        "notes": [
            "middleware_chain is the effective chain, outermost first; di_dependencies are the handler owner's "
            "injection points with their resolution status; relations are EXACT framework relations (never calls).",
        ],
    }


def build_framework_path_slice(graph: BundleGraph, *, target: str, match: str = "exact", depth: int = 6,
                               max_nodes: int = 500, max_paths: int = 20, max_rows: int = 50,
                               test_depth: int = 8, index: Optional[AppIndex] = None) -> Dict[str, Any]:
    idx = index or AppIndex(graph)
    how, rids, syms = idx.resolve_target(target, match=match)
    rids = sorted(rids, key=lambda x: (0 if idx.regs[x].get("kind") in _PATH_KINDS else 1,
                                       {"EXACT": 0, "AMBIGUOUS": 1}.get(str(idx.regs[x].get("status")), 2), x))
    # Only the first max_paths rows are emitted (bounded_section below), so only those are
    # computed; the totals still count every match. A broad target ("x", contains) matched
    # thousands of symbols and computed a full reach / tests walk for each (P7 F-3).
    shown = rids if max_paths is None or max_paths <= 0 else rids[:max_paths]
    paths = []
    for rid in shown:
        r = idx.regs[rid]
        if r.get("status") == "EXACT" and r.get("target"):
            starts, possible = [str(r["target"])], False
        elif r.get("status") == "AMBIGUOUS":
            starts, possible = [str(c) for c in r.get("candidates") or ()], True
        else:
            starts, possible = [], False
        extra = {h: idx.anonymous_fallback(h, r.get("site_line")) for h in starts}
        reach = idx.forward(starts, depth=depth, max_nodes=max_nodes, extra=extra)
        nodes = sorted(reach["nodes"].values(), key=lambda n: (n["depth"], n["symbol"]))
        tests = idx.affected_tests([rid] + starts + list(reach["nodes"]), depth=test_depth, max_nodes=max_nodes * 4)
        paths.append({
            "entry": _entry_block(idx, rid, depth=depth * 2),
            "registration": _registration_block(idx, rid),
            "handler": _handler_block(r),
            "path_status": "possible" if possible else ("complete" if starts else "ends_at_handler"),
            "reach": {**bounded_section("nodes", nodes, max_nodes), "truncated": reach["truncated"],
                      "depth": depth, "test_symbols_excluded": False},
            "dependencies": idx.dependencies(reach["nodes"], max_rows=max_rows),
            "affected_tests": _test_rows(tests, max_rows, primary=set([rid] + starts)),
        })
    sym_paths = []
    sym_shown = syms if max_paths is None or max_paths <= 0 else syms[:max_paths]
    if not rids:
        for s in sym_shown:
            reach = idx.forward([s], depth=depth, max_nodes=max_nodes)
            nodes = sorted(reach["nodes"].values(), key=lambda n: (n["depth"], n["symbol"]))
            tests = idx.affected_tests([s] + list(reach["nodes"]), depth=test_depth, max_nodes=max_nodes * 4)
            sym_paths.append({"symbol": s, "registration": None,
                              "reach": {**bounded_section("nodes", nodes, max_nodes), "truncated": reach["truncated"],
                                        "depth": depth},
                              "dependencies": idx.dependencies(reach["nodes"], max_rows=max_rows),
                              "affected_tests": _test_rows(tests, max_rows, primary={s})})
    warnings = list(_test_visibility(idx)["warnings"])
    if not idx.call_graph_complete:
        warnings.append("call_graph.edges is truncated in this bundle: reach and tests are lower bounds")
    if not (rids or syms):
        warnings.append("target_not_found: no registration id, route path or symbol matches the query")
    return {
        "schema": "pviz.slice.framework_path.v1",
        "query": {"target": target, "match": match, "resolved_as": how, "depth": depth, "test_depth": test_depth},
        "found": bool(rids or syms),
        **_sources(idx),
        "paths": paths, **bounded_markers("paths", len(rids), len(paths)),
        "symbol_paths": sym_paths, **bounded_markers("symbol_paths", len(syms) if not rids else 0, len(sym_paths)),
        "test_visibility": _test_visibility(idx)["by_language"],
        "warnings": warnings,
        "notes": [
            "Path hops: call (call_graph.edges, RESOLVED_INTERNAL only), CROSS_RUNTIME_CALL (EXACT client -> server joins), "
            "EVENT_PUBLISHES (publisher -> EXACT subscribers), COMPONENT_USES. Framework hops are not calls.",
            "dependencies.persistence basis: generated_binding (repository / mapper -> entity), orm_access (client "
            "delegate call -> model), entity_member (a member of the entity is reached).",
            "affected_tests: tests reaching the registration or its handler backwards over calls, REGISTERS, "
            "CROSS_RUNTIME_CALL (test HTTP/IPC clients), EVENT_PUBLISHES, GENERATED_BINDING / ORM_ACCESS; "
            "test_import_bindings are test files importing a reached symbol by exact name.",
        ],
    }


def build_affected_tests_slice(graph: BundleGraph, *, symbol: Optional[str] = None, file: Optional[str] = None,
                               match: str = "exact", depth: int = 8, max_nodes: int = 5000, max_rows: int = 100,
                               index: Optional[AppIndex] = None, include_candidates: bool = False) -> Dict[str, Any]:
    idx = index or AppIndex(graph)
    seeds: List[str] = []
    how = None
    if symbol:
        how, rids, syms = idx.resolve_target(symbol, match=match)
        seeds = list(rids) + list(syms)
        for rid in rids:
            if idx.regs[rid].get("status") == "EXACT" and idx.regs[rid].get("target"):
                seeds.append(str(idx.regs[rid]["target"]))
        if how == "symbol" and not syms and rids:
            # a symbol query that names a registration target: seed the symbol too
            seeds.extend(str(idx.regs[x].get("target")) for x in rids if idx.regs[x].get("target"))
    if file:
        f = str(file).replace("\\", "/").strip()
        how = how or "file"
        known = set(idx.calls_out) | set(idx.calls_in) | set(idx.rel_out) | set(idx.rel_in) | set(idx.regs_by_target)
        seeds.extend(sorted(s for s in known if _symbol_file(s) == f))
    seeds = sorted(set(s for s in seeds if s))
    res = idx.affected_tests(seeds, depth=depth, max_nodes=max_nodes, include_candidates=include_candidates)
    warnings = list(_test_visibility(idx)["warnings"])
    if not seeds:
        warnings.append("target_not_found: no symbol, registration or file symbols match the query")
    if not idx.call_graph_complete:
        warnings.append("call_graph.edges is truncated in this bundle: affected tests are a lower bound")
    return {
        "schema": "pviz.slice.affected_tests.v1",
        "query": {"symbol": symbol, "file": file, "match": match, "resolved_as": how, "depth": depth,
                  "include_candidates": include_candidates},
        **_sources(idx),
        **bounded_section("seeds", seeds, max_rows),
        **_test_rows(res, max_rows),
        "test_visibility": _test_visibility(idx)["by_language"],
        "warnings": warnings,
        "notes": [
            "A test is a symbol whose file is a test path (directory markers, Go *_test.go, pytest test_*.py / "
            "*_test.py, __tests__/). basis call_graph: every hop is a resolved call; framework_relation: the chain "
            "crosses REGISTERS / CROSS_RUNTIME_CALL / EVENT_PUBLISHES / GENERATED_BINDING / ORM_ACCESS / MIDDLEWARE hops.",
            "tests_with_unproven_call_sites counts UNRESOLVED/AMBIGUOUS call sites inside test files: those tests "
            "may also be affected but the bundle cannot prove it.",
            "With include_candidates, chains may also cross candidate edges (call_graph.candidate_edges: the one "
            "method of the repository with the called name, receiver type unknown); such tests have basis candidate.",
        ],
    }


def build_framework_overlay(graph: BundleGraph, base: Mapping[str, Any], *, max_rows: int = 200,
                            index: Optional[AppIndex] = None) -> Dict[str, Any]:
    """Framework relations touching the files of a blast-radius reach. The
    base slice is read, never modified; endpoints outside the base reach are
    listed separately and never merged into its layers."""
    idx = index or AppIndex(graph)
    reached_nodes: Set[str] = set()
    for layer in (base.get("layers") or {}).values():
        for n in layer or ():
            if isinstance(n, Mapping) and n.get("id"):
                reached_nodes.add(str(n["id"]))
    node_files: Dict[str, Set[str]] = {}
    for f, nid in idx.file_to_node.items():
        node_files.setdefault(nid, set()).add(f)
    reached_files = {f for nid in reached_nodes for f in node_files.get(nid, {nid})}

    def ep(x: str) -> Tuple[List[str], List[str]]:
        files = idx.reg_files(x) if x.startswith("fw:") else ([_symbol_file(x)] if _symbol_file(x) else [])
        return files, sorted({idx.file_to_node.get(f, f) for f in files})

    rows = []
    outside: Set[str] = set()
    for rel in idx.rels:
        if rel.get("status") not in (None, "EXACT"):
            continue
        src, dst = str(rel.get("src") or ""), str(rel.get("dst") or "")
        sf, sn = ep(src)
        df, dn = ep(dst)
        if not (set(sf) & reached_files or set(df) & reached_files):
            continue
        for n in sn + dn:
            if n not in reached_nodes:
                outside.add(n)
        rows.append({k: v for k, v in {"kind": rel.get("kind"), "framework": rel.get("framework"), "src": src,
                                       "dst": dst, "src_nodes": sn, "dst_nodes": dn, "via": rel.get("via"),
                                       "both_in_reach": bool(sn and dn and set(sn) <= reached_nodes and set(dn) <= reached_nodes)}.items()
                     if v is not None})
    for c in idx.xr_calls:
        if c.get("status") != "EXACT":
            continue
        sf = [x for x in (c.get("client_file"), _symbol_file(c.get("caller"))) if x]
        df = [x for x in (_symbol_file(c.get("handler")),) if x]
        if not (set(sf) & reached_files or set(df) & reached_files):
            continue
        sn = sorted({idx.file_to_node.get(f, f) for f in sf})
        dn = sorted({idx.file_to_node.get(f, f) for f in df})
        outside.update(n for n in sn + dn if n not in reached_nodes)
        rows.append({"kind": "CROSS_RUNTIME_CALL", "framework": c.get("client_framework"), "src": c.get("caller"),
                     "dst": c.get("handler"), "src_nodes": sn, "dst_nodes": dn, "via": c.get("id"),
                     "both_in_reach": bool(sn and dn and set(sn) <= reached_nodes and set(dn) <= reached_nodes)})
    rows = sorted(rows, key=lambda r: (str(r.get("kind")), str(r.get("src")), str(r.get("dst")), str(r.get("via") or "")))
    regs = [idx.regs[rid]["row"] for rid in sorted(idx.regs) if set(idx.reg_files(rid)) & reached_files]
    return {
        "schema": "pviz.slice.framework_overlay.v1",
        "base_reach_nodes": len(reached_nodes),
        **_sources(idx),
        **ranked_section("relations_by_kind", Counter(str(r.get("kind")) for r in rows)),
        **bounded_section("relations", rows, max_rows),
        **bounded_section("registrations_in_reach", regs, max_rows),
        **bounded_section("framework_nodes_outside_base_reach", sorted(outside), max_rows),
        "notes": [
            "The base blast-radius result (layers, edges, summary, aggregates) is identical to plain blast-radius: "
            "framework relations are only listed here and never added to the file graph.",
        ],
    }


__all__ = [
    "AppIndex", "build_affected_tests_slice", "build_framework_detail_slice", "build_framework_overlay",
    "build_framework_path_slice", "is_test_symbol",
]
