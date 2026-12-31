# SPDX-License-Identifier: AGPL-3.0-only
"""Build the refreshed demo pages' data and downloadable assets from the current analyzer's outputs.

usage: python3 -I build_demos.py REPO_ROOT RUNS_DIR OUT_DIR
Reads RUNS_DIR/<id>/{bundle.json, run.json, slices/} (analyze.sh, slice_plans.py, slices.sh)
and the inputs kept beside this script (inputs/README.md): the pins, the October 2026 demo data the pages compare
with, and the source-verification files.
Writes:
  REPO_ROOT/frontend/lib/demoData.generated.ts       typed demo records (no hand-written numbers)
  REPO_ROOT/frontend/public/demos/<analysis date>/<id>/...   downloads (bundle, complete output zip, slices)
  OUT_DIR/manifest.json, OUT_DIR/facts/<id>.json     every asset with size and sha256; resolved facts
Refuses to write if a narrative template contains a digit outside {{placeholders}} and `code
spans`, if a placeholder does not resolve, if a data-dependent claim's assertion fails, or if an
asset contains a private path.
"""
import hashlib, io, json, re, sys, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import facts as DF  # noqa: E402
from narratives import N  # noqa: E402
from extras import extra  # noqa: E402

WEB, RUNS, OUT = (Path(a) for a in sys.argv[1:4])
INPUTS = Path(__file__).resolve().parent / "inputs"
OCT_TS = INPUTS / "october-demoData.generated.ts"
VERIFY = INPUTS / "source-verification"
ORDER = ["flask", "supermemory", "prometheus", "fastify", "gson", "tokio", "arrow", "lobsters", "eshop", "bookstack",
         "jq", "leveldb", "alamofire", "gitbucket"]
META = {  # identity only; every metric comes from the analyzer output
    "flask": ("Flask", "Python", "pallets/flask", "from-blue-500 to-cyan-500"),
    "supermemory": ("Supermemory", "TypeScript", "supermemoryai/supermemory", "from-violet-500 to-purple-600"),
    "prometheus": ("Prometheus", "Go", "prometheus/prometheus", "from-orange-500 to-red-500"),
    "fastify": ("Fastify", "JavaScript", "fastify/fastify", "from-yellow-500 to-orange-500"),
    "gson": ("Gson", "Java", "google/gson", "from-blue-500 to-cyan-500"),
    "tokio": ("Tokio", "Rust", "tokio-rs/tokio", "from-orange-600 to-red-600"),
    "arrow": ("Arrow", "Kotlin", "arrow-kt/arrow", "from-purple-500 to-indigo-600"),
    "lobsters": ("Lobsters", "Ruby", "lobsters/lobsters", "from-red-500 to-rose-600"),
    "eshop": ("eShop", "C#", "dotnet/eShop", "from-fuchsia-500 to-purple-600"),
    "bookstack": ("BookStack", "PHP", "BookStackApp/BookStack", "from-lime-500 to-green-600"),
    "jq": ("jq", "C", "jqlang/jq", "from-slate-500 to-gray-600"),
    "leveldb": ("LevelDB", "C++", "google/leveldb", "from-sky-500 to-blue-600"),
    "alamofire": ("Alamofire", "Swift", "Alamofire/Alamofire", "from-orange-400 to-red-500"),
    "gitbucket": ("GitBucket", "Scala", "gitbucket/gitbucket", "from-rose-500 to-red-600"),
    "pviz": ("PViz", "Polyglot", None, "from-emerald-500 to-teal-500"),
}
PRIVATE = re.compile(rb"mbm" rb"93|pvizagent|C:\\\\Users|/tmp/claude|(?:^|[\x22\x27\s=(:])/workspace/(?!pviz/)")
ANALYZED_ON = "2026-12-12"
PUB_REL = f"demos/{ANALYZED_ON}"   # a set lives under its analysis date; earlier sets are archived (archive_set.py)
PUB = WEB / "frontend/public" / PUB_REL
ENGINE_NOTE = "PViz analyzer (the engine hosted analyses use)"
PINS = {l.split("\t")[0]: l.rstrip("\n").split("\t") for l in open(INPUTS / "pins.tsv", encoding="utf-8") if l.strip()}


