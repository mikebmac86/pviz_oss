# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_values.py
"""
TS/JS value-reference identity for the file-route and component adapters
(campaign PVIZ-FRAMEWORK-20261020, pass F04; FW-19 / FW-21).

A framework reads a VALUE (a JSX tag `<UserCard/>`, a template tag bound to
a script import, `component: PostPage` in a route definition, `export
default Page`) -- never a call. Its identity is resolved by the TS/JS call
resolver itself: every requested reference becomes a synthetic value-
reference record (`arg_count` VALUE_REFERENCE_ARG_COUNT, arity agnostic)
and ONE `build_ts_js_call_graph` run over them answers all requests with
the same lexical / import / export rules as real calls (the F02 handler
technique). Nothing here is written to the call graph.

Outcomes (framework target vocabulary):
  EXACT       RESOLVED_INTERNAL -> the callee symbol id
  AMBIGUOUS   the resolver's candidate set (>= 2)
  EXTERNAL    the name is an import binding of a package specifier (no
              internal module) -> `<spec>:<imported|default>[.<member>]`
  EXACT file  a default / namespace import of an ingested single-file
              component (`import Card from './Card.vue'`) -> the SFC file
              id (target_kind file): an SFC has no callable identity
  UNRESOLVED  anything else, with a closed-vocabulary reason:
              dynamic_expression (a local non-callable binding: `const
              Dyn = cond ? A : B`), external_unknown (unbound name),
              unsupported_form
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

SFC_SUFFIXES = (".vue", ".svelte", ".astro")
_TICKET_LINE = 1_000_000_000
# project-alias specifiers (SvelteKit $lib, Nuxt ~ / @/, subpath #imports
# other than framework virtual modules) are never package identities
_ALIAS_PREFIXES = ("$", "~", "@/", "#")


class _Scopes:
    """Lexical visibility of one file (innermost binding of a name)."""

    def __init__(self, bindings: Sequence[Mapping[str, Any]], decls: Sequence[Mapping[str, Any]]) -> None:
        self.locals: Dict[str, List[Tuple[int, int]]] = {}
        self.module_decls: Dict[str, Mapping[str, Any]] = {}
        for b in bindings or ():
            if isinstance(b, Mapping) and b.get("name") is not None and isinstance(b.get("scope_start"), int):
                self.locals.setdefault(str(b["name"]), []).append((int(b["scope_start"]), int(b["scope_end"])))
        for d in decls or ():
            if not isinstance(d, Mapping) or d.get("owner_class"):
                continue
            if isinstance(d.get("scope_start"), int):
                self.locals.setdefault(str(d.get("name")), []).append((int(d["scope_start"]), int(d["scope_end"])))
            elif str(d.get("path") or "") == str(d.get("name") or ""):
                self.module_decls.setdefault(str(d.get("name")), d)

    def local(self, name: str, pos: int) -> bool:
        return any(s <= pos < e for s, e in self.locals.get(name, ()))


class TsValueResolver:
    def __init__(self, *, graph_inputs: Mapping[str, Any], raw_imports_by_file: Mapping[str, Sequence[Any]],
                 sfc_files: Sequence[str] = (),
                 module_globals_by_file: Optional[Mapping[str, Sequence[str]]] = None) -> None:
        self.gi = dict(graph_inputs)
        # module-scope variable names (symbols pass `globals`): a name bound
        # there is never claimed unbound
        self.module_globals: Dict[str, set] = {
            f: {str(n) for n in (ns or ())} for f, ns in (module_globals_by_file or {}).items()
        }
        self.sfc_files = set(sfc_files)
        lex = self.gi.get("lexical_bindings_by_file") or {}
        decls = self.gi.get("decls_by_file") or {}
        self.scopes: Dict[str, _Scopes] = {}
        self._lex, self._decls = lex, decls
        self.classes: Dict[str, set] = {
            f: {str(c) for c in (cs or ())} for f, cs in (self.gi.get("classes_by_file") or {}).items()
        }
        resolved = self.gi.get("resolved_imports_by_file") or {}
        # file -> local name -> (spec, kind, imported, dst)
        self.imports: Dict[str, Dict[str, Tuple[str, str, Optional[str], Optional[str]]]] = {}
        for f, ris in raw_imports_by_file.items():
            dst_by_spec: Dict[str, Optional[str]] = {}
            for ri in resolved.get(f) or ():
                dst_by_spec.setdefault(str(getattr(ri, "spec", "")), getattr(ri, "dst_node_id", None))
            m: Dict[str, Tuple[str, str, Optional[str], Optional[str]]] = {}
            for ri in ris or ():
                if getattr(ri, "kind", "") != "import":
                    continue
                spec = str(getattr(ri, "spec", ""))
                for b in getattr(ri, "bindings", None) or ():
                    if isinstance(b, Mapping) and b.get("local"):
                        m[str(b["local"])] = (spec, str(b.get("kind") or "named"), b.get("imported"),
                                              dst_by_spec.get(spec))
            self.imports[f] = m
        self._requests: List[Tuple[str, Dict[str, Any]]] = []
        self._results: Dict[int, Any] = {}
        self._done = False

    def scope(self, f: str) -> _Scopes:
        if f not in self.scopes:
            self.scopes[f] = _Scopes(self._lex.get(f) or (), self._decls.get(f) or ())
        return self.scopes[f]

    def import_binding(self, f: str, name: str) -> Optional[Tuple[str, str, Optional[str], Optional[str]]]:
        return self.imports.get(f, {}).get(name)

    # ---- requests -----------------------------------------------------------------
    def request(self, f: str, name: str, *, pos: int, line: Optional[int], member: Optional[str] = None,
                caller: Optional[str] = None, owner_class: Optional[str] = None, is_static: bool = False) -> int:
        """Queue a value reference `name` (or `name.member`) read in `f` at
        `pos`; returns a ticket for `outcome`."""
        from analyzer.ts.ts_js_call_graph import VALUE_REFERENCE_ARG_COUNT

        rec: Dict[str, Any] = {"caller_name": caller or "<module>", "owner_class": owner_class,
                               "caller_is_static": bool(is_static), "arg_count": VALUE_REFERENCE_ARG_COUNT,
                               "line": line, "pos": int(pos), "this_rebound": False}
        if member:
            rec.update(name=member.split(".")[-1], receiver_kind="simple_name", receiver_name=name)
            if "." in member:
                rec["receiver_kind"] = "other"
        else:
            rec.update(name=name, receiver_kind="none")
        rec["_ticket"] = len(self._requests)
        self._requests.append((f, rec))
        self._done = False
        return int(rec["_ticket"])

    def _run(self) -> None:
        """One resolver run over every queued request. Each synthetic record
        carries a unique sentinel `line` (_TICKET_LINE + ticket): results
        are matched by it, never by output order (the resolver does not
        preserve record order). The sentinel only feeds receiver-bind
        lookups keyed by line, which never apply to a value reference."""
        if self._done:
            return
        from analyzer.ts.ts_js_call_graph import build_ts_js_call_graph

        by_file: Dict[str, List[Dict[str, Any]]] = {}
        for f, rec in self._requests:
            r = {k: v for k, v in rec.items() if k != "_ticket"}
            r["line"] = _TICKET_LINE + int(rec["_ticket"])
            by_file.setdefault(f, []).append(r)
        self._results = {}
        if by_file:
            seen: Dict[int, int] = {}
            for rc in build_ts_js_call_graph(calls_by_file=by_file, **self.gi):
                t = int(rc.line or 0) - _TICKET_LINE
                if 0 <= t < len(self._requests):
                    seen[t] = seen.get(t, 0) + 1
                    self._results[t] = rc
            for t, n in seen.items():
                if n != 1:
                    self._results.pop(t, None)
        self._done = True

    def outcome(self, ticket: int) -> Dict[str, Any]:
        """Framework target dict for one request (see module docstring)."""
        self._run()
        f, rec = self._requests[ticket]
        name = str(rec.get("receiver_name") or rec.get("name") or "")
        member = rec.get("name") if rec.get("receiver_name") else None
        pos = int(rec.get("pos") or 0)
        raw = f"{name}.{member}" if member else name
        sc = self.scope(f)
        if not sc.local(name, pos):
            imp = self.import_binding(f, name)
            if imp is not None:
                spec, kind, imported, dst = imp
                if not dst and (spec.startswith(_ALIAS_PREFIXES) or spec.startswith(".")):
                    # an unresolved relative / project-alias import is not a package
                    return {"status": ff.UNRESOLVED, "raw": raw, "reason": "unsupported_form",
                            "note": "unresolved_internal_import"}
                if not dst:
                    ext = f"{spec}:{imported or 'default'}" if kind != "namespace" else f"{spec}:*"
                    if member:
                        ext += f".{member}"
                    return {"status": ff.EXTERNAL, "external_symbol": ext, "raw": raw,
                            "reason": "ts_js_external_import_value"}
                if str(dst).endswith(SFC_SUFFIXES) and kind in ("default", "namespace") and not member:
                    if str(dst) in self.sfc_files:
                        return {"status": ff.EXACT, "symbol": str(dst), "target_kind": "file", "raw": raw,
                                "reason": "ts_js_sfc_default_import"}
                    return {"status": ff.UNRESOLVED, "raw": raw, "reason": "unsupported_form",
                            "note": "sfc_not_ingested"}
        rc = self._results.get(ticket)
        if rc is not None and rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol:
            out = {"status": ff.EXACT, "symbol": rc.callee_symbol, "raw": raw, "reason": rc.reason}
            if rc.callee_symbol.split("#", 1)[-1] in self.classes.get(str(rc.callee_file or ""), ()):
                out["target_kind"] = "type"
            return out
        if rc is not None and rc.status == "AMBIGUOUS" and len(set(rc.possible_callee_symbols or ())) >= 2:
            return {"status": ff.AMBIGUOUS, "candidates": sorted(set(rc.possible_callee_symbols)), "raw": raw,
                    "reason": rc.reason}
        if sc.local(name, pos):
            return {"status": ff.UNRESOLVED, "raw": raw, "reason": "dynamic_expression",
                    "resolver_reason": getattr(rc, "reason", None)}
        if name not in sc.module_decls and self.import_binding(f, name) is None \
                and name not in self.classes.get(f, ()) and name not in self.module_globals.get(f, ()):
            return {"status": ff.UNRESOLVED, "raw": raw, "reason": "external_unknown",
                    "resolver_reason": getattr(rc, "reason", None)}
        return {"status": ff.UNRESOLVED, "raw": raw, "reason": "dynamic_expression",
                "resolver_reason": getattr(rc, "reason", None)}
