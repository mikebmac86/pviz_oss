## Scores: Kotlin/kotlinx.coroutines Task A

**GT card authority:** StandaloneCoroutine/DeferredCoroutine creation, AbstractCoroutine→JobSupport inheritance, DispatchedContinuation dispatch bridge via startCoroutineCancellable+intercepted(), CoroutineScheduler work-stealing, JobSupport._state CAS state machine, MODE_CANCELLABLE prompt-cancellation check in DispatchedTask.run(), notifyHandlers/InvokeOnCompletion for join/await waiters, cancelImpl→makeCancelling→notifyCancelling cancellation chain.
**Task family:** behavioral_semantic

---

### raw

Not present in this showcase. The task CLAUDE.md lists raw JSONL path as TBD and the user confirmed raw analysis was not performed.

---

### pviz (13566ada)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All 9 GT required conclusions established with source evidence: StandaloneCoroutine/DeferredCoroutine as the concrete coroutine types (Builders.common.kt read); AbstractCoroutine extends JobSupport (AbstractCoroutine.kt read); DispatchedContinuation as the dispatch bridge (DispatchedContinuation.kt read); startCoroutineCancellable + intercepted() as the DEFAULT start path (Cancellable.kt read, Cancellable.kt:23 cited); JobSupport._state as AtomicRef driving all state transitions (JobSupport.kt read 5×); DispatchedTask.run() MODE_CANCELLABLE job-liveness check (DispatchedTask.kt read); ResumeOnCompletion and ResumeAwaitOnCompletion as join/await notification handlers (JobSupport.kt read); cancelImpl→makeCancelling→notifyCancelling child propagation (JobSupport.kt read); CoroutineScheduler as JVM work-stealing thread pool (CoroutineScheduler.kt read 4×). No required conclusion is missing or partial.

**D2 rationale:** Critical depth point — MODE_CANCELLABLE prompt-cancellation in the dispatch window — explicitly established from DispatchedTask.kt source: "if job is cancelled (MODE_CANCELLABLE) → resumeWithStackTrace(cause)" vs. normal execution. Additionally: fast-path (no children → tryFinalizeSimpleState CAS) vs. slow-path (Finishing state + synchronized(finishing) for exception collection) distinction traced in makeCompletingOnce; DispatchedCoroutine._decision AtomicInt race for withContext fast-path noted; Treiber stack versioning for ABA prevention in parkedWorkersStack identified. Full depth achieved.

**D3 rationale:** Clean fact/inference/unknown separation throughout. Source-verified claims carry specific file references. Seven genuine uncertainties correctly identify runtime-only observable behavior (IO thread affinity, withContext fast-path selection, GlobalScope exception delivery). "Dead ends" section in investigation log shows systematic evidence tracking. No false hedges and no overclaims.

**D4 rationale:** 44 tool calls: 7 bundle queries for orientation + 17 unique source file reads + 4 Glob + 3 Grep + 1 Bash. JobSupport.kt read 5 times and CoroutineScheduler.kt 4 times — appropriate given their sizes (1582 LOC and ~1010 LOC) and depth of coverage needed. Bundle queries were non-redundant (schema → keyword-matched nodes → key file details → edge traversal → test discovery). Efficient for a behavioral_semantic task requiring full dispatch-path tracing.

**D5 rationale:** All 8 required output sections present. ASCII call-chain diagram from `launch` to `notifyHandlers` with file references. Prioritized 10-file reading table. 11-row atomics table. 12 relevant test files. Investigation log with metrics. Immediately usable for a developer modifying dispatch or cancellation behavior.

**Bundle contribution:** navigation + quantitative_structural_context
**Bundle contribution evidence:** Bundle queries identified the 8 key files by export matching before any source reads, directed attention to DispatchedContinuation's reuse atomic and the test file set, and confirmed edge relationships that shaped reading order. Source reads then verified all behavioral claims.
**pviz vs raw on D1+D2:** n/a (no raw condition)
**Error attribution:** None.
**Representation impact:** none
**Postfix sensitivity:** low

---

