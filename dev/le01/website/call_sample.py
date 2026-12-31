# SPDX-License-Identifier: AGPL-3.0-only
"""Random samples of resolved calls for the syntax-mode demo pages (2026-12-03).

usage: python3 -I -X utf8 call_sample.py draw RUNS NAME...                 -> RUNS/NAME/call-sample-draw.json
       python3 -I -X utf8 call_sample.py merge RUNS NAME LABELS_JSON > inputs/source-verification/NAME-call-sample.json

draw   takes every resolved call site (one row per call-graph edge and line: two calls of one function on one line
       are one row) of the demo's own language from the published bundle, shuffles them with a fixed seed and keeps
       the first 40: file, line, caller, the callee the analyzer names and the callee's file. Nothing about how the
       call was resolved is in the draw, so the reviewer works from the source alone.
merge  joins the reviewer's labels ({id, label: correct|incorrect|unclear, note}) with the draw and records the
       analysis the sample was drawn from (its engine and the sha256 of its bundle); build_demos.py refuses a sample
       drawn from another analysis.

Who labels (2026-12-03, review). The labels on the published pages are made by AI reviewers: separate Claude
sessions that are given the repository source and, per row, the callee the analyzer names, and that do not see the
analyzer's reasoning. No person has audited them. REMEDIATION_PLAN.md ("an AI-labelled sheet is a provisional
baseline") asks for a human labeller or a human audit before a number is published as verified, so the pages say who
labelled and call the result an AI review, not a verification. `labeller` in the evidence file records it; pass
`--labeller "..."` to merge when a person labels or audits.
"""
import hashlib, json, random, sys
from pathlib import Path

SEED, SIZE = 20261203, 40
EXT = {"jq": (".c", ".h", ".cpp"), "leveldb": (".c", ".h", ".cc"), "alamofire": (".swift",), "gitbucket": (".scala",)}
AI_LABELLER = "AI reviewer (a separate Claude session; source and named callee only; not audited by a person)"


def bundle_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main(argv):
    cmd, runs = argv[1], Path(argv[2])
    if cmd == "draw":
        for name in argv[3:]:
            B = json.load(open(runs / name / "bundle.json", encoding="utf-8"))
            sites = []
            for e in B["call_graph"]["edges"]:
                if not e["caller_file"].endswith(EXT[name]):
                    continue
                for ln in e.get("lines") or []:
                    sites.append({"file": e["caller_file"], "line": ln, "caller": e["caller_symbol"].split("#", 1)[1],
                                  "callee": e["callee_symbol"].split("#", 1)[1], "callee_file": e["callee_file"]})
            sites.sort(key=lambda r: (r["file"], r["line"], r["callee"]))
            population = len(sites)
            random.Random(SEED).shuffle(sites)
            draw = [dict(r, id=i) for i, r in enumerate(sites[:SIZE], 1)]
            json.dump({"bundle_sha256": bundle_sha256(runs / name / "bundle.json"), "population": population, "rows": draw},
                      open(runs / name / "call-sample-draw.json", "w", encoding="utf-8"), indent=1)
            print(name, population, "resolved call sites;", len(draw), "drawn")
    elif cmd == "merge":
        args = argv[3:]
        labeller = AI_LABELLER
        if "--labeller" in args:
            i = args.index("--labeller")
            labeller = args[i + 1]
            del args[i:i + 2]
        name, labels = args[0], json.load(open(args[1], encoding="utf-8"))
        draw = json.load(open(runs / name / "call-sample-draw.json", encoding="utf-8"))
        run = json.load(open(runs / name / "run.json", encoding="utf-8"))
        assert draw["bundle_sha256"] == bundle_sha256(runs / name / "bundle.json"), "the draw is not of this bundle"
        by_id = {int(l["id"]): l for l in labels}
        assert set(by_id) == {r["id"] for r in draw["rows"]}, "the labels do not cover the draw"
        rows = [dict(r, label=by_id[r["id"]]["label"], note=by_id[r["id"]].get("note", "")) for r in draw["rows"]]
        json.dump({"demo": name, "engine": run["engine"], "bundle_sha256": draw["bundle_sha256"], "seed": SEED,
                   "population": draw["population"], "sample_size": len(rows), "labeller": labeller,
                   "method": "resolved call sites (one row per call-graph edge and line) drawn at random from the "
                             "published bundle; each labelled correct / incorrect / unclear from the source, without "
                             "the analyzer's reasoning, by: " + labeller,
                   "rows": rows}, sys.stdout, indent=1)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
