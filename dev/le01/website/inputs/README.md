# Inputs of the demo refresh

Everything `build_demos.py` reads besides the analyzer's own output is kept here, so the demo pages can be
regenerated from this repository alone.

| File | What it is | How it was made |
|---|---|---|
| `pins.tsv` | One row per demo: id, repository URL, commit, commit date. The `pviz` row is this repository's own commit. | The ten public pins are the commits the October 2026 demos used. Update the `pviz` row to the commit being analyzed. |
| `october-demoData.generated.ts` | The October 2026 demo data. The pages' "October 2026 demo" column and every `{{oct.*}}` figure come from it. | `git show c287d45:frontend/lib/demoData.generated.ts` |
| `source-verification/flask-import-cycles.json` | Independent parse of Flask's imports with Python's `ast`. | `addenda/py_import_truth.py TREE src/flask flask OUT` |
| `source-verification/eshop-verify.json` | Independent scan of eShop's C# declarations and literal route registrations. | `verify_newlangs.py csharp TREE BUNDLE` |
| `source-verification/bookstack-verify.json` | PSR-4 check and literal route count for BookStack. | `verify_newlangs.py php TREE BUNDLE` |
| `source-verification/lobsters-ks01-graph-delta.json` | Module dependencies of the October Lobsters bundle against the current one. | `lobsters_delta.py OCTOBER_BUNDLE CURRENT_BUNDLE` (the October bundle is in this repository's history; see the script) |

The verification files depend on the analyzed source tree and, for three of them, on the current bundle:
regenerate them whenever the analyzer changes, before running `build_demos.py`.

## Refresh procedure

1. Fetch each pinned commit of `pins.tsv` into its own directory (no `.git` needed).
2. Build the backend image from the commit being released, with `GIT_SHA` set to that commit.
3. `analyze.sh IMAGE TREE NAME RUNS/NAME` for each demo (on Windows / Docker Desktop: `dev/overhaul/run_demos.py IMAGE TREES RUNS`, which
   gives each run a NAMED VOLUME as scratch, as the worker's /tmp is; a bind mount of a Windows folder made the same gson analysis 25 times
   slower, 835 s against 34 s, with unchanged results; trees from `dev/overhaul/fetch_repos.py OUT --pins pins.tsv`, which fetches them
   through the dependency-fetch sandbox). For `pviz`, the tree is `backend/` and `frontend/`
   of this repository without env files, `frontend/public/` and `frontend/content/`.
4. `slice_plans.py RUNS NAME...`, then `slices.sh IMAGE RUNS NAME...` (not for `pviz`).
5. Regenerate the four source-verification files (table above).
6. `python3 -I -X utf8 build_demos.py REPO_ROOT RUNS OUT_DIR`. It stops if a statement on a page no longer matches the
   data; fix the statement in `narratives.py` (and its guard in `extras.py`), never the number.
7. The download zips are ignored by the root `*.zip` rule: `git add -f frontend/public/demos/2026-11/*/*.zip`.
