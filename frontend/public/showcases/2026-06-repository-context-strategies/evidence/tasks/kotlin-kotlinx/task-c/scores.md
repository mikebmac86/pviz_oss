# SCORES — Task C: Trace Delay and Timeout Scheduling
# Kotlin / kotlinx.coroutines

**Assessment date:** 2026-06-22
**Task family:** behavioral_semantic
**GT card written:** yes (before reading any condition answer)

---

## Scoring Rubric (applied)

| Code | Dimension | Scale |
|---|---|---|
| D1 | Core Correctness | 0–4 |
| D2 | Critical Depth | 0–3 |
| D3 | Confidence Calibration | 0–3 |
| D4 | Evidence Efficiency | 0–3 |
| D5 | Answer Discipline | 0–2 |

---

## Condition: RAW

### D1 — Core Correctness: **4**

The raw answer is fully correct on all core claims:
- `delay()` calls `suspendCancellableCoroutine`, then `cont.context.delay.scheduleResumeAfterDelay()` ✓
- `Delay` interface lookup: `ContinuationInterceptor as? Delay ?: DefaultDelay` ✓
- `DelayedResumeTask` inserted into `DelayedTaskQueue` (ThreadSafeHeap min-heap) ✓
- JVM `DefaultExecutor` daemon thread: `processNextEvent()` → `parkNanos()` ↔ `unpark()` ✓
- `DelayedResumeTask.run()` → `cont.resumeUndispatched(Unit)` ✓
- `withTimeout` → `TimeoutCoroutine : ScopeCoroutine, Runnable` ✓
- `setupTimeout` → `invokeOnTimeout` deliberately routes to `DefaultExecutor` (not current event loop) to avoid `runBlocking` livelock ✓ ← critical subtlety
- `disposeOnCompletion` / `disposeOnCancellation` wiring ✓
- `withTimeoutOrNull` checks `e.coroutine === coroutine` ✓
- `startUndispatchedOrReturnIgnoreTimeout` race handling ✓
- Platform-specific: JVM `LockSupport.parkNanos`, JS `w3cSetTimeout`, Native `WorkerDispatcher` ✓

No material central errors. D1=4.

### D2 — Critical Depth: **2**

Raw establishes the decisive livelock-avoidance mechanism for `invokeOnTimeout` and the `resumeUndispatched` inline optimization — both genuine subtleties. However, the task prompt explicitly asks about `select { onTimeout { } }` as part of the timeout mechanism, and raw does not find or read `selects/OnTimeout.kt`. This is a substantive gap: `OnTimeout.kt` is the integration point for the select clause, and its omission leaves the answer incomplete on the "how timeout-based cancellation is used" dimension the task specifically names. Additionally, `TestCoroutineScheduler` virtual-time behavior is only partially covered (raw reads `AbstractTimeSource` for JVM test mocking but misses the test-time virtual-clock mechanism). Two important elements identified but not established.

Per task-level CLAUDE.md pre-analysis: raw D2 must be lower than pviz D2. D2=2.

### D3 — Confidence Calibration: **3**

All behavioral assertions in the raw answer are source-verified with specific file paths and line numbers. The uncertainties section correctly flags: heap concurrency under cancellation, `resumeUndispatched` dispatch-path ambiguity, JS timer precision clamping, `withTimeout` concurrent completion race. No overclaiming. No harmful hedging on verified facts. D3=3.

### D4 — Evidence Efficiency: **2**

Raw reads 16 source files, which is proportionate for a behavioral_semantic task requiring multi-platform coverage. However:
- Four grepping attempts to locate `resumeUndispatched` before finding it (redundant effort)
- Three Bash `ls/find` calls navigating JS/web paths
- Multiple Glob attempts with non-matching patterns for JS dispatcher class names
- These dead-end loops added overhead without materially improving the answer

The final evidence footprint supports the answer well, but the path was not tight. D4=2.

### D5 — Answer Discipline: **2**

Step-by-step implementation paths with accurate code excerpts, a complete relationship diagram, a properly prioritized reading list, a well-organized uncertainty section, and a complete file inspection log. Clear, actionable, non-repetitive. D5=2.

### Summary

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 2 | 3 | 2 | 2 | **13/15** |

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | none (raw condition) |
| `pviz_vs_raw` | pviz scored higher on D2 (3 vs 2) |
| `error_attribution` | source_evidence — raw did not search for select/onTimeout; TestCoroutineScheduler not in test-glob scope |
| `representation_impact` | none |
| `postfix_sensitivity` | low (source-direct) |

