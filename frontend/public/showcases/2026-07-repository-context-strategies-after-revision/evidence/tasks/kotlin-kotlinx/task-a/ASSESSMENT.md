# Assessment: Kotlin/kotlinx.coroutines Task A

## Task summary

Trace the end-to-end path of `launch`/`async` through dispatch, execution, completion, and cancellation. Requires 8 output sections and source-grounded claims.

---

### pviz (13566ada)

**Approach:** Bundle-assisted navigation followed by direct source reads. Used 7 bundle queries to identify key files, then read all core source files directly.
**Tool counts:** Read=24, PowerShell=12, Glob=4, Grep=3, Bash=1
**Source files read:** Builders.common.kt, AbstractCoroutine.kt, CoroutineStart.kt, CoroutineDispatcher.kt, DispatchedTask.kt, DispatchedContinuation.kt, JobSupport.kt (×5 sections), CoroutineScheduler.kt (×4 sections), intrinsics/Cancellable.kt, jvm/Dispatchers.kt, CoroutineContext.common.kt, jvm/CoroutineContext.kt, internal/Scopes.kt, common/test/CoroutinesTest.kt, common/test/AsyncTest.kt, common/test/ParentCancellationTest.kt — 17 unique files.
**Bundle queries:** 7
**Evidence mode:** source_plus_bundle

**What the session established:**
All 9 GT required conclusions established with code-level evidence. Traced the full dispatch chain from `launch` to `DispatchedTask.run()`. Confirmed `AbstractCoroutine → JobSupport` inheritance from source. Established MODE_CANCELLABLE prompt-cancellation mechanism from `DispatchedTask.kt` source (the `resumeWithStackTrace(cause)` path). Traced `makeCompletingOnce` fast-path (no children → `tryFinalizeSimpleState` CAS) vs. slow-path (`Finishing` state + `synchronized(finishing)` for exception collection). Identified `DispatchedCoroutine._decision` AtomicInt race for `withContext` three-path optimization. Confirmed `CoroutineScheduler` internals: Treiber stack versioning, CPU permit management, `LockSupport.unpark` for worker wakeup.

**What the session missed or could not establish:**
Nothing required by the GT card was missed. The `withContext` three-path optimization is noted as an uncertainty (correctly) since determining which path fires requires runtime context comparison. `CancellableContinuationImpl` internals (the `decision` atomic for `await`/`delay` suspension) are listed as a file considered but not pursued — this is acceptable as it's a secondary path beyond the scope of the direct dispatch chain.

**Confidence calibration:**
Excellent. Source-verified claims carry specific file/line references. Seven genuine uncertainties explicitly flagged and all correctly identified as requiring runtime verification. "Dead ends" documented (initial `declarations` field lookup returned 0). No false hedges and no overclaims.

**Bundle contribution (pviz only):**
`navigation + quantitative_structural_context` — Bundle queries identified key files by export matching before reading began, confirming node names (`StandaloneCoroutine`, `DeferredCoroutine`, `DispatchedContinuation`), directed reading toward `DispatchedTask.kt` as a separate file from `DispatchedContinuation.kt`, and surfaced test file names for targeted reading. Bundle shaped reading order without replacing source verification.

**Anomalies:** None.

---

### solo (c2ac0c9b)

**Approach:** Bundle-only. Executed 18 distinct Python scripts querying `kotlinx_bundle_standard.json`. No source files read.
**Tool counts:** PowerShell=37, Glob=2, Bash=1
**Source files read:** none
**Bundle queries:** 18 (37 PowerShell calls across 18 distinct scripts)
**Evidence mode:** bundle_only

