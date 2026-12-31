# SPDX-License-Identifier: AGPL-3.0-only
"""FastAPI progression addendum (2026-02 showcase), refreshed with the current analyzer.

The published v1.1 snapshot figures (H) and the retired analyzer's October run (L) are historical
and come from the October series.json and legacy bundles; every current-analyzer figure (R) is
recomputed from RUNS/fastapi-<version>.
"""
import json
from collections import Counter

from common import (C, RETIRED, callout, claim, cur_bundle, cur_compressed_bytes, cur_dir, engine_ref, import_pairs, jl,
                    legacy_bundle, legacy_run_bytes, load_any, metrics_doc, nar, put, render, schema_of, sccs, sizes, table,
                    zip_bytes)

SLUG = "2026-10-fastapi-progression-reference-addendum"
KEY = ["fastapi/routing.py", "fastapi/applications.py", "fastapi/utils.py", "fastapi/dependencies/utils.py", "fastapi/__init__.py"]
A = "fastapi"


def _graph(B, reverse=False, kinds=("import",)):
    nodes = set(map(str, B["nodes"]))
    out = set()
    for e in B["edges"]:
        s, d = str(e["src"]), str(e["dst"])
        if reverse:
            s, d = d, s
        if s in nodes and d in nodes and s != d and e.get("kind") in kinds:
            out.add((s, d))
    return nodes, out


def _stats(nodes, pairs):
    fin, fout = Counter(), Counter()
    for s, d in pairs:
        fout[s] += 1; fin[d] += 1
    comps = sccs(pairs)
    fa = {(s, d) for s, d in pairs if s.startswith("fastapi/") and d.startswith("fastapi/")}
    return {"nodes": len(nodes), "edge_pairs": len(pairs), "fa_internal_pairs": len(fa),
            "scc_sizes": [len(c) for c in comps], "sccs": [[x.replace("fastapi/", "") for x in c] for c in comps[:4]],
            "key": {k: {"fan_in": fin.get(k, 0), "fan_out": fout.get(k, 0)} for k in KEY},
            "importers": {k: sorted(s for s, d in pairs if d == k) for k in KEY},
            "top_fan_in": fin.most_common(5), "top_fan_out": fout.most_common(5)}


def _r_extra(R):
    cg = R["call_graph"]
    fa_calls = Counter()
    for e in cg["edges"]:
        a, b = str(e["caller_file"]), str(e["callee_file"])
        if a.startswith("fastapi/") and b.startswith("fastapi/") and a != b:
            fa_calls[(a, b)] += e.get("call_site_count") or 1
    inv = R["framework"].get("inventories") or {}
    routes = inv.get("routes") or []
    docs = sum(1 for r in routes if str(r.get("site_file") or r.get("target") or "").startswith(("docs_src/", "docs/src/")))
    fw = R["framework"]["summary"]
    return {
        "sloc": R["meta"].get("sloc_code"),
        "call_sites": {k: sum(x.get(k, 0) for x in cg["summary"]["by_language"].values()) for k in ("call_sites_total", "RESOLVED_INTERNAL", "UNRESOLVED", "AMBIGUOUS", "EXTERNAL")},
        "resolved_call_edges": cg["summary"]["resolved_internal_edges_total"],
        "fa_cross_file_call_pairs": len(fa_calls),
        "fa_top_call_pairs": [(a.replace("fastapi/", ""), b.replace("fastapi/", ""), n) for (a, b), n in fa_calls.most_common(8)],
        "frameworks": fw.get("frameworks_detected"), "registrations_by_kind": fw.get("registrations_by_kind"),
        "routes_total": inv.get("routes_total"), "routes_listed": len(routes), "routes_listed_in_docs": docs,
    }


def _underscore(path):
    return any(p.startswith("_") and not p.startswith("__") for p in path.split("/"))


