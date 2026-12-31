# PViz remediation plan

> **Frozen record.** Work on PViz was paused on 2026-12-05; the current state and the open items are in
> [`../STATUS.md`](../STATUS.md). This file was `REMEDIATION_PLAN.md` at the root of the repository until that
> day, and code comments that name "REMEDIATION_PLAN" mean this file. Paths in it are as they were when each
> entry was written.

Source: the structural assessment of 2026-11-11 (code reading by five reviewers; six findings re-confirmed
by hand). Each item names the files, the change, and how it is proved. Status: `[x]` done and verified,
`[~]` done but not yet run in the image, `[ ]` open.

## Ground rules

- **Engine changes are fork patches.** One numbered patch per change in `dev/engine_fork/patches/`, a row in
  `dev/engine_fork/README.md`, a test in `tests/engine/`, its own commit. On a host without the reference
  backend, record the patch with `python3 -I dev/engine_fork/new_patch.py NNNN-name --orig DIR` (it proves
  the patch reproduces the edit, updates `SYNC_MANIFEST.json`, and runs `check`).
- **Every engine patch changes the engine version** (the manifest digest), so the engine golden and any
  cached slices keyed on it are expected to move.
- **Output changes need owner approval** (fork README rule 3). Items marked *output change* alter bundles for
  inputs that were previously wrong or lost; items marked *disclosure* only add health records.
- **Gate for every phase:** `sync_reference_engine.py check --reference /nonexistent` passes, the engine suite
  and backend suite pass in the image, and bundles for the pinned corpus (Phase 1) are diffed and explained.
- Run Python against the engine with `PYTHONDONTWRITEBYTECODE=1`; a `__pycache__` under `backend/pviz_engine`
  fails `check`.

## Environment prerequisites

