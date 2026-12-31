# SPDX-License-Identifier: AGPL-3.0-only
"""Refresh the 2026-10 showcase addenda (fastapi, context, vscode) with the current analyzer. The Scrapy SCC
refactor addendum was withdrawn at the owner's request (2026-11-02) and is no longer built.

usage:
  python3 -I build_addenda.py --web REPO --runs RUNS --oct OCT [--out SHOWCASES_DIR] [--replay] [fastapi context vscode]

  REPO   repository root (frontend/public/showcases holds the originals and index.json; backend/ the usage policy)
  RUNS   current-analyzer runs: RUNS/<name>/{bundle.json, bundle.compressed.json, run.json}; names from
         demo-refresh/pins.tsv (fastapi-v0.20 ... fastapi-v0.129, scrapy-baseline, scrapy-current,
         ctx-go-caddy ... ctx-typescript-vite, vscode); vscode also RUNS/vscode/slices/ (add_vscode.SLICE_PLAN)
  OCT    October 2026 evidence extracted from the published addendum zips (demo-refresh/addenda-october)
  --out  where to write <slug>/metrics.json, the evidence zips and index.json (default: REPO/frontend/public/showcases)
  --replay  use the October reference outputs in OCT as the "current" runs (reproduction check; write to a scratch --out)

Writes <out>/<slug>/{metrics.json, *-evidence.zip}, <out>/index.json (the addenda items replaced in a copy of
REPO's index.json), and OCT/../addenda-build[-replay].json (facts, claim decisions, asset manifest).
Templates contain no digits outside {{placeholders}} and `code spans`; every statement that depends on
the analyzer output is either computed or guarded by common.claim(), which stops the build when a
fact no longer holds (see CLAIMS_TO_REVIEW.md).
"""
import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I leaves the script directory off sys.path
import common  # noqa: E402
from common import C

p = argparse.ArgumentParser()
p.add_argument("--web", required=True, type=Path)
p.add_argument("--runs", type=Path)
p.add_argument("--oct", required=True, type=Path)
p.add_argument("--out", type=Path)
p.add_argument("--replay", action="store_true")
p.add_argument("--date", default="2026-11-01", help="generation / refresh date")
p.add_argument("which", nargs="*", default=["fastapi", "context", "vscode"])
a = p.parse_args()
if not a.replay and not a.runs:
    p.error("--runs is required unless --replay")
show = a.web / "frontend/public/showcases"
C.update(web=a.web, orig=show, oct=a.oct, runs=a.runs, replay=a.replay, show_out=a.out or show,
         gen_date=a.date, refreshed_at=a.date)

import add_context, add_fastapi, add_vscode  # noqa: E402

BUILDERS = {"fastapi": add_fastapi.build, "context": add_context.build, "vscode": add_vscode.build}
items, facts = [], {}
for k in a.which:
    it, f = BUILDERS[k]()
    items.append(it)
    facts[k] = {kk: vv for kk, vv in f.items() if isinstance(vv, (int, str, float, list, dict))}
    print(k, it["slug"], "hero", [x["value"] for x in it["hero"]["kpis"]])

idx_src = show / "index.json"
idx = json.load(open(idx_src, encoding="utf-8"))
slugs = {i["slug"]: i for i in items}
idx["items"] = [slugs.pop(i["slug"], i) for i in idx["items"]] + list(slugs.values())  # replace in place, keep order
out_idx = C["show_out"] / "index.json"
out_idx.parent.mkdir(parents=True, exist_ok=True)
out_idx.write_text(json.dumps(idx, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
log = a.oct.parent / ("addenda-build-replay.json" if a.replay else "addenda-build.json")  # evidence, not published
json.dump({"replay": a.replay, "facts": facts, "claims": common.claims_log, "assets": common.manifest},
          open(log, "w", encoding="utf-8"), indent=1, default=str)
print("claims checked", len(common.claims_log), "| assets", len(common.manifest))