**What the session established:**
8 of 9 GT required conclusions established from bundle metadata. Correctly identified all major type names, their inheritance relationships, all key function names (from bundle function tables), dispatch mode constants (`MODE_CANCELLABLE`, `isCancellableMode`), `CoroutineScheduler` with `WorkQueue`/`GlobalQueue`/steal modes, `ResumeOnCompletion`/`ResumeAwaitOnCompletion` handlers, and the full cancellation function chain (`cancelImpl`/`makeCancelling`/`notifyCancelling`/`cancelParent`/`childCancelled`/`parentCancelled`). Correctly inferred MODE_CANCELLABLE behavioral semantics ("checks whether the Job has been cancelled before running; if so, skips execution and resumes with CancellationException") from mode constant names. Generated a comprehensive 15-file prioritized reading list and 16 relevant test files.

**What the session missed or could not establish:**
- `makeCompletingOnce` fast-path vs. slow-path branching: state constants listed (`COMPLETING_WAITING_CHILDREN`, `COMPLETING_ALREADY`, `COMPLETING_RETRY`) but the conditional logic (no-children CAS vs. Finishing state for children) is not described.
- `synchronized(finishing)` JVM monitor: not identified (bundle cannot surface monitor-based locking in method bodies).
- `LockSupport.park/unpark` Worker parking: correctly listed as an uncertainty (Worker internals not in function table), but `LockSupport` itself not named.
- `DispatchedCoroutine._decision` race for `withContext` fast path: not described.

**Confidence calibration:**
Exemplary for a bundle-only condition. Every claim in the step-by-step section labeled with its bundle evidence source. Confidence levels noted (0.65 for heuristic symbol edges). Eight uncertainties precisely and correctly identify what the bundle cannot prove, including the `AbstractCoroutine` zero-function-table gap. Solo credit rule applies: all source-only behavioral claims explicitly deferred rather than guessed. No overclaims detected.

**Bundle contribution (pviz only):** n/a (solo condition)

**Anomalies:** None. `AbstractCoroutine.kt` exporting zero functions in the bundle function table is a known bundle representation limit for this file (all methods in superclass); agent correctly identified this and listed it as uncertainty #3.

---

### Cross-condition comparison

**Convergence:** Both conditions reach the same core conclusion: `launch`/`async` → `StandaloneCoroutine`/`DeferredCoroutine` → `AbstractCoroutine`/`JobSupport` state machine → `DispatchedContinuation` → `CoroutineScheduler` → `DispatchedTask.run()` → `makeCompletingOnce` → `notifyHandlers`. High convergence on all named types and functions.

**Evidence that pviz found that solo could not:**
pviz read `DispatchedTask.kt`, `JobSupport.kt` (full body), and `CoroutineScheduler.kt` source directly. This yielded: (a) the fast-path vs. slow-path distinction in `makeCompletingOnce` with specific function names (`tryFinalizeSimpleState`, `Finishing` state); (b) `synchronized(finishing)` as the lone JVM monitor in an otherwise lock-free design; (c) `LockSupport.unpark` for Worker wakeup; (d) `DispatchedCoroutine._decision` AtomicInt for `withContext` three-path optimization; (e) `resumeWithStackTrace` as the specific cancellation call in `DispatchedTask.run()`. All five are consequential for D1 and D2.

**Solo capability boundary for this task:**
Bundle correctly established: all type names, inheritance hierarchy, all function names in the dispatch chain, dispatch mode constants and their high-level behavioral semantics, `CoroutineScheduler` file structure and steal-mode constants, comprehensive test file inventory. Bundle could not establish: code body logic (branching in `makeCompletingOnce`), monitor-based synchronization, Worker park/unpark implementation (inner class not in function table), exact cancellation call path in `DispatchedTask.run()`, `withContext` fast-path optimization.

**Condition ranking for this task:**
pviz > solo (no raw). pviz achieves full depth by combining bundle-guided orientation with source verification of the critical behavioral mechanisms. Solo correctly identifies most of the architecture from bundle metadata and is well-calibrated, but the 2-point gap (D1, D2) reflects genuine behavioral information that is not recoverable from bundle exports and function names alone.