| Need | Why | State |
|---|---|---|
| Real git clone | history, one commit per patch, rollback | done: branch `remediation/phase0-silent-loss` |
| Docker daemon | engine suite, backend suite, helper builds (Go, Rust, JVM, Ruby, .NET, PHP) | running; image `pviz-local/backend:phase0`. On Windows, build and test from an LF export of the tree and call `docker` directly (the runner scripts' paths do not translate under Git Bash) |
| Network for pinned OSS clones | Phase 1 corpus | not yet needed |

## Phase 0 - stop silent loss

| # | Item | Files | Change | Proof | Status |
|---|---|---|---|---|---|
| 0.1 | tsconfig with comments is discarded | `analyzer/ts/tsconfig_paths.py` | patch 0114: string-aware comment and trailing-comma stripping, BOM accepted (*output change*: alias imports resolve where the tsconfig was dropped) | local: plain, commented, BOM, `"src/**/*"`, escaped-quote and broken inputs; `check` PASS | `[x]` test and README row added; engine suite green in the image |
| 0.2 | Python discovery excludes by absolute path | `analyzer/fs.py` | patch 0115: test only path parts below the scan root (*output change* only for checkouts under `build/`, `dist/`, `env/`, `venv/`) | local: repo under `.../build/job1/repo` yields its files, in-repo `build/`, `venv/`, `dist/`, `node_modules/` still excluded; `check` PASS | `[x]` test and README row added; the classic stage's folder index uses this walker (`folder_index.py::_iter_python_files`); engine suite green in the image |
| 0.3 | Slicer and START_HERE subprocesses inherit service credentials | `services/child_env.py` (new leaf), `services/analyzer_process.py`, `services/slice_runner.py`, `services/start_here.py` | `child_env` moved to a stdlib-only module and passed as `env=` to both subprocesses | `tests/backend/test_p3_worker_paths.py::test_slice_command_gets_no_service_credentials` (written) | `[x]` backend suite green in the image |
| 0.4 | Ruby: any `.require(...)` / `.load(...)` is an import | `tools/rubyextract/lib/pviz_ruby_extract/require_extractor.rb` | patch 0116: a file load only without a receiver or on `Kernel`, and not with a symbol argument (*output change*: false import edges removed) | reproduced on the engine first (`params.require(:user)` -> import of `app/models/user.rb` at confidence 1.0); `tests/engine/test_p0_wrong_edges.py` | `[x]` engine suite green in the image |
| 0.5 | Python module-id collision drops the second file | `analyzer_store/folder_index.py`, `analyzer/python_import_roots.py`, `core/build_pipeline/pipeline.py` | patch 0118: the file is kept under its repository-root module id; a name under several import roots resolves by the importer's own root; `python_module_ids` degradation (low) (*output change*) | reproduced on the engine first (`services/utils.py` absent, `services/worker.py` linked to `backend/utils.py`); `tests/engine/test_p0_python_module_ids.py` | `[x]` engine and backend suites green in the image |
| 0.6 | Unparseable Python file is not reported | `analyzer_store/{folder_index,nodefacts,call_graph_python}.py`, `core/build_pipeline/pipeline.py`, `core/language_engine_status.py` | patch 0117: `error` in folder index and node; `python_coverage` degradation with counts; call-graph `files_failed`; the 0106 EXTERNAL relabel is off while a file failed. Owner decision 2026-11-11: Python follows the other languages' rule (job fails above 2% failed files in a material language) | `tests/engine/test_p0_python_coverage.py` (5 of 7 fail on the pre-patch image). Correction to the assessment: the node already said `warn`; the folder index said `ok` | `[x]` engine and backend suites green in the image |
| 0.7 | Classic-build failure aborts with no record; framework-stage and Python call-graph failures are log-only | `core/stage_failures.py` (new), `analyzer/framework/stage.py`, `analyzer_store/integration.py`, `core/build_pipeline/pipeline.py` | patch 0119: log-only stage failures are recorded and become degradations; a classic-stage failure is Python's hard failure and the other languages are kept (*disclosure*; a mixed-language repository with a failed Python stage now yields a bundle instead of a failed build) | `tests/engine/test_p0_stage_failures.py` (fault injection) | `[x]` engine and backend suites green in the image |
| 0.8 | Java files read with syntax recovery or by the regex fallback count as parsed | `analyzer/java/java_parse/engine.py`, `analyzer/java/java_run.py`, `core/build_pipeline/buckets.py`, `core/language_engine_status.py` | patch 0120: syntax-recovered files are disclosed at full fidelity (`files_with_warnings`, as for TS/JS); regex-fallback files are a partial extraction (`java_coverage`, fidelity reduced) (*disclosure*) | probe: a file with a syntax error was a `warn` node in a `complete` run; `tests/engine/test_p0_java_coverage.py` | `[x]` engine and backend suites green in the image |
| 0.9 | Stray root files | `version 3.9.txt` (legacy compose file with a default database password, ports open on all interfaces), `count_files.py`, `split_json.py`, `containerization roadmap.docx` and its `~$` lock file | removed (unreferenced; all in history since the initial commit) | `git grep` finds no reference | `[x]` |
| 0.9b | `frontend/env.local` is tracked | `frontend/env.{local,development,production,example}` | none. Correction to the assessment: the four files are un-dotted templates that hold only the public API base URL; Next.js loads `.env*` (ignored), not these | read | `[x]` no change needed |
| 0.10 | Stale docs | `backend/pviz_engine/README.md` ("vendored unchanged", 5 helpers) | describe the fork and the 7 helpers; point to `new_patch.py` | review | `[x]` |

Exit: **met 2026-11-11.** All rows `[x]`; fork README rows for 0114-0120; engine at `fork-local-115`. The engine golden did not need regenerating (no fixture output changed). On the final image: engine suite 251 passed, backend suite 757 passed / 1 skipped (opt-in), S0 suite 112 passed, edge suite 34 checks passed, grammar / engine / slicer start-up fault suites PASS, `compileall`, `queue_isolation`, `backend_fixes` PASS.

## Phase 1 - measure accuracy (before any resolution work)

1. `tests/accuracy/corpus.json`: one pinned mid-size repository per language (click, express, zod, gson, okio,
   cobra, ripgrep, sinatra, serilog, monolog) `[x]`. Sheets: `tests/accuracy/sheets/<name>.jsonl`, 50 units per
   (language, status) stratum, labelled against the source by the rules in `tests/accuracy/README.md`.
   All ten sampled and labelled `[x]` (AI labellers; provisional).
2. `tests/accuracy/accuracy.py` (`sample`, `merge`, `score`): precision of resolved edges with a 95% interval,
   EXTERNAL correctness, internal share of UNRESOLVED / AMBIGUOUS, recall estimate; own unit tests `[x]`.
   Shelved by the owner (2026-11-12): the human check. An AI-labelled sheet is a provisional baseline (README, "Status of the numbers"); a published
   claim needs a human labeller or a human audit of a subset.
3. ~~`meta.language_analysis[*].resolution`~~ Already in every bundle: `call_graph.summary.by_language` has
   `call_sites_total`, `RESOLVED_INTERNAL`, `UNRESOLVED`, `AMBIGUOUS`, `EXTERNAL` per language (the assessment missed
   it). No engine change; the scorer reads it. `[x]`
4. Edge-identity goldens for the two fixtures: `tests/engine/test_edge_goldens.py` + `tests/engine/golden/edges.json`
   (every file edge and every resolved call edge; stable under two hash seeds) `[x]`. Fixture repo for C# and PHP `[x]` (engine 546, backend 757 passed): `tests/engine/fixtures/structural-mini`
   (12 files, 31 file edges, 19 resolved call edges, each call edge checked against the source by hand); it runs
   through the whole contract suite (health, counts, languages, artifacts, START_HERE, the 25 public slices).
5. Nightly job `[x]` (run locally; not yet observed on a GitHub runner, which needs the branch on `main`): `.github/workflows/accuracy-corpus.yml`.
   It builds the image,
   analyzes the pinned corpus twice per repository and fails when the two result digests differ (determinism),
   when a digest differs from the accepted `tests/accuracy/baseline_digests.json` (an unexplained change), when a
   language resolves fewer call sites than `baseline_totals.json`, or when an analysis is not `complete`.
   `tests/accuracy/bundle_digest.py` (nodes, file edges, resolved call edges, totals; no timestamps or paths; own
   unit tests); `run_corpus.py --determinism --digests FILE --write-digests FILE`. Run locally on 2026-11-12 with
   the `fork-local-142` image: all ten repositories gave the same digest twice. An engine change that is meant to
   change results now also commits new digests.

Exit: a baseline accuracy table committed; CI gate on "no regression"; Phase 4 ordered by measured recall.

### Baseline (provisional: AI-labelled, see `tests/accuracy/README.md`)

| Repository | Language | Engine | Labelled | Precision of resolved edges (95% interval) | EXTERNAL correct | UNRESOLVED that are internal | AMBIGUOUS that are internal | Recall estimate |
|---|---|---|---|---|---|---|---|---|
| pallets/click 8abb77a | Python | `fork-local-115` | 200 | 100% (92.9-100) | 100% | 56% | 28% | 74% of recorded call sites |

All ten (engine `fork-local-115`, 25 units per stratum except click at 50; `python tests/accuracy/accuracy.py score tests/accuracy/sheets/*.jsonl`):

| Repository | Language | Labelled | Precision (95% interval) | EXTERNAL correct | Recall estimate |
|---|---|---|---|---|---|
| spf13/cobra | Go | 98 | 100% (86.7-100) | 100% | 99% |
| serilog/serilog | C# | 74 | 100% (86.7-100) | 100% | 93% |
| Seldaek/monolog | PHP | 74 | 88% (70.0-95.8) | 100% | 81% |
| colinhacks/zod | TypeScript | 98 | 100% (86.7-100) | 65% | 79% |
| pallets/click | Python | 200 | 100% (92.9-100) | 100% | 74% |
| BurntSushi/ripgrep | Rust | 99 | 100% (86.7-100) | 100% | 54% |
| sinatra/sinatra | Ruby | 100 | 100% (86.7-100) | 76% | 53% |
| square/okio | Kotlin | 100 | 96% (80.5-99.3) | 100% | 46% |
| google/gson | Java | 99 | 100% (86.7-100) | 100% | 44% |
| expressjs/express | JavaScript | 59 | 100% (70.1-100) | 100% | 5% |

After patches 0121-0125 (engine `fork-local-120`; all ten re-analyzed with `tests/accuracy/run_corpus.py`, labels
carried where the engine's answer was unchanged and the about 240 changed units labelled again; totals saved as
`tests/accuracy/baseline_totals.json` for `run_corpus.py --baseline`):

| Repository | Language | Call sites recorded | Resolved, before -> after | Precision (95% interval) | EXTERNAL correct | Recall estimate, before -> after |
|---|---|---|---|---|---|---|
| spf13/cobra | Go | 4,408 | 2,201 -> 2,201 | 100% (86.7-100) | 100% | 99% -> 99% |
| serilog/serilog | C# | 5,288 | 2,887 -> 2,887 | 100% (86.7-100) | 100% | 93% -> 92% |
| Seldaek/monolog | PHP | 8,481 | 3,354 -> 3,354 (84 retargeted) | 88% -> 100% (86.7-100) | 100% | 81% -> 92% |
| pallets/click | Python | 7,124 | 2,922 -> 3,390 | 100% (92.9-100) | 100% | 74% -> 87% |
| square/okio | Kotlin | 20,238 | 5,322 -> 7,953 | 96% -> 100% (86.7-100) | 100% | 46% -> 71% |
| google/gson | Java | 19,995 | 3,552 -> 5,508 | 100% (86.7-100) | 100% | 44% -> 66% |
| BurntSushi/ripgrep | Rust | 13,431 | 3,878 -> 3,903 | 100% (86.7-100) | 100% | 54% -> 55% |
| sinatra/sinatra | Ruby | 2,766 | 620 -> 620 | 100% (86.7-100) | 76% | 53% -> 53% |
| colinhacks/zod | TypeScript | 7,121 -> 53,620 | 2,781 -> 14,358 | 100% (86.7-100) | 65% -> 100% | 79% -> 48% (over 7.5x the sites) |
| expressjs/express | JavaScript | 630 -> 11,832 | 11 -> 304 | 100% (86.7-100) | 100% -> 96% | 5% -> 10% (over 19x the sites) |

For zod and express the before and after recall are not comparable: the earlier figures were over the few call
sites the engine recorded. Precision now counts a declared dispatch target as correct (owner decision above).

After patches 0126-0133 (engine `fork-local-128`; all ten re-analyzed, every run `complete`, no language lost resolved
calls; 163 changed units labelled again by three independent AI labellers; `baseline_totals.json` updated):

| Repository | Language | Call sites recorded | Resolved, `fork-local-120` -> `fork-local-128` | Precision (95% interval) | EXTERNAL correct | Recall estimate, before -> after | Patches |
|---|---|---|---|---|---|---|---|
| spf13/cobra | Go | 4,408 | 2,201 -> 2,201 | 100% (86.7-100) | 100% | 99% -> 99% | |
| serilog/serilog | C# | 5,288 | 2,887 -> 2,887 | 100% (86.7-100) | 100% | 92% -> 92% | |
| Seldaek/monolog | PHP | 8,481 | 3,354 -> 3,354 | 100% (86.7-100) | 100% | 92% -> 92% | |
| pallets/click | Python | 7,124 | 3,390 -> 3,398 (UNRESOLVED 909 -> 542) | 100% (92.9-100) | 100% | 87% -> 88% | 0130 |
| google/gson | Java | 19,995 | 5,508 -> 6,477 | 100% (86.7-100) | 100% | 66% -> 78% | 0129 |
| BurntSushi/ripgrep | Rust | 13,431 | 3,903 -> 5,247 | 100% (86.7-100) | 100% | 55% -> 77% | 0127, 0133 |
| square/okio | Kotlin | 20,238 | 7,953 -> 7,953 (9,145 with patch 0134, after this table) | 100% (86.7-100) | 100% | 71% -> 71% | (0134 not in this run) |
| sinatra/sinatra | Ruby | 2,766 | 620 -> 620 (990 EXTERNAL -> UNRESOLVED) | 100% (86.7-100) | 76% -> 100% (1 of 22 unknowable) | 53% -> 65% | 0126 |
| colinhacks/zod | TypeScript | 53,620 | 14,358 -> 16,627 | 100% (86.7-100) | 100% | 48% -> 60% | 0131, 0132 |
| expressjs/express | JavaScript | 11,832 | 304 -> 982 | 100% (86.7-100) | 96% -> 100% | 10% -> 36% | 0128 |

sinatra's recall estimate rose without new edges: the calls patch 0126 moved from EXTERNAL to UNRESOLVED are mostly
external, so the estimated number of internal call sites fell. Labellers' caveats worth knowing: Rust `#[derive(Clone)]`
calls were labelled external (no written symbol); zod's `schema.parse(..)` truths are interface members
(`ZodType.parse`), whose run-time body is an object-literal entry the engine has no symbol for.

After patches 0134-0136 (engine `fork-local-131`; all ten re-analyzed, every run `complete`; only okio's sample changed:
38 units labelled again by an independent AI labeller; `baseline_totals.json` updated). The other eight are unchanged
from the table above.

| Repository | Language | Call sites recorded | Resolved, `fork-local-128` -> `fork-local-131` | Precision (95% interval) | EXTERNAL correct | Recall estimate, before -> after | Patches |
|---|---|---|---|---|---|---|---|
| square/okio | Kotlin | 20,238 | 7,953 -> 10,527 (AMBIGUOUS 840 -> 375, UNRESOLVED 2,966 -> 857) | 100% (86.7-100) | 100% | 71% -> 92% | 0134, 0135 |
| colinhacks/zod | TypeScript | 53,620 | 16,627 -> 17,734 | 100% (86.7-100) | 100% | 60% -> 62% | 0136 |

zod's sample did not draw any of the 1,107 call sites patch 0136 resolved, so its closure edges have no label check
yet (patch 0137, after this table, adds 112 more resolved sites). Labeller's caveat for okio: members an `actual`
class declares that its `expect` class does not (`SegmentedByteString.toByteArray`, `Buffer.hashCode`) have no
`expect` declaration to cite; the truth is the platform declaration visible from the caller's source set.

After patches 0137-0142 (engine `fork-local-137`; click, express and zod re-analyzed, every run `complete`; the other
seven have no Python or TS/JS call sites and are unchanged; 71 changed units labelled again by two independent AI
labellers; `baseline_totals.json` updated).

| Repository | Language | Call sites recorded | Resolved, `fork-local-131` -> `fork-local-137` | Precision (95% interval) | EXTERNAL correct | Recall estimate, before -> after | Patches |
|---|---|---|---|---|---|---|---|
| colinhacks/zod | TypeScript | 53,620 | 17,734 -> 24,551 (UNRESOLVED 21,629 -> 6,493, EXTERNAL 13,797 -> 22,156) | 100% (86.7-100) | 100% | 62% -> 91% | 0137, 0139, 0141, 0142 |
| expressjs/express | JavaScript | 11,832 | 982 -> 1,035 (UNRESOLVED 8,887 -> 7,511, EXTERNAL 1,963 -> 3,286) | 100% (86.7-100) | 100% | 36% -> 46% (75 units) | 0138, 0139 |
| pallets/click | Python | 7,124 | 3,398 -> 3,398 (AMBIGUOUS 896 -> 769, EXTERNAL 2,288 -> 2,415) | 100% (92.9-100) | 100% | 88% -> 88% | 0140 |

All nine sampled zod edges that patches 0141 / 0142 produced were labelled `correct` (the labeller rebuilt the
`<object#N>` numbering independently and it matched every target). express's estimate moved because its unresolved
population shrank (supertest calls are now EXTERNAL), not because of new edges. Labellers' caveats: (a) much of zod v4
outside `ZodType` / `ZodString` / `ZodNumber` / `ZodObject` assigns arrows per instance inside the constant's init
callback (`inst.min = (..) => inst.check(..)` for `ZodSet`, `ZodMap`, `ZodPromise`, all of mini); those functions have
no symbol, the labels name the interface member (`schemas.ts#ZodSet.min`) and count as missed edges (9 of the 10
AMBIGUOUS units sampled); (b) a callback a third-party framework supplies (`next`, `done`) was labelled `dynamic`,
`external` is defensible; (c) a receiver declared `any` but initialised by a repository factory was labelled by its
initialiser.

After patches 0143-0147 (engine `fork-local-142`; express, zod, gson, okio and ripgrep re-analyzed, every run
`complete`; the other five have no TS/JS, Java or Rust call sites; 47 changed units labelled again by two independent
AI labellers; `baseline_totals.json` updated).

| Repository | Language | Call sites recorded | Resolved, `fork-local-137` -> `fork-local-142` | Precision (95% interval) | EXTERNAL correct | Recall estimate, before -> after | Patches |
|---|---|---|---|---|---|---|---|
| expressjs/express | JavaScript | 11,832 | 1,035 -> 1,791 (UNRESOLVED 7,511 -> 4,627, EXTERNAL 3,286 -> 5,414) | 100% (86.7-100) | 100% | 46% -> 62% (75 units) | 0144, 0145 |
| colinhacks/zod | TypeScript | 53,620 | 24,551 -> 25,352 | 100% (86.7-100) | 100% | 91% -> 92% | 0143 |
| google/gson | Java | 19,995 | 6,477 -> 6,868 (AMBIGUOUS 761 -> 370) | 100% (86.7-100) | 100% | 78% -> 83% | 0146 |
| BurntSushi/ripgrep | Rust | 13,431 | 5,247 -> 5,494 | 100% (86.7-100) | 100% | 77% -> 83% (85 units) | 0147 |

okio (471 Java call sites) did not change. All nine sampled express edges of patch 0145 and both sampled gson edges of
patch 0146 were labelled `correct`. Labellers' caveats: (a) `res.send(..)` inside an inline `app.get` handler was
labelled internal (`lib/response.js#send`) because the handler is registered on an `express()` app; a stricter reading
makes it `dynamic` (an untyped callback parameter); (b) a Rust enum tuple-variant constructor (`Mode::Search(..)`) was
labelled internal with the enum as target: the conventions do not say whether it is a call; (c) for a receiver
declared as a subtype that overrides the method, the label names the subtype.

What the second round shows is still missed, by size:
- Java: overloads on a typed receiver (`gson.fromJson(String, Class)`): 16 of 16 sampled AMBIGUOUS are internal, and the
  argument types select one overload. Needs argument types from the JavaParser solver.
- Kotlin: 19 of 19 sampled AMBIGUOUS are internal (overloads and members on declared receivers the patch does not reach).
- TS/JS: methods attached at run time: zod's `$constructor` member tables (`X.init`, `.parse`, `.safeParse`), Express
  prototype methods (`res.send`), and the `require`d module itself (`express()`): finding M11.
- Rust: receiver typing (builder chains, workspace-crate imports, struct fields, typed parameters): 72% of sampled
  UNRESOLVED are internal.
- Ruby: 24% of sampled EXTERNAL and 48% of UNRESOLVED are internal (not yet analysed by cause).
- C#: implicit constructors and local functions (80% of sampled UNRESOLVED; only 297 unresolved sites in all).

Further measured findings for Phase 4 (see the sheets' `reason` and `verdict` columns):
M4 PHP: a call on a concrete class resolves to the interface's declaration, not the trait that defines it (3 of 25). Patch 0125: implementations are asked before interfaces; monolog 84 edges retargeted, the 3 sampled wrong edges fixed `[x]`.
M5 Java: a typed receiver whose method a subclass overrides, and overloads, stay AMBIGUOUS (23 of 25 are internal). Patch 0124 (declared target) and patch 0129 (overloads selected by declared-variable and class-literal arguments): gson resolved 3,552 -> 5,508 -> 6,477, AMBIGUOUS 3,684 -> 761 `[x]` (engine 308, backend 757 passed).
M6 Rust: `self.x()` in a trait default method is AMBIGUOUS (20 of 25); typed receivers UNRESOLVED (16 of 25). Patch 0127: `use` re-exports are followed (the cause of most of the typed-receiver misses); ripgrep resolved 3,903 -> 4,873 `[x]`. Patch 0133: the return type of a fn of an inline module is read in that module's scope (`let td = tmpdir(); td.path()` in `mod tests`); ripgrep resolved 4,873 -> 5,247 `[x]` (engine 347, backend 757 passed). The 3,015 sites left are fragmented (measured by how the receiver is bound: call results 489, `self.a.b` field paths 337, match / `if let` patterns 281, locals bound to a method result 232, loop variables 123, closure parameters 120, struct literals 20; many are std types). Still open: locals bound to a struct literal or `Default::default()`, fields of other structs, `dyn` / generic fields.
M7 Kotlin: declared-type receivers stay AMBIGUOUS (25 of 25 internal); UNRESOLVED 21 of 25 internal. Patch 0134: member extensions (companion-object extensions reached by an explicit import) are in the callable index for the compiler evidence to name; okio resolved 7,953 -> 9,145 `[x]` (engine 355, backend 757 passed; the 8 sampled units it reaches match their labels). Patch 0135: expect / actual overloads find their `expect` counterpart (typed key in the helper) and an extension on an expect / actual class is trusted when no version of the class has a member of that name; okio resolved 9,145 -> 10,527, 2 wrong edges retargeted `[x]` (engine 360, backend 757 passed). Still open (okio, after 0135): unknown receivers 397, complex receivers 258, unqualified calls 118, typed-receiver overloads the compiler itself reports ambiguous 105.
M8 TS: imports of the monorepo's own package are EXTERNAL (zod: 8 of 23) - patch 0123: zod resolved 6,418 -> 14,358, EXTERNAL 24,742 -> 13,790 `[x]`. M9 Ruby: 6 of 25 EXTERNAL are internal. Patch 0126: EXTERNAL on an unknown receiver needs the name to be declared nowhere in the repository; sinatra 990 of 1,573 such calls become UNRESOLVED, 5 of the 6 wrong answers fixed `[x]`.
M10 C#: constructions of classes without a declared constructor and local functions are UNRESOLVED.
M12 Python: `python_attribute_call_complex_receiver` is the largest UNRESOLVED reason in click (755 sites); 495 are `x.attr.method(..)` and most are chains rooted at an external module (`pytest.mark.parametrize` 229, `os.path.join`, `os.environ.get`), few are typed fields. Patch 0130: external-module chains are EXTERNAL, `self.field.method()` resolves through the field's declared type, an overridden method on an annotated receiver is an edge to the declared target; click UNRESOLVED 909 -> 542, +8 edges `[x]` (engine 324, backend 757 passed). Still open: chains through a call result (`result.output.splitlines()`), fields assigned from a constructor call without an annotation.
M13 TS (zod, the largest remaining gap: about 12,000 internal call sites unresolved). `ts_js_imported_target_not_found` 3,623 sites, all internal, four causes: (a) default / named import of a namespace alias, about 750; (b) `const stringType = ZodString.create; export { stringType as string }`, about 1,350; (c) `export const parse = core._parse(Err)` (a closure made by an internal function), about 1,180; (d) members of a TS `namespace util { .. }`, about 240. `ts_js_complex_receiver_expression` 14,774 sites: about 8,000 are test matchers (`expect(x).toBe(..)`) that stay UNRESOLVED instead of EXTERNAL because 14 files create properties under computed names and that switches the declared-nowhere rule (patch 0108) off for the whole repository (the same repository-wide switch is why click's `monkeypatch.setattr(..)` stays AMBIGUOUS: 8 `__getattr__` hooks); the internal ones are namespace paths (`z.core.util.f()`) and fluent chains on call results (`z.string().min(1)`), which need return types. Patch 0131: (a) and namespace paths; zod resolved 14,358 -> 15,295 `[x]` (engine 334, backend 757 passed). Patch 0132: (b), exported const aliases of functions and static members; zod resolved 15,295 -> 16,627 `[x]` (engine 344, backend 757 passed). Patch 0136: (c), a call of `const f = factory(..)` whose factory returns a function it creates is an edge to the factory; zod resolved 16,627 -> 17,734 `[x]` (engine 370, backend 757 passed). Patch 0137: a function value under a cast or parentheses is a declaration (`validate`), and a factory's named closure (`_parse.fn`) is the edge target; zod resolved 17,734 -> 17,846 `[x]` (engine 371, backend 757 passed). Open: (d) members of a TS `namespace` (they have no symbols at all), a narrower dynamic-names switch, return-type chains. Not edges by nature (the labels count them as internal, the engine has no symbol to point at): C# implicit constructors (M10, 121 sites in serilog), Python calls of function-local classes and nested functions (106 sites in click). Also seen: `.mts` / `.cts` files have no parser route.
M14 JS (express, recall estimate 36%): the library is written as functions stored on objects (`res.send = function send() {..}`, `app.use = function use() {..}`). Patch 0138: `this.n(..)` inside such a function resolves to the named function the file stores as `X.n`; express resolved 982 -> 1,035, 36 new edges inside `lib/` `[x]` (engine 380, backend 757 passed; the one sampled unit it reaches matches its label). Still open and the bulk of express: calls on a parameter or local (`res.send(..)` 240, `app.use(..)` 573, `app.get(..)` 190 in tests and examples), where the receiver is the object `express()` returns or the `req` / `res` a callback receives: it needs the value `createApplication` returns (an object built with `mixin(app, proto)`) and callback parameter types, not a naming rule. Patch 0144: an unqualified call of a name nothing in the repository binds (`describe`, `it`, `require`) is an EXTERNAL runtime / test-runner global; express UNRESOLVED 7,511 -> 5,383, no edge changed `[x]` (engine 461, backend 757 passed). Patch 0145: a `var` / `let` the file never writes again is typed like a `const`, and a factory that copies module objects onto the object it returns (`mixin(app, proto)`) gives that object their named functions, so `var app = express(); app.use(..)` is an edge to `lib/application.js#use`; express resolved 1,035 -> 1,791, 131 new edges, none removed `[x]` (engine 480, backend 757 passed). Still open in express: `app.get / post / ..` (created from `http.METHODS` under computed names, anonymous: no symbol), `req` / `res` inside handlers (callback parameters the router fills), `this.app`, supertest chains whose method name express also declares.
M15 TS/JS and Python, the repository-wide dynamic-names switch (owner decision 2026-11-12: narrow it). The switch stays for receivers that may be repository objects; it no longer covers a receiver that provably comes from a library. Patch 0139 (TS/JS): a method on what an imported library function returned (`expect(x).not.toBe(y)`, `request(app).get('/').expect(200)`) whose name the repository's readable declarations do not carry is EXTERNAL; zod UNRESOLVED 21,629 -> 13,270, express 8,834 -> 7,511, no edge changed `[x]` (engine 394, backend 757 passed). Not narrowed (would be a guess): calls on a plain name or parameter (`arr.push(..)`, `app.post(..)`) in a repository with dynamic definitions; express really does create `app.get / post / ..` from `http.METHODS`. Patch 0140 (Python): a call on a parameter pytest fills with one of its own fixtures (`monkeypatch.setattr(..)`, `capfd.readouterr()`) is EXTERNAL; click AMBIGUOUS 896 -> 769, no edge changed `[x]` (engine 403, backend 757 passed). Seen while measuring: click's `click.types.convert_type(..)` (a call through an internal module attribute path) is UNRESOLVED `python_attribute_call_complex_receiver`.
M16 TS, return-type chains (owner instruction 2026-11-12). Patch 0141: a receiver that is a call result (`make().with(1).run()`, `const q = make(); q.run()`) is typed by the DECLARED return type of the called function and of every method in the chain, then dispatched like a parameter declared with that type; zod resolved 17,846 -> 19,118 (379 new edges, none removed), UNRESOLVED 13,270 -> 6,581 `[x]` (engine 425, backend 757 passed). 5,417 of the typed calls end at zod v4's schema interfaces (`ZodString`, `ZodType`), which no class implements: the methods live in an object literal passed to the same-named constant (`export const ZodType = core.$constructor("ZodType", init, { parse: function _parse() {..}, check() {..} })`); they are AMBIGUOUS interface dispatch until that link exists. Patch 0142: a module constant beside the same-named interface is its companion, and the function its object literal stores under the member name is the declared target; zod resolved 19,118 -> 24,551, AMBIGUOUS 5,765 -> 420, 1,198 new edges, none removed `[x]` (engine 438, backend 757 passed). Patch 0143: the return type is also read from agreeing overload signatures, from bodies whose every return constructs one class (the producer table) or returns `this` / `this.m(..)`, and a chain may start at a namespace path (`z.coerce.boolean()`); zod resolved 24,551 -> 25,352, 49 new edges, none removed `[x]` (engine 452, backend 757 passed). Still open in zod: functions assigned per instance inside a constant's init callback (`inst.min = (..) => ..`: `ZodSet`, `ZodMap`, all of mini; no symbol), `core.$ZodType.init(inst, def)` (248 sites, a member of the value `$constructor` returns), calls on untyped parameters and on property reads (`schema.shape.a.parse(..)`).
M17 Java overloads, second pass (gson, recall estimate 78%; 23 of its 29 sampled misses were AMBIGUOUS overloads on a typed receiver). Patch 0146: three JDK facts for the existing selection (a JDK type is never a subtype of a repository type; complete supertypes of `reflect.Type`, `Reader`, `Writer`, ..; `Appendable` and other `java.lang` names in parameter types); gson resolved 6,477 -> 6,868, AMBIGUOUS 761 -> 370, 308 new edges, none removed `[x]` (engine 489, backend 757 passed). Still open: an argument that is a method call or field access has no type (146 sites; needs return types in the helper), third-party argument types.
M18 Rust local receivers, second pass (ripgrep, recall estimate 77%; 13 of its 16 sampled misses were `rust_method_call_unknown_receiver_type`). Of 1,766 unresolved calls on a plain name, about 400 were locals bound to a repository type that the helper dropped. Patch 0147: statement-level chains, clones and borrows, struct literals, written `let` types, loop / match bodies, derived `Default`, locals bound to a call chain; ripgrep resolved 5,247 -> 5,494, 173 new edges, none removed `[x]` (engine 505, backend 757 passed). Still open: field paths (`self.a.b.m()`, `work.dent.depth()`), match-arm and closure bindings, tuple results (`let (a, err) = ig.add_parents(..)`), cross-crate paths through re-exports (`grep::printer::X`), trait defaults on `self` inside an impl of the trait.

Recall is over the call sites the engine records. Where the engine does not record a call at all (finding M1),
the true recall is lower and this method cannot see it; a source-level call count beside `call_sites_total`
is needed to bound that.

## Phase 2 - contain untrusted input (parallel with Phase 1)

1. Analyzer isolation `[x]` (engine 546, backend 831 passed; sandbox probe passed). Owner decision (2026-11-12): one container per analysis, with a
   separate launcher so the worker never holds the Docker socket. Finding that settled it: the in-process child's
   environment was scrubbed, but it ran as the worker's user in the worker's container, so it could read the
   worker's secrets from `/proc/<pid>/environ` (shown in the hardened container) and reach every service.
   `services/sandbox_launcher.py` (the `analyzer_launcher` service: Docker socket, no network, no credentials,
   read-only root; a request names a job and its scratch directories, never an image, command, mount or flag; it
   enforces the deadline and removes what is left behind), `services/analyzer_sandbox.py` (the worker's side, same
   contract and error kinds as the in-process child; start-up guard, no fallback), `services/sandbox_probe.py` (the
   in-sandbox self-test). The sandbox: backend image, no network, read-only root, no capability, own pid namespace,
   own memory / pid limits, only the job's clone and work directory mounted (volume sub-paths; the whole scratch
   volume on Docker Engine < 26). Off by default: `deploy/docker-compose.sandbox.yml` via `PVIZ_COMPOSE_FILES`;
   `deploy.sh` starts the launcher before the worker and removes it on a release without the overlay.
   Evidence (2026-11-12, `dev/phase2/sandbox_probe.sh`, production compose file, real containers): the self-test
   holds in a sandbox and FAILS in the worker (negative control: credentials in the environment, database / queue /
   storage reachable); a sandboxed analysis equals the in-process one (1.3 s for the small fixture, including
   container start); cancel kills and removes the sandbox; a sandbox past its deadline is removed with no worker
   asking; an analysis in a 64 MiB sandbox is reported `oom_killed`; eight malformed or hostile requests refused; a
   request carrying image / command / mount / privilege keys got the launcher's own settings (inspected). Also in CI.
   Files: `deploy/docker-compose.sandbox.yml`, `backend/services/sandbox_*.py`, `backend/services/analyzer_sandbox.py`.
2. Compose hardening that needs no redesign: `read_only`, `cap_drop: [ALL]`, `no-new-privileges`, `pids_limit`,
   healthchecks for `worker`, `worker_slice`, `reconciler`; a `frontend.env` instead of `prod.env`.
   `[x]` (engine 546, backend 768 passed). In `deploy/docker-compose.yml` for every service: `cap_drop: [ALL]` (Caddy keeps
   `NET_BIND_SERVICE`), `no-new-privileges`, pid limits; health checks for `worker`, `worker_slice`, `reconciler`
   (`services/process_health.py`: an RQ worker of the container is registered on its queue; the reconciler finished a
   pass within three intervals). Behind the release manifest, off by default (owner, 2026-11-12): read-only roots as
   the overlay `deploy/docker-compose.readonly.yml` (`PVIZ_COMPOSE_FILES`), and `PVIZ_FRONTEND_ENV_FILE`. Finding: a
   read-only worker needs DISK scratch (a tmpfs clone counts against its 1,792 MiB memory limit), so the overlay
   mounts a volume at `/tmp` for the two workers. Evidence (2026-11-12): engine suite 546 passed and okio / gson /
   serilog gave the accepted digests in a read-only, capability-less, pid-limited container (peak 49 pids);
   `dev/phase2/hardening_probe.sh` booted the production compose file in both shapes with throwaway dependencies:
   migrate ran, api / worker / worker_slice / reconciler healthy, writes outside `/tmp` refused; stock Caddy served
   80 / 443 and wrote its log with `NET_BIND_SERVICE` only. `dev/ci/compose_hardening_check.sh` is a CI gate
   (`deploy-config`). Owner actions before switching the optional parts on: `deploy/README.md` "Container hardening".
   Not verified here: Caddy against the live log directory, the frontend image under a read-only root.
3. Rate limiting: apply the edge model, then `PVIZ_RATE_LIMIT_CLIENT_IP=xff-last`, `PVIZ_RATE_LIMIT_ROUTE_KEYS=1`.
   `[x]` repository side (2026-11-12); the two production changes are the owner's deploys. The code and the edge
   rules already existed (P2a); what was missing was a safe switch. `deploy/ops/rate_limit_edge_guard.sh` runs in
   `deploy.sh`'s pre-flight and refuses `xff-last` while the deployed Caddyfile does not replace `X-Forwarded-For`
   (every visitor would be counted under a shared Cloudflare address); the reverse order is safe, so the runbook is
   edge first, API setting second (`deploy/README.md` "Rate-limit identity"). Evidence: the isolated edge suite, 34
   checks passed on the current image; `dev/ci/rate_limit_edge_guard_test.sh`, 12 cases, in CI (`deploy-config`).
   Open (owner): the edge window (OPS-EDGE-1), then the manifest switch.
4. Lifecycle: expire slice outputs with their job (`services/reconciler.py`); requeue `WORKER_LOST` within
   `max_retries`; completion email links to the app, not a presigned URL.
   `[x]` (engine 546, backend 778 passed). (a) Retention deletes the stored outputs of every slice job made from a job whose artifacts
   expire (and sweeps outputs left by earlier expiries); the slice job keeps its row, loses its manifest and answers
   `errorCode: ARTIFACT_EXPIRED`. (b) `job_lifecycle.requeue_lost`: a running job whose worker was lost (lease
   expiry in the reconciler, a dead work-horse in the RQ main process) is queued for its next attempt while
   `retry_count < max_retries`, keeping its slot and reservation under a NEW generation, so the lost worker is fenced
   exactly as when the job was failed; without retries left it fails `WORKER_LOST` as before. Not retried: an OOM
   kill (`ANALYSIS_MEMORY_LIMIT`), a pending cancel, a job no worker ever took (`QUEUE_TIMEOUT`), slice jobs (they
   have no retry count). Consequence to know: a repository that reliably crashes the worker now runs
   `max_retries + 1` times (default 3) before it fails. (c) The completion e-mail links to the job's page
   (`PVIZ_APP_FRONT_URL/jobs/<id>`, sign-in required) and states the retention date; the worker no longer imports
   the presigned-URL function. `tests/backend/test_p2_lifecycle.py` (10 tests); the four earlier lost-worker tests
   now set `max_retries = 0` and keep their assertions.
5. CI: pip-audit, npm audit, image scan, secret-content scan; upgrade `fastapi` / `starlette`; drop unused
   `GitPython`, `bcrypt`; password hashing rounds explicit or argon2id with rehash on login.
   `[x]` Found by the first audit of the image: GitPython 3.1.40 (unused, 40+ advisories),
   starlette 0.41.3 (six), python-jose and ecdsa (advisories with no fixed release), pyasn1; frontend production
   packages: 7 (Next.js critical: a proxy bypass, where the frontend's auth check lives; sharp, postcss, ..).
   Done: fastapi 0.162.5 / starlette 1.10.0; PyJWT replaces python-jose (removes ecdsa, rsa, pyasn1); bcrypt and
   GitPython dropped; `constraints.txt` regenerated (every other pin unchanged) and equal to the built image;
   `npm audit fix` in the lockfile only (next 16.4.6, sharp 0.35.5; `package.json` unchanged; install, eslint, tsc
   and build pass). After: Python packages 0 advisories, frontend production packages 0. Password hashing: PBKDF2
   rounds explicit at 600,000 (passlib's default was 29,000), not lowerable in production; weaker hashes verify and
   are replaced at the next successful login; an unknown e-mail spends a verification too. CI gates
   (`dev/ci/supply_chain.sh`): pip-audit of the image (no accepted list), Trivy image scan against
   `dev/ci/image_scan_accepted.json` ("nothing new"), gitleaks over the whole history (`.gitleaks.toml`: four
   reviewed fixture paths), `npm audit --omit=dev --audit-level=high`. `tests/backend/test_p2_dependencies.py`.
   Accepted, with reasons, and moved to Phase 3 item 3: 31 fixable HIGH / CRITICAL image findings, all in build
   inputs: the Go standard library inside the goextract helper (builder golang:1.22; 26), Debian apt / zlib of the
   pinned base image (4), Guava in a JVM helper jar (1). Fixing them moves a toolchain or the base image and has to
   be validated against the engine goldens and the corpus digests. Not done: 8 moderate advisories in frontend DEV
   tooling (eslint; `npm audit fix --force` is a breaking upgrade); an image scan of the frontend image.

Exit: `tests/backend` cases for each; a probe job that tries to read the supervisor's environment and reach
the database fails.
Exit status (2026-11-12): items 1-4 have backend tests; the probe job is `services/sandbox_probe.py`, run by the
worker at every start in container mode and by `dev/phase2/sandbox_probe.sh` (also a CI step). It fails to read any
credential and to reach the database, queue or storage inside a sandbox, and succeeds at both in the worker.

## Phase 3 - own the engine

1. Decision needed: keep the patch series, or promote `backend/pviz_engine` to first-party source with
   history (archive the base tree and the series as a tag). Recommended: promote.
   `[x]` promoted (owner decision 2026-11-12). Tag `engine-fork-archive-0150` (pushed) holds the base tree
   record, patches 0001-0150 and the tools that verified them. In the tree: the engine files are edited
   directly; `dev/engine/engine_manifest.py update|check` keeps `SYNC_MANIFEST.json` (still the engine version,
   now with a `provenance` record instead of the patch list; schema `pviz.engine_manifest/2`); CI runs `check`
   and the tool's tests; `dev/engine_fork/patches`, `new_patch.py` and `sync_reference_engine.py` are deleted;
   `dev/engine_fork/README.md` is the frozen rationale table. Rules that stay (`backend/pviz_engine/README.md`):
   one engine change per commit, with its reason, a test in `tests/engine`, and no output change unless stated.
   The engine version changed once at the cut-over (manifest format); no engine file changed: the corpus
   digests are identical.
2. Recover the reference test suite from `pviz-phase1/reference:full` if it is there; run it in CI.
   `[x]` closed, not pursued (owner, 2026-11-12). The image is not on the host this work runs on (no
   `pviz-phase1/*` image, no image `9a21c4ce085d`; it was recorded on another host, 2026-10-29) and may still
   exist on a VM on the owner's other system. Nothing confirmed it held engine tests, the base tree itself is in
   this repository, and item 1 (promotion) removes the other use of the reference copy. The engine's tests are
   `tests/engine`.
3. CI: `sync check`, helper unit tests (`cargo test`, and tests for the Go, JVM, C#, PHP, Ruby helpers),
   ruff, mypy on new code, coverage report.
   `[x]` 2026-11-12. New jobs in `release-gates.yml`, both required by `publish`: **python-quality**
   (`dev/ci/python_quality.sh`: the `ruff.toml` baseline - syntax errors, undefined names, misused comparisons -
   over all of `backend`, `tests`, `dev`, the engine fork included; ruff E + F and mypy on the files of
   `dev/ci/new_code.txt`; then the engine fork `check`) and **helper-tests** (`cargo test --locked` for the Rust
   helper in its pinned toolchain image: 17 tests that ran nowhere before). The baseline found six undefined
   names, all in annotations: one in `services/artifacts.py`, five in the engine (patch 0149; one of them from
   0148, fixed there). `tests/engine/test_p3_helper_contracts.py` runs the Go, Java, C#, PHP, Ruby and Rust helper
   binaries directly on a syntax error, an empty file, a non-UTF-8 file, a missing file and a malformed request,
   and pins that a bad file is an error record, never a failed process. Coverage: `PVIZ_TEST_COVERAGE=1` makes
   both suite runners write `coverage.xml` (pytest-cov in the test image only); CI prints a per-package table to
   the job summary (`dev/ci/coverage_summary.py`), with no threshold. Not done: unit tests written in Go, Java,
   Kotlin, C#, PHP and Ruby inside the helpers' own source trees (they need each toolchain in CI and new files in
   the engine tree); the Kotlin helper has no direct contract test (the Kotlin engine tests reach it); the Debian
   base, Go toolchain and Guava bumps accepted in Phase 2 item 5 are still open here.
4. Failure isolation: chunk and bisect on helper crash or timeout for Go, Ruby, C#, PHP (as Java does).
   `[x]` 2026-11-12. Patch 0148 (`analyzer/helper_isolation.py`). Go's helper output is per file: split, retry,
   merge. Ruby, C# and PHP produce one document with cross-file resolution, so merging halves would change the
   edges between them: the halves are run only to find the file that fails alone, then the whole request runs
   again without it (the other files' edges are identical to a run without the file; tested). The file is counted
   and the language is `partial`. A broken helper (fails on single files too), a size-driven failure (each half
   works alone) and a memory limit are reported as before; limits: 5 files, 48 runs, 600 s, the analysis deadline.
   Found on the way and fixed in the same patch: the Go bucket reported no failed files at all (a Go file with a
   syntax error was missing from a language reported complete).
5. Delete the no-op `.github/workflows/main.yml`; make the visual job block publish.
   `[x]` 2026-11-12: `main.yml` ("Auto Update", one `echo`) deleted; `publish` needs `visual`. The visual job has
   passed on every green `main` run, so nothing that publishes today stops publishing.

## Phase 4 - resolution depth (order confirmed by Phase 1 numbers)

### Decision: what an edge means under dynamic dispatch (owner, 2026-11-11)

When the declared target of a call is known but a subtype may override it, **the declared target is the edge**,
marked as dispatch (own reason, confidence 0.7) with the possible overrides attached. Patch 0124 applies it to
Java, Kotlin and Rust (M5-M7): gson resolved 3,552 -> 5,508, okio 5,322 -> 7,953, ripgrep 3,878 -> 3,903 `[x]`. Consumers that need certain run-time targets filter on the `*_virtual_dispatch` / `*_dispatch`
reasons or on confidence.

### Measured findings (Phase 1 samples), most valuable first

| # | Finding | Evidence | Status |
|---|---|---|---|
| M1 | **TS/JS: every call outside a named function is dropped.** `analyzer/ts/extract_calls.py` attributes a callback's calls to the nearest enclosing durable callable and drops them when there is none (its docstring: "top-level script/module code is dropped"). Test suites (`describe(..., function () { it(..., function () { ... }) })`) and application wiring (`app.get('/', function (req, res) { ... })`) are almost entirely such code | expressjs/express at 43fca52: about 1,159 `it(` calls in the source, 7 recorded; about 1,408 `.expect(`, 14 recorded; 630 call sites recorded for 142 files, 11 resolved. `call_sites_total` counts recorded sites only, so the loss is invisible in the bundle | `[x]` patch 0122: module-scope calls belong to the file's `<file>` caller. express 630 -> 11,832 call sites (resolved 11 -> 304); zod 7,121 -> 53,620 (resolved 2,781 -> 6,418); no resolved edge removed. Engine and backend suites green |
| M2 | Python: a function with `typing.overload` stubs is never resolved through a re-export | click: 475 call sites (a third of the unresolved); 21 of 21 sampled are internal | `[x]` patch 0121: resolved 2,922 -> 3,390 of 7,124; engine and backend suites green |
| M3 | Python: a method on the object a decorator factory returns (`@cli.command()` where `cli` is a `Group` made by `@click.group()`) is AMBIGUOUS | click sample: 9 of 14 internal AMBIGUOUS units | `[x]` patch 0150 (suites green; corpus: only click's digest changed, accepted; its sample sheet was not re-drawn): a decorated `def` binds its name to the one internal class its outermost decorator's return annotations name (all overload signatures; `Callable[[..], R]` for `@d(..)`, the type itself for `@d`), also through a method of a name typed this way and for module-level names used in the file's functions. click resolved 3,398 -> 3,504, AMBIGUOUS 769 -> 663, 91 new edges, none removed |
| M11 | JS (CommonJS): a call of a `require`d module itself or of a prototype-style method is never resolved: `var express = require('../'); express()` (index.js re-exports `lib/express.js`, whose export is `exports = module.exports = createApplication`), `res.send = function send(..)`, `app.use(..)` | express after 0122: 662 `express()` sites and about 1,000 `request(..)` sites are `ts_js_unresolved_unqualified_call`; 9 of 25 sampled UNRESOLVED are internal prototype methods. A rule that calls undeclared bare globals (`it`, `describe`) EXTERNAL was tried and dropped: it reclassified nothing in express (the declared-name rules are off for a repository that stores functions under computed names) or zod | `[~]` patch 0128 for the module call: root directory imports, `var` / `let` require bindings, `exports = module.exports = X`; express resolved 304 -> 982, import edges 58 -> 154 (suites green). Prototype-style methods (`res.send = function send`) remain open. Assessed 2026-12-01 on the labelled sample: 5 of the 6 internal UNRESOLVED units are `res.send` / `res.redirect` on a request handler's parameter, which only express's own framework typing could resolve (and only inside express itself); one (`this.get` in a method assigned onto `req`) is a general pattern. Not worth building now |
| M18 | **Decision needed (owner): candidate edges for untyped receivers.** The two lowest recall estimates of the corpus are the two dynamically typed framework repositories, and what is left there is not a missing rule: the receiver has no declared or provable type. express (recall about 62%): 4,627 UNRESOLVED sites, 4,039 of them in tests; `res.send` / `res.end` / `res.json` on a callback parameter (about 700), `app.get` / `app.use` on the object `express()` builds with a run-time mixin (about 350), chained `request(app).get(..).set(..).expect(..)`. sinatra (about 65%): 990 `ruby_unknown_receiver_method_declared_in_repository` spread over hundreds of receivers (`@app.call`, `builder.use`, `response.status`). Resolving them means choosing a target by METHOD NAME (the repository declares exactly one `send` on a response-like object) or by framework convention, which every rule so far has refused (precision is 100% in all ten samples) | measured 2026-11-12 on the accepted corpus run | `[x]` first step (suites green; corpus digests of express, zod, sinatra, ripgrep changed by their candidate edges only, accepted). **Owner decision 2026-11-12: option (b).** Implemented for TS/JS and Ruby (`analyzer_store/candidate_edges.py`): an UNRESOLVED member call on a receiver of unknown type gets `candidate_callee_symbol` when the repository has exactly ONE declaration of the called name and the name is not one the language's own objects answer; the bundle lists them under `call_graph.candidate_edges` (basis `unique_callable_name_in_repository`, confidence 0.3) with their own totals. Status, reason, `call_graph.edges`, the file graph and every resolved count are unchanged (tested). TS/JS additionally requires that the declaration is reachable as a member, that no OTHER file stores a function under that name, and that the receiver does not come from an imported library call. Measured on 40 sampled candidate sites per repository, labelled by independent readers (`tests/accuracy/candidates.py`, `sheets/candidates/`): first version express 23/40, sinatra 23/40, zod 17/40; after the three TS/JS conditions **express 33/40 (83%), zod 40/40**; **sinatra 23/40 (58%)**, unchanged (Ruby has no such conditions yet: 11 of its 17 wrong ones are `.status` / `.headers` on a Rack response). Candidate sites: express 497 of 4,627 unresolved, zod 207, sinatra 84. Known wrong classes left: objects of the external `router` package in express (`new Router()`), Rack objects in sinatra. Done 2026-12-02 (owner: a separate, labelled list): Python (top-level class methods only; module functions and nested classes' methods count against uniqueness; builtin-type and common stdlib names excluded) and PHP (none while any class declares `__call`, so monolog has none); Ruby no longer offers Rack request / response names (sinatra: 20 candidates gone, all `status` / `headers` / `body=` / `user_agent`). click: 72 candidate sites; a first sample of 40 was 30 correct (7 `getvalue` on io.BytesIO, 3 subprocess / optparse), those stdlib names were excluded, and a fresh sample of 40 from the rest was 40 correct (independent readers, `test_cg71`). The dead-code pass treats a candidate target like a possible callee (not reported as never called), and `affected-tests` follows candidate edges only with `includeCandidates` (basis `candidate`). Go has sole-implementation candidates (`test_cg37`); Java, Kotlin, Rust and C# receivers are typed, not done. Original options: (a) leave them UNRESOLVED; (b) a separate, clearly marked class of CANDIDATE edges (unique method name in the repository, low confidence, own reason, excluded from RESOLVED_INTERNAL and from the precision figure), as plan item 4 already proposes for Go interfaces; (c) framework-specific typing of handler parameters (express, sinatra, ..), one framework at a time |


1. Monorepos: TS workspaces, `package.json` `exports` / `main`, `tsconfig.*.json` and `references`,
   `jsconfig.json`, `.mts` / `.cts`; Python import roots from `pyproject.toml` / `setup.cfg`; module-id
   disambiguation (0.5 step 2).
2. Python: field types from `__init__` assignments and annotations (`self.x.method()`); star-import expansion
   with `__all__`; subscripted bases; class bodies and conditionally defined functions; owner class for
   inherited callees.
3. Java: constructor, `this(...)` / `super(...)` and method-reference edges; solver-backed chained receivers;
   initializer and enum-constant calls; Lombok members.
4. Go: candidate edges through interfaces (capped); package name from the non-test file; generic calls.
5. Kotlin: constructors and capitalised calls by the compiler verdict; Java <-> Kotlin edges.
6. Rust: `self::` / `super::` paths; `pub use` re-exports; calls inside common macros.
7. TS: type-only import tagging. C#: preprocessor symbols, method groups. PHP: `include` / `require`.

### Audit of items 1-7 (2026-11-12, owner instruction: audit first, then build the gaps)

Method: one small repository per sub-item, analysed by the current engine (what does it answer at the marked
line?), then the size of each gap counted on the accuracy corpus (source patterns and diagnostics). "No record"
means the call site is in NO count: a silent loss, not an unresolved call.

| Sub-item | Engine today | Size on the corpus | Decision |
|---|---|---|---|
| 1 TS `package.json` `exports` (root and subpath), `main`; workspaces | resolved | - | `[x]` done |
| 1 Python import roots (`pyproject.toml` `where = ["src"]`, `setup.cfg` `package_dir`) | resolved | - | `[x]` done |
| 1 TS `tsconfig` `extends` (inherited `paths`), `jsconfig.json` `paths` | EXTERNAL (alias not followed) | zod: 15 tsconfig files with `extends`, no jsconfig | `[x]` G5: an inherited `baseUrl` stays relative to the file that writes it, a child's `paths` replace the parent's (TypeScript's rules); `jsconfig.json` is read. zod unchanged (it has no inherited alias) |
| 1 TS `.mts` / `.cts` reached as `./x.mjs` / `./x.cjs` | EXTERNAL | zod: 4 files, 3 imports | `[x]` later (Phase 5 follow-ups, `tests/engine/test_cg38`): `.mts` / `.cts` are TypeScript sources; zod +134 call sites / +104 resolved |
| 2 Python field typed by an annotation (`store: Store`) | resolved (patch 0130) | - | `[x]` done |
| 2 Python field typed by `self.x = Foo()` in `__init__` | UNRESOLVED | click: 88 `self.f.m()` sites | `[x]` G6: `self.x = Cls()` types the field when the callee is a class and the field has one such callee |
| 2 Python star import with `__all__`; conditionally defined function; call in a class body | UNRESOLVED / UNRESOLVED / no record | click: 0 / few / 0 | `[x]` conditionally defined functions (G6); `[x]` later (Phase 5 follow-ups, `test_cg39`): star imports of internal modules bind their names, calls in class bodies are call sites |
| 2 Python subscripted base (`class Sub(Boxed[int])`); inherited callee through it | AMBIGUOUS / UNRESOLVED | click: 23 class statements | `[x]` G6. click as a whole: resolved 3,504 -> 3,529, 20 new edges, none removed |
| 3 Java constructor calls `new X(..)`, `this(..)` / `super(..)`, method references, field / static initializers, enum-constant arguments | **no record** | gson: 3,669 `new`, 73 `this(` / `super(`, 47 method references | `[x]` G1 for `new` / `this(..)` / `super(..)`: call records named `<init>`, resolved to the declared constructor; a class without one has the implicit default constructor (UNRESOLVED `java_implicit_default_constructor`, as C# reports it). `[x]` later (`test_cg40`): method references are call sites, initializer calls have the class as caller. `[ ]` enum-constant arguments: not checked separately |
| 3 Java chained receivers (`a.b().c()`) | UNRESOLVED `java_complex_receiver_expression` | gson: 5,665 sites, the largest unresolved group | `[x]` G1: the receiver is typed by the written return type of the resolved inner call (`new T(..).m()` by `T`); a type variable or external return type decides nothing. gson: recorded sites 19,995 -> 23,501, resolved 6,868 -> 10,011, 2,601 new edges, none removed; 4,638 chained calls remain (inner call external or generic) |
| 3 Java Lombok members | UNRESOLVED | corpus: no Lombok | `[x]` later (`test_cg44`): generated accessors, constructors and builders |
| 4 Go package name from the non-test file; inferred generic calls | resolved | - | `[x]` done |
| 4 Go interface dispatch | AMBIGUOUS (satisfactions listed, no edge) | cobra: 46 external-interface sites, internal ones rare | `[x]` G7: a candidate edge when the interface has exactly one implementing type in the repository (basis `sole_internal_implementation_of_interface`) |
| 4 Go explicit generic instantiation `F[int](x)` | **no record** | cobra: 0 | `[x]` later (`test_cg42`): calls written with type arguments |
| 5 Kotlin constructor calls and capitalised function calls | **no record** | okio: about 1,850 sites | `[x]` G3: `Name(..)` on an internal class is an edge to `<fq>.<init>` (for an `expect` / `actual` class, the `expect` declaration); a capitalised top-level function is an ordinary call. okio: recorded Kotlin sites 20,238 -> 22,136, resolved 10,527 -> 11,871, 1,117 new edges, none removed |
| 5 Kotlin -> Java, Java -> Kotlin | EXTERNAL (an internal class called external) or AMBIGUOUS | okio: 238 Java -> Kotlin sites EXTERNAL | `[x]` later (`test_cg45`, `cg46`): Java <-> Kotlin calls in both directions (the Kotlin run writes what Java can see; a multiplatform class through its `expect`); okio Java 57 -> 269 resolved |
| 6 Rust `pub use` re-exports | resolved | - | `[x]` done |
| 6 Rust `self::f()` / `super::f()` | EXTERNAL (wrong: the target is in the crate) | ripgrep: 12 sites | `[x]` G2: rewritten to the absolute module path |
| 6 Rust calls inside macro arguments (`println!("{}", f())`, `assert_eq!(f(), 1)`, `vec![f()]`) | **no record** | ripgrep: about 1,870 call sites in 74 files | `[x]` G2: the helper reads the arguments of the common expression macros (`println!`, `format!`, `assert_eq!`, `vec!`, ..; not an unknown macro's tokens). ripgrep: recorded sites 13,431 -> 16,486, resolved 5,494 -> 6,702, 360 new edges, none removed |
| 7 TS type-only imports | file edge of kind `import`, not tagged | zod: 208 `import type` statements, 89 inline `type` specifiers | `[x]` later (`test_cg43`): type-only imports are tagged `type_only` |
| 7 C# preprocessor symbols | the `#else` branch is analysed even when the project file defines the symbol; `#if DEBUG` code has no record | serilog: 190 `#if` in 43 files, symbols defined in the project files | `[x]` G4: `DefineConstants` of every project file are read as data and the files are parsed with them (DEBUG / TRACE / target-framework symbols stay undefined). serilog: recorded sites 5,288 -> 5,805, resolved 2,887 -> 3,155, 262 new edges; 11 edges of `#else` code that no project builds are gone |
| 7 C# method groups (`Func<int> f = Util.Compute`) | no record | not counted | `[x]` later (`test_cg41`): call sites, the delegate conversion selects the overload |
| 7 PHP `include` / `require` | calls into the included file resolve; the file edge is a call edge | - | `[x]` done (no separate include edge) |

Order of work, by size: **G1** Java constructors and chained receivers, **G2** Rust macro arguments and
`self::` / `super::`, **G3** Kotlin constructors and Java <-> Kotlin, **G4** C# preprocessor symbols and method
groups, **G5** TS config inheritance, `.mts` / `.cts`, type-only tagging, **G6** Python fields and bases,
**G7** Go interface candidates.

Status column updated 2026-12-01: the `[ ]` rows above were closed by the later passes recorded under Phase 5
("Follow-ups closed"); each names its test. The table's other columns are the 2026-11-12 measurements.


## Phase 5 - analysis correctness

1. Dead code: use the reachability set already computed (`dead_code.py:2127-2133`); report unused exports;
   graded confidence; full sidecar instead of the top 40. `[x]` Reachability runs over imports and resolved
   calls; a dead module says why (`dead_basis`: unreachable from every entry, or an island reached only by
   dead files); `unused_exports`; confidence graded by evidence; every finding in
   `<bundle>.code_quality.json` (`pviz.code_quality_population.v1`, referenced by sha256).
2. Duplicates: implement near-miss; drop the 3-line fallback. `[x]` Near-miss groups (seed and chain, with a
   similarity) beside the exact ones, each with its own cap; the fallback is gone.
3. Discovery: one ignore policy, `.gitignore` support, vendored / generated / minified detection, a
   "discovered but not analysed" count per language in `meta`. `[x]` `analyzer/ignore_policy.py` is the only
   list; `build` and `dist` are no longer skipped by name (the repository's `.gitignore` decides);
   generated files are analysed and tagged; `meta.files_not_analysed` counts what was left out, by language
   and reason.
4. Slices for dead code, duplicates, shortest path and external dependencies; slicer accepts compressed
   bundles. `[x]` Slicer commands `dead-code`, `duplicates`, `shortest-path`, `external-deps` (29 public
   slice ids); a compressed bundle is decoded with the engine's own decoder and gives the same slice. In the
   slice form as the modes Code Quality, Dependency Path and External Dependencies (migration 0003, which
   also admits the form's `symbol` mode: the API refused it before).

Follow-ups closed with the same verification (recorded call-resolution gaps): `.mts` / `.cts` files are
TypeScript sources (they were not analysed at all); Python star imports of internal modules bind their
names and re-export through package facades; calls in Python class bodies are call sites.
Also closed: Java calls in field initializers and initializer blocks (the caller is the class) and Java
method references (`Type::m`, `this::m`, `var::m`, `Type::new`) as call sites; C# method groups as call
sites (the delegate conversion selects the overload). Discovery never treats `site-packages`,
`dist-packages` or `.nuxt` as source.
Closed after that, each with a regression test in `tests/engine` (cg42 - cg46): Go calls written with
type arguments; TypeScript type-only imports tagged (`type_only`); Lombok-generated accessors, constructors
and builders, and a class's own member types in scope in its body; Java <-> Kotlin calls in both directions
(the Kotlin run goes first and writes what Java can see of its declarations; a multiplatform class is exposed
from its `expect` declaration). Every gap on the recorded list is closed. Not exposed by design: Kotlin
property accessors called from Java (properties have no node), and member extensions. For the deferred full-stack review: the API pre-scan (`services/repo_scan.py`, which sizes a job)
and the engine's ignore policy disagreed on 16 of the exclusion probe's 55 directories. Closed
2026-11-12: the pre-scan asks the engine's policy, and the engine declares that policy to the validator. The full-stack
review of the frontend against the new analyzer was done on 2026-11-12 (see the log).

Demos refreshed on 2026-11-12 (the owner moved them ahead of the merge): the ten demo pages and the PViz
self-analysis were regenerated with this branch's analyzer, at the same pinned commits. The pipeline
(`dev/le01/website`) is now reproducible from this repository: its inputs are in `dev/le01/website/inputs/`
(pins, the October 2026 demo data the pages compare with, the four source-verification files) and
`inputs/README.md` has the procedure. The scripts read the self-contained bundle. Page statements that the new
analyzer made untrue were rewritten with their guards (Prometheus, Fastify, Gson, Lobsters, Supermemory;
vendored and minified third-party files are no longer analyzed, a misread `params.require` is gone, constructor
calls and calls outside named functions are counted). The downloads grew from 75 MB to 166 MB because every
call row is in the bundle; the largest file is Prometheus's compressed bundle at 47 MB.

Still open: the showcase addenda (`dev/le01/website/addenda`, `dev/phase6c/website/tools`: fastapi, context,
vscode). Their inputs were never committed either (the pins of the showcase repositories and the October
evidence directory `addenda-october/`, which the README says was extracted from the published zips), their
builders hard-code `/workspace/...` paths and read the side files the bundle no longer has beside it. Same
treatment as the demos: recover the inputs, commit the small ones, take paths as arguments, read the bundle.
Done 2026-12-02: `dev/le01/website/addenda/recover_october.py` rebuilds the October evidence directory from the
October zips in history (`50737b7`, whose layout is the one the builders read) and reads the one missing file (the
October vscode bundle sizes) back from that page's table; `addenda/inputs/pins.tsv` pins every run the builders
read (fastapi x9, context x7, vscode); the LE01 builders already took their paths as arguments (the README's
example no longer names `/workspace`), and `run_analysis.py` writes the compressed bundle they read. Replay
against the recovered evidence: fastapi and vscode build; context stops at a claim rewritten for the November
runs (documented in the addenda README). Done 2026-12-02 (`bc7b7f3`): the three pages refreshed with this branch's
analyzer (17 analyses at the pins, vscode with its slices; 34 claims checked). Two claims were rewritten for the
new runs (Vite: `defineConfig` is the most-called export of `config.ts`; vscode: one more small cycle group than
October, the large groups and the hub unchanged), and the builder now reads text as UTF-8 (`402c26e`).

## Test coverage work (from the trace matrix, 2026-11-12 and 13)

Started from `docs/TRACE_MATRIX.md` (66% of 78,745 Python statements executed; `analyzer/framework` the
largest and least executed area at 43%). Owner instruction: work through the assessment's list without
intervention, then address the gaps.

Done:

- Efficiency. `tests/backend/conftest.py::replayed_engine` runs the real analyzer child once per distinct
  source tree in a session and replays its output for worker tests whose subject is not the analyzer
  (finished-job tests of `test_p3_worker_paths`, `test_s2_lifecycle`, the worker tests of
  `test_p9_language_limits`). Backend suite 499 s -> about 215 s locally. Tests of the analyzer process, and
  tests that change what the engine does, keep real runs. The engine suite needed nothing: the 140 s of
  `test_engine_contract` in the trace run was the cost of per-test coverage, 47 s in a normal run.
- Dead code. Six engine modules that nothing imports or names were removed (`core/workspace_core.py`,
  `i_o/export_pdf.py`, `i_o/diagnostics_export.py`, `analyzer_store/validators.py`,
  `analyzer/ruby/ruby_parse_dispatch.py`, `analyzer/kotlin/kotlin_parse_dispatch.py`).
- Framework adapters. 27 test files, `tests/engine/test_fw01` .. `test_fw37` (about 350 tests), analyze small
  inline repositories and assert on the complete framework population, by language group: TypeScript (fw0x),
  Rust (fw1x), Go (fw2x), JVM and the shared modules (fw3x). They were written by four agents working only in
  new test files, told to assert what is correct for the framework and to report, not encode, engine output
  that looked wrong.
- Defects those tests exposed, each fixed in its own commit with the case asserted:
  Rust method-router routes all lost to an AttributeError on a slotted class (Axum, Poem, Actix builder -
  the serious one: no imperative Rust route in any repository that used them); Go empty path literal,
  Gorilla `.Methods(http.MethodX)` and its false route conflict, a router mounted through a variable, a DI
  provider type of another package, `http.NewRequest` with a method constant and "unknown method is GET",
  Cobra commands returned by a factory; Remix pathless layout reported as a page at "/", Strapi router
  exported with `module.exports`, TanStack missing-tree row per package, the older cross-talk extractor
  reading `fetch(url, {method: 'POST'})` as a GET of `/POST`, module files given the path "/", React Router
  `routes.ts` sites and rule names; Diesel / tonic macros read out of string literals, chained clap
  subcommands, tonic service given as a struct literal, Bevy set given as an enum variant, Diesel
  `joinable!` depending on file order; Spring Data `First` / `Top` matched anywhere, a repository behind its
  own base interface; `summary.declarations_by_kind` omitting kinds.
- Measured for the first time: the Go extractor's own line coverage under the engine suite, with a
  `go build -cover` binary swapped in behind a wrapper that sets GOCOVERDIR: 58.3% of 2,533 statements, 17
  of 125 functions never called (before the Go framework tests). Not yet part of `dev/trace`.

- Trace matrix re-measured at 7e979b9: 77% of 78,979 statements executed (66% before), `analyzer/framework`
  90% (43%). The Go extractor: 74.6% of its statements (58.3%), 8 of 125 functions never called (17);
  `dev/trace/go_helper_coverage.sh` repeats the measurement. The matrix script's `extract` step failed when
  mounted alone in the test image, as the weekly workflow mounts it; fixed.
- Call resolvers (second round, from the re-measured matrix: `java_call_graph.py` 700 and
  `kotlin_call_graph.py` 690 statements never run). `tests/engine/test_cg50` .. `cg54` (Java, 70 cases) and
  `cg55` .. `cg60` (Kotlin, about 135 cases, the syntactic rules with `PVIZ_KOTLIN_SEMANTIC=off`), written the
  same way. Kotlin, fixed: a local class in scope is what its name constructs (it was the package class of that
  name, on both resolution paths); `this@Outer.m()` is the outer class's member (the Kotlin helper now records
  the label); companion members are in scope before any top-level function, and with an external supertype a
  same-named package function is only a possible callee; invoking a function-typed parameter on a receiver is
  not a library call. Java, fixed: a local or anonymous class whose supertypes are known reaches the methods of
  its enclosing class. The Java tests found no call credited to a wrong method. Corpus accepted for gson
  (10,281 -> 10,300 resolved) and okio (same edges, 30 reasons).
- CI: the sandbox probe's deadline check read the moment between the janitor's kill and its removal as the
  outcome and failed once on a runner; it now waits for the removal.

- Ruby ancestry and Rails (third round: `ruby_ancestry.py`, 416 statements never run). `tests/engine/test_cg61`
  .. `cg66` (135 cases): `super` and `prepend` dispatch, concerns and singleton chains, route scopes, inflections,
  callbacks. Fixed: a call WITHOUT a receiver that no rule settled had no row at all and was in no count (now
  EXTERNAL when the repository declares no such name, UNRESOLVED otherwise; sinatra goes from 2,766 to 4,079
  Ruby call sites with the same 620 resolved); rows of that fallback without a line; a callback's condition
  credited to classes that skip the callback; inflection rules anchored with `\A` / `\z` refused, which dropped
  every singular `resource` of the application; a hash-rocket route (`post "/x" => "c#a"`) recorded at "/"
  (Ruby extractor). Removed: the unused Python-AST dead-code analyzer (`analyze_dead_code_python_legacy`, about
  330 statements). Open in Ruby: `super` to an `attr_reader` or to an external definer, a module `super` with
  one possible receiver, an undeclared constant receiver reported AMBIGUOUS, a class-constant edge for a method
  the class does not have, top-level `draw(:name)` routes PARTIAL; they are marked in the test files.

Open in the call resolvers (weaker than the language allows, no wrong target): Kotlin `super.m()` with one
internal superclass, calls on enum entries, `with(x) { .. }` on a typed value, nested receiver lambdas, an
extension with a supertype receiver, sibling extensions on the implicit receiver, local classes extending
local classes, property chains; Java inherited interface defaults with another argument count,
`Iface.super.m(arg)` among overloads, `Outer.super.m()`, member types inherited from a superclass, static
methods through a subclass name, `var` receivers typed only by a call's return type, types named through
`import java.util.*`. The full lists, with inputs and code locations, are in the test files' comments
(`Not asserted`).

Open (reported by the same tests, not fixed): Go method values in struct-literal fields
(`RunE: check.Verify`, `fx.Hook{OnStop: srv.stop}`), a gRPC implementation passed as an interface value
(never AMBIGUOUS; the unexported `mustEmbedUnimplemented..` method is probably not counted),
`http.DefaultServeMux.HandleFunc`, Beego `@router` without a verb (default not verified against Beego);
Redux `{reducer, prepare}` targets and thunk lifecycle reducers, Astro endpoint join dropping a literal
suffix after a parameter, Angular `<router-outlet>`; Axum `.layer(middleware::from_fn(f))` through a
`{self}` import and `.nest("/api", api())` through a function; `@Order` values and web.xml positions on one
precedence scale. Also still open from the assessment: unit tests of the extractors themselves (Go and
Kotlin first; the Go measurement above is the starting point), the Java and Kotlin call-graph files (777
and 760 statements never run), frontend tests (deferred until the UI work), re-measuring the trace matrix,
and one more demo regeneration, because several of these fixes change framework and cross-talk facts.

### Testing buildout (2026-11-13)

State after the open-defect passes and the test buildout of 2026-11-13. This supersedes the "Open" paragraph
above where they differ: since it was written, Go method values in struct fields, the Axum `{self}` import and
`.nest(fn())`, the Java and Kotlin resolver items and the Rails items were fixed or closed with a reason (the
record of each pass is in the commit messages of that date).

Suites added (how to run each is in its directory's README or script header):

| Suite | Where | Size | In CI |
|---|---|---|---|
| Frontend unit, component and contract tests | `frontend/tests` (Vitest, `npm test`) | 182 tests | yes: one step of the `frontend` job |
| Slice parameter contract | `tests/contract/slice_params.schema.json`, written by `dev/ci/slice_params_contract.py`; checked by `tests/backend/test_slice_params_contract.py` and by `frontend/tests/contract` | every slice mode | yes: both sides |
| Kotlin extractor fixture tests | `backend/pviz_engine/tools/kotlinparser_cli/src/test` (JUnit, `gradle test`) | 63 tests | no |
| C# extractor fixture tests | `tests/helpers/csharpextract.Tests` (xUnit) | 81 tests | no |
| Ruby extractor fixture tests | `tests/helpers/rubyextract` (Minitest) | 34 tests | yes: `backend-image` job |
| PHP extractor fixture tests | `tests/helpers/phpextract` | 48 checks | yes: `backend-image` job |
| End-to-end browser flows | `e2e/flows` (Playwright on a throwaway real stack) | 6 flows | no |

Decisions for the owner (each costs Actions minutes on every push; the repository is private):

- [ ] Kotlin and C# fixture tests in CI: a job each in its toolchain image, about 1 to 2 minutes.
- [ ] End-to-end flows in CI: a job of its own (frontend image build plus the stack), about 5 to 8 minutes.
- [ ] The scheduled workflows `accuracy-corpus` (daily) and `trace-matrix` (weekly) start running once they are
  on `main`; until then they do not run. Decide their schedule before the merge.

Suspected defects the fixture tests found (not asserted, not fixed; none is a wrong call-graph edge). **All fixed
2026-12-01** (C# `ed3c3fb`; Kotlin `12dca3f`, `75fb182`, `08603b6`, `3324e7d`, `f662139`, `d1bc27f`, `fdb69ec`,
`b67c36e`), each with tests; the corpus moved only okio (`8b9e546`: 43 files no longer "warn", 25 dependency edges they
had hidden). Kept as found:

- C# extractor: an UNRESOLVED base after a class base is "extends" in semantic mode ("implements" in syntax
  mode); destructors and operators have name `<init>` (their ids are right); the static constructor's name is
  `<init>` (id `<clinit>`); constructor and overload ids differ between syntax and semantic mode;
  `protected internal` is recorded as "protected" and `private protected` as "private". Design notes: any method
  named like an HTTP verb with `Async` gets `arg_values` (the adapter filters on `external`); a target-typed
  `new(x)` in a URL position is read as a `Uri`.
- Kotlin extractor: init blocks and secondary constructors set `parse_status` "warn"
  (`unknown_declaration:KtClassInitializer` / `KtSecondaryConstructor`); enum entries are in `classes` with kind
  "class"; `const_ref` ignores a class member that shadows a top-level const; `receiver_binding` can point at the
  call itself (`val web = web.get()`); a top-level `val` is invisible from inside a class (`receiver_decl` null,
  like a type name); safe-call chains (`a?.b()?.c(1)`) lose `receiver_pos`; `super.m(x)` has receiver_kind
  "other" in call sites; a spread argument is a plain name; annotation member kinds are coarse (`true` is
  "number").

Still open from this work:

- [x] Regenerate the demos (2026-12-02, `9705724`, analyzed at `88827b4`): every guarded statement held except the
  PViz page's ambiguous detections, which now include `junit5` and `spring_web` from the Kotlin helper's fixture
  tests (statement and guard updated).
- [x] Re-measure the trace matrix (2026-12-02, at `97e48c3`): 393 files, 80,083 statements, 79% executed by
  either suite; 167 test files, 2,490 tests. The Java and Kotlin call-graph files are at 86% and 84% (280 and 305
  statements not executed; they had 777 and 760 never run before the helper and resolver tests).
- [x] Remove the `Not asserted` comments for the cases fixed since (2026-12-02, `f832db5`): each note was checked against
  the engine of `main`; 14 were fixed and are asserted, 10 are open. The open call-resolver and framework gaps, as
  checked then (weaker answers, no wrong edge):
  - Java: a call from an inner class whose external superclass might declare the method (`cg51`); an anonymous
    class with an external supertype calling its enclosing class (`cg52`). Both conservative by design (the
    external type may declare the method, and would win). Fixed since: a `var` reassigned under a condition
    (`d934db2`). Fixed 2026-12-02 (`a787ae9`): the Java helper reads a JDK superclass's methods by reflection,
    so a name it has is EXTERNAL and any other name goes on to the enclosing class (cg51, cg52 asserted).
  - Ruby: `super` to an `attr_reader` (AMBIGUOUS; the generated method has no symbol) (`cg61`); a hook parent's
    method, a method of a module the `included` hook extends with, a module included from another file
    (UNRESOLVED, `cg62`). Fixed since (`88feada`): `super` with only an external definer is EXTERNAL (sinatra: 27
    calls), a module `super` whose receivers all agree is resolved. Fixed 2026-12-02: the three cg62 cases
    (`78ccdc8`: a hook whose body changes nothing keeps subclasses / includers exact, `base.extend(X)` in
    `included` extends the includer, `X.include(M)` in another file is X's include); `super` to an `attr_*`
    accessor is AMBIGUOUS `ruby_generated_attribute_accessor` (`7b05f15`; the accessor still has no symbol).
  - TS (M13 (d), M15), fixed 2026-12-02: `namespace` members are declarations and calls on them resolve
    (`7d0964c`, `test_cg69`, also `.mts` -> `.cts`); a computed-key write whose key runs over a literal list keeps
    the dynamic-names switch on (`faaf7e1`, `test_cg70`).
  - Framework: fixed since: Redux `{ reducer, prepare }` targets (`d7a80fa`); axum method routers chaining three
    or more methods, which lost every method (`8b354f6`, found while testing hyper). Re-checked 2026-12-02 with
    test inputs, and fixed: thunk lifecycle reducers in a chained builder (`.addCase(a).addCase(b)`: the second was
    lost; `test_fw04`); a gRPC implementation passed as an interface value (an embed qualified by another package
    of the repository switched promotion off, so no type satisfied the generated interface; `test_fw25`);
    `http.DefaultServeMux.HandleFunc` (the helper's package index did not type `var X = &y`, and the receiver was
    not known as the default mux; `test_fw23`); Beego `@router` without a verb (GET, as Beego's parser defaults
    it; `test_fw23`); a parameter with a literal suffix (`[id].json`: the join key dropped `.json`, so
    `/posts/:id.json` and `/posts/:id` were one key; `test_xr15`); `@Order` values beside web.xml positions in
    one module (sorted on one scale and called EXACT; now UNRESOLVED; `test_fw38`). Already covered: Axum
    `.layer(middleware::from_fn(f))` (`test_fw17`). Done 2026-12-02 (`8722d13`, `test_fw39`): Angular
    `<router-outlet>` uses the components its routes render. Was open: the engine did not read
    Angular router configuration (`Routes` arrays given to `provideRouter` / `RouterModule.forRoot`) at all, so
    routed components are not linked; a feature of its own (the route arrays are variables, which the call-site
    facts do not follow).
- [x] Line coverage for the frontend tests, and for the Kotlin, C#, Ruby
  and PHP extractors under their own tests.
  Frontend measured 2026-12-02 (`npm run test:coverage`, `@vitest/coverage-v8` 3.2.4 added with the owner's
  approval; not run in CI): 65.8% of 9,920 lines of app/components/lib under 626 tests (the generated demo data is
  excluded). Least covered: components/layout 15% (navigation and footer), lib/faqContent and the home page 0%,
  components/auth 33%, components/slicing 65%, the dashboard pages 67%.
  Ruby measured 2026-12-02 (`PVIZ_RUBY_COVERAGE=1
  tests/helpers/rubyextract/run.sh`, Ruby's standard Coverage module): 57.6% of 2,033 lines under its 34 native
  tests; the per-file extractors are at 51-100%, the repository-level parts (indexes, CLI, analysis builder) at
  11-28%, which only the engine suite runs. Done 2026-12-02 for the others, none in CI: C# 95.0% of
  977 lines under 84 tests (`coverlet.collector` 6.0.2 added to the test project, command in its README); PHP
  81.8% of 400 lines under 48 tests (`PVIZ_PHP_COVERAGE=1 tests/helpers/phpextract/run.sh`: Debian's pcov,
  installed in the throwaway container); Kotlin 75.0% of 2,758 lines under its 72 fixture tests (JaCoCo through
  a Gradle init script, `tests/helpers/kotlinparser/README.md`; the helper's build file is unchanged).
- [x] Frontend tests for sign-up, verification, password reset, the OAuth callbacks, the job pages, account and usage
  (2026-12-01: 153 tests, `011a4e3`, `3c6129d`, `5282f1f`; 340 frontend tests in all). What they found and the owner
  chose to fix: a failed sign-out went to /login as if signed out (`92ebbdd`), the download tab kept `window.opener`
  (`965d563`), the OAuth callback ignored the provider's `error` and called the API without a code (`1b9fe2a`).
  Left for the UI work (owner): an expired reset link offers no new-link action; verify-pending and forgot-password
  drop the retry time of a rate limit (both marked `Not asserted` in their tests).
- [x] Frontend tests for the showcase and blog pages (2026-12-02: 248 tests, 588 frontend tests in all). Five
  defects found, all five fixed the same day on the owner's instruction (`4916de8`, `2cf1ec0`, `62ff325`,
  `5cbc5c8`; 626 frontend tests): blog dates shown in the server's time zone
  (a day early west of UTC); the blog Topics links set `?topic=` but the page ignores it; a malformed slug escape
  throws (500) instead of 404; the June showcase's evidence explorer links no Raw transcript (its manifest has
  them under `conditions.raw`, the mapper reads only `reusedRaw`); chart legends ignore a series' `label`. The blog index is now dynamic (it reads `searchParams`). Not
  run by any test: the server-only experiment loaders (`loadExperiment`, `loadEvidenceManifest`).
- [x] Intermittent backend-suite failures (seen 2026-12-02; cause found the same day). In 4 of 6 full local runs, 1
  to 3 tests failed with 401 `authentication_required` for a valid session, a different set each run, in parallel
  and in single-process runs; each passed alone. The earlier reading (the user row vanished mid-test) was wrong:
  in the failed run every token, of different users in different workers, had the same issue second, and two
  workers failed in that second, so the cause was shared by all databases. It was the clock: PyJWT, which replaced
  python-jose in Phase 2, refuses a token whose `iat` is later than its clock, with no tolerance, and the Docker
  VM's time sync stepped the clock back (its journal logs "Time jumped backwards" several times that day; five
  diagnostic full runs without a step passed, with statement logging and a per-test trace). A session minted just
  before a step was refused until the clock caught up. The same would hit production with two API replicas whose
  clocks differ. Fix: `iat` is not checked (`security._DECODE_OPTIONS`; the signature, the exact `exp` and
  token_version still decide), test `test_a_session_minted_by_a_clock_ahead_of_the_verifier_is_valid`.

## Phase 7 - cross-talk: one engine, every language (owner go-ahead 2026-11-13)

Cross-talk is what links code across a process or language boundary: a client call to the route that
serves it, an RPC to its implementation, two programs reading one setting.

State at the start. Two systems, built at different times:

- "Cross-talk v1" (`analyzer/extract_crosstalk.py`, `analyzer/ts/extract_crosstalk.py`,
  `core/build_pipeline/{py,ts}_crosstalk_contract.py`, `core/artifact_sets_merge/crosstalk.py`): candidates
  on nodes, joined by one rule, Python server to TypeScript client. HTTP routes and calls, tRPC calls and
  environment variables, found by text shape (a call spelled `fetch`, a decorator named `get`). A join is a
  file-level `crosstalk` edge in the module graph; an environment variable read by two files makes them a
  module dependency (251 of Supermemory's 873).
- The framework cross-runtime engine (`analyzer/framework/crossruntime.py` and the `*_crossruntime.py`
  adapters): client sites proven by import or external symbol, joined by key to the registrations every
  framework adapter already emits (HTTP routes, gRPC, tRPC, Tauri, Electron IPC, server actions, wasm), each
  join with a status. Clients exist for TypeScript, Python, Go and Rust; servers for every language with
  routes. Its result is in `framework.cross_runtime` and one slice kind, and nowhere in the graph.

Decisions (owner, 2026-11-13):

1. One engine: the framework cross-runtime engine is the source of HTTP and RPC links. v1's HTTP and RPC
   extraction is retired once the measurement of step 1 shows what it found that the engine does not.
2. Two files reading one environment variable are NOT a module dependency. The link is kept as its own
   relation ("shared configuration"), for every language.
3. A proven cross-runtime call counts in blast radius and in its own view; it does not make cycles or hubs
   (a client and its server are not a code cycle).
4. A client URL with an unknown base (`${API}/users`) lists the routes it could reach as candidates, marked
   as such; it never joins as exact.
5. Clients for every language that lacks them: Java, Kotlin, C#, PHP, Ruby; then more Python, TypeScript,
   Go and Rust clients.

Steps:

1. [x] Measure both systems on the demo bundles (2026-11-13). The old rule produced environment-variable
   edges only (Supermemory 277, PViz 2) and no route edge in any demo; where it did join a route (a FastAPI
   route and a `fetch` of the same path) the edge pointed from the server to its client. The engine: 33 client
   sites on Supermemory (5 EXACT, 2 AMBIGUOUS, 24 UNRESOLVED of which 11 partial keys), 140 on Prometheus and
   343 on Fastify almost all UNRESOLVED (tests and examples with built URLs), PViz's own front end 5 UNRESOLVED
   (3 partial keys: `${API}/..`). The engine's weak point was the unknown base, not missing joins of the old rule.
2. [x] File-level view of the proven joins: `framework.cross_runtime.file_edges` (client file -> file of the
   handler, `structural: false`). Not in `edges`, so no cycle and no hub; the blast-radius slice follows it
   (`tests/engine/test_xr08`).
3. [x] Environment variables are rows of the new `shared_configuration` section (a variable read by two or
   more files, any language pair) and no longer edges of the module graph (`test_xr07`). Readers are recorded
   for all nine languages (`test_xr09`): the Python and TypeScript / JavaScript node candidates, and
   `config_reads` rows of the framework facts for Go (`os.Getenv`), Java and Kotlin (`System.getenv`), Rust
   (`std::env::var`), C# (`Environment.GetEnvironmentVariable`), PHP (`getenv`, `env`) and Ruby (`ENV`). Only
   reads with a literal name are known. Not covered: configuration that is not the process environment
   (Spring `@Value`, .NET `IConfiguration`, Laravel `config()`), PHP `$_ENV[..]`.
4. [x] The old Python-to-TypeScript join rule makes no edge any more (`core/artifact_sets_merge/api.py`).
   Its candidates stay on the nodes: the dead-code analysis reads them as evidence. TypeScript candidate
   lines are 1-based now (they were tree-sitter's 0-based rows).
5. [~] Clients, each with tests on an inline repository (`tests/engine/test_xr01` .. `xr05`, 76 cases):
   - [x] Java: RestTemplate, WebClient / RestClient, OkHttp, java.net.http, Retrofit, OpenFeign.
   - [x] Kotlin: Ktor client, and the Java clients above. The Kotlin helper now records the type of a
     receiver's nearest binding and whole call chains.
   - [x] C#: HttpClient, System.Net.Http.Json, HttpRequestMessage, Refit. The C# helper reads URL arguments.
   - [x] PHP: Guzzle, Laravel `Http` (also at the end of a chain), Symfony HttpClient.
   - [x] Ruby: Net::HTTP, Faraday (also a connection built in the same method), HTTParty (also as a mixin
     with `base_uri`), RestClient, Typhoeus, Excon, http.rb.
   - [x] Python: aiohttp sessions, `urllib.request.urlopen` (`test_xr10`).
   - [x] TypeScript: ky, got, superagent, ofetch and Nuxt's `$fetch`; a client instance made in one file
     (`export const api = axios.create({baseURL})`) and imported by name in another (`test_xr10`).
   - [x] Rust: ureq (`test_xr11`).
   - [x] (2026-12-02) Rust http / hyper requests: the constructors and `Request::builder()` chains (`4a62c53`,
     `test_xr14`); RTK Query endpoint definitions (`2b9f088`, `test_xr13`).
   - [x] (2026-12-02) RTK Query `api.injectEndpoints(..)`: endpoints injected into a `createApi` result of the
     same file or imported by name, also into an injected api (`test_xr16`).
   - [x] (2026-12-02) Go resty, without the dependency's types: the receiver-binding chain proves a resty
     request (constructor or a `*resty.Client` field, then `R()` and setters); verbs and `Execute` (`test_xr26`).
     A client's `SetBaseURL` is not followed (a relative URL is partial).
   - [x] (2026-12-02) The clients that were not covered: Java / Kotlin Apache HttpClient (4 and 5), Spring
     `@HttpExchange` interfaces, a RestTemplate with a builder `rootUri`, a client reached through `this.x` in
     Kotlin (`75b839b`, `test_xr28`); C# RestSharp, Flurl, a literal `BaseAddress` (`9ab3ef2`, `test_xr29`); PHP
     the `base_uri` option, PSR-7 / PSR-18 requests, curl (`7d78ca1`, `test_xr30`); Ruby `Net::HTTP.start` blocks
     (`92f05c8`, `test_xr31`; a URL from a constant was done in `test_xr19`).
6. [~] Keys. Done: a client URL with an unknown base (`${API}/orders`, a path given to a client instance
   whose base is configuration) lists the routes it could reach as `pattern_candidates` and never joins
   (`test_xr06`); a base written where the instance is built joins (`WebClient.create("..")`,
   `builder().baseUrl("..")`, `Faraday.new(url: "..")`, `@FeignClient(url = "..")`, HTTParty `base_uri`).
   Done 2026-12-02 (TS, `3137290`, `6d0c276`, `test_xr12`): a URL built from a `const` string, in the same file
   or imported, or a bare constant name, joins; even a same-file constant had given only a partial key.
   Python done 2026-12-02 (`test_xr17`): module string constants bound once, in f-strings, `+` and as names;
   same file only. The other languages done 2026-12-02, each a helper change plus the adapter: Go (`8f7c1ff`,
   `test_xr18`: file and other-package constants, folded `const` chains, `fmt.Sprintf`), Ruby (`fa479f0`,
   `test_xr19`: constants through lexical scopes), PHP (`ca83b12`, `test_xr20`: class, namespace and `define`
   constants; `static::` stays unknown), Rust (`51b87fe`, `test_xr21`: `const` / `static` and `format!`), Java
   (`da07feb`, `test_xr22`: chained, another type's, static imports, `String.format`), Kotlin (`73f316e`,
   `test_xr23`: templates, `+`, object and companion constants), C# (`static readonly string`, `test_xr24`; `const`
   already joined). Constants of another Python module done 2026-12-02 (`7e06ec1`, `test_xr25`). Done 2026-12-02
   (`1882179`, `test_xr32`): OpenAPI Generator clients (TypeScript `__request(OpenAPI, {method, url})` /
   `request({path, method})`, Python `param_serialize` / `call_api`), recognized in generated files only. Message queues and
   background jobs: done 2026-12-02 as two channels of the same join, `queue:<broker>:<topic>` (fan-out: one EXACT
   row per consumer) and `job:<system>:<name>` (`analyzer/framework/queues.py`, `ts_queues.py`, `ruby_queues.py`, the
   JVM adapter): Python Kafka / RabbitMQ (pika) / Redis pub/sub / Celery (`test_xr34`), TS / JS kafkajs / amqplib /
   BullMQ / Bull / Redis / NATS (`test_xr35`), Spring Kafka and AMQP in Java and Kotlin (`test_xr36`), Sidekiq and
   ActiveJob (`test_xr37`). Not done: SQS / SNS and Google Pub/Sub (destinations are configuration; Pub/Sub
   subscriptions map to topics outside the code), Hangfire, the Go / C# / PHP / Rust brokers; a publish to a named
   RabbitMQ exchange stays PARTIAL (bindings are not modeled).
7. [x] Slices and guide: the bundle guide describes `shared_configuration`, `file_edges` and the
   unknown-base candidates; blast radius follows the file edges; "who calls this route" is the existing
   `framework-inventory --kind cross_runtime --symbol <handler>` slice (a row matches on either end). The
   demo pages are regenerated with this engine (the Supermemory page no longer counts shared environment
   variables as dependencies).
8. [x] One polyglot repository in the accuracy corpus, with a client and a server in different languages.
   Done 2026-12-02: `boutique` (GoogleCloudPlatform/microservices-demo v0.10.7, `5b608cb`; Go, C#, Python, Java and
   Node services over gRPC), deterministic, digest and totals accepted. What it shows: the engine links NO call
   between its services (2 HTTP client sites, both unresolved; no gRPC client site). Two causes, both open:
   - [x] (fixed 2026-12-02, `test_xr27`) Go generated gRPC clients and servers are keyed through the `.proto` file's `go_package`; this
     repository's `go_package` (`.../hipstershop`) is not where the generated code lives (each service has its
     own `genproto/`). The generated `_grpc.pb.go` names its service itself (`ServiceName:
     "hipstershop.CurrencyService"`, the `FullMethodName` constants): key from that.
   - [x] (fixed 2026-12-02, `test_xr27`; servers for Python, C#, Java, Node; Python stub clients) gRPC servers were registrations only for Go, Rust and TS; Python (`add_XServicer_to_server`), C#
     (`MapGrpcService<T>`) and Java (`ServerBuilder.addService`, `extends XImplBase`) servers are not modeled.
   - [x] (2026-12-02, `cae8049`, `test_xr33`) gRPC clients in C# (`<Svc>.<Svc>Client`, sync and `Async`), Java
     (`newBlockingStub` / `newStub` / `newFutureStub`, bound or chained) and Node (`new pkg.Svc(addr, creds)`).

## Phase 6 - does the tool earn its place? (agent comparison)

**Scrapped by the owner (2026-12-02).** Nothing below is planned; it is kept as the record of what was designed.

Postponed by the owner (2026-11-12). Decided so far: the runs use the Claude Code CLI on the owner's Teams
subscription (no API key), so their size is bounded by the weekly usage limit; start with a smoke test of
about twelve runs to measure time and usage per run before choosing a size. Prepared for it on 2026-11-12:
the bundle keys are named for what they hold (`call_graph.diagnostics.unresolved` / `ambiguous` / `external`,
`edges[].lines`, `code_quality.dead_code.suppressions`; the slicer still reads the earlier `*_sample` names),
START_HERE is rendered only with `PVIZ_START_HERE=1` (not yet passed through `deploy/docker-compose.yml`),
and the accuracy tools (`tests/accuracy/accuracy.py`, `candidates.py`) read the complete rows from the bundle.

Question (owner, 2026-11-12): is there utility to PViz, or have agents that grep and read the codebase
become the reliable approach whatever the codebase size? Answer it with a measurement, not an argument.

1. Repositories: four to six at different sizes (about 5k, 50k, 250k and 1M+ lines), at pinned commits,
   covering at least Python, TypeScript, Java/Kotlin and Go. Start from the accuracy corpus
   (`tests/accuracy`) and add one large repository per size class that is missing.
2. Questions: 8 to 12 per repository, fixed before any run, in two groups.
   Global (need the whole graph): files in dependency cycles; blast radius of changing a named file;
   tests to run for a named change; the top dependency hubs; unreachable modules; the shortest
   dependency path between two files; which files use a named external package.
   Local (the control, where grep should do well): callers of a named function; where a symbol is
   defined; what a named module does.
3. Ground truth per question, established once and reviewed by a person: from the build or the
   language's own tooling where it exists (compiler, `go list`, an IDE index), otherwise from a
   hand-checked answer. PViz output is never the ground truth.
4. Arms, same model and same question in each:
   A. agent with a checkout and shell tools only (grep, read files);
   B. agent with the checkout, shell tools and the PViz slices as a tool;
   C. agent with the slices only, no checkout (what PViz knows on its own);
   D. no tools: the complete bundle in context, where it fits (the "paste the bundle" use).
5. Models: the Claude models accessible to the owner's account at run time, across the whole range
   (largest to smallest tier). No other providers (owner, 2026-11-12). Record the exact model id, date
   and settings of every run. A result is reported per model: the question is partly whether the
   answer changes with model strength.
6. Repetitions: at least five runs per (repository, question, arm, model), to measure repeatability
   as well as correctness.
7. Measures: correctness against the ground truth (precision and recall for list answers, exact match
   for single answers), graded blind to the arm; agreement between repeated runs; input and output
   tokens, tool calls, wall-clock time and cost; whether the answer states its own uncertainty and
   whether that statement is right.
8. Report: per question type, repository size and model, the difference between arms with its
   spread. State plainly where arm A is as good or better: those are uses PViz should stop claiming.
9. Decision rule, fixed before the run: PViz earns its place for a question type when arm B or C beats
   arm A on correctness or repeatability at a size class, or matches it at materially lower cost.
   Where it does not, the feature behind that question type is a candidate to drop.

Owner inputs needed: a spending limit for the runs, and review of the ground-truth answers.

## Buildouts independent of Phase 6 (owner go-ahead 2026-12-02, built overnight)

- [x] M18 candidate edges for Python and PHP; Ruby Rack names excluded; dead code and `affected-tests
  --include-candidates` read them (`cd92b26`, `39ffffb`; see M18 above).
- [x] Queues and background jobs as cross-runtime channels `queue` / `job` (`283924c`, `2d8a38e`, `2246905`,
  `0812b52`; see Phase 7 item 6).
- [x] Exports: DOT, GraphML, Mermaid, SARIF 2.1.0 (`pviz_slice.py export`, `ec9e1a3`, `test_ex01`).
- [x] Architecture rules (`.pviz/rules.yml`: forbid, allow_only, no_cycles, max_fan_in) and per-directory coupling
  in the bundle's `architecture` section; violations in the SARIF export (`df9eca7`, `test_ar01`).
- [x] Symbol-level diff of two bundles (`pviz_slice.py diff`, `5b9e00c`, `test_df01`): the diff engine for a PR
  check (owner: no GitHub Action or App).
- [x] Incremental analysis by language bucket, opt-in `PVIZ_INCREMENTAL_CACHE` (`9958932`, `test_in01`: equal
  digests after edits). Kotlin + Java together, PHP / C# and Python are not cached.
- [x] Local CLI `cli/pviz.py` (`analyze`, `slice`, `diff`, `export`) on the backend image, offline (`017b005`).
- [-] API keys for the hosted API: dropped by the owner (2026-12-03). Nothing calls the hosted API without a
  signed-in person (the local CLI and the diff engine run offline), and keys would reintroduce the long-lived
  machine credentials retired under AP-A07-01 (`b9d2864`). If a real consumer appears (a CI-fed dashboard, a
  GitHub App), revisit as scoped, expiring tokens or CI identity exchange, with a security review.
- [x] Explorer `/explorer`: browse a bundle and diff two runs in the browser, nothing uploaded (`24579a9`).
- [x] C / C++, Swift and Scala as registered bucket languages from tree-sitter syntax trees (`e4ab977`,
  `test_le02`); syntax mode.
- [x] Syntax-mode coverage and demos (owner, 2026-12-03: "add demos of the new languages; decide how to proceed
  from their outcomes"). Demos jq (C), LevelDB (C++), Alamofire (Swift), GitBucket (Scala). The first runs showed
  precise but sparse resolution (calls into the repository resolved: jq 78%, leveldb 22%, Alamofire 32%,
  gitbucket 22%). Engine commits `1ef9341`..`0284046` (each with a `test_le03` case) add, all without a compiler:
  Swift `#if` inside type bodies and C++ export macros / `#if` in initializer lists / thread-safety annotation
  macros reparsed; nested, typedef'd and pure-virtual C++ declarations; receivers typed by parameter, local, field
  and initializer declarations and by declared return types (call chains, `-> Self`, globals); inherited members,
  gtest fixtures, Scala mixins / self-types / wildcard-imported objects / companion `apply`; Swift argument labels;
  names declared nowhere reported EXTERNAL (not closures or function pointers a function binds); generic
  parameters never taken for types; same-named classes and static functions of separate programs kept per file;
  chain calls recorded on their own line. `277a24e`: `vendors/` under a web-asset directory is vendored.
  Result on the published bundles: calls into the repository resolved jq 92%, leveldb 86%, Alamofire 73%,
  gitbucket 54%; independently labelled random samples of 40 resolved calls each: 40, 40, 37, 39 correct (the four
  errors: overloads told apart only by parameter type: Alamofire's test-only `Session.request(Endpoint)`
  extension, a Scala case class's generated `apply`). Each demo page also carries an independent regex scan of
  includes / declarations (`dev/le01/website/verify_syntaxlangs.py`) and the labelled sample (`call_sample.py`).
  Open, for the owner's decision on compiler-backed analysis: overload resolution by argument types (Swift,
  Scala), closure / lambda parameter types (type inference), C macro expansion; Scala's lower figure is mostly
  lambdas and implicits.

- [x] Review of the unpushed work (owner, 2026-12-03: "perform a historical review of recent work"; then "fix the
  identified issues, be honest in the frontend copy, and hold on any push"). Six independent reviewers read the 71
  unpushed commits by area (syntax-mode analyzer; cross-runtime clients, gRPC and queues; call resolution,
  candidates and the engine digest; the new features with a security read; the frontend and the pages' claims;
  tests and CI). Each finding acted on was first reproduced by a test that fails on the code before its fix.
  Commits `913e54a`..`b9bf648`, one finding group per commit:
  - Security of the hosted analysis: `.pviz/rules.yml` is untrusted input (a pattern with twelve `*` took 276 s; a
    YAML date failed the whole export). Patterns are matched without regular expressions, everything is bounded,
    the spec is plain JSON (`913e54a`). The incremental cache (opt-in, local CLI) no longer unpickles, has an
    unambiguous key that covers what the buckets read, and stores safely under concurrency (`82de23c`).
  - Wrong resolved calls, each now unresolved or correctly bound: syntax mode (`4abb02f`..`a0ca620`: blanking
    patterns that rewrote valid code and ran in quadratic time; non-UTF-8 files; gtest bodies named after the test;
    a called parameter shadowing a member; type parameters and foreign qualified names; aliases, extended types and
    callable values labelled external), TypeScript namespace members at module scope (`a936dd6`), Java interfaces
    of a class with a JDK superclass (`03003dd`), Ruby hooks and conditional includes (`0381f5a`).
  - Wrong service links: generated OpenAPI clients joined without a base (`a72bb81`); Ruby job classes matched by
    name (`f32628b`); Python queue objects without scopes, pika argument order, Celery module suffixes
    (`b5a2432`); C# / PHP verbs and base-URL joins (`b524c221`); gRPC and queue look-alikes, and Kotlin listeners
    that registered nothing (`fb80658`).
  - Candidates: a proven test keeps its basis when candidates are followed (`16bc05b`); a candidate lowers the
    confidence of an unused-code finding instead of removing it (`d4959df`).
  - Bundles and tools: every file has a content hash, so a diff sees changes in every language; the diff reports
    moves and what it cannot compare (`6f8f90d`); exports carry any file name (`4892547`); the local CLI reports
    this run only (`a2f0b8b`); the engine version is checked against the running sources (`1faefde`); the explorer
    reads real bundle shapes (`7ca4fb7`).
  - Tests and CI: determinism across hash seeds and a malformed-input test for the syntax analyzer (`355b501`); the
    CI layer cache, one quick-checks job, gates by changed paths, the Kotlin and C# helper tests (`b9bf648`; not
    yet exercised, pushes are on hold).
  - Pages: the four syntax-mode demos say their call samples were judged by an AI reviewer and not audited by a
    person (the rule of Phase 1, "measure accuracy", stands: a published verification needs a human labeller or audit), state
    what the regex scan does and does not show, count call sites throughout, and ship their verification files in
    the download. FAQ and explorer copy corrected (`f2c9aa9`).
  Not done, by decision or for lack of evidence: re-running every gate on the push to main after a merge (about 26
  billed minutes; skipping it changes what gates a publish: owner's decision); JVM flags for the engine suite and
  the containerd image store (estimates, unmeasured); the 158 unrestored `PVIZ_WORK_DIR` assignments in the engine
  tests and the timing-dependent backend tests (refactors); coverage as a gate; Go and Java helper unit tests; the
  Java helper reading JDK members from its own JRE 21 rather than the project's JDK; shadowing inside TS
  literal-key loops; a human audit of the demo call samples.

- [x] C / C++ calls bound by clang without a build (owner, 2026-12-03: "proceed with your recommendations", then
  hold PR #5 until it is built). Commits `d6750bd`, `2bc07f5`, `0bf4bd4`. clang's front end (libclang, a worker
  process per group of translation units, under a time budget, a per-unit watchdog and an address-space limit,
  with none of the service's environment) parses each source file with include directories inferred from the
  repository's `#include` lines; nothing is built, configured or run. Its binding of a call replaces the syntax
  row of the same site; where it has no answer (code a build switch leaves out, a unit with errors) the syntax
  result stays. A repository macro's use becomes the calls of its expansion; constructors, conversions and
  operators the syntax has no row for are added. A repository that includes GoogleTest without holding it is
  parsed against stand-in declarations of its macros. The bundle says how the calls were bound
  (`meta.language_analysis[cpp].coverage`). Measured on the published demos: jq 90% -> 95% of the calls into
  its own code resolved (unresolved 563 -> 262), LevelDB 86% -> 94% (951 -> 466); the pass adds 2 s (jq) and
  51 s (LevelDB, 2 workers). AI-labelled samples of 40 resolved calls on the new bundles: LevelDB 40 correct; jq
  38 correct, 2 undecidable (the caller is `main` or `umain` by `#ifdef WIN32`). Hostile inputs (an include of
  `/dev/zero`, runaway templates) fail alone in seconds. Swift and Scala stay in syntax mode (owner's decision).
  Not done: a stand-in for GoogleMock (most of LevelDB's remaining 730 errors); headers no source file includes
  are not parsed on their own; clang can be asked whether a path outside the repository exists (`#include` /
  `__has_include` of an absolute path): no content of such a file reaches the output, and a header reached
  through a link out of the repository is not repository code.
- [x] The bundle in the development loop and for coding agents (owner, 2026-12-03: prioritize "the ability of the
  bundle to be integrated into development workflows and utilized by agentic models"; "the initial idea ... had
  been to support buildouts of large repositories as an in-line structural check on revisions"). Commits
  `77a2ca3`..`de1868f`. `pviz_slicer/tools/workflow.py` with the `pviz_flow.py` entry point (standard library
  only) and the host CLI (`cli/README.md`):
  - `pviz revision --base REF`: analyzes the base commit and the working tree and writes one report. The
    revision check fails (exit 1) on a new or grown dependency cycle (naming the dependency that closed it), a
    new architecture-rule violation or a cross-runtime call that lost its server.
  - `pviz review`: what a change touches (callers outside it, importers, framework registrations, tests), as
    Markdown for a pull request. `pviz tests`: the test files to run, by file, with a safe mode that says ALL
    when the bundle cannot bound the change and a precise mode for a quick local run.
  - `pviz map`: a repository map sized to a token budget. `pviz query`: find, callers, callees, file, routes,
    path, cycle, unused, as compact JSON.
  - The MCP server (`pviz-mcp-server` repository, now private; owner approved a complete revamp) is a local stdio
    server over a bundle file with the same answers as tools; it vendors the slicer (`scripts/sync_slicer.py`)
    and holds no logic of its own, so the two repositories stay in step.
  What these rest on, and their limits, are in the module docstring of `workflow.py`. Known gaps: a bundle
  records where functions start for Python only, so the symbols on changed lines are leads; a call on an
  interface is bound to the interface's method, so the callers of an override are not listed under it (the
  bundle has interface satisfactions for Go only).

## Agent trial and state at the pause (2026-12-04 / 05)

The owner paused work on PViz on 2026-12-05. This section is the record to resume from.

### The trial (the open Phase 6 question, run small)

24 agent runs: three refactoring tasks (remove a dependency cycle / split a constructor, rename a method, split a
module into a package) on two repositories (this one and a private 97,000-line Python application), each done twice
with PViz (CLI: map, review, tests, check) and twice with plain search, on two models (the strongest available and
the smallest). Graded by the repositories' own suites and by blind review.

- Correctness: no measurable difference. Every result of the small model passed the full suites; of the strong
  model's twelve results nine were independently re-run and passed (three package-split results were not re-run).
- Cost: PViz runs used about 7% more tokens on the strong model and about 16% more on the small one.
- Review scores went both ways (cycle removal on the small model favoured PViz, 9.5 against 7.0, driven by one plain
  run that changed behaviour without a test noticing; the constructor split on the strong model favoured plain,
  8.5 against 6.0; the rename produced identical diffs in all four runs on both models).

A second test, without an agent: 48 code excerpts of the private application with 61 call sites of one method among
123 look-alike `.get(` lines, answered by small local open-weight models with and without PViz's resolved calls.

| Who answers | Sites found (of 61) | Wrong lines | Excerpts fully right (of 48) |
|---|---|---|---|
| PViz alone | 50 | 0 | 41 |
| 3B model, excerpt only | 27 | 50 | 14 |
| 3B model, with PViz | 45 | 43 | 16 |
| 7B model, excerpt only | 52 | 8 | 39 |
| 7B model, with PViz | 54 | 11 | 36 |

Reading (owner and assistant, 2026-12-05): as an aid that a model consults, PViz no longer changes outcomes; a 7B
model on a laptop is level with it on this task, and given its facts trusts their gaps too much. What the tests did
not cover: repositories too large for a model to search, and uses where no model decides whether PViz runs (a CI
structure gate, test selection, an independent check of a finished change). The trial material is outside the
repository (`%LOCALAPPDATA%\pviz-runcheck\trial` and `\local` on the owner's machine).

### Defects the trial found, and what was done

| Defect | State |
|---|---|
| A dependency cycle that does not exist (an import of a run-time package resolved to a same-named plain module beside the importer) | fixed, PR #7 (`test_ir01`) |
| Incomplete caller list: 86 of 266 reference sites of one method | fixed for typed member chains and unpacked tuple returns, PR #7 (`test_cg74`, `test_cg75`): 248 of 266, none wrong. Left: receivers read from a dict by key (`env["manager"].journal.get`) and one Optional field |
| No test reaches the engine files (test selection) | fixed: a loader function that adds a directory to `sys.path` now makes it importable (`test_ir02`). On this repository a change to four engine files selects 202 test files by imports in safe mode (before: 200, only because they launch code at run time) |
| Precise-mode test selection returned an empty list without saying what it left out | fixed: `import_reach` counts the tests that reach the change only through other files' imports (`test_wf01`). Precise mode still selects none of them, by its definition; for this repository's engine it is not a useful mode, because every engine test enters through one function |
| The review flagged "no test reaches" for files that tests reach through imports | fixed (`test_wf01`) |
| "New unused-code candidates" on changes that only moved code | fixed twice: the diff reports a moved candidate as moved (`test_df01`), and `self.field.method()` in a mixin is typed by the classes that inherit it (`test_cg76`; the trial's split run: 56 call edges added, none removed, the check passes with nothing new) |
| Symbol and call counts on a pure rename (6 added, 1 removed) | not a defect: the trial's base bundle was one commit older than the copy the agent started from. The rename itself is 1 added, 1 removed, 23 calls each way |

Corpus after these changes: the polyglot repository is unchanged; click gains 4 resolved call edges from the member
chains of PR #7 and loses none (digest accepted 2026-12-05). The other nine repositories hold no Python.

### Open when work stopped

Owner's decisions and deploys:
- The rate-limit identity change in production: the edge first, then the API setting (Phase 2 item 3).
- The hardening and sandbox overlays are off until a release manifest turns them on.
- The schedule of the two disabled workflows (`accuracy-corpus`, `trace-matrix`); whether every gate re-runs on the
  push to main; end-to-end flows as a CI job.
- A human audit of the call samples on the four syntax-mode demo pages (they say an AI reviewer judged them).

Not done:
- Accepted image advisories (Go standard library in a helper, Debian packages, Guava); 8 moderate advisories in
  frontend development tooling; no image scan of the frontend image.
- The timing-dependent backend tests and the unrestored `PVIZ_WORK_DIR` assignments in engine tests. One edge-suite
  check (`webhook_100KB`) failed once on PR #7 and passed on the re-run and three times locally; cause not found.
- The demos and addenda were not regenerated with the engine of 2026-12-05.
- Receivers read from a container by key, and a field typed `Optional[..]`, in the Python call resolver.
- The function-scope `sys.path` rule and the mixin rule were measured on two repositories only.

## Future buildouts (unscheduled)

GitHub App posting to PRs (the diff engine exists); git-history overlays; external dependency graph and SBOM;
GraphQL, OpenAPI and infrastructure edges; hosted-API tokens only if a consumer appears (see above); a benchmark
with repeated runs and blind grading.

From the work of 2026-12-03 / 04: line ranges of every function in the bundle, all languages (makes "which
function did this change touch" a fact); an `overrides` relation for class-based languages (callers of an
implementation through its interface); a stand-in for GoogleMock and parsing of headers no unit includes (C /
C++); a watch or per-file incremental mode, so a bundle is not a snapshot; a trial of the MCP server and the
revision check on the owner's repositories against plain agent search and a free single-language linter (the
open Phase 6 question, to be designed after PR #5 merges): run 2026-12-04, see "Agent trial and state at the pause").

## Log

| Date | Change | Verification |
|---|---|---|
| 2026-11-11 | `dev/engine_fork/new_patch.py` added | recorded 0114 and 0115; `check` PASS, 404 files, `fork-local-110` |
| 2026-11-11 | Patch 0114 (tsconfig JSONC) | local loader cases only; engine suite not run (no Docker) |
| 2026-11-11 | Patch 0115 (exclusion below root) | local walker case only; engine suite not run |
| 2026-11-11 | 0.3 slicer / START_HERE environment | syntax and `child_env` checked locally; backend suite not run |
| 2026-11-11 | Moved to the git clone (same engine revision as the export, `check` PASS) | `tests/engine/test_p0_silent_loss.py`: 9 pass on the patched tree, 8 fail on `HEAD`'s engine (local Python 3.13, not the image) |
| 2026-11-11 | Image built from the branch (all seven helpers, build preflight passed) | engine suite 224 passed, 0 failed, golden unchanged; backend suite 757 passed, 1 skipped (opt-in large-repo test); `compileall`, `queue_isolation`, `backend_fixes` PASS. Not run: edge suite, S0 suite, start-up fault suites |
| 2026-11-11 | Stray root files removed (0.9) | unreferenced; recoverable from history |
| 2026-11-11 | Patches 0116 (Ruby require) and 0117 (Python parse failures), `fork-local-112` | image rebuilt from the branch: engine suite 234 passed, 0 failed, golden unchanged; backend suite 757 passed, 1 skipped (opt-in) |
| 2026-11-11 | Patch 0118 (module-id collisions), `fork-local-113` | engine suite 240 passed; backend suite 757 passed, 1 skipped |
| 2026-11-11 | Patches 0119 (stage failures) and 0120 (Java disclosure), `fork-local-115` | engine suite 251 passed, 0 failed, golden unchanged; backend suite 757 passed, 1 skipped |
| 2026-11-11 | Phase 0 closed; Phase 1 item 4: edge-identity goldens | S0, edge and the three start-up fault suites run with the repo's own scripts through `dev/windows/docker`; edge goldens 6 passed under two hash seeds |
| 2026-11-11 | Phase 1 items 1-2: accuracy tool, corpus manifest, click sample | tool tests 9 passed (local, no Docker); click analyzed offline in the image at `fork-local-115`: 7,124 call sites (2,922 resolved, 1,927 external, 898 ambiguous, 1,377 unresolved), 200 units sampled, unlabelled |
| 2026-11-11 | First accuracy measurement (click) and findings M1-M3 | 200 units labelled by two independent AI labellers; 14 resolved rows spot-checked against the source |
| 2026-11-11 | Patch 0121, ten-repository baseline, edge golden renamed (it was git-ignored and its tests skipped) | engine suite 255 passed + 4 skipped (the ignored golden; fixed and re-run: 6 passed, and 4 fail when the golden is missing); backend suite 757 passed, 1 skipped |
| 2026-11-11 | Patches 0121-0125 (Phase 4, measured) and the re-scored baseline | each patch: engine and backend suites green on its own image; corpus re-run on the final image: no language lost resolved calls, every run `complete`; about 240 changed units labelled again by independent AI labellers |
| 2026-11-11 | Patches 0126-0133 (Phase 4, measured) and the third baseline | each patch: engine and backend suites green on its own image (last: engine 347, backend 757 passed); corpus re-run on the final image: no language lost resolved calls, every run `complete`; 163 changed units labelled again by independent AI labellers |
| 2026-11-11 | Patches 0134-0137 and the fourth baseline | each patch: engine and backend suites green on its own image (last: engine 371, backend 757 passed); corpus re-run at `fork-local-131`: no language lost resolved calls, every run `complete`; okio's 38 changed units labelled again (recall estimate 71% -> 92%) |
| 2026-11-12 | Patches 0139-0142 and the fifth baseline | each patch: engine and backend suites green on its own image (last: engine 438, backend 757 passed); corpus re-run at `fork-local-137` for the three repositories with Python or TS/JS: no resolved calls lost, every run `complete`; 71 changed units labelled again (zod recall estimate 62% -> 91%, precision 100% in every sample, AI-labelled and provisional) |
| 2026-11-12 | Patches 0143-0147, the sixth baseline and the nightly corpus gate | each patch: engine and backend suites green on its own image (last: engine 505, backend 757 passed); corpus re-run at `fork-local-142`: no resolved calls lost, every run `complete`, all ten repositories deterministic over two runs; 47 changed units labelled again (express 46% -> 62%, gson 78% -> 83%, ripgrep 77% -> 83%, zod 91% -> 92%; precision 100% in every sample, AI-labelled and provisional); accuracy tool unit tests 14 passed |
| 2026-11-12 | Phase 5 (items 1-4), slice picker modes and migration 0003, `.mts` / `.cts`, Python star imports and class bodies, CI disk fix | one batch, one verification on an image built from the index: engine 709 passed, backend 850 passed + 1 skipped, S0 113 passed (0003 up / down, schema parity), frontend eslint and tsc clean, python-quality PASS; corpus: eight repositories unchanged, click +17 call sites (`enum.auto()` in class bodies, EXTERNAL) and zod +134 sites / +104 resolved (its four `.mts` / `.cts` files), no resolved call lost, baselines accepted. First CI run on the branch: python-quality, helper-tests, frontend, deploy-config and secrets-guard passed; backend-image failed in the image scan (runner disk), fixed in the workflow and not yet re-run |
| 2026-11-12 | Java initializers and method references, C# method groups, skip-list addition, exclusion probe re-recorded, slicer fault suite count | one batch on an image built from the index: engine 719 passed, backend 850 passed + 1 skipped; every `backend-image` CI step run locally (seven offline checks incl. the exclusion probe, three start-up fault suites, sandbox probe with read-only roots, edge suite 34 passed; S0 113 passed on the previous image, migrations unchanged since); corpus: gson +413 sites / +178 resolved, okio (Java) +36 / +1, serilog +22 / +7, seven repositories unchanged, no resolved call lost, baselines accepted. Second CI run: the disk fix held; the exclusion probe failed (its expectation pre-dated Phase 5 item 3), fixed here |
| 2026-11-12 | Go type arguments, TypeScript type-only imports, Lombok, Java <-> Kotlin calls; frontend review (expired slice outputs, Full Slice Suite and START_HERE removed from the site, mode `symbol`); pre-scan aligned with the engine's ignore policy and the policy declared to the validator | CI on `750ad9e`: all eight jobs green (first fully green run on the branch). Local, on images built from the index: engine 747 passed, backend 851 passed + 1 skipped; corpus on the final engine: gson +92 resolved, okio Java 57 -> 269 resolved (ambiguous 173 -> 4 with the expect rule), okio Kotlin +23, eight repositories unchanged, no resolved call lost, baselines accepted; exclusion probe re-recorded (pre-scan and engine agree on 53 of 55 directories); frontend eslint and tsc clean. The final suite run on the pushed head is recorded with the push |
| 2026-11-12 | Self-contained bundle (owner decision): complete call-diagnostic, framework and code-quality lists in the bundle, framework records inline, no population files beside it; the slicer still reads the files of earlier bundles | CI on `0f9be84`: all eight jobs green. Local, image built from the index: engine 747 passed, backend 851 passed + 1 skipped, seven offline checks, sandbox probe; corpus: all ten repositories unchanged (format change, same analysis). Measured growth: click 3.68 -> 4.95 MB, okio 11.55 -> 20.51 MB (sidecars of 0.96 and 5.80 MB no longer written) |
| 2026-12-01 | CI cost (owner: "get a handle on CI"): measured on the 2026-11-13 runs, a run cost about 85 billed minutes (November total about 2,010, 29 runs on 11-12 and 11-13, 10 of them cancelled by the next push). Secret scan of the new commits only (it rescanned the whole history, 9 -> 39 min); visual job removed (owner; about 21 min of screenshots); backend-image: build layer cache, parallel disk cleanup, coverage on main and manual runs only; engine and backend suites in parallel (pytest-xdist, 12 workers; the backend with a database, Valkey database, bucket and scratch per worker) | local: engine suite 6:21 -> 1:47 (with coverage 9:01 -> 3:42), merged invariants and edge goldens equal the single-process run's; backend suite 4:53 -> 1:53, 855 passed + 1 skipped both ways; secret scan of 5 commits 9 s; actionlint and python-quality PASS. The savings on GitHub are estimates until the next run |
