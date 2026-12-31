# SPDX-License-Identifier: AGPL-3.0-only
"""Facts for the refreshed demo pages, computed from the current analyzer's outputs (read-only).

Definitions (unchanged from the October demos, so figures stay comparable):
  importers(m)   distinct modules with a structural edge to m, test-only edges excluded
  structural     node-to-node edges except structural=false and test-only scope (the SCC policy)
  cycles         strongly connected components (>1 node) of the structural graph
"""
import json, re
from collections import Counter, defaultdict
from pathlib import Path

_cache = {}


def load(path):
    path = str(path)
    if path not in _cache:
        _cache[path] = json.load(open(path, encoding="utf-8"))
    return _cache[path]


# October rule, extended for C# and PHP: `*Test(s).cs|php` files and `.Tests` / `.UnitTests` project folders
TESTY = re.compile(r"(^|/)(tests?|specs?|__tests__|testdata|benches|examples?)(/|$)|_test\.|\.test\.|\.spec\.|_spec\.rb$"
                   r"|Tests?\.(java|kt|cs|php)$|(^|/)[^/]*\.(Unit|Functional|Integration)?Tests(/|$)")






def norm(s):
    return str(s).replace("\\", "/")


def test_only(e):
    sc = e.get("scope")
    return isinstance(sc, dict) and sc.get("production") is False and sc.get("test") is True


def structural_pairs(B, historical=False):
    nodes = {norm(k) for k in B["nodes"]}
    out = set()
    for e in B["edges"]:
        s, d = norm(e["src"]), norm(e["dst"])
        if historical and s.endswith(".py") and d.endswith(".py"):
            s, d = d, s
        if s in nodes and d in nodes and s != d and e.get("structural") is not False and not test_only(e):
            out.add((s, d))
    return out


def sccs(pairs):
    adj = defaultdict(set)
    for s, d in pairs:
        adj[s].add(d)
    idx, low, st, on, res, c = {}, {}, [], set(), [], [0]

    def go(v0):
        work = [(v0, iter(sorted(adj.get(v0, ()))))]
        idx[v0] = low[v0] = c[0]; c[0] += 1; st.append(v0); on.add(v0)
        while work:
            u, it = work[-1]
            for w in it:
                if w not in idx:
                    idx[w] = low[w] = c[0]; c[0] += 1; st.append(w); on.add(w)
                    work.append((w, iter(sorted(adj.get(w, ())))))
                    break
                if w in on:
                    low[u] = min(low[u], idx[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[u])
                if low[u] == idx[u]:
                    comp = []
                    while True:
                        w = st.pop(); on.discard(w); comp.append(w)
                        if w == u:
                            break
                    if len(comp) > 1:
                        res.append(sorted(comp))
    for v in sorted(adj):
        if v not in idx:
            go(v)
    return sorted(res, key=lambda x: (-len(x), x))


def graph_facts(B, historical=False):
    ps = structural_pairs(B, historical)
    fin, fout = Counter(), Counter()
    for s, d in ps:
        fin[d] += 1; fout[s] += 1
    comps = sccs(ps)
    prod_fin = [(k, v) for k, v in fin.most_common() if not TESTY.search(k)]
    meta, summ = B.get("meta") or {}, B.get("summary") or {}
    return {
        "nodes": len(B["nodes"]), "sloc": meta.get("sloc_code"), "edge_rows": len(B["edges"]),
        "structural_pairs": len(ps), "cycle_groups": len(comps), "cycle_files": sum(map(len, comps)),
        "largest": len(comps[0]) if comps else 0, "second": len(comps[1]) if len(comps) > 1 else 0,
        "largest_members": comps[0] if comps else [], "groups": comps[:6],
        "top_importer": prod_fin[0][0] if prod_fin else None, "top_importer_count": prod_fin[0][1] if prod_fin else 0,
        "fan_in": fin, "fan_out": fout,
        "functions": (summ.get("api_surface") or {}).get("total_functions"),
        "classes": (summ.get("api_surface") or {}).get("total_classes"),
        "reported_conceptual": ((summ.get("cycles") or {}).get("scc_conceptual") or {}),
        "reported_runtime": ((summ.get("cycles") or {}).get("scc_runtime") or {}),
        "test_files": (summ.get("testing") or {}).get("test_files"),
        "kinds": dict(Counter(e.get("kind") for e in B["edges"])),
    }


def call_facts(R):
    cg = R["call_graph"]
    tot = Counter()
    by_lang = {}
    for lang, v in cg["summary"]["by_language"].items():
        if v.get("call_sites_total"):
            by_lang[lang] = v
            tot.update({k: x for k, x in v.items() if isinstance(x, int)})
    callers = defaultdict(set)
    for e in cg["edges"]:
        callers[e["callee_symbol"]].add(e["caller_file"])
    top = sorted(((s, len(f)) for s, f in callers.items()), key=lambda x: (-x[1], x[0]))
    sites = tot.get("call_sites_total", 0)
    return {
        "sites": sites, "resolved": tot.get("RESOLVED_INTERNAL", 0), "unresolved": tot.get("UNRESOLVED", 0),
        "ambiguous": tot.get("AMBIGUOUS", 0), "external": tot.get("EXTERNAL", 0),
        "dynamic": tot.get("DYNAMIC", 0),  # accuracy overhaul: decided at run time, not a gap
        "macro": tot.get("MACRO", 0),      # 2026-12-12: repository macro invocations (C / C++), expanded by the preprocessor
        # the engine's own split (call_graph.metrics): production / test / vendored / combined, per language; None for
        # a bundle of an engine without it
        "metrics": cg.get("metrics"),
        "resolved_pct": round(100 * tot.get("RESOLVED_INTERNAL", 0) / sites) if sites else 0,
        "resolved_edges": cg["summary"]["resolved_internal_edges_total"],
        "interface_satisfactions": cg["summary"].get("interface_satisfactions_total") or 0,
        "by_language": by_lang, "top_called": top[:10], "callers": callers,
    }


def framework_facts(R):
    fw = R["framework"]
    s = fw["summary"]
    inv = fw.get("inventories") or {}
    return {
        "detected": [x for x in (s.get("frameworks_detected") or [])],
        "registrations": s.get("registrations_total") or 0,
        "by_kind": s.get("registrations_by_kind") or {},
        "by_status": s.get("registrations_by_status") or {},
        "inventory_totals": {k[:-6]: v for k, v in inv.items() if k.endswith("_total")},
        "cross_runtime": s.get("cross_runtime_calls_by_status") or {},
        "routes_sample": (inv.get("routes") or inv.get("file_routes") or [])[:5],
    }
