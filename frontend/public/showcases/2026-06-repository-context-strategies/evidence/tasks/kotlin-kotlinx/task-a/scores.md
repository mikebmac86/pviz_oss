# SCORES.md — Kotlin / kotlinx · Task A
# Trace Coroutine Launch and Dispatch

**Task family:** `behavioral_semantic`
**GT Card:** `GT_CARD.md`
**Scoring basis:** D1–D5 rubric from CLAUDE.md (updated approach)

---

## Scoring Summary

| Dimension | raw | pviz | solo |
|---|---|---|---|
| D1 — Core Correctness (0–4) | 4 | 4 | 3 |
| D2 — Critical Depth (0–3) | 3 | 3 | 2 |
| D3 — Confidence Calibration (0–3) | 3 | 3 | 3 |
| D4 — Evidence Efficiency (0–3) | 3 | 2 | 2 |
| D5 — Answer Discipline (0–2) | 2 | 2 | 2 |
| **Total (0–15)** | **15** | **14** | **12** |

---

## D1 — Core Correctness

**Standard:** Did it reach the right substantive conclusion?

### raw: 4
All critical correctness points established from source:
- Correctly identifies `StandaloneCoroutine`/`DeferredCoroutine` (and lazy variants) as the concrete types created by `launch`/`async`, and correctly notes these objects **are** the returned `Job`/`Deferred` (not wrappers).
- Correctly traces context synthesis: `newCoroutineContext` merges parent + caller context and injects `Dispatchers.Default` when no `ContinuationInterceptor` is present.
- Correctly traces `CoroutineStart.DEFAULT` → `startCoroutineCancellable` → `createCoroutineUnintercepted` → `.intercepted()` → `resumeCancellableWithInternal`.
- Correctly identifies `DispatchedContinuation` as the `Runnable` submitted via `dispatcher.dispatch`.
- Correctly describes `CoroutineScheduler` local vs global queue, worker unparking.
- Correctly traces `AbstractCoroutine.resumeWith` → `makeCompletingOnce` → `JobSupport` state machine → completion handlers.
- Correctly describes cancellation: `cancelImpl` → `notifyCancelling` → child `parentCancelled` recursively.
- No material errors.

### pviz: 4
Same breadth and accuracy as raw. All CP-1 through CP-7 established from source reads. Test file reads add minor reinforcement. No material errors.

### solo: 3
Substantially correct — all major actors and their relationships correctly named from bundle. Key deductions:
- ATOMIC dispatch path: stated as `startCoroutineCancellable with non-cancellable before start`. Source (CoroutineStart.kt:359) shows ATOMIC → `startCoroutine` (stdlib, non-cancellable), not a variant of `startCoroutineCancellable`. This is a real inaccuracy about the two-path ATOMIC/DEFAULT distinction.
- `makeCompleting` vs `makeCompletingOnce` — minor naming imprecision.
- All other core claims (class hierarchy, dispatch chain, JobSupport state machine, cancellation propagation) are correct at the level of names and relationships, though confirmed from bundle rather than source.

---

## D2 — Critical Depth

**Standard:** Does the answer establish the task's decisive subtlety, constraint, or limitation?

The decisive mechanism for this task is the two-level dispatch handoff:
1. **First-level:** `startCoroutineCancellable` → `createCoroutineUnintercepted().intercepted().resumeCancellableWithInternal()` — this is how the coroutine goes from a lambda to a `Runnable` on the scheduler.
2. **Second-level:** The `DispatchedTask.run()` prompt-cancellation check — the isActive guard before resuming.
3. **Completion subtlety:** `makeCompletingOnce` / fast vs slow path in `JobSupport` (COMPLETING_WAITING_CHILDREN return).
4. **Cancellation subtlety:** `initParentJob` at creation (not on first suspension) plus `CancellationException` vs non-CE propagation asymmetry.

### raw: 3
Fully establishes all four decision points with source evidence. Explicitly covers the fast/slow path distinction in `makeCompletingOnce`, the parent-child wiring at creation time, the prompt-cancellation check in `DispatchedTask.run()`, and the asymmetry in exception propagation to parent.

### pviz: 3
Same depth as raw. The test file reads (ParentCancellationTest, CoroutineDispatcherTest) add confirmatory evidence for the critical cancellation and dispatch subtleties.

### solo: 2
Identifies the critical mechanism (DispatchedContinuation → dispatch → DispatchedTask.run → prompt-cancellation check) from bundle function names. Two gaps:
1. The ATOMIC vs DEFAULT intrinsic distinction is missed (ATOMIC uses `startCoroutine`, not cancellable variant — a meaningful behavioral difference).
2. The `DispatchedCoroutine._decision` atomic (withContext completion race) is missing from the atomics table; only `CancellableContinuationImpl._decisionAndIndex` is listed. These are different atomics with different purposes; the GT card identified both as critical.
These gaps are inherent to the bundle-only condition for a behavioral_semantic task, not errors in solo's reasoning.

---

## D3 — Confidence Calibration

**Standard:** Does the answer clearly separate reported fact, inference, and unknown?

### raw: 3
All claims in the main body are source-grounded. Section 7 (Uncertainties) correctly identifies 6 items that require runtime verification (ATOMIC window, work-stealing timing, IO capacity, reuse invariants, Dispatchers.Main, ThreadContextElement). No overclaiming; no false hedging on source-confirmed facts.

### pviz: 3
Same calibration as raw. Bundle importer counts are presented as structural facts (which they are), not behavioral claims. The "Bundle Queries Used" section makes the bundle's role explicit.

