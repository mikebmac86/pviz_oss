# SPDX-License-Identifier: AGPL-3.0-only
"""Shared configuration and helpers of the LE01 addenda builder (see build_addenda.py).

Inputs
  OCT   October 2026 evidence extracted from the published addendum zips (the retired analyzer's
        bundles and run records, AST import truth, pins, recovery and hash logs, GT cards, vscode
        facts and slices). Historical: never regenerated.
  RUNS  current-analyzer runs, RUNS/<name>/{bundle.json, bundle.compressed.json, run.json, ...}
        with <name> from demo-refresh/pins.tsv (fastapi-v0.20, scrapy-baseline, ctx-go-caddy, vscode).
  ORIG  the original showcases (frontend/public/showcases/<slug>/), read only.
Replay mode uses the October reference outputs from OCT as the "current" runs, to prove the
builder reproduces the published addenda (only the intended wording changes differ).
"""
import hashlib, io, json, re, sys, zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bundle_decode import load_any  # noqa: E402

C = {}            # configuration: web, show_out, orig, oct, runs, replay, gen_date, refreshed_at
manifest = []
claims_log = []   # (addendum, claim id, value) for every data-driven claim decision

PH = re.compile(r"\{\{([A-Za-z0-9_.]+)\}\}")
CODE = re.compile(r"`[^`]*`")
NUMBER_WORDS = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|dozen|hundred|thousand)\b", re.I)
# Local machine names and paths; /workspace/pviz/... strings are example paths inside the analyzer's own guide text.
PRIVATE = re.compile(rb"mbm" rb"93|pvizagent|C:\\\\Users|/tmp/claude|(?:^|[\x22\x27\s=(:])/workspace/(?!pviz/)")
RETIRED = "Earlier analyzer (retired; October 2026 run)"
RETIRED_SHORT = "retired analyzer"
LABELS = {"oct": "October 2026"}  # fixed labels usable as {{placeholders}} in every template


def jl(p):
    return json.load(open(p, encoding="utf-8"))


# ------------------------------------------------------------------ text

def render(t, f):
    bare = re.sub(r"\bv\d+(?:\.\d+)*\b", "", CODE.sub("", PH.sub("", t)))  # version labels such as v1.1, Pydantic v2
    if re.search(r"\d", bare) or NUMBER_WORDS.search(bare):
        raise SystemExit(f"hard-coded number in template: {bare[:200]!r}")

    def sub(m):
        cur = dict(LABELS, **f) if isinstance(f, dict) else f
        for p in m.group(1).split("."):
            if not isinstance(cur, dict) or p not in cur:
                raise SystemExit(f"unresolved {{{{{m.group(1)}}}}}")
            cur = cur[p]
        return f"{cur:,}" if isinstance(cur, int) and not isinstance(cur, bool) else str(cur)
    return PH.sub(sub, t)


def nar(id_, title, md, f):
    return {"id": id_, "type": "narrative", "title": title, "markdown": render(md, f)}


def callout(id_, title, text, f, tone="info"):
    return {"id": id_, "type": "callout", "tone": tone, "title": title, "text": render(text, f)}


def table(id_, title, columns, rows, caption=None):
    b = {"id": id_, "type": "table", "title": title, "columns": columns, "rows": rows}
    if caption:
        b["caption"] = caption
    return b


def claim(addendum, cid, cond, if_true=True, if_false=None):
    """A data-dependent statement: returns if_true when cond holds, else if_false; with no
    alternative a changed fact stops the build (the text must be reviewed and rewritten)."""
    claims_log.append({"addendum": addendum, "claim": cid, "holds": bool(cond)})
    if cond:
        return if_true
    if if_false is None:
        raise SystemExit(f"[{addendum}] claim '{cid}' no longer holds for the current runs: review and rewrite (CLAIMS_TO_REVIEW.md)")
    return if_false


def sizes(lst):
    return " + ".join(str(x) for x in lst) if lst else "none"


# ------------------------------------------------------------------ assets

def put(rel, data, kind):
    probe = data
    if rel.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            probe = b"".join(z.read(n) for n in z.namelist())
    if PRIVATE.search(probe):
        raise SystemExit(f"private path pattern in {rel}")
    p = C["show_out"] / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    manifest.append({"path": f"/showcases/{rel}", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "kind": kind})
    return f"/showcases/{rel}"


