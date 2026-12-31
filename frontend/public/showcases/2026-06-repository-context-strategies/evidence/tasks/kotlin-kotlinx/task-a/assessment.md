# ASSESSMENT.md — Kotlin / kotlinx · Task A
# Trace Coroutine Launch and Dispatch

**Task family:** `behavioral_semantic`
**Sessions assessed:** raw (`abc7fd9b`), pviz (`3dda5080`), solo (`90b94f0c`)
**Assessed against:** `GT_CARD.md` (written before reading any condition answer)

---

## Task Prompt (from raw JSONL, first user message)

> Investigate the implementation path for how `launch`/`async` create a coroutine and a
> `Job`/`Deferred`, how the `CoroutineContext`/`CoroutineScope` determines the dispatcher,
> how the dispatcher schedules execution onto a thread, how completion/cancellation updates
> the `Job`/`Deferred` and notifies waiters, and how cancellation propagates. Provide a
> source-grounded end-to-end summary, a reading list, step-by-step path, type relationships,
> synchronization/atomics, tests, uncertainties, and inspected files.

This is a broad, multi-part behavioral/semantic task that requires reading method bodies and
call-ordering across the coroutines source tree. Solo ceiling is architectural orientation;
behavioral details (exact call ordering, atomics internals) require source.

---

## RAW CONDITION — Session abc7fd9b

### Session Metadata
- Cost: $1.72 | Duration: 5m 5s wall | has_subagents: false

### Tool Calls Summary
| Tool | Count |
|---|---|
| Bash (find, search) | 5 |
| Read (source files) | 20 |
| Grep | 3 |
| **Total** | **28** |

### Source Files Read
1. `common/src/Builders.common.kt` — launch/async entry points, concrete coroutine classes
2. `common/src/AbstractCoroutine.kt` — coroutine base class, `resumeWith`
3. `common/src/CoroutineScope.kt` — scope interface
4. `common/src/CoroutineStart.kt` — dispatch mode enum and `invoke` operator
5. `common/src/CoroutineDispatcher.kt` — `dispatch`/`isDispatchNeeded` contract
6. `common/src/intrinsics/Cancellable.kt` — `startCoroutineCancellable`
7. `common/src/internal/DispatchedContinuation.kt` — dispatch decision, Runnable wrapping
8. `common/src/internal/DispatchedTask.kt` — thread execution, cancellation check
9. `jvm/src/scheduling/Dispatcher.kt` — DefaultScheduler, DefaultIoScheduler
10. `jvm/src/scheduling/CoroutineScheduler.kt` (4 partial reads across offsets) — thread pool
11. `common/src/JobSupport.kt` (4 partial reads across offsets: 0–150, 150–250, 400–250, 650–200, 849–...) — state machine
12. `common/src/Await.kt` — awaitAll
13. `common/src/CoroutineContext.common.kt` — expect declaration
14. `jvm/src/CoroutineContext.kt` (partial, 80 lines) — newCoroutineContext JVM
15. `common/src/intrinsics/Undispatched.kt` — UNDISPATCHED path

Note: `jvm/src/CoroutineContext.kt` was only read for 80 lines after a Bash search; the `newCoroutineContext` implementation is within those lines and was captured.

### Dead Ends / Navigation
- 5 Bash `find` calls for directory exploration — standard navigation for a raw session
- Test file search (last Bash call) returned results but no test files were actually read

### Explicit Uncertainty Statements
Yes — Section 7 lists 6 uncertainties: ATOMIC start atomicity window, work-stealing timing, IO capacity, reusable continuation invariants, Dispatchers.Main ServiceLoader, ThreadContextElement behavior.

### Evidence Citations
All claims in the final answer are traced to specific source files and line numbers. The step-by-step path names specific files and code patterns for each step. The atomics table names atomics with their source location.

### Final Answer Quality
Comprehensive 9-section response covering all eight question components. Correctly identifies:
- `StandaloneCoroutine`/`DeferredCoroutine` as the concrete coroutine types (IS the Job)
- `newCoroutineContext` injecting `Dispatchers.Default` when no interceptor is present
- `startCoroutineCancellable` → `intercepted()` → `resumeCancellableWithInternal` path
- `DispatchedContinuation` as the `Runnable` submitted to the scheduler
- `CoroutineScheduler.dispatch` → local queue / global queue → worker unparking
- `DispatchedTask.run()` with prompt-cancellation check
- `AbstractCoroutine.resumeWith` → `makeCompletingOnce` → `JobSupport` state machine
- Cancellation via `cancelImpl` → `notifyCancelling` → child `parentCancelled`
- All relevant atomics (JobSupport._state, DispatchedCoroutine._decision, CoroutineScheduler.controlState/parkedWorkersStack, AwaitAll.notCompletedCount)
- Test files listed (from inference/Bash search; not read but named plausibly)