def build():
    O = C["oct"] / "fastapi"
    pins = [l.rstrip("\n").split("\t") for l in open(O / "pins.tsv", encoding="utf-8") if l.strip()]
    vers = [p[0] for p in pins]
    names = [f"fastapi-{v}" for v in vers]
    REF, engine, sha = engine_ref(names)
    S_oct = jl(O / "series.json")
    T = {v: jl(O / f"{v}/ast-import-cycles.json") for v in vers}
    orig = jl(C["orig"] / "2026-02-fastapi-progression/metrics.json")
    orig_rows = {(b["id"], r[0]): r[1:] for b in orig["blocks"] if b.get("type") == "table" for r in b["rows"]}
    o_scc = orig_rows[("table-master", "Largest SCC")]
    o_rfo = orig_rows[("table-coupling-evolution", "routing.py fan-out")]
    hashv = {}
    for line in open(O / "content-hash-verification.txt", encoding="utf-8"):
        parts = line.split()
        if parts and parts[0] in vers:
            hashv[parts[0]] = (int(parts[3]), int(parts[4]))

    S, acc, vs_ast, schema = {}, {}, [], None
    oct_nonexact = []
    for v, n in zip(vers, names):
        R = cur_bundle(n)
        schema = schema_of(R)
        L = legacy_bundle(n)
        tp = {(e["src"], e["dst"]) for e in T[v]["edges"]}
        rp, lp = import_pairs(R, "fastapi/"), import_pairs(L, "fastapi/")
        conc, rt = R["summary"]["cycles"]["scc_conceptual"], R["summary"]["cycles"]["scc_runtime"]
        S[v] = {"H": S_oct[v]["H"], "L": S_oct[v]["L"], "H_reported": S_oct[v]["H_reported"],
                "R_import": _stats(*_graph(R)), "R_extra": _r_extra(R),
                "R_reported": {"conceptual": conc, "runtime": rt}}
        acc[v] = {"truth_pairs": len(tp), "truth_sizes": T[v]["graphs"]["all"]["scc_sizes"],
                  "truth_runtime": T[v]["graphs"]["runtime"]["scc_sizes"], "truth_import_time": T[v]["graphs"]["import_time"]["scc_sizes"],
                  "ref_missing": len(tp - rp), "ref_spurious": len(rp - tp), "leg_missing": len(tp - lp), "leg_spurious": len(lp - tp),
                  "ref_missing_pairs": sorted(tp - rp), "ref_spurious_pairs": sorted(rp - tp), "leg_missing_pairs": sorted(tp - lp),
                  "ref_sizes": S[v]["R_import"]["scc_sizes"], "leg_sizes": S_oct[v]["L"]["scc_sizes"], "pub_sizes": S_oct[v]["H"]["scc_sizes"],
                  "ref_runtime_reported": rt.get("largest_scc_size"), "ref_conceptual_reported": conc.get("largest_scc_size"),
                  "leg_runtime_reported": (L["summary"]["cycles"].get("scc_runtime") or {}).get("largest_scc_size"),
                  "leg_conceptual_reported": (L["summary"]["cycles"].get("scc_conceptual") or {}).get("largest_scc_size")}
        vs_ast.append(f"{v:9s} truth {len(tp):3d} SCC{acc[v]['truth_sizes']} | current {len(rp):3d} missing {len(tp - rp):2d} spurious {len(rp - tp):2d}"
                      f" | retired (October 2026) {len(lp):3d} missing {len(tp - lp):2d} spurious {len(lp - tp):2d}")
        vs_ast += [f"      current missing: {a} -> {b}" for a, b in sorted(tp - rp)] + [f"      current spurious: {a} -> {b}" for a, b in sorted(rp - tp)]
        if not C["replay"]:  # the October reference run of the same version, for the "defect fixed" wording
            Ro = load_any(str(C["oct"] / f"fastapi/{v}/reference/bundle.compressed.json"))
            op = import_pairs(Ro, "fastapi/")
            if tp != op:
                oct_nonexact.append(v)
            del Ro
        del R, L

    tc = {}
    for v in ("v0.85.2", "v0.129"):
        for e in T[v]["edges"]:
            if e["src"] == "fastapi/utils.py" and e["dst"] == "fastapi/routing.py" and e["where"] == "type_checking":
                tc[f"utils_tc_line_{v.replace('.', '_')}"] = e["line"]
            if e["src"] == "fastapi/utils.py" and e["dst"] == "fastapi/__init__.py" and e["where"] == "module":
                tc[f"utils_init_line_{v.replace('.', '_')}"] = e["line"]
    first, last = vers[0], vers[-1]
    key = lambda v, m, d: S[v]["R_import"]["key"][f"fastapi/{m}"][d]
    nonexact = [v for v in vers if acc[v]["ref_missing"] or acc[v]["ref_spurious"]]
    code_list = lambda vs: " and ".join(f"`{v}`" for v in vs) if len(vs) < 3 else ", ".join(f"`{v}`" for v in vs[:-1]) + f" and `{vs[-1]}`"
    and_list = lambda xs: " and ".join(str(x) for x in xs) if len(xs) < 3 else ", ".join(str(x) for x in xs[:-1]) + f" and {xs[-1]}"
    f = {
        "versions": len(vers), "first": first, "last": last,
        "hashed_files": sum(h[0] for h in hashv.values()), "hash_mismatches": sum(h[1] for h in hashv.values()),
        "t20": acc[first]["truth_sizes"][0], "t61": acc["v0.61"]["truth_sizes"][0], "t852": acc["v0.85.2"]["truth_sizes"][0],
        "t104_second": acc["v0.104.1"]["truth_sizes"][1],
        "exact_versions": len(vers) - len(nonexact), "nonexact_list": code_list(nonexact),
        "nonexact_missing": and_list([acc[v]["ref_missing"] for v in nonexact]),
        "nonexact_truth": and_list([sizes(acc[v]["truth_sizes"]) for v in nonexact]),
        "nonexact_ref": and_list([sizes(acc[v]["ref_sizes"]) for v in nonexact]),
        "oct_nonexact_list": code_list(oct_nonexact),
        "leg_missing_min": min(acc[v]["leg_missing"] for v in vers), "leg_missing_max": max(acc[v]["leg_missing"] for v in vers),
        "o_scc_max": max(x for x in o_scc if isinstance(x, int)), "o_rfo_first": o_rfo[0], "o_rfo_last": o_rfo[-1],
        "routing_in_first": key(first, "routing.py", "fan_in"), "routing_in_last": key(last, "routing.py", "fan_in"),
        "routing_out_first": key(first, "routing.py", "fan_out"), "routing_out_last": key(last, "routing.py", "fan_out"),
        "app_out_first": key(first, "applications.py", "fan_out"), "app_out_852": key("v0.85.2", "applications.py", "fan_out"),
        "app_in_last": key(last, "applications.py", "fan_in"),
        "routes_first": S[first]["R_extra"]["routes_total"], "routes_max": max(S[v]["R_extra"]["routes_total"] for v in vers),
        "routes_last": S[last]["R_extra"]["routes_total"],
        "calls_first": S[first]["R_extra"]["fa_cross_file_call_pairs"], "calls_last": S[last]["R_extra"]["fa_cross_file_call_pairs"],
        "ref": REF, "tag_versions": sum(1 for p in pins if p[1] != p[2][:len(p[1])]), "v129_date": pins[-1][3][:10],
        "refreshed": C["refreshed_at"],
        "rt_list": and_list([f"{acc[v]['ref_runtime_reported']} at `{v}`" for v in vers]),
        **tc,
    }

    # ---------------------------------------------------------------- data-dependent statements
    defect_only = bool(nonexact) and all(
        all(d.startswith("fastapi/_compat") for _, d in acc[v]["ref_missing_pairs"]) and all(d == "fastapi/__init__.py" for _, d in acc[v]["ref_spurious_pairs"])
        and bool(set(map(tuple, acc[v]["ref_missing_pairs"])) & set(map(tuple, acc[v]["leg_missing_pairs"])))  # same defect in the retired analyzer
        and len(acc[v]["ref_sizes"]) < len(acc[v]["truth_sizes"]) for v in nonexact)
    if nonexact:
        claim(A, "non-exact versions are only the underscore-module defect (also in the retired analyzer) merging real cycles", defect_only, True)
    exact_para = (
        claim(A, "all versions exact", not nonexact,
              "**The current analyzer is exact in every version.** Its import relations for the package match the source in all {{versions}} versions"
              + (", including {{oct_nonexact_list}}, where the October run attributed the imports of `fastapi/_compat` to the package's top-level `__init__.py`." if oct_nonexact else ".")
              + " The retired analyzer missed between {{leg_missing_min}} and {{leg_missing_max}} relations per version.",
              "**The current analyzer is exact on {{exact_versions}} of {{versions}} versions.** At {{nonexact_list}} it attributes the imports of `fastapi/_compat` to the package's top-level `__init__.py` (an underscore-module resolution defect, present in the retired analyzer too) and misses {{nonexact_missing}} relations, which merges the real cycles ({{nonexact_truth}} modules) into one group ({{nonexact_ref}}). The retired analyzer missed between {{leg_missing_min}} and {{leg_missing_max}} relations per version."))
    app_only_init = all(set(S[v]["R_import"]["importers"]["fastapi/applications.py"]) <= {"fastapi/__init__.py"} for v in vers)
    app_tail = claim(A, "applications.py imported only through __init__.py", app_only_init,
                     ", growing steadily, and is imported only through the package's `__init__.py`.",
                     ", growing steadily; at {{last}} it is imported by {{app_in_last}} modules.")
    split_absent = all(acc[v]["ref_runtime_reported"] == acc[v]["ref_conceptual_reported"] for v in vers)
    claim(A, "retired analyzer reported runtime = full (historical)", all(acc[v]["leg_runtime_reported"] == acc[v]["leg_conceptual_reported"] for v in vers))
    lim_split = claim(A, "current analyzer does not separate TYPE_CHECKING imports", split_absent,
                      "Neither the current nor the retired analyzer separates `TYPE_CHECKING` imports from runtime imports for FastAPI, so their runtime cycle figures equal their full cycle figures; the AST rows give the split.",
                      "The current analyzer reports a separate runtime cycle figure without `TYPE_CHECKING` imports ({{rt_list}}); the retired analyzer's runtime figures equal its full figures. The AST rows give the split from the source.")
    top2 = S[last]["R_extra"]["fa_top_call_pairs"][:2]
    f["top_pair_1"], f["top_pair_2"] = (f"`{a}` → `{b}`" for a, b, _ in (top2 + [("-", "-", 0)] * 2)[:2])
    busiest = claim(A, "busiest call pairs: routing and applications calling datastructures",
                    {(a, b) for a, b, _ in top2} == {("routing.py", "datastructures.py"), ("applications.py", "datastructures.py")},
                    "the busiest are routing and applications calling `datastructures`.", "the busiest at {{last}} are {{top_pair_1}} and {{top_pair_2}}.")
    lr = S[last]["R_extra"]
    docs_share = lr["routes_listed_in_docs"] / lr["routes_listed"] if lr["routes_listed"] else 0
    f["routes_docs_pct"] = round(100 * docs_share)
    routes_where = claim(A, "routes nearly all in documentation tutorials", docs_share >= 0.9,
                         "nearly all in `docs_src` tutorials.", "{{routes_docs_pct}}% of the listed ones in documentation tutorials.")
    concl_tail = claim(A, "conclusion: exact in every version", not nonexact,
                       "With the current analyzer the package's import structure is reproduced exactly in every version, and route registrations and calls become visible.",
                       "With the current analyzer the package's import structure is reproduced exactly in most versions, and route registrations and calls become visible. Its one resolution defect here, with underscore-prefixed modules, is documented above.")

    rows_src = [[p[0], p[1], p[2][:12], p[3][:10], f"{hashv[p[0]][0]:,} files, {hashv[p[0]][1]} differ"] for p in pins]
    cyc_rows = [
        ["Published (Feb 2026, v1.1)"] + [sizes(acc[v]["pub_sizes"]) for v in vers],
        ["Source: every `fastapi/` import (AST)"] + [sizes(acc[v]["truth_sizes"]) for v in vers],
        ["Source: without TYPE_CHECKING imports"] + [sizes(acc[v]["truth_runtime"]) for v in vers],
        ["Source: module-level imports only"] + [sizes(acc[v]["truth_import_time"]) for v in vers],
        [RETIRED] + [sizes(acc[v]["leg_sizes"]) for v in vers],
        ["Current analyzer"] + [sizes(acc[v]["ref_sizes"]) for v in vers],
    ]
    if not split_absent:
        cyc_rows.append(["Current analyzer, runtime (reported largest)"] + [str(acc[v]["ref_runtime_reported"]) for v in vers])
    acc_rows = [
        ["Internal import relations in `fastapi/` (AST)"] + [acc[v]["truth_pairs"] for v in vers],
        ["Current analyzer: missing / extra vs AST"] + [f"{acc[v]['ref_missing']} / {acc[v]['ref_spurious']}" for v in vers],
        ["Retired analyzer (October 2026): missing / extra vs AST"] + [f"{acc[v]['leg_missing']} / {acc[v]['leg_spurious']}" for v in vers],
    ]
    cpl_rows = [
        ["routing.py: imported by (current analyzer)"] + [key(v, "routing.py", "fan_in") for v in vers],
        ["routing.py: imports (current analyzer)"] + [key(v, "routing.py", "fan_out") for v in vers],
        ["routing.py fan-out as published"] + list(o_rfo),
        ["applications.py: imports (current analyzer)"] + [key(v, "applications.py", "fan_out") for v in vers],
        ["applications.py: imported by (current analyzer)"] + [key(v, "applications.py", "fan_in") for v in vers],
        ["FastAPI route handlers registered (mostly documentation examples)"] + [S[v]["R_extra"]["routes_total"] for v in vers],
        ["Cross-module call pairs inside `fastapi/`"] + [S[v]["R_extra"]["fa_cross_file_call_pairs"] for v in vers],
        ["Call sites resolved in repo / all"] + [f"{S[v]['R_extra']['call_sites']['RESOLVED_INTERNAL']:,} / {S[v]['R_extra']['call_sites']['call_sites_total']:,}" for v in vers],
    ]
    blocks = [
        callout("callout-addendum", "Addendum: re-examined with the current analyzer",
                "This page re-examines the February showcase with the current PViz analyzer. The original report, metrics and snapshots are unchanged and remain the historical record. Every number here comes from analyzer output on the same {{versions}} source versions, or from an independent parse of the source. First published in {{oct}}; refreshed on {{refreshed}} with the current analyzer.", f),
        nar("q", "1. Original research question",
            "How did FastAPI's internal structure evolve from {{first}} to {{last}}: growth, coupling, cycles, test investment, and the effect of the Pydantic v2 migration?", f),
        nar("orig", "2. Original analyzer and evidence",
            "The February study used the analyzer of that time (bundle schema v1.1) on the {{versions}} versions it describes as tagged releases, and published a report, a metrics file and a compressed snapshot of each. Some properties of that format matter here. Python import edges were stored from provider to consumer, the reverse of today's convention, so importer and dependency counts were swapped for Python files. And imports that re-export names from a package's `__init__.py`, or import the package itself (`import fastapi`), were not recorded.", f),
        nar("src", "3. Source revisions",
            "Each snapshot was matched to upstream source by content: for every file the snapshot hashed, the file at the pinned revision has the same hash ({{hashed_files}} files checked, {{hash_mismatches}} differ). {{tag_versions}} snapshots are the release tags named in the study. The snapshot labelled `v0.129` is not the `0.129.0` tag: it matches `master` on {{v129_date}} (version string `0.129.0`), and this addendum uses that commit.", f),
        table("table-sources", "Pinned sources", ["Label", "Ref", "Commit", "Date", "Content check"], rows_src),
        nar("cfg", "4. Analyzer and configuration",
            "{{ref}}. The earlier analyzer's {{oct}} run on the same source is kept as a control (that analyzer has since been retired), and the `fastapi/` package's imports were parsed independently with Python's `ast` module.", f),
        table("table-cycles", "5a. Cycles in the `fastapi/` package (sizes of each cycle group)", ["Source of the figure"] + vers, cyc_rows,
              "Every row except the first was computed for this addendum. The AST rows are the reference point: they list what Python itself imports."),
        table("table-accuracy", "5b. Import relations compared with the source", ["Measure"] + vers, acc_rows),
        table("table-coupling", "5c. Coupling, framework and call-graph measures", ["Measure"] + vers, cpl_rows,
              "Importer and import counts are distinct modules in the current analyzer's import graph. The published fan-out row is quoted from the original metrics file."),
        nar("diff", "6. Material differences from the earlier analysis",
            "**Cycles were never absent.** The source contains a cycle in every version: {{t20}} modules at {{first}}, {{t61}} at `v0.61` and `v0.69` (where the study reported zero), {{t852}} from `v0.85.2`, and a second cycle around the Pydantic compatibility layer from `v0.104.1` ({{t104_second}} modules). The study's largest cycle never exceeded {{o_scc_max}} because the edges that close the larger cycle (`import fastapi` in `utils.py`, and the package's re-exports) were not recorded.\n\n"
            "**Fan-in and fan-out were swapped for Python files.** The study's routing.py fan-out ({{o_rfo_first}} to {{o_rfo_last}}) is its number of importers: routing.py is imported by {{routing_in_first}} modules at {{first}} and {{routing_in_last}} at {{last}}, and itself imports {{routing_out_first}} to {{routing_out_last}}. Likewise, applications.py did not \"absorb\" imports at `v0.85.2`: it imports {{app_out_first}} modules at {{first}} and {{app_out_852}} at `v0.85.2`" + app_tail + "\n\n"
            + exact_para, f),
        table("table-findings", "7. Findings retained, revised and new", ["Original finding", "Status", "Addendum"], [
            ["Within-file growth during the Pydantic v2 migration rather than between-file coupling", "Retained", "Not contradicted: the large files grew far faster than the import graph; this addendum does not recompute the original's line counts."],
            ["The early cycle was resolved at v0.61; cycle nodes hit zero once", "Revised", render("A {{t61}}-module cycle through `fastapi/__init__.py` exists at v0.61 and v0.69.", f)],
            [render("The core cycle routing → utils → dependencies/utils, bounded at {{o_scc_max}} modules", f), "Revised", render("That loop closes only through an import inside `if TYPE_CHECKING:` in `utils.py` (line {{utils_tc_line_v0_129}} at {{last}}), which Python never executes. The cycle that does execute has {{t852}} modules and closes through `import fastapi` (line {{utils_init_line_v0_129}}).", f)],
            ["routing.py fan-out grew to its maximum; it is the most-used and most complex module", "Revised", render("routing.py's importers grew to {{routing_in_last}}; its own imports grew to {{routing_out_last}}. It remains a large, central module.", f)],
            ["applications.py broke a zero-dependency streak at v0.85.2", "Revised", "It imported other modules in every version; the zero was an importer count."],
            ["Test/source ratio volatility is a documentation artifact", "Retained", "Consistent with the framework inventory: most route registrations come from documentation examples."],
            ["(new) Route registrations", "New", render("The current analyzer lists FastAPI route handlers: {{routes_first}} at {{first}}, peaking at {{routes_max}}, {{routes_last}} at {{last}}, " + routes_where, f)],
            ["(new) Call graph inside the package", "New", render("Cross-module call pairs inside `fastapi/` grow from {{calls_first}} to {{calls_last}}; " + busiest, f)],
        ]),
        nar("ev", "8. Supporting source evidence",
            "At `v0.85.2`, `fastapi/utils.py` line {{utils_init_line_v0_85_2}} is `import fastapi`, and line {{utils_tc_line_v0_85_2}} imports `routing` under `if TYPE_CHECKING:`. `fastapi/__init__.py` imports `applications` and `routing`, which import `utils`, which closes the cycle at module load. The per-version AST results, the current and retired analyzers' bundles and the comparison tables are in the downloads below.", f),
        nar("lim", "9. Limitations and comparability",
            "The comparison covers the `fastapi/` package. File counts, line counts and edge totals in the original also included documentation examples and tests and used the v1.1 line measure; they are not restated here. " + lim_split, f),
        nar("concl", "10. Updated conclusion",
            "FastAPI's package has had an import cycle throughout its history. It grew from {{t20}} to {{t852}} modules and acquired a second cycle around the Pydantic compatibility layer; it was never resolved. The study's account of a resolved, then permanent but bounded {{o_scc_max}}-module cycle reflects what the analyzer of that time could see, not the code. Its observations about within-file growth and documentation-driven test ratios stand. " + concl_tail, f),
    ]
    files = []
    for v, n in zip(vers, names):
        files.append((f"{v}/current/bundle.compressed.json", cur_compressed_bytes(n)))
        files.append((f"{v}/current/run.json", (cur_dir(n) / "run.json").read_bytes()))
        files.append((f"{v}/retired-analyzer-2026-10/bundle.compressed.json", (O / f"{v}/legacy/bundle.compressed.json").read_bytes()))
        files.append((f"{v}/retired-analyzer-2026-10/run.json", legacy_run_bytes(n)))
        files.append((f"{v}/ast-import-cycles.json", (O / f"{v}/ast-import-cycles.json").read_bytes()))
    series_out = {v: {k: x for k, x in S[v].items()} for v in vers}
    files.append(("series.json", json.dumps(series_out, indent=1, default=list).encode()))
    files.append(("pins.tsv", (O / "pins.tsv").read_bytes()))
    files.append(("content-hash-verification.txt", (O / "content-hash-verification.txt").read_bytes()))
    files.append(("current-vs-ast.txt", ("FastAPI fastapi/ package: current and retired analyzers' import pairs vs independent AST import truth (py_import_truth.py)\n"
                                         + "\n".join(vs_ast) + "\n").encode()))
    z = put(f"{SLUG}/fastapi-reference-addendum-evidence.zip", zip_bytes(files), "addendum-evidence")
    put(f"{SLUG}/metrics.json", metrics_doc(blocks, schema), "addendum-metrics")
    exact_summary = claim(A, "summary: exact in every version", not nonexact,
                          "The current analyzer matches the source's import graph exactly in all {{versions}} versions.",
                          "The current analyzer matches the source's import graph exactly in {{exact_versions}} of {{versions}} versions.")
    item = {
        "slug": SLUG, "month": "2026-10", "kind": "addendum", "addendumOf": "2026-02-fastapi-progression", "preview": False,
        "refreshedAt": C["refreshed_at"],
        "title": "FastAPI Structural Evolution: Addendum",
        "subtitle": "The same FastAPI versions re-examined with the current analyzer and checked against the source.",
        "publishedAt": None, "repo": {"owner": "fastapi", "name": "fastapi"}, "languages": ["Python"],
        "themes": ["addendum", "current analyzer", "circular dependencies", "source verification"],
        "summary": [render(s, f) for s in [
            "The package had an import cycle in every version ({{t20}} to {{t852}} modules); the study's resolved cycle at v0.61 came from imports the analyzer of that time did not record.",
            "The study's core {{o_scc_max}}-module cycle closes only through a `TYPE_CHECKING` import that Python never executes.",
            exact_summary,
        ]],
        "hero": {"kpis": [{"label": "Versions", "value": str(f["versions"])}, {"label": "Exact versions", "value": f"{f['exact_versions']} of {f['versions']}"},
                          {"label": "Real cycle at v0.61", "value": f"{f['t61']} modules"}]},
        "assets": {"metricsJson": f"/showcases/{SLUG}/metrics.json",
                   "evidenceFiles": [{"label": "Addendum evidence (zip)", "description": "Current-analyzer and retired-analyzer compressed bundles and run records for every version, the AST import check, and the comparison tables.", "file": z}]},
    }
    return item, {k: v for k, v in f.items()}