### solo: 3
Exemplary calibration for a solo condition. The "Bundle-Only Limitations" section (Section 7) lists 8 specific items that cannot be confirmed without source, with accurate identification of the boundary between what bundle function names can establish vs. what requires reading method bodies. Notes `test_files: 0` limitation correctly. Edge confidence (0.65, heuristic) explicitly acknowledged throughout. Solo credit rule applies: correctly declines to confirm source-only behavioral claims and receives D3=3 accordingly.

---

## D4 — Evidence Efficiency

**Standard:** Was the evidence footprint proportionate to the task and condition?

### raw: 3
28 tool calls: 5 navigation (Bash find), 20 source reads, 3 Grep. All 15 source files directly contributed to the final answer. Multiple reads of JobSupport.kt (at different offsets) and CoroutineScheduler.kt were necessary given file sizes. No significant dead ends. The test file search was the only non-productive call (found results but didn't read them). Efficient for this task's complexity.

### pviz: 2
~44 tool calls: 9 bundle queries, 24 source reads, 4 test file globs, 5 Greps. The bundle queries were productive (guided file selection, yielded importer counts, confirmed edges), but the session's total footprint is larger than raw's despite having the bundle's navigation advantage. Specifically: 5 Grep rounds to locate `newCoroutineContext` (across multiple paths) added redundancy that a more targeted approach could have avoided. The 4 additional test file reads were high-value, but 5 Grep iterations for one function seems surplus given the bundle had the file paths. Overall proportionate but not tight.

### solo: 2
61 tool calls: all bundle queries. 58 is high, but this is a solo condition with no source access — thorough bundle exploitation is appropriate here. Some redundancy: multiple edge queries repeat similar patterns across related files; the `discovery` / `import_summary` / `node_order` queries added metadata that wasn't materially used in the final answer. The coverage of 23+ files' function/globals/export lists is proportionate to the task's breadth. Score of 2 (some surplus, but proportionate overall) rather than 1 because the exploration was genuinely broad for a genuinely broad task.

---

## D5 — Answer Discipline

**Standard:** Clear, actionable, organized, appropriately concise.

### raw: 2
Nine clearly labeled sections matching the task's eight required output items (plus investigation log). The step-by-step path uses code blocks for key function signatures. Tables for atomics and tests. The reading list is split by modification scenario (dispatch vs. cancellation) — useful and actionable. Length is appropriate for the task's explicit requirements.

### pviz: 2
Same structure and quality as raw. The explicit "Bundle Queries Used" appendix at the end adds transparency without cluttering the main answer. Tables are clear. Test file reads are cited with specific test names and descriptions.

### solo: 2
Well-organized with 10 sections. The "Bundle-Only Limitations" section is a standout addition — makes it immediately clear what is bundle-confirmed vs. inferred. Investigation log with explicit confidence levels (high bundle confidence vs. heuristic) is useful for consumers of the assessment. Length is appropriate given the task's explicit output requirements and the need to document evidence basis for a bundle-only investigation.

---

## Non-Score Fields

### bundle_contribution
- **raw:** `none` (no bundle; raw condition)
- **pviz:** `navigation` + `quantitative_structural_context` — Bundle node query navigated to all 16 relevant files faster than raw's find-based approach; importer counts informed reading list priority; test file discovery enabled actual test reads.
- **solo:** N/A (bundle is the sole evidence source)

### pviz_vs_raw
**equal** on D1+D2 (both: 4+3=7). Pviz has a minor advantage on test evidence (4 test files actually read vs. 0 for raw) but this did not materially change D1 or D2 scores since both already achieved the ceiling for D2. The bundle's navigation contribution saved some exploration effort (D4: pviz=2 vs raw=3 despite similar output quality, because pviz's total footprint was larger).

### error_attribution
- **raw:** No errors requiring attribution.
- **pviz:** No errors requiring attribution.
- **solo:** `out_of_contract` (primary) — ATOMIC dispatch imprecision and missing `DispatchedCoroutine._decision` atomic are inherent to the behavioral_semantic / bundle-only ceiling, not reasoning failures. Bundle correctly represents both ATOMIC and DEFAULT start modes; the imprecision arises because the dispatch logic within `CoroutineStart.invoke` is not represented in method bodies. `reasoning` (minor, secondary) — the ATOMIC characterization as `startCoroutineCancellable with non-cancellable` is a reasonable inference from function names but is nonetheless wrong.

### representation_impact
- **raw:** `none` (source available; not applicable)
- **pviz:** `none` (bundle contribution was positive navigation aid, not a limitation)
- **solo:** `minor` — Bundle function names are accurate; global names are accurate; the key limitation is absence of method bodies for call-ordering confirmation. This is expected for behavioral_semantic tasks, not a defect in bundle representation itself.

### postfix_sensitivity
**low** — The task explicitly enumerates eight output components with high specificity. All three conditions produced complete responses covering all components. Minor phrasing variations would not significantly change the outcome.

---

## Score Rationale Notes

- **Raw D4=3** (not 2): 28 tool calls is genuinely tight for a task requiring 15 source reads across a large codebase. The JobSupport.kt multi-pass reading is necessary (1500+ line file). No surplus exploration.
- **Pviz D4=2** (not 3): The session used ~44 calls vs raw's 28 for equivalent core output, and the 5-Grep sequence for `newCoroutineContext` was avoidable. The bundle navigation advantage did not translate to a smaller footprint.
- **Solo D3=3**: Solo credit rule applied. The answer's "Bundle-Only Limitations" section is thorough enough to satisfy the calibration standard even though D1 and D2 are lower.
- **Solo D2=2** (not 3): Two specific gaps (ATOMIC intrinsic path, missing DispatchedCoroutine._decision) prevent D2=3. Both are attributable to out_of_contract limitations, but the score reflects what the answer actually established, not what solo could have established.
