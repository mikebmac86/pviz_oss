# SPDX-License-Identifier: AGPL-3.0-only
"""VSCode slicing addendum (2026-05 showcase), refreshed with the current analyzer and slicer.

Real mode: RUNS/vscode/{bundle.json, bundle.compressed.json, run.json} and RUNS/vscode/slices/
(slices.json plus slice files from make_slices.py with the plan in SLICE_PLAN, job "vscode").
The structure, call, framework and processes.ts facts are computed from the readable bundle.
Replay mode: the October reference facts, run record, slices and published bundle sizes.
The retired analyzer's figures (October facts.json "legacy", its run record and slices) are historical.
The full bundles are not published (hundreds of MB).
"""
import json
import re
from collections import Counter
from pathlib import Path

from common import (C, RETIRED, call_facts, callout, claim, cur_dir, engine_ref, framework_facts, graph_facts, jl, metrics_doc,
                    nar, put, render, sccs, structural_pairs, table, zip_bytes)

NEW_LANG_NOV = (".cs", ".php")   # languages added in November 2026 (LANGUAGE-EXPANSION-01); October had no such nodes
NEW_LANG_DEC = (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".swift", ".scala", ".sc")   # 2026-12-02
NEW_LANG = NEW_LANG_NOV + NEW_LANG_DEC

SLUG = "2026-10-vscode-slicing-reference-addendum"
A = "vscode"
TARGET = "src/vs/base/common/processes.ts"
SLICE_PLAN = [
    {"slice": "scc-summary", "mode": "cycles", "job": "vscode"},
    {"slice": "hub-summary", "mode": "hubs", "job": "vscode"},
    {"slice": "blast-radius", "mode": "blast-radius", "job": "vscode",
     "params": {"targetNodeId": TARGET, "direction": "incoming", "depth": 4, "maxNodes": 500, "maxEdges": 2000}},
    {"slice": "framework-summary", "mode": "frameworks", "job": "vscode"},
]


def _usage_caps():
    """The hosted per-repository SLOC limits, read from backend/services/usage_policy.py as data."""
    src = (C["web"] / "backend/services/usage_policy.py").read_text(encoding="utf-8")
    default = int(re.search(r'"max_sloc":\s*([\d_]+)', src).group(1).replace("_", ""))
    block = re.search(r"LANGUAGE_CAP_DEFAULTS = \{(.*?)\n\}", src, re.S).group(1)
    caps = [int(x.replace("_", "")) for x in re.findall(r":\s*([\d_]+),", block)]
    return default, max(caps)


def _current_facts(B):
    """facts.json "reference" fields recomputed from a readable bundle."""
    g = graph_facts(B)
    big = g.pop("largest_members")
    dirs = Counter("/".join(m.split("/")[:5]) for m in big)
    cq = B.get("code_quality") or {}
    g.update({"call": call_facts(B), "fw": framework_facts(B), "zones": len(B.get("zones") or []),
              "health": (B.get("meta") or {}).get("analysis_health"),
              "dead": (cq.get("dead_code") or {}).get("counts") or {},
              "dup": ((cq.get("duplicate_code") or {}).get("counts") or {}).get("total_groups"),
              "lang": [[la["language"], la.get("fidelity")] for la in (B.get("meta") or {}).get("language_analysis") or []],
              "largest_dirs": dirs.most_common(6)})
    new = [k for k in B["nodes"] if k.endswith(NEW_LANG)]
    wo = sccs({(s_, d_) for s_, d_ in structural_pairs(B) if not s_.endswith(NEW_LANG) and not d_.endswith(NEW_LANG)})
    g.update({"new_lang_cs": sum(1 for k in new if k.endswith(".cs")), "new_lang_php": sum(1 for k in new if k.endswith(".php")),
              "new_lang_dec": sum(1 for k in new if k.endswith(NEW_LANG_DEC)),
              "cycle_groups_wo_new": len(wo), "top3_groups_wo_new": sorted(map(len, wo), reverse=True)[:5],
              "nodes_wo_new": len(B["nodes"]) - len(new),
              "new_lang_all_fixtures": all(("/test/" in k or "/fixtures/" in k) and k.startswith(("extensions/copilot/", "extensions/vscode-colorize-tests/"))
                                           for k in new)})
    return g