No material errors found. The `DispatchedCoroutine._decision` atomic is correctly attributed to `Builders.common.kt` (withContext slow path) and correctly distinguished from JobSupport's `_state`.

---

## PVIZ CONDITION — Session 3dda5080

### Session Metadata
- Cost: $1.50 | Duration: 6m 49s wall | has_subagents: false

### Tool Calls Summary
| Tool | Count |
|---|---|
| Glob (bundle/source discovery) | 2 |
| Bash/Python (bundle queries) | 9 |
| Read (source files) | 24 |
| Glob (test file discovery) | 4 |
| Grep (source search) | 5 |
| **Total** | **~44** |

### Bundle Usage
Six early Bash/Python queries against `kotlinx_bundle_standard.json`:
1. Schema/structure inspection
2. Node matching: all nodes whose paths contain dispatch/launch/async/Job/Scope keywords → 355 matches; used to build the initial reading list
3. LOC and importer counts for 16 core files: confirmed Job.kt (91 importers), CoroutineScope.kt (84), CoroutineDispatcher.kt (55) as most-imported
4. Edge query between 12 core files: confirmed `Builders → AbstractCoroutine → JobSupport`, `DispatchedContinuation → CoroutineDispatcher → DispatchedTask`, and `Dispatcher → CoroutineScheduler` chains
5. Two additional late-session edge queries for `awaitInternal` and test discovery

Three more Bash bundle queries late in session to clarify specific function names and test/hotspot data.

### Source Files Read
Same core set as raw, **plus**:
- `jvm/src/scheduling/Tasks.kt` (task type definitions)
- 4 test files actually read: `common/test/LaunchLazyTest.kt`, `common/test/ScopedBuildersCancelledStartTest.kt`, `common/test/ParentCancellationTest.kt`, `jvm/test/scheduling/CoroutineDispatcherTest.kt`

### Bundle Contribution
**Concrete contributions:**
1. **Navigation**: Bundle node query (keyword match → 355 nodes) gave a rapid file inventory that replaced raw's 5 `find` calls with a structured query. The list correctly prioritized all relevant files.
2. **Quantitative structural context**: Importer counts (Job: 91, CoroutineScope: 84, CoroutineDispatcher: 55) directly informed the reading list priority order with a data-backed rationale.
3. **Test file discovery**: Bundle-assisted glob searches located and enabled actual reading of 4 test files. Raw's equivalent test search found names but did not read any test files.
4. **Edge confirmation**: Bundle edge queries confirmed the dependency chain before source was read, enabling more targeted reads.

Classification: `navigation` + `quantitative_structural_context`.

### Final Answer Quality
Structurally and substantively equivalent to raw, with two incremental improvements:
1. Four test files actually read (not just named) — Section 6 cites specific tests and describes what each verifies.
2. Bundle importer counts in the reading list (quantitative rationale for priority order).

All critical points (CP-1 through CP-7) correctly established with source evidence. The "Bundle Queries Used" appendix makes bundle contribution explicit and traceable.

No material errors. `DispatchedCoroutine._decision` correctly attributed (withContext path). `makeCompletingOnce` correctly named.

---

## SOLO CONDITION — Session 90b94f0c

### Session Metadata
- Cost: $1.56 | Duration: 13m 6s wall | has_subagents: false

### Tool Calls Summary
| Tool | Count |
|---|---|
| Glob (bundle discovery) | 2 |
| Bash (schema) | 1 |
| PowerShell (bundle queries) | 58 |
| **Total** | **61** |

No source file reads. All evidence from `kotlinx_bundle_standard.json`.

### Bundle Query Coverage
58 PowerShell queries covering:
- Schema, node structure, sample nodes
- `functions` lists for: Builders.common.kt, AbstractCoroutine.kt, JobSupport.kt, CoroutineDispatcher.kt, DispatchedContinuation.kt, DispatchedTask.kt, CoroutineScheduler.kt, Dispatcher.kt (JVM), CoroutineContext.kt (JVM), CoroutineStart.kt, Cancellable.kt, Undispatched.kt, Scopes.kt, Tasks.kt, WorkQueue.kt, CancellableContinuationImpl.kt, Job.kt, Deferred.kt, Await.kt, CompletionState.kt (and more)
- `globals` for JobSupport, CoroutineScheduler, CancellableContinuationImpl, DispatchedContinuation, DispatchedCoroutine
- `facts.exports` for key files
- Edge queries for multiple core files
- `summary.hotspots.top_imported`
- `summary.testing` (→ `test_files: 0` — no test files indexed)
- Benchmark files, `discovery.counts`
- `node_order`, `import_summary`, edge kinds
- Various other structural metadata

