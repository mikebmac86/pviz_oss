# Showcase addenda refresh (LE01)

This builder regenerates the 2026-10 addenda (fastapi, context, vscode) with the current analyzer. The Scrapy SCC refactor addendum was withdrawn at the owner's request on 2026-11-02: its page, evidence zip and index entry were removed and it is no longer built (the original 2026-04 Scrapy showcase is unchanged). It is a parameterized port of `dev/phase6c/website/tools/{build_addenda,fastapi_series,context_addendum,addendum_vscode,bundle_decode,py_import_truth}.py`, and those originals were removed on 2026-12-05 (they are in the git history before that date).

## Sources

| Data | Source |
|---|---|
| Current analyzer | `RUNS/<name>/{bundle.json, bundle.compressed.json, run.json}`. Names come from `dev/le01/website/inputs/pins.tsv`. The vscode run also needs `RUNS/vscode/slices/` (`make_slices.py` output with `add_vscode.SLICE_PLAN`, job `vscode`) |
| Historical October 2026 evidence (`OCT`) | `demo-refresh/addenda-october/`, extracted from the published zips: the retired analyzer's bundles and run records, AST truth, pins, recovery logs, GT cards, vscode legacy facts and slices, and `vscode/october-published-sizes.json` |
| Originals | `frontend/public/showcases/<original slug>/` |

## Inputs (recovered 2026-12-02)

Everything the builders read besides the current analyzer's runs comes from this repository:

- `OCT` is recovered from history: `python3 -I recover_october.py --web REPO --out OCT`. The October zips
  (commit `50737b7`) have exactly the layout the builders read (`legacy/` and `reference/` runs, AST truth, pins,
  recovery logs, slices); `vscode/october-published-sizes.json`, the one file no zip held, is read back from the
  October vscode page's own size table. `OCT/RECOVERED.json` records the source commit and each zip's sha256.
- `inputs/pins.tsv`: one row per run name the builders read from `RUNS` (`fastapi-v0.20` .. `fastapi-v0.129`,
  `ctx-*`, `vscode`): name, repository URL, commit, commit date. The commits are the October pins (the
  `pins.tsv` files and the vscode commit recovery in the zips). vscode is the nearest upstream commit to the May
  source, abbreviated as the recovery log names it: clone the repository and check it out by that prefix.
- `RUNS/<name>/{bundle.json, bundle.compressed.json, run.json}` are written by `../run_analysis.py` (through
  `../analyze.sh IMAGE TREE NAME RUNS/NAME`), as for the demos; it writes the compressed bundle the analyzer no
  longer leaves beside the standard one. vscode also needs `RUNS/vscode/slices/` (`make_slices.py` with
  `add_vscode.SLICE_PLAN`).

Replay check (2026-12-02): fastapi and vscode replay against the recovered October evidence; context stops at
the claim "gap statuses as reviewed on 2026-11-02", which was rewritten for the November runs and no longer holds
for the October ones (a replay of context needs that claim's October statuses).

## Usage

Real refresh (writes into the repository's showcases dir):

```
python3 -I dev/le01/website/addenda/build_addenda.py --web REPO --runs RUNS --oct OCT
```

Replay (reproduction check against the published October pages):

```
python3 -I dev/le01/website/addenda/build_addenda.py --web REPO --oct OCT --replay --out SCRATCH
```

Then compare `SCRATCH/<slug>/metrics.json` with the published one.

Before writing into the repository, run the real refresh with `--out SCRATCH` first if you want to inspect it.

Outputs:
- `<out>/<slug>/metrics.json`
- `<out>/<slug>/<evidence>.zip` (same file names and URLs as October)
- `<out>/index.json`, with the four items replaced in place: `preview: false` and `refreshedAt`
- `OCT/../addenda-build[-replay].json`, which holds the facts, claim decisions and asset manifest and is not published

See `CLAIMS_TO_REVIEW.md` for how data-dependent statements are guarded.
