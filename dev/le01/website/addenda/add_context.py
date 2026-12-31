# SPDX-License-Identifier: AGPL-3.0-only
"""Repository-context-strategies findings addendum (2026-06 / 2026-07 showcases), refreshed.

For each task-D target named by the July ground-truth cards, the current analyzer's bundle of the
recovered input commit is examined (port of dev/phase6c/website/tools/context_addendum.py, current
side only); the retired analyzer's figures are the October task-d-targets.json values.
Every status in the gap table is decided by a check on the current bundle (gt-checks.txt).
"""
import json
import re
from collections import Counter, defaultdict, deque

from common import (C, callout, claim, cur_bundle, cur_compressed_bytes, cur_dir, engine_ref, jl, legacy_run_bytes,
                    metrics_doc, nar, put, render, schema_of, table, zip_bytes)

SLUG = "2026-10-repository-context-strategies-reference-findings"
A = "context"
TARGETS = {
    "go-caddy": "github.com/caddyserver/caddy/v2",
    "java-micrometer": "micrometer-core/src/main/java/io/micrometer/core/instrument/MeterRegistry.java",
    "kotlin-kotlinx": "kotlinx-coroutines-core/common/src/Job.kt",
    "python-textual": "src/textual/app.py",
    "ruby-huginn": "app/models/agent.rb",
    "rust-ripgrep": "crates/ignore/src/lib.rs",
    "typescript-vite": "packages/vite/src/node/config.ts",
}
OCT_STATUS = ["Closed: call data available", "Closed", "Partly closed", "Partly closed", "Closed; card corrected", "Open", "Open"]
# KS01 refresh (2026-11-02): Vite's per-export usage gap is partly closed (calls into config.ts now resolve across files);
# the diff, conclusion and summary texts were reviewed against this set (type-only imports remain a gap).
REVIEWED_STATUS = OCT_STATUS[:6] + ["Partly closed"]


def _edges_to(B, t, structural_only=True):
    nodes = set(B["nodes"])
    out = defaultdict(set)
    for e in B["edges"]:
        if e["dst"] == t and e["src"] in nodes and e["src"] != t:
            if structural_only and e.get("structural") is False:
                continue
            out[e["src"]].add(e["kind"])
    return out


def _scc_of(B, t):
    n = B["nodes"].get(t) or {}
    sid, size = n.get("scc_id"), n.get("scc_size")
    members = sorted(k for k, x in B["nodes"].items() if x.get("scc_id") == sid) if size and size > 1 else []
    return {"size": size, "runtime_size": n.get("scc_size_runtime"), "members": members}


def _target_files(B, t):
    n = B["nodes"].get(t) or {}
    if t.startswith("github.com/"):
        f0 = n.get("file") or ""
        d = f0.rsplit("/", 1)[0] if "/" in f0 else ""
        return lambda f: (str(f).rsplit("/", 1)[0] if "/" in str(f) else "") == d
    return lambda f: f == t


def _current(k, B):
    t = TARGETS[k]
    ins_any = _edges_to(B, t, structural_only=False)
    cg = B["call_graph"]
    is_t = _target_files(B, t)
    callee = defaultdict(lambda: {"sites": 0, "caller_files": set()})
    callers_by_symbol = defaultdict(set)
    for e in cg["edges"]:
        callers_by_symbol[e["callee_symbol"]].add(str(e["caller_file"]))
        if is_t(e["callee_file"]) and not is_t(e["caller_file"]):
            c = callee[e["callee_symbol"]]
            c["sites"] += e.get("call_site_count") or 1
            c["caller_files"].add(e["caller_file"])
    return {
        "target": t, "nodes": len(B["nodes"]), "distinct_any_in": len(ins_any), "in_kinds": ins_any,
        "scc": _scc_of(B, t),
        "reported_cycles": B["summary"]["cycles"].get("scc_conceptual"), "reported_runtime": B["summary"]["cycles"].get("scc_runtime"),
        "most_called": sorted(((s, len(v["caller_files"]), v["sites"]) for s, v in callee.items()), key=lambda x: (-x[1], -x[2]))[:12],
        "call_sites": {lang: v.get("call_sites_total", 0) for lang, v in cg["summary"]["by_language"].items() if v.get("call_sites_total")},
        "callers_by_symbol": callers_by_symbol,
    }