### What the Bundle Established
- File existence and paths for all relevant files ✓
- Function names in all files ✓
- Global variable names: `_state`, `_parentHandle`, `_rootCause`, `_decisionAndIndex`, `controlState`, `parkedWorkersStack`, `workerCtl`, `_reusableCancellableContinuation` ✓
- Import edges (heuristic, confidence 0.65) ✓
- LOC, importer counts ✓
- Export types (which classes are exported from each file) ✓
- `test_files: 0` — test directory not indexed in bundle ✓ (correctly noted as limitation)

### Explicit Uncertainty Statements
Yes — Section 7 "Bundle-Only Limitations" lists 8 specific things that could not be confirmed without source:
1. Exact coroutine creation code in launch/async
2. CoroutineStart.invoke dispatch logic
3. Atomic field types (AtomicReference vs atomicfu AtomicRef)
4. CoroutineScheduler.dispatch routing logic
5. DispatchedContinuation reuse pool semantics
6. Parent-child job linkage at launch time
7. Thread-local context management
8. withContext path

This is an excellent, correctly-calibrated limitations section.

### Final Answer Quality: Critical Assessment

**Correct:**
- StandaloneCoroutine/DeferredCoroutine identification ✓
- newCoroutineContext role in context synthesis ✓
- CoroutineStart.DEFAULT/LAZY/ATOMIC/UNDISPATCHED routing named ✓
- DispatchedContinuation → CoroutineDispatcher.dispatch → CoroutineScheduler chain ✓
- JobSupport._state atomic state machine ✓ (names are correct from globals)
- controlState, parkedWorkersStack, _reusableCancellableContinuation ✓
- Cancellation propagation via cancelImpl → childCancelled ✓
- Tests correctly noted as "not indexed" → pivots to benchmark/test-utils files (correctly calibrated) ✓

**Imprecise/incomplete (source-confirming issues):**
- ATOMIC dispatch: stated as `startCoroutineCancellable with non-cancellable before start`. Source shows ATOMIC → `startCoroutine` (a different stdlib intrinsic), not a variant of `startCoroutineCancellable`. This is a minor but real inaccuracy about the dispatch path for ATOMIC start.
- `makeCompletingOnce` vs `makeCompleting`: the solo answer calls the function `makeCompleting` / `tryMakeCompleting`. The source uses `makeCompletingOnce` at the AbstractCoroutine call site. Minor naming imprecision.
- `_decisionAndIndex` is correctly attributed to `CancellableContinuationImpl`. However, solo does NOT identify the separate `DispatchedCoroutine._decision` atomic (from GT Card CP-7) that handles the withContext completion race in `Builders.common.kt`. This is a missed atomic.
- The call chain `startCoroutineCancellable` → `intercepted()` → `resumeCancellableWithInternal` is correctly inferred from bundle function/export names, but acknowledged as inferred rather than confirmed.

**Evidence basis:**
All claims are clearly labeled as bundle-sourced. The inferences from function names are reasonable and largely correct. The limitations section is thorough and accurate.

---

## Cross-Condition Observations

| Aspect | raw | pviz | solo |
|---|---|---|---|
| Entry point (launch/async types) | Confirmed (source) | Confirmed (source) | Confirmed (bundle exports) |
| newCoroutineContext dispatch injection | Confirmed (source read) | Confirmed (source read) | Inferred (bundle function names) |
| startCoroutineCancellable → intercepted → dispatch | Confirmed (source) | Confirmed (source) | Inferred (partially) |
| CoroutineScheduler work-stealing | Confirmed (source) | Confirmed (source) | Inferred (globals/functions) |
| JobSupport state machine | Confirmed (extensive reads) | Confirmed (extensive reads) | Inferred (global/function names) |
| Cancellation propagation path | Confirmed (source) | Confirmed (source) | Inferred (function names) |
| Atomics (all) | Confirmed (source) | Confirmed (source) | Confirmed for names; types inferred |
| Test files | Named (not read) | Read (4 files) | Not accessible (noted correctly) |
| DispatchedCoroutine._decision | Confirmed (source) | Confirmed (source) | Missing |
| ATOMIC vs DEFAULT intrinsic | Confirmed (startCoroutine vs startCoroutineCancellable) | Confirmed | Imprecise |

All three sessions produced high-quality answers. The primary differentiator is depth of confirmation: raw and pviz have fully source-grounded claims; solo's claims are 95% accurate from bundle function/global names but cannot confirm exact call ordering or distinguish closely related atomics.

---

## Anomalies
None identified for this session.