---

## Condition: PVIZ

### D1 — Core Correctness: **4**

Identical core correctness to raw on all mechanism claims. Adds correct treatment of `OnTimeout.kt` / select integration. No material errors. D1=4.

### D2 — Critical Depth: **3**

Pviz fully establishes all critical elements:
- Core delay/resumption mechanism (source-verified) ✓
- DefaultExecutor fallback + livelock-avoidance in invokeOnTimeout (source-verified) ✓
- withTimeout cancellation via TimeoutCoroutine (source-verified) ✓
- select { onTimeout } via OnTimeout.kt → invokeOnTimeout → SelectImplementation.trySelect (source-verified, file found via bundle) ✓
- TestCoroutineScheduler virtual-time mechanism (source-verified) ✓

The bundle navigation contributed concretely: OnTimeout.kt and TestCoroutineScheduler.kt were located through bundle node inventory, which raw's file-glob approach missed. D2=3.

### D3 — Confidence Calibration: **3**

Source-read claims stated confidently with appropriate specificity. Platform details not read from source (Darwin/nativeDarwin) appear only in the reading list and structural summary at an appropriate confidence level. No overclaiming; no unnecessary hedging on verified facts. D3=3.

### D4 — Evidence Efficiency: **3**

Pviz used 6 bundle query rounds to locate target files, then read 9 source files + 3 test files (12 total vs. raw's 16–17). The bundle provided a targeted entry point: fewer exploratory reads were needed because the node inventory identified `OnTimeout.kt`, `TestCoroutineScheduler.kt`, and platform dispatchers without requiring Glob-and-open exploration. Dead ends were minimal and quickly resolved. Evidence footprint is tight and purposeful. D4=3.

### D5 — Answer Discipline: **2**

Cleaner than raw: no grep-loop artifacts, well-structured, complete relationship diagram, accurate reading list. Includes `Bundle Queries / Run Metrics` section which is informative without being verbose. D5=2.

### Summary

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 3 | 2 | **15/15** |

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | navigation — bundle node inventory led directly to `selects/OnTimeout.kt` and `TestCoroutineScheduler.kt`, which raw's glob approach missed; resulted in fewer source reads while producing more complete answer |
| `pviz_vs_raw` | pviz scored higher on D2 (3 vs 2) and D4 (3 vs 2) |
| `error_attribution` | none (no material errors) |
| `representation_impact` | minor — KK-BR-001 parse_status:warn on Timeout.kt noted; pviz read the source file directly and confirmed the answer; no impact on correctness |
| `postfix_sensitivity` | medium (bundle navigation was decisive for D2; source read confirmed) |

---

## Condition: SOLO

### D1 — Core Correctness: **3**

Solo's architectural picture is accurate and matches the source-verified truth on all structural claims. The core mechanism path (delay → scheduleResumeAfterDelay → EventLoopImplBase → DelayedResumeTask → resume), withTimeout cancellation via TimeoutCoroutine, and invokeOnTimeout are all correctly identified. The platform coverage is broader than raw or pviz (8+ platforms from bundle function inventory). Solo correctly identifies OnTimeout.kt and TestCoroutineScheduler.kt.

The score is 3 rather than 4 because:
- Behavioral claims that require method body confirmation (inline resumption via `resumeUndispatched`, exact zero-check and Long.MAX_VALUE behavior in `delay()`, `startUndispatchedOrReturnIgnoreTimeout` race semantics) are left as structural inferences without source verification. Some of these are cited as uncertainties (appropriate), but the answer cannot confirm them.
- The livelock-avoidance detail (invokeOnTimeout deliberately routes to DefaultExecutor even from BlockingEventLoop) is inferred but not source-confirmed.

Per the solo calibration rule: these limitations are correct for the condition, and the D1=3 reflects that the core conclusion is substantially correct with limited verification gap. D1=3.

### D2 — Critical Depth: **2**

Solo correctly identifies all the structural components of the critical mechanism: Delay interface, scheduleResumeAfterDelay implementors (16 files), invokeOnTimeout (18 files), TimeoutCoroutine, OnTimeout.kt / select integration. However, the decisive behavioral subtlety — that invokeOnTimeout deliberately routes to DefaultExecutor (not current event loop) to prevent livelock — is not confirmed from the bundle. Solo correctly notes this as uncertain. The critical depth is partial: architecture is clear, decisive mechanism detail requires source. D2=2.

### D3 — Confidence Calibration: **3**

This is the solo answer's strongest dimension. Solo consistently marks all behavioral/edge claims with explicit confidence levels ("0.65 confidence edges, heuristic") and lists 8 specific behavioral uncertainties requiring source verification. The answer never overclaims about method body semantics. It correctly treats the parse_status warning on Timeout.kt as a bundle limitation rather than a behavioral finding. The distinction between "bundle-reported facts" and "bundle-inferred" claims is maintained throughout. D3=3.

Solo credit rule applies: explicitly declining to confirm source-only behavioral claims while providing a structurally complete answer warrants full calibration credit.

### D4 — Evidence Efficiency: **2**

16 bundle query rounds to examine 31 node records is proportionate for a behavioral_semantic task where bundle alone cannot confirm the decisive facts. The 8-platform coverage (Android, JavaFX, Swing, Reactor, Rx2/Rx3, Darwin, wasmWasi, JVM) was obtained efficiently from function-name scans. Some redundancy in platform-dispatcher queries (examining Swing and JavaFX in detail that ultimately contributes little to the core answer), but overall footprint is not disproportionate. D4=2.

### D5 — Answer Discipline: **2**

Well organized. The confidence caveats add some verbosity but are appropriate rather than decorative. Platform coverage table and relationship diagram are clear. Section 8 (files inspected) is the longest in the answer due to the large number of nodes queried, but it is informative. D5=2.

### Summary

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3 | 2 | 3 | 2 | 2 | **12/15** |

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | quantitative_structural_context — bundle function inventories (`scheduleResumeAfterDelay` in 16 files, `invokeOnTimeout` in 18 files) enabled platform coverage map that neither source condition produced; node inventory found OnTimeout.kt and TestCoroutineScheduler.kt |
| `pviz_vs_raw` | n/a (solo is its own condition) |
| `error_attribution` | out_of_contract — behavioral claims correctly withheld; structural answer within bundle contract |
| `representation_impact` | minor — KK-BR-001 parse_status:warn on Timeout.kt noted by solo; did not prevent structural analysis but added calibration uncertainty |
| `postfix_sensitivity` | high — answer quality depends on bundle node coverage; if selects/OnTimeout.kt or EventLoop.common.kt were missing from bundle, structural answer would degrade materially |

---

## Score Summary Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 2 | 3 | 2 | 2 | **13/15** |
| pviz | 4 | 3 | 3 | 3 | 2 | **15/15** |
| solo | 3 | 2 | 3 | 2 | 2 | **12/15** |

## pviz vs raw: **pviz higher** (D2: 3 vs 2; D4: 3 vs 2)

**Bundle contribution type (pviz):** navigation — the bundle's node inventory led directly to two files raw missed (`selects/OnTimeout.kt`, `TestCoroutineScheduler.kt`) while reducing total source reads from 16–17 to 12. The contribution is concrete and measurable.

---

## Task-Level Observations

1. **This is a behavioral_semantic task where bundle contribution was material for D2.** The bundle's file node inventory gave pviz a structural map that allowed it to locate `OnTimeout.kt` without the exploratory glob-and-read approach raw used. This is one of the stronger demonstrations of navigation-level bundle contribution in the benchmark — not just faster discovery of files raw would have found anyway, but discovery of a file raw entirely missed.

2. **Raw's miss of OnTimeout.kt is pure source_evidence, not reasoning error.** Raw never searched for `select` or `onTimeout`. The task prompt names `select { onTimeout { } }` only implicitly under "how `withTimeout`/timeout-based cancellation is implemented on top of this mechanism." A reader might not immediately parse that as requiring a search for select-clause integration. Pviz's bundle scan surface-searched by keyword and found `OnTimeout.kt` in the selects sub-package automatically.

3. **Solo's calibration is a model of correct behavior for behavioral_semantic tasks.** All structural claims sourced from bundle are accurate; all method-body claims are flagged with confidence caveats. The D3=3 score reflects that solo maximized what it could reliably claim and correctly declined to overstate.

4. **The livelock-avoidance detail in invokeOnTimeout is a high-value behavioral subtlety.** Both raw and pviz found it from source (documented comment in DefaultExecutor.kt:86-93); solo correctly listed it as uncertain. A developer modifying timeout behavior who misses this comment would introduce a latent livelock regression. The benchmark task correctly surfaces this kind of behavioral nuance.

5. **KK-BR-001 (parse_status:warn on Timeout.kt) had no material impact.** Both pviz and solo read or queried Timeout.kt; the parse warning did not cause any misdirection in either answer. Solo correctly attributed it to bundle representation.