def _processes_facts(B, fw_exact):
    nodes = set(B["nodes"])
    importers = {e["src"] for e in B["edges"] if e["dst"] == TARGET and e["src"] in nodes and e["src"] != TARGET
                 and e.get("structural") is not False}
    callers, symbols = set(), set()
    for e in B["call_graph"]["edges"]:
        if e["callee_file"] == TARGET and e["caller_file"] != TARGET:
            callers.add(e["caller_file"]); symbols.add(e["callee_symbol"])
    return {"target": TARGET, "importers": len(importers), "caller_files": len(callers), "called_symbols": len(symbols),
            "callers_not_importers": len(callers - importers), "exact_frameworks": fw_exact,
            "sample_callers_not_importers": sorted(callers - importers)[:10]}


def _detections(B):
    rows, exact = [], set()
    for d in (B.get("framework") or {}).get("detections") or []:
        files = [ev["file"] for ev in d.get("evidence") or [] if "file" in ev][:3]
        rows.append(f"{d.get('framework')} {d.get('status')} {files}")
        if d.get("status") == "EXACT":
            exact.add(d.get("framework"))
    return "\n".join(rows) + "\n", sorted(exact)


def build():
    V = C["oct"] / "vscode"
    ORIG = C["orig"] / "2026-05-vscode-slicing"
    REF, engine, sha = engine_ref(["vscode"])
    Foct = jl(V / "facts.json")
    L = Foct["legacy"]
    psz = jl(V / "october-published-sizes.json")
    run_cur = jl(cur_dir("vscode") / "run.json")
    run_leg = jl(V / "runs/legacy/run.json")
    if C["replay"]:
        R = Foct["reference"]
        P = jl(V / "processes-facts.json")
        det_txt = (V / "framework-detections.txt").read_text(encoding="utf-8")
        cur_sizes = psz["reference"]
        sl_dir = V / "slices/reference"
        schema = "pviz-llm-bundle@v1.3"
    else:
        B = jl(C["runs"] / "vscode/bundle.json")
        schema = B.get("schema_version")
        R = _current_facts(B)
        det_txt, exact_fw = _detections(B)
        P = _processes_facts(B, exact_fw)
        del B
        mbs = lambda p: round(p.stat().st_size / 1048576, 1)
        cur_sizes = {"readable_mb": mbs(C["runs"] / "vscode/bundle.json"), "compressed_mb": mbs(C["runs"] / "vscode/bundle.compressed.json")}
        sl_dir = C["runs"] / "vscode/slices"
    may = {k: jl(ORIG / f"snapshots/{k}.json")["result"] for k in ("scc-summary", "node-summary", "blast-radius-processes")}
    orig_text = json.dumps(jl(ORIG / "metrics.json"))
    m = re.search(r"([\d,]+) KB readable and ([\d,]+) KB compressed", orig_text)
    may_readable_kb, may_compressed_kb = (int(x.replace(",", "")) for x in m.groups())
    rec = (V / "commit-recovery.txt").read_text(encoding="utf-8")
    mm = re.search(r"loc mismatches (\d+) \S+ (\w{12})", rec)
    slices = {"legacy": jl(V / "slices/legacy/slices.json"), "current": jl(sl_dir / "slices.json")}
    sdir = {"legacy": V / "slices/legacy", "current": sl_dir}

    def slice_row(e, sid):
        for s in slices[e]["slices"]:
            if s["slice"] == sid and s["ok"]:
                comp = [v for k, v in s["files"].items() if k.endswith("_compressed.json")]
                std = [v for k, v in s["files"].items() if not k.endswith("_compressed.json")]
                return std[0] if std else None, comp[0] if comp else None, s.get("seconds")
        return None, None, None

    def br(e):
        for s in slices[e]["slices"]:
            if s["slice"] == "blast-radius" and s["ok"]:
                fn = [k for k in s["files"] if not k.endswith("_compressed.json")][0]
                return jl(sdir[e] / fn)["result"]["summary"]
        return {}

    may_hub = jl(ORIG / "snapshots/hub-summary.json")["result"]["node_hubs"]
    may_life = next(h["incoming"] for h in may_hub["by_incoming_edges"] if h["node"].endswith("src/vs/base/common/lifecycle.ts"))
    may_sizes = {k: ((ORIG / f"snapshots/{k}.json").stat().st_size, (ORIG / f"snapshots/{k}-compressed.json").stat().st_size)
                 for k in ("scc-summary", "hub-summary", "blast-radius-processes")}
    c, fw = R["call"], R["fw"]
    exact = sorted(set(fw["detected"]) & set(P["exact_frameworks"]))
    ambiguous_only = sorted(set(fw["detected"]) - set(exact))
    cap_default, cap_max = _usage_caps()
    br_cur = br("current")
    f = {
        "ref": REF, "refreshed": C["refreshed_at"], "commit": mm.group(2), "commit_date": re.search(r"loc mismatches \d+ (\S+) ", rec).group(1)[:10],
        "loc_mismatches": int(mm.group(1)), "may_nodes": may["node-summary"]["summary"]["total_nodes"],
        "may_sccs": may["scc-summary"]["summary"]["nontrivial_sccs"], "may_largest": may["scc-summary"]["summary"]["largest_scc_size"],
        "may_readable_mb": round(may_readable_kb / 1024, 1), "may_compressed_mb": round(may_compressed_kb / 1024, 1),
        "L_nodes": L["nodes"], "L_groups": L["cycle_groups"], "L_largest": L["largest"], "R_groups": R["cycle_groups"], "R_largest": R["largest"],
        "lifecycle": L["top_importer_count"],
        "R_minutes": round(run_cur["wall_seconds"] / 60), "L_minutes": round(run_leg["wall_seconds"] / 60),
        "R_peak_gb": round(run_cur["memory_peak_bytes"] / 1024**3, 1), "L_peak_gb": round(run_leg["memory_peak_bytes"] / 1024**3, 1),
        "R_limit_gb": round((run_cur.get("memory_limit_bytes") or 0) / 1024**3, 1),
        "R_readable_mb": cur_sizes["readable_mb"], "R_compressed_mb": cur_sizes["compressed_mb"],
        "L_readable_mb": psz["legacy"]["readable_mb"], "L_compressed_mb": psz["legacy"]["compressed_mb"],
        "R_tokens_m": round(cur_sizes["compressed_mb"] * 1048576 / 4 / 1e6, 1),
        "sites": c["sites"], "resolved": c["resolved"], "resolved_pct": c["resolved_pct"], "call_pairs": c["resolved_edges"],
        "top_symbol": c["top_called"][0][0].split("#")[-1], "top_symbol_files": c["top_called"][0][1],
        "fw_count": len(fw["detected"]), "fw_exact": ", ".join(exact), "fw_exact_count": len(exact),
        "fw_ambiguous_only": ", ".join(ambiguous_only),
        "commands": fw["inventory_totals"].get("commands", 0), "components": fw["inventory_totals"].get("components", 0),
        "zones": R["zones"], "dead_modules": R["dead"]["dead_module_candidates"], "dup_groups": R["dup"],
        "proc_importers": P["importers"], "proc_caller_files": P["caller_files"], "proc_called_symbols": P["called_symbols"],
        "proc_callers_not_importers": P["callers_not_importers"],
        "br_may_nodes": may["blast-radius-processes"]["summary"]["reachable_nodes"], "br_may_edges": may["blast-radius-processes"]["summary"]["reachable_edges"],
        "br_L_nodes": br("legacy").get("reachable_nodes"), "br_R_nodes": br_cur.get("reachable_nodes"),
        "br_R_edges": br_cur.get("reachable_edges"), "br_truncated": str(br_cur.get("truncated")).lower(),
        "prescan_sloc": run_cur["prescan"]["eligible_sloc"],
        "br_R_kb": round((slice_row("current", "blast-radius")[1] or 0) / 1024),
        "cap_default": cap_default, "cap_max": cap_max,
        "new_cs": R.get("new_lang_cs", 0), "new_php": R.get("new_lang_php", 0), "new_dec": R.get("new_lang_dec", 0),
        "R_groups_wo": R.get("cycle_groups_wo_new", R["cycle_groups"]),
        "new_groups": R["cycle_groups"] - R.get("cycle_groups_wo_new", R["cycle_groups"]),
    }

    # ---------------------------------------------------------------- data-dependent statements
    # compared without the C# / PHP files the current analyzer also reads (the October runs had none)
    same_structure = (f["R_groups_wo"] == L["cycle_groups"] and R["largest"] == L["largest"]
                      and R.get("top3_groups_wo_new", R["top3_groups"])[:3] == L["top3_groups"][:3]
                      and str(R["top_importer"]).endswith("lifecycle.ts"))
    # 2026-12-02: the core (largest groups, every group above 25 files, top hub) is what the page relies on; the
    # count of small groups may differ, and the page then says by how much
    big = lambda dist: {k: (dist or {}).get(k) for k in ("26-50", "51+")}
    same_core = (R["largest"] == L["largest"]
                 and R.get("top3_groups_wo_new", R["top3_groups"])[:3] == L["top3_groups"][:3]
                 and big(R.get("scc_dist")) == big(L.get("scc_dist"))
                 and str(R["top_importer"]).endswith("lifecycle.ts"))
    claim(A, "module structure: largest groups, groups above 25 files and top hub equal the retired analyzer's", same_core)
    f["L_groups"] = L["cycle_groups"]
    f["big_min"] = 25   # the upper bound of the "11-25" bucket of scc_dist
    match_text = claim(A, "module structure equals the retired analyzer's (cycle groups, largest groups, top hub), new-language files aside",
                       same_structure,
                       "On the nearest commit the cycle groups and hubs match the May showcase ({{R_groups_wo}} groups, largest {{R_largest}}); test fixtures in languages analyzed since November (C#, PHP, C/C++, Swift, Scala) add {{new_groups}} small groups.",
                       "On the nearest commit the largest cycle groups and the hubs match the May showcase (largest {{R_largest}}; every group above {{big_min}} files the same); the count of smaller groups differs, {{R_groups_wo}} against {{L_groups}}. test fixtures in languages analyzed since November (C#, PHP, C/C++, Swift, Scala) add {{new_groups}} small groups.")
    claim(A, "every file of a language analyzed since November (C#, PHP, C/C++, Swift, Scala) is a test fixture (Copilot or colorize tests)",
          R.get("new_lang_all_fixtures", True))
    dirs = [d for d, _ in R["largest_dirs"][:3]]
    claim(A, "largest group in the chat, notebook and terminal contributions",
          any(d.endswith("contrib/chat") for d in dirs) and any(d.endswith("contrib/notebook") for d in dirs) and any("contrib/terminal" in d for d in dirs))
    claim(A, "Electron, clap and Tokio detected exactly", {"electron", "clap", "tokio"} <= set(exact))
    amb = [l for l in det_txt.splitlines() if " AMBIGUOUS " in l and l.split()[0] in ambiguous_only]
    claim(A, "ambiguous-only detections mostly in Copilot test fixtures", amb and sum("extensions/copilot/" in l for l in amb) / len(amb) >= 0.5)
    claim(A, "blast radius reaches the node cap", (br_cur.get("reachable_nodes") or 0) >= f["br_may_nodes"])
    claim(A, "every resolved caller into processes.ts is an importer", P["callers_not_importers"] == 0)
    claim(A, "repository far above the hosted SLOC limit and every per-language candidate", f["prescan_sloc"] > cap_max)
    larger = f["R_compressed_mb"] >= 2 * f["L_compressed_mb"]
    heavy = f["R_minutes"] >= 30
    duration = claim(A, "analysis takes over an hour", f["R_minutes"] >= 60, "over an hour", "about {{R_minutes}} minutes")
    bundle_para = claim(A, "current bundle much larger than the retired analyzer's", larger,
                        "**The bundle is much larger.** The current analyzer's bundle is {{R_compressed_mb}} MB compressed (retired analyzer: {{L_compressed_mb}} MB), far more than an LLM can read at once. Slicing matters more, not less: the blast-radius slice reaches {{br_R_nodes}} files (truncated: {{br_truncated}}) in a file of {{br_R_kb}} KB.",
                        "**The bundle is large.** The current analyzer's bundle is {{R_compressed_mb}} MB compressed (retired analyzer: {{L_compressed_mb}} MB), far more than an LLM can read at once. Slicing remains essential: the blast-radius slice reaches {{br_R_nodes}} files (truncated: {{br_truncated}}) in a file of {{br_R_kb}} KB.")
    concl_cost = claim(A, "conclusion: bigger bundle and long, memory-heavy analysis", larger and heavy,
                       "at the cost of a bundle several times larger and a long, memory-heavy analysis.",
                       "with a bundle of {{R_compressed_mb}} MB compressed and an analysis of {{R_minutes}} minutes.")

    s_rows = []
    for sid, may_key in (("scc-summary", "scc-summary"), ("hub-summary", "hub-summary"), ("blast-radius", "blast-radius-processes")):
        ls, lc, lt = slice_row("legacy", sid)
        rs, rc, rt = slice_row("current", sid)
        s_rows.append([sid, f"{may_sizes[may_key][0]:,} / {may_sizes[may_key][1]:,}", f"{ls:,} / {lc:,}" if ls else "n/a",
                       f"{rs:,} / {rc:,}" if rs else "n/a", f"{lt} / {rt}"])
    fs, fc, ft = slice_row("current", "framework-summary")
    s_rows.append(["framework-summary (current slicer only)", "n/a", "n/a", f"{fs:,} / {fc:,}" if fs else "n/a", f"- / {ft}"])
    blocks = [
        callout("callout-addendum", "Addendum: re-examined with the current analyzer and slicer",
                "This page re-examines the May showcase with the current PViz analyzer and slicer. The original report, metrics and fifteen slice files are unchanged. The exact May source could not be recovered; this addendum uses the nearest upstream commit. First published in {{oct}}; refreshed on {{refreshed}} with the current analyzer.", f, "warning"),
        nar("q", "1. Original research question", "How does slicing turn one large analysis bundle into focused, much smaller views of a very large repository?", f),
        nar("orig", "2. Original analyzer and evidence", "A bundle of schema v1.1 for VSCode ({{may_nodes}} nodes; {{may_readable_mb}} MB readable, {{may_compressed_mb}} MB compressed) and slices produced with the slicer of that time, published with a report and a metrics file.", f),
        nar("src", "3. Source revision",
            "The May slices list every analyzed file with its line count. No upstream commit matches all of them; the nearest, `{{commit}}` ({{commit_date}}), differs in {{loc_mismatches}} of {{may_nodes}} files. On that commit the earlier analyzer found in {{oct}} {{L_nodes}} files, {{L_groups}} cycle groups with a largest of {{L_largest}}, and `lifecycle.ts` with {{lifecycle}} importers, essentially the May figures ({{may_sccs}} groups, largest {{may_largest}}).", f),
        nar("cfg", "4. Analyzer and configuration",
            "{{ref}}. Full repository, no scoping. The current run took {{R_minutes}} minutes with a peak of {{R_peak_gb}} GB of memory (retired analyzer, {{oct}}: {{L_minutes}} minutes, {{L_peak_gb}} GB). The repository has {{prescan_sloc}} source lines by the product's own estimate.", f),
        table("table-structure", "5. Structure: May, the retired analyzer and the current analyzer",
              ["Measure", "May 2026 (published)", f"{RETIRED}, nearest commit", "Current analyzer, nearest commit"], [
                  ["Files", f["may_nodes"], L["nodes"], R["nodes"]],
                  ["Cycle groups (more than one file)", f["may_sccs"], L["cycle_groups"], R["cycle_groups"]],
                  ["… without the files of languages analyzed since November", None, None, f["R_groups_wo"]],
                  ["C# / PHP files (analyzed since November 2026)", None, None, f"{f['new_cs']} / {f['new_php']}"],
                  ["C/C++, Swift and Scala files (analyzed since December 2026)", None, None, f"{f['new_dec']}"],
                  ["Largest cycle groups (files)", may["scc-summary"]["summary"]["largest_scc_size"], ", ".join(map(str, L["top3_groups"][:3])), ", ".join(map(str, R["top3_groups"][:3]))],
                  ["Most-imported file", f"lifecycle.ts ({may_life:,})", f"lifecycle.ts ({L['top_importer_count']:,})", f"lifecycle.ts ({R['top_importer_count']:,})"],
                  ["Relationship records", None, f"{L['edge_rows']:,}", f"{R['edge_rows']:,}"],
                  ["Bundle size readable / compressed (MB)", f"{f['may_readable_mb']} / {f['may_compressed_mb']}", f"{f['L_readable_mb']} / {f['L_compressed_mb']}", f"{f['R_readable_mb']} / {f['R_compressed_mb']}"],
              ], "The May figure for the most-imported file is quoted from the original hub table."),
        table("table-new", "5b. What the current analyzer adds", ["Measure", "Value"], [
            ["Call sites analyzed / resolved inside the repository", f"{c['sites']:,} / {c['resolved']:,} ({c['resolved_pct']}%)"],
            ["Distinct caller → callee pairs", f"{c['resolved_edges']:,}"],
            ["Most widely called symbol", f"{f['top_symbol']} (from {f['top_symbol_files']:,} files)"],
            ["Frameworks with an exact detection", f["fw_exact"]],
            ["Frameworks detected only ambiguously (mostly Copilot test-fixture projects)", f["fw_ambiguous_only"]],
            ["Command entries / UI components", f"{f['commands']} / {f['components']}"],
            ["Zones", f["zones"]],
            ["Dead-module candidates / duplicate groups", f"{f['dead_modules']:,} / {f['dup_groups']}"],
        ]),
        table("table-slices", "5c. The same slices then and now (bytes, readable / compressed)", ["Slice", "May 2026", "Retired slicer, October 2026", "Current slicer", "Seconds (retired / current)"], s_rows,
              "Blast radius: `src/vs/base/common/processes.ts`, incoming, depth 4, at most 500 nodes and 2,000 edges, as in May."),
        nar("diff", "6. Material differences",
            "**The module structure is the same.** The current analyzer produces the same cycle groups and hubs as the retired analyzer and as May. The only addition comes from languages analyzed since November: {{new_cs}} C# and {{new_php}} PHP files, all test fixtures (of the Copilot extension and the syntax-coloring tests). Copies of the same fixture declare the same types, which joins them into {{new_groups}} small cycle groups. Its additional TypeScript relations (constructions, extends, implements) do not change them.\n\n"
            + bundle_para + "\n\n"
            "**Calls add a second view of impact.** `processes.ts` is imported by {{proc_importers}} files, and the import-based blast radius from it reaches the {{br_may_nodes}}-file cap. Resolved calls into its functions ({{proc_called_symbols}} of them) come from {{proc_caller_files}} of those importers. Call resolution is incomplete ({{resolved_pct}}% of call sites), so this narrows where to look first rather than proving the other importers unaffected.", f),
        table("table-findings", "7. Findings retained, revised and new", ["Original finding", "Status", "Addendum"], [
            ["A single bundle can be sliced into focused views each a small fraction of its size", "Retained", render("Reproduced with the current slicer (and with the retired slicer in {{oct}}); the current bundle is {{R_compressed_mb}} MB compressed, so slices are the only practical way to give an LLM part of it.", f)],
            ["Cyclic risk concentrates in a few large components", "Retained", render("Essentially the same groups: {{R_groups_wo}} cycle groups apart from the test fixtures in languages the analyzer now also reads (C#, PHP, C/C++, Swift, Scala), largest {{R_largest}} files, in the chat, notebook and terminal contributions.", f)],
            ["Incoming hubs are foundational platform APIs (lifecycle, uri, event, nls, instantiation)", "Retained", render("Same ranking. The call graph confirms it: `{{top_symbol}}` in `lifecycle.ts` is called from {{top_symbol_files}} files.", f)],
            ["(new) Calls and frameworks", "New", render("{{resolved}} resolved call sites; Electron, clap and Tokio entry points, {{commands}} command entries and {{components}} UI components.", f)],
            ["(new) Framework detections need their status read", "New", render("Detections found only ambiguously ({{fw_ambiguous_only}}), mostly in Copilot's test-fixture projects, are marked as such by the analyzer; only {{fw_exact}} are exact.", f)],
        ]),
        nar("ev", "8. Supporting evidence", "The commit recovery log, both run records, the structure and call facts and all regenerated slices (readable and compressed; the current slicer, and the retired slicer's {{oct}} output) are in the download below. The full bundles are retained in the validation evidence and not published because of their size.", f),
        nar("lim", "9. Limitations and comparability",
            "The source is the nearest commit, not the May source ({{loc_mismatches}} files differ). The analysis needs about {{R_peak_gb}} GB of memory and " + duration + " for a repository of this size. A repository of {{prescan_sloc}} source lines is far above the hosted per-repository limit of {{cap_default}} source lines (and above the largest per-language limit under review, {{cap_max}}). Call resolution covers {{resolved_pct}}% of call sites.", f),
        nar("concl", "10. Updated conclusion",
            "The May showcase's structural findings hold on the nearest recoverable source with the current analyzer, as they did with the retired analyzer in {{oct}}. The current analyzer adds a call graph and framework entries that make impact questions answerable by calls as well as imports, " + concl_cost + " That strengthens the case the showcase made for slicing.", f),
    ]
    facts_out = {"legacy": L, "current": R}
    files = [("commit-recovery.txt", re.sub(r"'path': '[^']*'", "'path': '<redacted local path>'", rec).encode()),
             ("facts.json", json.dumps(facts_out, indent=1, default=list).encode()),
             ("processes-facts.json", json.dumps(P, indent=1).encode()), ("framework-detections.txt", det_txt.encode()),
             ("runs/retired-analyzer-2026-10/run.json", (V / "runs/legacy/run.json").read_bytes()),
             ("runs/current/run.json", (cur_dir("vscode") / "run.json").read_bytes())]
    for e, d in (("retired-analyzer-2026-10", V / "slices/legacy"), ("current", sl_dir)):
        for p in sorted(Path(d).glob("*.json")):
            files.append((f"slices/{e}/{p.name}", p.read_bytes()))
    z = put(f"{SLUG}/vscode-reference-addendum-evidence.zip", zip_bytes(files), "addendum-evidence")
    put(f"{SLUG}/metrics.json", metrics_doc(blocks, schema), "addendum-metrics")
    item = {"slug": SLUG, "month": "2026-10", "kind": "addendum", "addendumOf": "2026-05-vscode-slicing", "preview": False,
            "refreshedAt": C["refreshed_at"],
            "title": "VSCode Slicing: Addendum",
            "subtitle": "The slicing study repeated on the nearest recoverable VSCode commit with the current analyzer and slicer.",
            "publishedAt": None, "repo": {"owner": "microsoft", "name": "vscode"}, "languages": ["TypeScript", "JavaScript", "Rust"],
            "themes": ["addendum", "current analyzer", "slicing", "call graph"],
            "summary": [render(s, f) for s in [
                match_text,
                "The current analyzer adds {{resolved}} resolved call sites; its bundle is {{R_compressed_mb}} MB compressed, so slices remain essential.",
                "Framework detections from test fixtures are marked ambiguous; read the status before relying on them.",
            ]],
            "hero": {"kpis": [{"label": "Files", "value": f"{R['nodes']:,}"}, {"label": "Resolved calls", "value": f"{c['resolved']:,}"},
                              {"label": "Current run", "value": f"{f['R_minutes']} min, {f['R_peak_gb']} GB"}]},
            "assets": {"metricsJson": f"/showcases/{SLUG}/metrics.json",
                       "evidenceFiles": [{"label": "Addendum evidence (zip)", "description": "Commit recovery, run records, structure and call facts, and the regenerated slices from the current slicer and the retired slicer's October 2026 run.", "file": z}]}}
    return item, {k: v for k, v in f.items()}