def build():
    O = C["oct"] / "context"
    D_oct = jl(O / "task-d-targets.json")
    pins = [l.rstrip("\n").split("\t") for l in open(O / "pins.tsv", encoding="utf-8") if l.strip()]
    names = [f"ctx-{p[0]}" for p in pins]
    REF, engine, sha = engine_ref(names)
    rec = {}
    for line in open(O / "input-recovery.txt", encoding="utf-8"):
        if line[:1].isalpha() and "best" in line:
            m = re.search(r"content-checked (\d+) mismatches (\d+)", line)
            rec[line.split()[0]] = (int(m.group(1)), int(m.group(2)))
    T = jl(O / "textual-ast-import-cycles.json")
    R, checks, schema, edges_kinds = {}, [], None, {}
    for p, n in zip(pins, names):
        k = p[0]
        B = cur_bundle(n)
        schema = schema_of(B)
        R[k] = _current(k, B)
        if k == "java-micrometer":
            srch = {nm: f"micrometer-core/src/main/java/io/micrometer/core/instrument/search/{nm}.java" for nm in ("Search", "RequiredSearch")}
            R[k]["back_refs"] = {nm: sorted(R[k]["in_kinds"].get(path, ())) for nm, path in srch.items()}
            R[k]["scc_has_search"] = all(path in R[k]["scc"]["members"] for path in srch.values())
        if k == "kotlin-kotlinx":
            base = "kotlinx-coroutines-core/common/src/"
            R[k]["implements"] = {}
            for src in ("JobSupport.kt", "AbstractCoroutine.kt"):
                es = [e for e in B["edges"] if e["src"] == base + src and e["dst"] == TARGETS[k]]
                R[k]["implements"][src] = sorted({(e["kind"], e.get("structural")) for e in es}, key=str)
        if k == "typescript-vite":
            es = [e for e in B["edges"] if e["dst"] == TARGETS[k]]
            R[k]["type_only_flags"] = sum(1 for e in es for kk, vv in (e.get("evidence") or {}).items()
                                          if "type" in kk.lower() and "only" in kk.lower() and vv)
        if k == "python-textual":
            R[k]["split"] = (B["summary"]["cycles"]["scc_conceptual"].get("largest_scc_size"), B["summary"]["cycles"]["scc_runtime"].get("largest_scc_size"))
        del B

    gt = {k: D_oct[k]["gt_card"] for k in TARGETS}
    L = {k: D_oct[k]["L"] for k in TARGETS}
    f = {"ref": REF, "repos": len(pins), "proposed_runs": 3,  # proposal parameter, not a measurement
         "refreshed": C["refreshed_at"],
         "checked_files": sum(v[0] for v in rec.values()), "mismatches": sum(v[1] for v in rec.values()),
         "mm_l_in": L["java-micrometer"]["distinct_any_in"], "mm_r_in": R["java-micrometer"]["distinct_any_in"], "mm_r_scc": R["java-micrometer"]["scc"]["size"],
         "kx_l_in": L["kotlin-kotlinx"]["distinct_any_in"], "kx_r_in": R["kotlin-kotlinx"]["distinct_any_in"],
         "hg_l_scc": L["ruby-huginn"]["scc"]["size"], "hg_r_scc": R["ruby-huginn"]["scc"]["size"],
         "tx_l_scc": L["python-textual"]["scc"]["size"], "tx_r_scc": R["python-textual"]["scc"]["size"],
         "tx_r_runtime": R["python-textual"]["split"][1],
         "tx_truth": T["graphs"]["all"]["scc_sizes"][0], "tx_runtime": T["graphs"]["runtime"]["scc_sizes"][0], "tx_import_time": T["graphs"]["import_time"]["scc_sizes"][0],
         "vt_scc": R["typescript-vite"]["scc"]["size"], "rg_in": R["rust-ripgrep"]["distinct_any_in"],
         "cd_in": R["go-caddy"]["distinct_any_in"],
         "gt_mm_in": gt["java-micrometer"]["importers"], "gt_hg_scc": gt["ruby-huginn"]["scc"],
         "gt_rg_missed": len(gt["rust-ripgrep"]["missed_importers"])}
    top = lambda k, n=3: "; ".join(f"`{s.split('#')[-1].split('.')[-1] if '#' in s else s}` ({c} files)" for s, c, _ in R[k]["most_called"][:n])

    # ---------------------------------------------------------------- checks deciding each row
    caddy_ok = bool(R["go-caddy"]["call_sites"].get("go")) and bool(R["go-caddy"]["most_called"])
    mm = R["java-micrometer"]
    mm_ok = all(mm["back_refs"].values()) and mm["scc_has_search"]
    kx = R["kotlin-kotlinx"]["implements"]
    kx_linked = all(any(kind == "kotlin:implements" for kind, _ in v) for v in kx.values())
    kx_structural = [st for v in kx.values() for kind, st in v if kind == "kotlin:implements"]
    kx_name_level = all(st is False for st in kx_structural) if all(st is not None for st in kx_structural) else None  # None: compressed replay, flag not stored
    tx_split = f["tx_r_runtime"] != R["python-textual"]["split"][0]
    hg_callers = R["ruby-huginn"]["callers_by_symbol"].get("app/models/agent.rb#Agent.receive!", set())
    hg_ok = f["hg_r_scc"] == f["gt_hg_scc"] and {"app/models/event.rb", "app/controllers/agents_controller.rb"} <= hg_callers
    rg_missed = set(gt["rust-ripgrep"]["missed_importers"])
    rg_open = not (rg_missed & set(R["rust-ripgrep"]["in_kinds"]))
    vt_callers = sum(c for _, c, _ in R["typescript-vite"]["most_called"])
    f["vt_callers"] = vt_callers
    vt_open = R["typescript-vite"]["type_only_flags"] == 0 and vt_callers <= 3
    # 2026-12-02: per-export usage of config.ts. `defineConfig` (called from every playground's vite.config.ts through
    # the workspace package `vite`) and `resolveConfig` are named with their caller-file counts when both resolve
    vt_by = {s.split("#")[-1]: c for s, c, _ in R["typescript-vite"]["most_called"]}
    f["vt_resolve_files"] = vt_by.get("resolveConfig", 0)
    f["vt_define_files"] = vt_by.get("defineConfig", 0)
    vt_partly = (R["typescript-vite"]["type_only_flags"] == 0 and not vt_open
                 and f["vt_resolve_files"] >= 2 and f["vt_define_files"] >= 2)
    checks += [f"go-caddy: go call sites {R['go-caddy']['call_sites'].get('go')}; most-called target symbols {R['go-caddy']['most_called'][:3]}",
               f"java-micrometer: back-references into MeterRegistry {mm['back_refs']}; target SCC size {mm['scc']['size']}, includes Search and RequiredSearch: {mm['scc_has_search']}",
               f"kotlin-kotlinx: edges to Job.kt (kind, structural) {kx}",
               f"python-textual: reported conceptual / runtime largest {R['python-textual']['split']}; target SCC {f['tx_r_scc']}; AST all/runtime/import-time {f['tx_truth']}/{f['tx_runtime']}/{f['tx_import_time']}",
               f"ruby-huginn: target SCC {f['hg_r_scc']} (card {f['gt_hg_scc']}); callers of Agent.receive! {sorted(hg_callers)}",
               f"rust-ripgrep: importers of crates/ignore/src/lib.rs {sorted(R['rust-ripgrep']['in_kinds'])}; card's missed importers still missing: {sorted(rg_missed - set(R['rust-ripgrep']['in_kinds']))}",
               f"typescript-vite: type-only flags on edges into config.ts {R['typescript-vite']['type_only_flags']}; caller files of resolved calls into config.ts {vt_callers}; target SCC {f['vt_scc']}"]

    rows = [
        ["Caddy (Go)", "No call-frequency data; symbol usage only by grep",
         claim(A, "caddy: call data available", caddy_ok, top("go-caddy")),
         "Closed: call data available"],
        ["Micrometer (Java)", render("Missed the MeterRegistry ↔ Search/RequiredSearch cycle (wildcard import); {{gt_mm_in}} importers", f),
         render(claim(A, "micrometer: back-references and search classes in the cycle", mm_ok,
                      "Back-references resolved; MeterRegistry is in a {{mm_r_scc}}-class cycle with the search classes; {{mm_r_in}} referencing files (retired analyzer {{mm_l_in}})."), f),
         "Closed"],
        ["kotlinx.coroutines (Kotlin)", "Same-package users of Job.kt invisible",
         render(claim(A, "kotlinx: JobSupport/AbstractCoroutine implements Job.kt", kx_linked,
                      "`JobSupport.kt` and `AbstractCoroutine.kt` now linked to `Job.kt` (implements); {{kx_r_in}} referencing files (retired analyzer {{kx_l_in}}).")
                + claim(A, "kotlinx: name-level links stay out of cycle detection", kx_name_level is not False,
                        " Name-level links stay out of cycle detection.", " These links take part in cycle detection."), f),
         claim(A, "kotlinx status partly closed", kx_name_level is not False, "Partly closed", "Closed")],
        ["Textual (Python)", "Cannot tell TYPE_CHECKING from runtime imports; no call edges",
         render(claim(A, "textual: no runtime split", not tx_split,
                      "Call data available ({{_tx}}). Cycle reported as {{tx_r_scc}} modules (retired analyzer {{tx_l_scc}}); the source has {{tx_truth}}, {{tx_runtime}} without TYPE_CHECKING imports, {{tx_import_time}} at module load. No runtime split in either analyzer.",
                      "Call data available ({{_tx}}). Cycle reported as {{tx_r_scc}} modules, {{tx_r_runtime}} without TYPE_CHECKING imports (retired analyzer {{tx_l_scc}}, no split); the source has {{tx_truth}}, {{tx_runtime}} without TYPE_CHECKING imports, {{tx_import_time}} at module load."),
                dict(f, _tx=top("python-textual", 2))),
         claim(A, "textual status", not tx_split or f["tx_r_runtime"] != f["tx_runtime"], "Partly closed", "Closed")],
        ["Huginn (Ruby)", render("{{gt_hg_scc}}-node cycle from the source; `receive!` said to have a single caller", f),
         render(claim(A, "huginn: full cycle and extra receive! callers", hg_ok,
                      "The current analyzer reproduces the {{hg_r_scc}}-node cycle (retired analyzer {{hg_l_scc}}). The call graph lists more callers of `Agent.receive!` than the card: `event.rb` and `agents_controller.rb` call it too (checked in the source)."), f),
         "Closed; card corrected"],
        ["ripgrep (Rust)", render("Bundle missed {{gt_rg_missed}} importers of the ignore crate in `crates/core`", f),
         render(claim(A, "ripgrep: cross-crate use still unresolved", rg_open,
                      "Unchanged: {{rg_in}} importers; cross-crate `use ignore::...` paths are not resolved.",
                      "Resolved: {{rg_in}} importers, including the `crates/core` files the card listed."), f),
         "Open" if rg_open else "Closed"],
        ["Vite (TypeScript)", "Cannot distinguish type-only imports; no per-export usage",
         render(claim(A, "vite: no type-only marking; calls into config.ts open or partly closed", vt_open or vt_partly,
                      claim(A, "vite: almost no resolved calls into config.ts", vt_open,
                            "Unchanged: {{vt_scc}}-file cycle, no type-only marking, almost no resolved calls into `config.ts`.",
                            "Partly closed: the {{vt_scc}}-file cycle and the missing type-only marking are unchanged, but calls into `config.ts` now resolve across files, so per-export usage is visible: `defineConfig` is called from {{vt_define_files}} files (the playground configs, through the workspace package `vite`) and `resolveConfig` from {{vt_resolve_files}}.")), f),
         "Open" if vt_open else "Partly closed"],
    ]
    statuses = [r[3] for r in rows]
    claim(A, "gap statuses as reviewed on 2026-11-02 (diff, conclusion and summary text)", statuses == REVIEWED_STATUS)
    blocks = [
        callout("callout-addendum", "Addendum: what the current analyzer adds to the experiments' inputs",
                "This page does not change any score from the June or July evaluations and does not claim that richer analyzer output would change task results. It re-analyzes the {{repos}} repositories at the exact commits used as experiment inputs and checks, for each structural task, whether the current PViz analyzer supplies information the ground-truth cards recorded as missing from the bundle. First published in {{oct}}; refreshed on {{refreshed}} with the current analyzer.", f, "warning"),
        nar("q", "1. Original research question", "Which repository-context strategy (raw source exploration, PViz-assisted source reads, or bundle-only analysis) suits which task family?", f),
        nar("orig", "2. Original analyzer and evidence", "June used bundles from the analyzer of that time (schema v1.2, published as inputs). July used bundles from the then-current analyzer (schema v1.3, generated in July and not published), since retired. Both published transcripts, scores and ground-truth cards.", f),
        nar("src", "3. Source availability",
            "The commit behind each June input bundle was recovered by matching the bundle's file list and file contents to upstream history: {{checked_files}} analyzed files checked, {{mismatches}} differ. In {{oct}}, running the July analyzer on those commits reproduced the July ground-truth figures (for example Micrometer's {{mm_l_in}} importers and Textual's {{tx_l_scc}}-module cycle), so the July bundles used the same commits.", f),
        table("table-sources", "Recovered input commits", ["Repository", "Commit", "Date"], [[p[0], p[1][:12], p[2][:10]] for p in pins]),
        nar("cfg", "4. Analyzer and configuration", "{{ref}}. The earlier analyzer's {{oct}} run on the same commits is kept as a control (that analyzer has since been retired).", f),
        table("table-gaps", "5–7. Representation gaps named in the July ground-truth cards, and what the current analyzer shows", ["Repository", "Gap in the card", "Current analyzer at the same commit", "Status"], rows),
        nar("diff", "6. Material differences",
            "The current analyzer adds function-level call data in all {{repos}} languages, resolves Java and Kotlin references that need no import, and reproduces Huginn's full cycle. It does not resolve Rust cross-crate imports, does not mark TypeScript type-only imports, and, like the retired analyzer, does not separate `TYPE_CHECKING` imports in Python.", f),
        nar("ev", "8. Supporting evidence", "Each row was checked against the bundle of the same commit (gt-checks.txt); the Micrometer back-references, the Huginn callers and the Textual AST figures were checked against the source. The checks, run records and bundles are in the download below.", f),
        nar("lim", "9. Limitations", "This addendum describes analyzer output, not model behaviour. Whether these additions would change answer quality, efficiency or calibration can only be measured by repeating the evaluation with controls. The Raw baseline in July was reused from June, so it cannot serve as a control for a new cycle either.", f),
        nar("concl", "10. Updated conclusion",
            "For the structural tasks, the current analyzer closes several gaps the ground-truth cards attributed to the bundle: call-frequency data, Java wildcard and same-package references, and Huginn's full cycle. Others remain: Rust cross-crate use, TypeScript type-only imports and Python `TYPE_CHECKING` separation. The original conclusion that task family predicts the useful context strategy is unaffected; this page provides no evidence either way about scores.", f),
        nar("proposal", "Proposed follow-up experiment (not run)",
            "Re-run the structural-native and mixed tasks with current-analyzer bundles, with a same-cycle Raw arm, identical prompt text across arms, and at least {{proposed_runs}} runs per condition; score blind to condition with the existing rubric; report per-task deltas with intervals. Publish the input bundles, prompts and transcripts as in June.", f),
    ]
    claim(A, "all languages have call data", all(R[k]["call_sites"] for k in TARGETS))
    task_d = {k: {"target": TARGETS[k], "gt_card": gt[k], "retired_2026_10": L[k],
                  "current": {kk: vv for kk, vv in R[k].items() if kk not in ("in_kinds", "callers_by_symbol")}} for k in TARGETS}
    gt_txt = ("Current-analyzer checks deciding each row of the gap table\n" + "\n".join(checks) + "\n\n"
              "October 2026 checks (retired analyzer and the reference analyzer of that time)\n" + (O / "gt-checks.txt").read_text(encoding="utf-8"))
    files = [("task-d-targets.json", json.dumps(task_d, indent=1, default=sorted).encode()),
             ("gt-checks.txt", gt_txt.encode()),
             ("input-recovery.txt", (O / "input-recovery.txt").read_bytes()),
             ("pins.tsv", (O / "pins.tsv").read_bytes()),
             ("textual-ast-import-cycles.json", (O / "textual-ast-import-cycles.json").read_bytes())]
    for p, n in zip(pins, names):
        files += [(f"{p[0]}/current/bundle.compressed.json", cur_compressed_bytes(n)), (f"{p[0]}/current/run.json", (cur_dir(n) / "run.json").read_bytes()),
                  (f"{p[0]}/retired-analyzer-2026-10/bundle.compressed.json", (O / f"{p[0]}/legacy/bundle.compressed.json").read_bytes()),
                  (f"{p[0]}/retired-analyzer-2026-10/run.json", legacy_run_bytes(n))]
    z = put(f"{SLUG}/context-strategies-reference-findings.zip", zip_bytes(files), "addendum-evidence")
    put(f"{SLUG}/metrics.json", metrics_doc(blocks, schema), "addendum-metrics")
    closed = sum(1 for s in statuses if s.startswith("Closed"))
    item = {"slug": SLUG, "month": "2026-10", "kind": "addendum", "addendumOf": "2026-07-repository-context-strategies-after-revision",
            "alsoAddendumOf": ["2026-06-repository-context-strategies"], "preview": False, "refreshedAt": C["refreshed_at"],
            "title": "Repository Context Strategies: Findings Addendum",
            "subtitle": "What the current analyzer adds to the experiments' inputs, without changing any score.",
            "publishedAt": None, "languages": ["Go", "Java", "Kotlin", "Python", "Ruby", "Rust", "TypeScript"],
            "themes": ["addendum", "current analyzer", "codebase context", "ground truth"],
            "summary": ["Input commits recovered for every repository; the July bundles used the same commits.",
                        "Call data, Java wildcard and Kotlin same-package references, and Huginn's full cycle are now in the bundle.",
                        "Rust cross-crate use, TypeScript type-only imports and Python TYPE_CHECKING separation remain gaps. Scores are unchanged."],
            "hero": {"kpis": [{"label": "Repositories", "value": str(f["repos"])}, {"label": "Gaps closed", "value": f"{closed} of {len(rows)}"},
                              {"label": "Scores changed", "value": "none"}]},
            "assets": {"metricsJson": f"/showcases/{SLUG}/metrics.json",
                       "evidenceFiles": [{"label": "Addendum evidence (zip)", "description": "Current-analyzer and retired-analyzer bundles at the recovered input commits, the gap checks and the recovery log.", "file": z}]}}
    return item, {k: v for k, v in f.items()}