def october():
    s = OCT_TS.read_text(encoding="utf-8")
    i = s.index("export const DEMOS: Demo[] = ") + len("export const DEMOS: Demo[] = ")
    return {d["id"]: d for d in json.loads(s[i:s.rindex(";")])}


OCT = october()

# ------------------------------------------------------------------ template rendering

PH = re.compile(r"\{\{([A-Za-z0-9_.]+)\}\}")
CODE = re.compile(r"`[^`]*`")
NUMBER_WORDS = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|dozen|hundred|thousand)\b", re.I)


def lint_template(t, where):
    bare = CODE.sub("", PH.sub("", t))
    if re.search(r"\d", bare):
        raise SystemExit(f"hard-coded digit in template {where}: {bare!r}")
    if NUMBER_WORDS.search(bare):
        raise SystemExit(f"number word in template {where}: {NUMBER_WORDS.search(bare).group(0)!r}")


def resolve(ctx, key):
    cur = ctx
    for p in key.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            raise SystemExit(f"unresolved placeholder {{{{{key}}}}}")
    return cur


def fmt(v):
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.1f}"
    return str(v)


def render(t, ctx, where, used):
    lint_template(t, where)

    def sub(m):
        used.add(m.group(1))
        return fmt(resolve(ctx, m.group(1)))
    return PH.sub(sub, t)


# ------------------------------------------------------------------ assets

def sha(b):
    return hashlib.sha256(b).hexdigest()