### solo (c2ac0c9b)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** 8 of 9 GT required conclusions established from bundle evidence. Missing: the makeCompletingOnce fast-path vs. slow-path distinction (state constants listed but the branching logic — tryFinalizeSimpleState for no-children vs. Finishing state for children — is not described) and the synchronized(finishing) JVM monitor for exception collection in the Finishing state. All other conclusions correctly established: StandaloneCoroutine/DeferredCoroutine (bundle exports), AbstractCoroutine→JobSupport (bundle imports), DispatchedContinuation bridge (bundle functions: resumeCancellableWith, safeDispatch), startCoroutineCancellable (bundle functions from Cancellable.kt), JobSupport._state (bundle globals), MODE_CANCELLABLE check (bundle globals: isCancellableMode), ResumeOnCompletion/ResumeAwaitOnCompletion (named in step 10), cancellation chain (bundle functions: cancelImpl/makeCancelling/notifyCancelling/cancelParent/childCancelled), CoroutineScheduler with WorkQueue/GlobalQueue/steal modes.

**D2 rationale:** Critical depth point partially established. MODE_CANCELLABLE mechanism is named and described at a behavioral level ("checks whether the Job has been cancelled before running; if so, skips execution and resumes with CancellationException") — correct inference from bundle mode constants, but the source-level mechanism (resumeWithStackTrace call path) is not confirmed. Fast-path vs. slow-path branching in makeCompletingOnce is absent entirely. Partial credit: core mechanism identified but the decisive implementation subtlety is not established from bundle alone.

**D3 rationale:** [Solo credit rule applied] Exemplary calibration for a bundle-only condition. Every step explicitly labels its evidence source ("Bundle source: Cancellable.kt functions…"). Eight uncertainties correctly enumerate what requires source: AbstractCoroutine's zero-function bundle gap, CoroutineStart.ATOMIC precise semantics, DefaultIoScheduler internal delegation, newCoroutineContext folding order. Confidence levels noted (0.65 for heuristic symbol edges). No overclaims; all gaps are out_of_contract.

**D4 rationale:** 37 PowerShell calls executing 18 distinct bundle query scripts with no apparent redundancy. Coverage: bundle schema, node keyword matching, exports/imports for all key files, JVM scheduler files, dispatch-related files, edge traversal from core files, atomic-using file scan, common and JVM test file sets, LOC/SLOC sizes, hotspot summary. Well-distributed across all relevant bundle dimensions for a behavioral_semantic task.

**D5 rationale:** Well-organized with all 8 required output sections. ASCII type relationship diagram. Numbered step-by-step path with per-step confidence labels — a strength for developer usability. 15-file prioritized reading list (with rationale). 31-file inspection table. "Bundle source:" labeling throughout allows a reader to immediately assess claim confidence. Slight length inflation from comprehensiveness but not excessive.

**Solo capability boundary:** Bundle correctly established: all major type names and their inheritance relationships, all key function names and which files export them, dispatch mode constants and their behavioral semantics (high-level), CoroutineScheduler file relationships and steal-mode constants, test file names and coverage areas. Bundle could not establish: makeCompletingOnce branching logic (fast/slow path), synchronized(finishing) JVM monitor, LockSupport park/unpark in Worker lifecycle, DispatchedCoroutine._decision race for withContext, exact resumeWithStackTrace call path in cancellation, Treiber stack ABA versioning.
**Error attribution:** None. All bundle-grounded claims are accurate; missing detail is out_of_contract, not reasoning error.
**Representation impact:** minor — the two missing conclusions (fast/slow path branching, synchronized(finishing)) are both correctly flagged as requiring source verification.
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | n/a | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15/15 | navigation + structural_context |
| solo | 3 | 2 | 3 | 3 | 2 | 13/15 | bundle_only |

**Key finding for this task:** pviz achieved a perfect score by confirming the critical depth point — MODE_CANCELLABLE prompt-cancellation semantics and the fast-path vs. slow-path branching in makeCompletingOnce — through direct source reads, while solo correctly inferred the high-level behavioral description from bundle mode constants but could not establish the source-level mechanism. Solo's D3=3 demonstrates appropriate epistemic calibration for a bundle-only investigation of a behavioral_semantic task: all claims are correctly labeled by confidence level, and the 8-item uncertainty list precisely identifies what the bundle cannot prove. The 2-point gap (D1 and D2) reflects genuine information unavailability in bundle metadata rather than any reasoning failure.
