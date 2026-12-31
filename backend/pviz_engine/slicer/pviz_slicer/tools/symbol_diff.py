# SPDX-License-Identifier: AGPL-3.0-only
"""Symbol-level diff of two bundles (2026-12-02): what a change did to the code graph.

    pviz_slice.py CURRENT.json diff --baseline BASELINE.json [--max-rows N]

Sections (each `added` / `removed` list sorted, capped at --max-rows, with exact counts in `summary`):
  files           added / removed analyzed files, and `changed`: in both, with a different content hash
  symbols         symbols seen in the call graph (callers of any call site, callees of resolved calls): the
                  bundle keeps no full declaration list, so a symbol nothing calls and that calls nothing is
                  not seen
  call_edges      resolved call edges (caller symbol -> callee symbol)
  file_edges      structural file dependencies
  cycles          import cycles (groups of files) that are new or resolved; a group whose members changed is
                  both resolved (old members) and new (new members)
  cross_runtime   proven joins (CROSS_RUNTIME_CALL relations: client caller -> server registration, key) added /
                  removed, and `broken`: client calls (file, key) that were EXACT and are not any more
  dead_code       dead-code candidates (file, symbol, finding type) that appeared / disappeared, and `moved`: a
                  candidate that left one file and appeared in another under the same symbol (basis `same_symbol`)
                  or, for a method, under the same method name on another class (basis `same_name`: a method
                  moved into a mixin). A moved candidate was unused before the change and is not counted as new
                  (2026-12-05: splitting a module into a package reported every already-listed method as new)
  architecture    rule violations (rule, file, target) that are new / fixed
  impact          callers OUTSIDE the changed files of symbols in the changed files (current bundle): the code a
                  reviewer should look at besides the diff itself
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple


def _file_hashes(graph: Any) -> Dict[str, Optional[str]]:
    out: Dict[str, Optional[str]] = {}
    for nid, rec in graph.nodes.items():
        facts = rec.facts if isinstance(rec.facts, Mapping) else {}
        h = facts.get("hash")
        out[str(rec.file or nid)] = str(h) if h else None
    return out


def _call_graph(graph: Any) -> Mapping[str, Any]:
    return graph.call_graph if isinstance(graph.call_graph, Mapping) else {}


def _call_edges(graph: Any) -> Set[Tuple[str, str]]:
    return {(str(e.get("caller_symbol")), str(e.get("callee_symbol"))) for e in _call_graph(graph).get("edges") or ()
            if isinstance(e, Mapping) and e.get("caller_symbol") and e.get("callee_symbol")}


def _symbols(graph: Any) -> Set[str]:
    cg = _call_graph(graph)
    out: Set[str] = set()
    for a, b in _call_edges(graph):
        out.update((a, b))
    for rows in (cg.get("diagnostics") or {}).values() if isinstance(cg.get("diagnostics"), Mapping) else ():
        if not isinstance(rows, list):   # the map also holds flags (`*_truncated`)
            continue
        for r in rows:
            if isinstance(r, Mapping) and r.get("caller_symbol"):
                out.add(str(r["caller_symbol"]))
    return {s for s in out if not s.endswith("#<file>") and not s.endswith("#<module>")}


def _file_edges(graph: Any) -> Set[Tuple[str, str]]:
    out = set()
    for e in graph.edges:
        raw = getattr(e, "_raw", None) or {}
        if raw.get("structural") is False or e.src == e.dst:
            continue
        a, b = graph.nodes.get(e.src), graph.nodes.get(e.dst)
        if a is not None and b is not None:
            out.add((str(a.file or e.src), str(b.file or e.dst)))
    return out


def _cycles(graph: Any) -> Set[Tuple[str, ...]]:
    groups: Dict[str, List[str]] = {}
    for nid, rec in graph.nodes.items():
        if (rec.scc_size or 0) > 1 and rec.scc_id:
            groups.setdefault(str(rec.scc_id), []).append(str(rec.file or nid))
    return {tuple(sorted(v)) for v in groups.values()}


def _population(graph: Any) -> Mapping[str, Any]:
    fw = graph.framework if isinstance(graph.framework, Mapping) else {}
    pop = fw.get("population")
    return pop if isinstance(pop, Mapping) else fw


def _xr_joins(graph: Any) -> Set[Tuple[str, str, str]]:
    xr = _population(graph).get("cross_runtime") or {}
    return {(str(r.get("src")), str(r.get("dst")), str((r.get("attributes") or {}).get("key")))
            for r in xr.get("relations") or () if isinstance(r, Mapping)}


def _xr_exact_calls(graph: Any) -> Set[Tuple[str, str]]:
    xr = _population(graph).get("cross_runtime") or {}
    return {(str((c.get("client") or {}).get("file")), str(c.get("key"))) for c in xr.get("calls") or ()
            if isinstance(c, Mapping) and c.get("status") == "EXACT"}


def _xr_all_calls(graph: Any) -> Set[Tuple[str, str]]:
    xr = _population(graph).get("cross_runtime") or {}
    return {(str((c.get("client") or {}).get("file")), str(c.get("key"))) for c in xr.get("calls") or ()
            if isinstance(c, Mapping)}


def _dead(graph: Any) -> Set[Tuple[str, str, str]]:
    cq = graph.code_quality if isinstance(graph.code_quality, Mapping) else {}
    return {(str(d.get("file")), str(d.get("symbol") or ""), str(d.get("finding_type") or ""))
            for d in ((cq.get("dead_code") or {}).get("top_candidates") or ()) if isinstance(d, Mapping)}


def _samples(baseline: Any, current: Any) -> List[str]:
    """Sections of either bundle that hold a bounded sample instead of every row (2026-12-03, review). A row missing
    from a sample is not a row that is gone, so the diff of such a section says it is a comparison of samples."""
    notes: List[str] = []
    for label, graph in (("baseline", baseline), ("current", current)):
        cq = graph.code_quality if isinstance(graph.code_quality, Mapping) else {}
        dead = cq.get("dead_code") or {}
        if dead.get("top_candidates_truncated"):
            notes.append(f"dead_code: the {label} bundle lists its top candidates only")
        arch = getattr(graph, "architecture", None) or {}
        if arch.get("violations_truncated"):
            notes.append(f"architecture: the {label} bundle lists its first violations only")
        diag = _call_graph(graph).get("diagnostics") or {}
        if isinstance(diag, Mapping) and (diag.get("rows_complete") is False
                                          or any(k.endswith("_truncated") and v for k, v in diag.items())):
            notes.append(f"symbols: the {label} bundle samples its unresolved call sites; a caller seen only there "
                         f"may be missing")
        fw = graph.framework if isinstance(graph.framework, Mapping) else {}
        pop = fw.get("population")
        if isinstance(pop, Mapping) and pop.get("embedded") is False:
            notes.append(f"cross_runtime: the {label} bundle keeps its framework population in a separate file; "
                         f"service links are not compared")
    return sorted(set(notes))


def _moved(baseline: Any, current: Any, added: Set[str], removed: Set[str]) -> List[Dict[str, str]]:
    """Files removed at one path and added at another with the same content (one of each with that hash)."""
    old_h, new_h = _file_hashes(baseline), _file_hashes(current)
    by_old: Dict[str, List[str]] = {}
    by_new: Dict[str, List[str]] = {}
    for f in removed:
        if old_h.get(f):
            by_old.setdefault(str(old_h[f]), []).append(f)
    for f in added:
        if new_h.get(f):
            by_new.setdefault(str(new_h[f]), []).append(f)
    return [{"from": by_old[h][0], "to": by_new[h][0]} for h in sorted(set(by_old) & set(by_new))
            if len(by_old[h]) == 1 and len(by_new[h]) == 1]


def _violations(graph: Any) -> Set[Tuple[str, str, str]]:
    arch = getattr(graph, "architecture", None) or {}
    return {(str(v.get("rule")), str(v.get("file")), str(v.get("target") or ""))
            for v in arch.get("violations") or () if isinstance(v, Mapping)}


def _cap(rows: List[Any], max_rows: int) -> List[Any]:
    return rows if not max_rows or max_rows <= 0 else rows[:max_rows]


def _pair(old: Set[Any], new: Set[Any], max_rows: int, fmt=None) -> Dict[str, Any]:
    fmt = fmt or (lambda x: x)
    added, removed = sorted(new - old), sorted(old - new)
    return {"added": [fmt(x) for x in _cap(added, max_rows)], "removed": [fmt(x) for x in _cap(removed, max_rows)],
            "added_total": len(added), "removed_total": len(removed)}


def _dead_pair(old: Set[Tuple[str, str, str]], new: Set[Tuple[str, str, str]], max_rows: int) -> Dict[str, Any]:
    added, removed = set(new - old), set(old - new)
    moved: List[Dict[str, Any]] = []

    def match(key, basis: str) -> None:
        gone: Dict[Any, List[Tuple[str, str, str]]] = {}
        came: Dict[Any, List[Tuple[str, str, str]]] = {}
        for rows, by in ((removed, gone), (added, came)):
            for row in rows:
                k = key(row)
                if k is not None:
                    by.setdefault(k, []).append(row)
        for k in sorted(set(gone) & set(came)):
            if len(gone[k]) == 1 and len(came[k]) == 1 and gone[k][0][0] != came[k][0][0]:
                a, b = gone[k][0], came[k][0]
                removed.discard(a)
                added.discard(b)
                moved.append({"symbol": b[1], "finding_type": b[2], "from": a[0], "to": b[0], "basis": basis,
                              **({"from_symbol": a[1]} if a[1] != b[1] else {})})

    match(lambda r: (r[1], r[2]) if r[1] else None, "same_symbol")
    match(lambda r: (r[1].rsplit(".", 1)[1], r[2]) if "." in r[1] else None, "same_name")
    fmt = lambda t: {"file": t[0], "symbol": t[1] or None, "finding_type": t[2]}
    moved.sort(key=lambda m: (m["to"], m["symbol"]))
    return {"added": [fmt(x) for x in _cap(sorted(added), max_rows)],
            "removed": [fmt(x) for x in _cap(sorted(removed), max_rows)],
            "added_total": len(added), "removed_total": len(removed),
            "moved": _cap(moved, max_rows), "moved_total": len(moved)}


def build_symbol_diff(baseline: Any, current: Any, *, max_rows: int = 200) -> Dict[str, Any]:
    old_h, new_h = _file_hashes(baseline), _file_hashes(current)
    changed = sorted(f for f in set(old_h) & set(new_h) if old_h[f] != new_h[f] and (old_h[f] or new_h[f]))
    files = _pair(set(old_h), set(new_h), max_rows)
    files["changed"] = _cap(changed, max_rows)
    files["changed_total"] = len(changed)
    # 2026-12-03 (review): a file moved without a change is reported as a move (its symbols and calls still appear
    # as removed and added, under their old and new ids), and files without a recorded hash cannot be compared
    moved = _moved(baseline, current, set(new_h) - set(old_h), set(old_h) - set(new_h))
    files["moved"] = _cap(moved, max_rows)
    files["moved_total"] = len(moved)
    unhashed = sorted(f for f in set(old_h) & set(new_h) if not old_h[f] or not new_h[f])
    files["not_comparable_total"] = len(unhashed)

    old_cycles, new_cycles = _cycles(baseline), _cycles(current)
    cycles = {"new": [list(c) for c in _cap(sorted(new_cycles - old_cycles), max_rows)],
              "resolved": [list(c) for c in _cap(sorted(old_cycles - new_cycles), max_rows)],
              "new_total": len(new_cycles - old_cycles), "resolved_total": len(old_cycles - new_cycles)}

    xr = _pair(_xr_joins(baseline), _xr_joins(current), max_rows,
               lambda t: {"caller": t[0], "server_registration": t[1], "key": t[2]})
    still_called = _xr_all_calls(current)
    broken = [b for b in sorted(_xr_exact_calls(baseline) - _xr_exact_calls(current)) if b in still_called]
    xr["broken"] = [{"client_file": f, "key": k} for f, k in _cap(broken, max_rows)]
    xr["broken_total"] = len(broken)

    moved_to = {m["to"] for m in moved}
    touched = set(changed) | ((set(new_h) - set(old_h)) - moved_to)   # changed and added files; not unchanged moves
    impact: Dict[str, Set[str]] = {}
    for caller, callee in _call_edges(current):
        cf, ef = caller.split("#", 1)[0], callee.split("#", 1)[0]
        if ef in touched and cf not in touched:
            impact.setdefault(callee, set()).add(caller)
    impact_rows = [{"symbol": s, "callers_outside_change": sorted(c)[:50], "callers_total": len(c)}
                   for s, c in sorted(impact.items(), key=lambda kv: (-len(kv[1]), kv[0]))]

    out = {
        "files": files,
        "symbols": _pair(_symbols(baseline), _symbols(current), max_rows),
        "call_edges": _pair(_call_edges(baseline), _call_edges(current), max_rows,
                            lambda t: {"caller": t[0], "callee": t[1]}),
        "file_edges": _pair(_file_edges(baseline), _file_edges(current), max_rows,
                            lambda t: {"src": t[0], "dst": t[1]}),
        "cycles": cycles,
        "cross_runtime": xr,
        "dead_code": _dead_pair(_dead(baseline), _dead(current), max_rows),
        "architecture": _pair(_violations(baseline), _violations(current), max_rows,
                              lambda t: {"rule": t[0], "file": t[1], "target": t[2] or None}),
        "impact": {"symbols": _cap(impact_rows, max_rows), "symbols_total": len(impact_rows)},
    }
    out["summary"] = {
        "files": {"added": files["added_total"], "removed": files["removed_total"], "changed": files["changed_total"]},
        "symbols": {"added": out["symbols"]["added_total"], "removed": out["symbols"]["removed_total"]},
        "call_edges": {"added": out["call_edges"]["added_total"], "removed": out["call_edges"]["removed_total"]},
        "file_edges": {"added": out["file_edges"]["added_total"], "removed": out["file_edges"]["removed_total"]},
        "cycles": {"new": cycles["new_total"], "resolved": cycles["resolved_total"]},
        "cross_runtime": {"added": xr["added_total"], "removed": xr["removed_total"], "broken": xr["broken_total"]},
        "dead_code": {"new": out["dead_code"]["added_total"], "gone": out["dead_code"]["removed_total"],
                      "moved": out["dead_code"]["moved_total"]},
        "architecture": {"new": out["architecture"]["added_total"], "fixed": out["architecture"]["removed_total"]},
        "impacted_symbols": len(impact_rows),
    }
    out["summary"]["files"]["moved"] = files["moved_total"]
    # what this comparison cannot say
    notes = _samples(baseline, current)
    if files["not_comparable_total"]:
        notes.append(f"files: {files['not_comparable_total']} files have no content hash in one of the bundles "
                     f"(written by an older engine); a change in them is not seen")
    old_e, new_e = _engine(baseline), _engine(current)
    if old_e != new_e:
        notes.append(f"engine: the bundles come from different engine versions ({old_e or 'unknown'} and "
                     f"{new_e or 'unknown'}); differences may come from the analyzer, not the code")
    out["notes"] = notes
    out["schema"] = "pviz.slice.symbol_diff.v1"
    return out


def _engine(graph: Any) -> Optional[str]:
    meta = graph.meta if isinstance(getattr(graph, "meta", None), Mapping) else {}
    engine = meta.get("pviz_engine")
    return str(engine.get("version")) if isinstance(engine, Mapping) and engine.get("version") else None