def zip_bytes(files):
    y, m, d = (int(x) for x in C["gen_date"].split("-"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for arc, data in files:
            z.writestr(zipfile.ZipInfo(arc, date_time=(y, m, d, 0, 0, 0)), data, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def metrics_doc(blocks, schema):
    return json.dumps({"meta": {"schemaVersion": "showcase-metrics@v1", "generatedAt": C["gen_date"], "pvizSchema": schema},
                       "blocks": blocks}, indent=1, ensure_ascii=False).encode()


def pins_bytes(rows):
    return "".join("\t".join(r) + "\n" for r in rows).encode()


# ------------------------------------------------------------------ runs

def oct_dir(name):
    """October evidence directory of a run name (fastapi-v0.20 -> OCT/fastapi/v0.20, ...)."""
    O = C["oct"]
    if name.startswith("fastapi-"):
        return O / "fastapi" / name[len("fastapi-"):]
    if name.startswith("scrapy-"):
        return O / "scrapy" / name[len("scrapy-"):]
    if name.startswith("ctx-"):
        return O / "context" / name[len("ctx-"):]
    if name == "vscode":
        return O / "vscode"
    raise KeyError(name)


def cur_dir(name):
    if C["replay"]:
        return oct_dir(name) / ("runs/reference" if name == "vscode" else "reference")
    return C["runs"] / name


def cur_bundle(name):
    d = cur_dir(name)
    if C["replay"]:
        return load_any(str(d / "bundle.compressed.json"))
    return jl(d / "bundle.json")


def cur_run(name):
    return jl(cur_dir(name) / "run.json")


def cur_compressed_bytes(name):
    return (cur_dir(name) / "bundle.compressed.json").read_bytes()


def legacy_bundle(name):
    return load_any(str(oct_dir(name) / "legacy/bundle.compressed.json"))


def legacy_run_bytes(name):
    return (oct_dir(name) / "legacy/run.json").read_bytes()


def engine_ref(names):
    """The current analyzer's identity, from the run records; every run of an addendum must agree."""
    ids = set()
    for n in names:
        r = cur_run(n)
        ids.add((str(r.get("engine")), str(r.get("image_git_sha") or "")[:12]))
    if len(ids) != 1:
        raise SystemExit(f"runs of one addendum come from different analyzers: {sorted(ids)}")
    engine, sha = ids.pop()
    return (f"Current PViz analyzer (`{engine}`), backend image revision `{sha}`, run offline on the recovered source "
            f"with the product's own analysis call"), engine, sha


def schema_of(B):
    return B.get("schema_version") or "unknown"


# ------------------------------------------------------------------ graphs (same definitions as the October tools)

def norm(s):
    return str(s).replace("\\", "/")


def test_only(e):
    sc = e.get("scope")
    return isinstance(sc, dict) and sc.get("production") is False and sc.get("test") is True


def sccs(pairs):
    """Strongly connected components (> 1 node), iterative Tarjan; largest first."""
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


def import_pairs(B, prefix):
    return {(e["src"], e["dst"]) for e in B["edges"] if e["kind"] == "import" and str(e["src"]).startswith(prefix)
            and str(e["dst"]).startswith(prefix) and e["src"] != e["dst"]}


def structural_pairs(B):
    nodes = {norm(k) for k in B["nodes"]}
    out = set()
    for e in B["edges"]:
        s, d = norm(e["src"]), norm(e["dst"])
        if s in nodes and d in nodes and s != d and e.get("structural") is not False and not test_only(e):
            out.add((s, d))
    return out


TESTY = re.compile(r"(^|/)(tests?|specs?|__tests__|testdata|benches|examples?)(/|$)|_test\.|\.test\.|\.spec\.|_spec\.rb$|Test\.(java|kt)$")


def graph_facts(B):
    """demo_facts.graph_facts plus the vscode extras (scc_dist, top3_groups, reported, top fan-in/out)."""
    ps = structural_pairs(B)
    fin, fout = Counter(), Counter()
    for s, d in ps:
        fin[d] += 1; fout[s] += 1
    comps = sccs(ps)
    prod_fin = [(k, v) for k, v in fin.most_common() if not TESTY.search(k)]
    meta, summ = B.get("meta") or {}, B.get("summary") or {}
    dist = Counter()
    for cpt in comps:
        n = len(cpt)
        dist["51+" if n > 50 else "26-50" if n > 25 else "11-25" if n > 10 else "6-10" if n > 5 else "3-5" if n > 2 else "2"] += 1
    rc = (summ.get("cycles") or {}).get("scc_conceptual") or {}
    return {
        "nodes": len(B["nodes"]), "sloc": meta.get("sloc_code"), "edge_rows": len(B["edges"]),
        "structural_pairs": len(ps), "cycle_groups": len(comps), "cycle_files": sum(map(len, comps)),
        "largest": len(comps[0]) if comps else 0, "second": len(comps[1]) if len(comps) > 1 else 0,
        "largest_members": comps[0] if comps else [],
        "top_importer": prod_fin[0][0] if prod_fin else None, "top_importer_count": prod_fin[0][1] if prod_fin else 0,
        "test_files": (summ.get("testing") or {}).get("test_files"),
        "scc_dist": {k: dist[k] for k in ("51+", "26-50", "11-25", "6-10", "3-5", "2") if dist[k]},
        "top3_groups": [len(x) for x in comps[:5]], "kinds": dict(Counter(e.get("kind") for e in B["edges"])),
        "reported": {k: rc.get(k) for k in ("cycle_nodes", "largest_scc_size", "scc_count")},
        "top_fan_in": fin.most_common(6), "top_fan_out": fout.most_common(4),
    }


def call_facts(B):
    cg = B["call_graph"]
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
        "dynamic": tot.get("DYNAMIC", 0),
        "resolved_pct": round(100 * tot.get("RESOLVED_INTERNAL", 0) / sites) if sites else 0,
        "resolved_edges": cg["summary"]["resolved_internal_edges_total"],
        "interface_satisfactions": cg["summary"].get("interface_satisfactions_total") or 0,
        "top_called": top[:8],
    }


def framework_facts(B):
    fw = B["framework"]
    s = fw["summary"]
    inv = fw.get("inventories") or {}
    return {
        "detected": list(s.get("frameworks_detected") or []),
        "registrations": s.get("registrations_total") or 0,
        "by_kind": s.get("registrations_by_kind") or {},
        "by_status": s.get("registrations_by_status") or {},
        "inventory_totals": {k[:-6]: v for k, v in inv.items() if k.endswith("_total")},
        "cross_runtime": s.get("cross_runtime_calls_by_status") or {},
    }


def runtime_split(B):
    """(conceptual largest, runtime largest) as the bundle reports them."""
    cy = B["summary"]["cycles"]
    return (cy.get("scc_conceptual") or {}).get("largest_scc_size"), (cy.get("scc_runtime") or {}).get("largest_scc_size")