def put(path, data, manifest, kind):
    if PRIVATE.search(data):
        raise SystemExit(f"private path pattern in {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    rel = "/" + path.relative_to(WEB / "frontend/public").as_posix()
    manifest.append({"path": rel, "bytes": len(data), "sha256": sha(data), "kind": kind})
    return rel, len(data)


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for arc, data in files:
            zi = zipfile.ZipInfo(arc, date_time=(2026, 11, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    return buf.getvalue()


SLICE_TITLES = {
    "scc-summary": ("Cycle summary", "Every cycle group with its members and size."),
    "hub-summary": ("Hub summary", "The most depended-on and most dependent files, with the reasons they rank high."),
    "blast-radius": ("Blast radius", "Everything that depends on the main hub, two levels deep."),
    "affected-tests": ("Affected tests", "Test-side callers reachable from the most-called symbol (see limitations)."),
    "framework-summary": ("Framework summary", "Detected frameworks and how their registrations were resolved."),
    "framework-inventory": ("Endpoint inventory", "Routes and handlers, with method, path and target."),
    "call-diagnostics": ("Call detail", "Resolved calls to the most-called symbol, with call sites."),
}


def assets_for(name, manifest):
    rd = RUNS / name
    d = PUB / name
    out = {}
    # 2026-12-12 (owner decision): no compressed bundle or slice is published (16% smaller than gzip would make them, and no
    # bundle fits a model's context window); runs made before that date may still hold a bundle.compressed.json -- ignored
    full = [(p.name, p.read_bytes()) for p in sorted(rd.glob("bundle*.json")) if ".compressed." not in p.name]
    # 2026-12-03 (review): the pages point to their verification files; they are in the download
    full += [(f"verification/{p.name}", p.read_bytes()) for p in sorted(VERIFY.glob(f"{name}-*.json"))]
    out["fullZip"] = put(d / f"{name}-full.zip", zip_bytes(full), manifest, "full-zip")
    out["readableBytes"] = (rd / "bundle.json").stat().st_size
    sl = json.load(open(rd / "slices/slices.json"))
    bad = [s["slice"] for s in sl["slices"] if not s["ok"]]
    if bad:
        raise SystemExit(f"{name}: failed slices {bad}")
    slice_rows, zip_files = [], []
    for s in sl["slices"]:
        std = [k for k in s["files"] if not k.endswith("_compressed.json")][0]
        zip_files.append((std, (rd / "slices" / std).read_bytes()))
        rel, size = put(d / "slices" / f"{name}-{s['slice']}.json", (rd / "slices" / std).read_bytes(), manifest, "slice")
        title, desc = SLICE_TITLES[s["slice"]]
        slice_rows.append({"id": s["slice"], "title": title, "description": desc, "path": rel, "bytes": size, "params": s["params"]})
    zip_files.append(("slices.json", (rd / "slices/slices.json").read_bytes()))
    out["slicesZip"] = put(d / f"{name}-slices.zip", zip_bytes(zip_files), manifest, "slices-zip")
    out["slices"] = slice_rows
    return out


# ------------------------------------------------------------------ records

def tokens(nbytes):
    return round(nbytes / 4)


def short(p):
    if not p:
        return "-"
    return p.replace("github.com/prometheus/prometheus/", "").rsplit("/", 1)[-1] if "/" in p else p


def in_repo_pct(c):
    """Share of the calls that could reach repository code (resolved + ambiguous + unresolved) that were resolved.
    External calls (libraries, standard library) are not in the denominator."""
    in_repo = c["resolved"] + c["ambiguous"] + c["unresolved"]
    return round(100 * c["resolved"] / in_repo) if in_repo else 0


def coverage_pct(c):
    """Accuracy overhaul: share of the calls that may reach repository code -- dynamic ones (decided at run time) included --
    whose target is known. `in_repo_pct` is the resolution rate: of the calls the source could settle."""
    reach = c["resolved"] + c["ambiguous"] + c["unresolved"] + c.get("dynamic", 0)
    return round(100 * c["resolved"] / reach) if reach else 0


def call_breakdown(c):
    return {"resolved": c["resolved"], "external": c["external"], "ambiguous": c["ambiguous"], "unresolved": c["unresolved"],
            # accuracy overhaul: decided at run time (a function value or computed name); outside the in-repo rate
            "dynamic": c.get("dynamic", 0)}


def _scope_view(b):
    """One metrics scope block (the engine's own numbers) in the page's shape; percentages to one decimal."""
    pct = lambda v: None if v is None else round(100 * v, 1)  # noqa: E731
    return {"sites": b["sites"], "resolved": b["RESOLVED_INTERNAL"], "external": b["EXTERNAL"], "ambiguous": b["AMBIGUOUS"],
            "unresolved": b["UNRESOLVED"], "dynamic": b.get("DYNAMIC", 0), "macro": b.get("MACRO", 0),
            "resolutionPct": pct(b.get("resolution_rate")), "coveragePct": pct(b.get("coverage")),
            "decidedPct": pct(b.get("decided_share"))}


def call_scopes(c):
    """2026-12-12: the call numbers by scope -- production, test, vendored / generated, and all together -- as the engine
    reports them (call_graph.metrics). None for a bundle of an engine without the section."""
    m = c.get("metrics")
    if not m or not m.get("by_scope") or not m["by_scope"].get("production"):
        return None
    return {k: _scope_view(v) for k, v in m["by_scope"].items() if v and (k != "vendored" or v["sites"])}


def call_by_language(c):
    """Per language (only when the analysis covers more than one): the same scope views of the languages with call sites."""
    m = c.get("metrics")
    if not m or not m.get("by_language") or len(m["by_language"]) < 2:
        return None
    return [{"language": lang, **{k: _scope_view(v) for k, v in blocks.items() if k != "vendored" or v["sites"]}}
            for lang, blocks in sorted(m["by_language"].items(), key=lambda kv: -kv[1]["combined"]["sites"])
            if blocks["combined"]["sites"]]


def macro_invocations(c):
    """Repository-macro invocations per language (C / C++): how many, how many are of macros whose body calls functions
    (the blind spot), and the top ones by name. None when there are none."""
    m = (c.get("metrics") or {}).get("macro_invocations") or {}
    return m or None


def headline_calls(c):
    """The page's headline call numbers: production code when the engine splits it, else everything (older bundles)."""
    sc = call_scopes(c)
    if not sc:
        return {"callSites": c["sites"], "resolvedCalls": c["resolved"], "resolvedPct": c["resolved_pct"],
                "inRepoPct": in_repo_pct(c), "coveragePct": coverage_pct(c), "callBreakdown": call_breakdown(c)}
    p = sc["production"]
    return {"callSites": p["sites"], "resolvedCalls": p["resolved"],
            "resolvedPct": round(100 * p["resolved"] / p["sites"]) if p["sites"] else 0,
            "inRepoPct": round(p["resolutionPct"]) if p["resolutionPct"] is not None else 0,
            "coveragePct": round(p["coveragePct"]) if p["coveragePct"] is not None else 0,
            "callBreakdown": {k: p[k] for k in ("resolved", "external", "ambiguous", "unresolved", "dynamic", "macro")},
            "callScope": "production", "scopes": sc, "byLanguage": call_by_language(c), "macroInvocations": macro_invocations(c)}


def comparison(name, f):
    o = OCT.get(name)
    if not o:
        return None
    orow = {r[0]: r[-1] for r in o["comparison"]["rows"]}  # the October reference column
    R, c = f["R"], f["call"]
    op = o["provenance"]
    rows = [
        ["Files analyzed", "graph nodes (Go: packages)", orow["Files analyzed"], R["nodes"]],
        ["Source lines (SLOC)", "non-blank, non-comment lines of analyzed files", orow["Source lines (SLOC)"], R["sloc"]],
        ["Module dependencies", "distinct file-to-file links, test-only and name-match links excluded", orow["Module dependencies"], R["structural_pairs"]],
        ["Relationship records", "all edge rows of every kind, including links to external symbols", orow["Relationship records"], R["edge_rows"]],
        ["Cycle groups", "groups of files that depend on each other", orow["Cycle groups"], R["cycle_groups"]],
        ["Largest cycle (files)", "size of the largest cycle group", orow["Largest cycle (files)"], R["largest"]],
        ["Most-imported module", "distinct production importers of the top module", orow["Most-imported module"], f"{R['top_importer_count']} ({short(R['top_importer'])})"],
        ["Call sites resolved in repo", "calls resolved to a function inside the repository / all call sites", orow["Call sites resolved in repo"], f"{c['resolved']:,} / {c['sites']:,}"],
        # CG02: the full resolution picture (the October demo recorded only the resolved count)
        ["Calls to libraries (external)", "calls into other packages or the language's standard library", None, f"{c['external']:,}"],
        ["Ambiguous calls", "calls with several possible targets inside the repository", None, f"{c['ambiguous']:,}"],
        ["Unresolved calls", "calls that could reach repository code but were not pinned to a target", None, f"{c['unresolved']:,}"],
        ["Resolved of in-repo calls", "resolved / (resolved + ambiguous + unresolved): external calls cannot reach the repository; all code, tests included", None, f"{in_repo_pct(c)}%"],
        *([["Resolved of in-repo calls, production code", "the same rate over production code only (tests, vendored and generated files left out)", None,
            f"{call_scopes(c)['production']['resolutionPct']}%"]] if call_scopes(c) else []),
        ["Framework registrations", "routes, handlers, hooks, entry points with resolution status", orow["Framework registrations"], f["fw"]["registrations"]],
        ["Architectural zones", "package-hierarchy zones", orow["Architectural zones"], f["zones"]],
        ["Analysis time (s)", "wall time of the analysis call", op["referenceSeconds"], f["run"]["seconds"]],
        ["Peak memory (MB)", "container memory peak during the analysis", op["referencePeakMb"], f["run"]["peak_mb"]],
    ]
    return {"columns": ["October 2026 demo", "Current analyzer"], "rows": rows}


def facts_for(name):
    rd = RUNS / name
    B = DF.load(rd / "bundle.json")
    rr = DF.load(rd / "run.json")
    if rr["status"] != "ok":
        raise SystemExit(f"{name}: run status {rr['status']}: {rr.get('error')}")
    f = {"name": name, "R": DF.graph_facts(B), "call": DF.call_facts(B), "fw": DF.framework_facts(B)}
    f["R"]["schema"] = B["schema_version"]
    f["zones"] = len(B.get("zones") or [])
    meta = B["meta"]
    f["language_fidelity"] = {la["language"]: la.get("fidelity") for la in meta.get("language_analysis") or []}
    # the engine says when a language is read from its syntax only (C / C++, Swift, Scala); the page shows it
    # ... or, for C / C++ since 2026-12-03, bound by clang's front end without a build
    f["language_mode"] = {la["language"]: ("syntax" if "syntax-mode" in str(la.get("reason") or "")
                                           else "clang" if "clang-no-build" in str(la.get("reason") or "") else None)
                          for la in meta.get("language_analysis") or []}
    f["analysis_health"] = meta.get("analysis_health")
    f["parse_status"] = B["summary"].get("parse_status")
    f["bundle_sha256"] = hashlib.sha256((rd / "bundle.json").read_bytes()).hexdigest()
    f["run"] = {"seconds": rr["wall_seconds"], "peak_mb": (rr["memory_peak_bytes"] or 0) // 2**20,
                "limit_mb": (rr["memory_limit_bytes"] or 0) // 2**20 or None,
                "prescan_files": rr["prescan"]["eligible_files"], "prescan_sloc": rr["prescan"]["eligible_sloc"],
                "image": rr["image_git_sha"] or (rr["engine"] or "").split("@")[-1], "engine": rr["engine"]}
    if name in OCT:
        o = OCT[name]
        orow = {r[0]: r[-1] for r in o["comparison"]["rows"]}
        f["oct"] = {"files": o["headline"]["files"], "largest": o["headline"]["largestCycle"], "cycle_groups": o["headline"]["cycleGroups"],
                    "resolved": o["headline"]["resolvedCalls"], "sites": o["headline"]["callSites"], "resolved_pct": o["headline"]["resolvedPct"],
                    "registrations": o["headline"]["registrations"], "pairs": orow["Module dependencies"], "seconds": o["provenance"]["referenceSeconds"],
                    "peak_mb": o["provenance"]["referencePeakMb"]}
    return f, B


def record(name, manifest):
    title, lang, slug, color = META[name]
    f, B = facts_for(name)
    f["x"] = extra(name, f, B, RUNS / name, VERIFY)
    n, used = N[name], set()
    rec = {
        "id": name, "name": title, "language": lang, "description": n["description"], "color": color,
        "githubUrl": f"https://github.com/{slug}", "logoUrl": f"https://github.com/{slug.split('/')[0]}.png",
        "status": "published",
        "insight": render(n["insight"], f, f"{name}.insight", used),
        "findings": [{"kind": k, "title": render(t, f, f"{name}.title", used), "text": render(x, f, f"{name}.finding", used)} for k, t, x in n["findings"]],
        "limitations": [render(t, f, f"{name}.limitation", used) for t in n["limitations"]],
    }
    a = assets_for(name, manifest)
    c = f["call"]
    rec["provenance"] = {
        "repository": slug, "commit": PINS[name][2], "commitDate": PINS[name][3],
        "selection": n.get("selection", "default-branch HEAD on the October 2026 analysis date (same commit as the October demo)"),
        "analyzedOn": ANALYZED_ON, "engine": ENGINE_NOTE, "analyzerRevision": (f["run"]["image"] or "")[:12],
        "schema": f["R"]["schema"], "analysisHealth": f["analysis_health"],
        # the engine's `cpp` analyzer reads C as well as C++; a C project's page names its language
        "languages": [dict({"language": "c" if (k == "cpp" and META[name][1] == "C") else k, "fidelity": v},
                           **({"mode": f["language_mode"][k]} if f["language_mode"].get(k) else {}))
                      for k, v in f["language_fidelity"].items()],
        "parseStatus": f["parse_status"], "seconds": f["run"]["seconds"], "peakMb": f["run"]["peak_mb"], "memoryLimitMb": f["run"]["limit_mb"],
    }
    rec["headline"] = {
        "files": f["R"]["nodes"], "sloc": f["R"]["sloc"], "cycleGroups": f["R"]["cycle_groups"], "largestCycle": f["R"]["largest"],
        **headline_calls(c),
        "frameworks": f["fw"]["detected"], "registrations": f["fw"]["registrations"], "zones": f["zones"],
    }
    rec["comparison"] = comparison(name, f)
    rec["examples"] = examples(name, f, B)
    rec["downloads"] = {
        "fullZip": {"path": a["fullZip"][0], "bytes": a["fullZip"][1], "readableBytes": a["readableBytes"]},
        "slicesZip": {"path": a["slicesZip"][0], "bytes": a["slicesZip"][1]},
        "slices": [dict(s, tokens=tokens(s["bytes"])) for s in a["slices"]],
    }
    dump_facts(name, f, used)
    return rec


def dump_facts(name, f, used):
    OUT.joinpath("facts").mkdir(parents=True, exist_ok=True)
    slim = {k: v for k, v in f.items() if k not in ("R", "call")}
    slim["R"] = {kk: vv for kk, vv in f["R"].items() if kk not in ("fan_in", "fan_out")}
    slim["call"] = {k: v for k, v in f["call"].items() if k != "callers"}
    slim["placeholders_used"] = sorted(used)
    json.dump(slim, open(OUT / f"facts/{name}.json", "w"), indent=1, default=list)


def examples(name, f, B):
    ex = []
    groups = f["R"]["groups"]
    if groups:
        ex.append({"title": "Largest cycle group", "items": list(groups[0])[:30], "total": len(groups[0])})
    skip = tuple(f["x"].get("skip_symbols_prefix", ()))
    top = [(s, n) for s, n in f["call"]["top_called"] if not (skip and s.startswith(skip))][:6]
    if top:
        ex.append({"title": "Most widely called symbols (calling files)", "items": [f"{s}  ({n})" for s, n in top], "total": len(top)})
    inv = B["framework"].get("inventories") or {}
    rows = (inv.get("routes") or []) + (inv.get("file_routes") or [])
    if rows:
        items = []
        for r in rows[:8]:
            m = r.get("method") or r.get("http_method") or ""
            p = r.get("path") or r.get("route") or ""
            tgt = r.get("target") or r.get("site_file") or ""
            items.append(f"{m} {p} -> {tgt}".strip())
        ex.append({"title": "Endpoints (first rows of the inventory)", "items": items,
                   "total": (inv.get("routes_total") or 0) + (inv.get("file_routes_total") or 0)})
    return ex


def pviz_record():
    rd = RUNS / "pviz"
    R = DF.load(rd / "bundle.json")
    rr = DF.load(rd / "run.json")
    f = {"R": DF.graph_facts(R), "call": DF.call_facts(R), "fw": DF.framework_facts(R)}
    inv = f["fw"]["inventory_totals"]
    f["x"] = {"frameworks": ", ".join(f["fw"]["detected"]), "routes": inv.get("routes", 0), "file_routes": inv.get("file_routes", 0)}
    # The full product, including the analysis engine (owner decision 2026-11-02). The hosted service's line
    # limit is not part of this page (owner decision 2026-11-12): it reflects the hosted machine's size, and the
    # demos are not bound by it.
    engine = sum((v.get("sloc") or 0) for k, v in R["nodes"].items() if k.startswith("backend/pviz_engine/"))
    assert engine > 0, "PViz: the analysis engine is not in the analyzed tree"
    f["x"].update({"engine_sloc": engine, "engine_pct": round(100 * engine / f["R"]["sloc"])})
    # Framework detections: exact ones are listed as detected; the ambiguous ones are named and explained (the
    # tokio one is a false detection: the Rust helper only searches source text for the string "#[tokio::test]";
    # since 2026-12-02 the Kotlin helper's fixture tests add junit5, their test dependency, and spring_web, which
    # one test's input source imports).
    det = R["framework"]["detections"]
    exact = sorted(d["framework"] for d in det if d.get("status") == "EXACT")
    amb = {d["framework"]: d for d in det if d.get("status") == "AMBIGUOUS"}
    assert sorted(amb) == ["junit5", "spring_web", "starlette", "tokio"], \
        ("PViz: ambiguous framework detections changed", sorted(amb))
    kt = "backend/pviz_engine/tools/kotlinparser_cli/"
    assert [(e.get("file"), e.get("kind")) for e in amb["junit5"]["evidence"]] == [(kt + "build.gradle", "manifest")]
    assert all(str(e.get("file")).startswith(kt + "src/test/") for e in amb["spring_web"]["evidence"])
    # CG02 refresh: since the helper's modularization the string lives in visitor.rs (it was main.rs in the KS01 refresh)
    assert [e.get("file") for e in amb["tokio"]["evidence"]] == ["backend/pviz_engine/tools/rustparser_cli/src/visitor.rs"]
    assert [e.get("kind") for e in amb["starlette"]["evidence"]] == ["manifest"]
    f["x"]["frameworks_exact"] = ", ".join(exact)
    n, used = N["pviz"], set()
    rec = {
        "id": "pviz", "name": "PViz", "language": "Polyglot", "description": n["description"], "color": META["pviz"][3],
        "githubUrl": None, "logoUrl": "/brand/pviz-tile.svg", "status": "metrics-only",
        "insight": render(n["insight"], f, "pviz.insight", used),
        "findings": [{"kind": k, "title": render(t, f, "pviz.title", used), "text": render(x, f, "pviz.finding", used)} for k, t, x in n["findings"]],
        "limitations": [render(t, f, "pviz.limitation", used) for t in n["limitations"]],
        "provenance": {"repository": "pviz-generator (private)", "commit": PINS["pviz"][2], "commitDate": PINS["pviz"][3],
                       "selection": n["selection"], "analyzedOn": ANALYZED_ON, "engine": ENGINE_NOTE,
                       "analyzerRevision": (rr["image_git_sha"] or (rr["engine"] or "").split("@")[-1])[:12], "schema": R["schema_version"],
                       "analysisHealth": R["meta"].get("analysis_health"),
                       "languages": [{"language": la["language"], "fidelity": la.get("fidelity")} for la in R["meta"].get("language_analysis") or []],
                       "parseStatus": R["summary"]["parse_status"], "seconds": rr["wall_seconds"],
                       "peakMb": (rr["memory_peak_bytes"] or 0) // 2**20, "memoryLimitMb": (rr["memory_limit_bytes"] or 0) // 2**20 or None},
        "headline": {"files": f["R"]["nodes"], "sloc": f["R"]["sloc"], "cycleGroups": f["R"]["cycle_groups"], "largestCycle": f["R"]["largest"],
                     **headline_calls(f["call"]),
                     "frameworks": exact, "registrations": f["fw"]["registrations"], "zones": len(R.get("zones") or [])},
        "comparison": None, "examples": [], "downloads": None,
    }
    dump_facts("pviz", f, used)
    return rec


def main():
    manifest = []
    recs = [record(n, manifest) for n in ORDER]
    recs.append(pviz_record())
    ts = ["// lib/demoData.generated.ts",
          "// GENERATED by dev/le01/website/build_demos.py from the analyzer outputs. Do not edit by hand:",
          "// every number below comes from a bundle, run record or source-verification file.",
          'import type { Demo } from "./demoTypes";', "",
          "export const DEMOS: Demo[] = " + json.dumps(recs, indent=2, ensure_ascii=False) + ";", ""]
    (WEB / "frontend/lib/demoData.generated.ts").write_bytes("\n".join(ts).encode("utf-8"))  # LF on every host
    OUT.mkdir(parents=True, exist_ok=True)
    json.dump({"generated_for": "website/le01-demo-refresh", "assets": manifest,
               "total_bytes": sum(m["bytes"] for m in manifest)}, open(OUT / "manifest.json", "w"), indent=1)
    print("assets", len(manifest), "bytes", sum(m["bytes"] for m in manifest))
    for r in recs:
        print(r["id"], "|", r["insight"][:160])


main()
