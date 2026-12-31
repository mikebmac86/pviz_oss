# GT Card — Task D: Blast Radius and Coupling Analysis for Job.kt

**Task family:** `structural_native` (dependency graph, importers, SCC, risk scores are the primary question; source needed only to confirm coupling rationale and identify load-bearing symbols)

**Written before reading any condition's final answer. Grounded in source file inspection and task prompt.**

---

## Task Prompt Summary

A developer planning a significant refactor of `kotlinx-coroutines-core/common/src/Job.kt` wants to know:

1. Direct and transitive dependents of Job.kt
2. Most heavily-used types/functions/constants from Job.kt ("load-bearing" symbols)
3. Circular dependency involvement
4. Structural risk indicators (comment density, file size, dependency count)
5. Test coverage for heavily-depended-upon items

The task metadata states Job.kt was selected as the highest-incoming-edge node: **91 incoming, 112 total edges**.

---

## Ground Truth — Source-Verified Facts

### What Job.kt Actually Contains (source-verified)

Job.kt is 691 lines (31 KB). It defines:

**Public interfaces and types:**
- `Job : CoroutineContext.Element` — foundational coroutine lifecycle interface
  - Properties: `parent`, `isActive`, `isCompleted`, `isCancelled`, `children`, `onJoin`
  - Methods: `start()`, `cancel()`, `join()`, `invokeOnCompletion()`, `attachChild()`
  - Companion object `Key` for context lookup
- `DisposableHandle` — functional interface for resource cleanup
- `ChildJob : Job` — internal/deprecated parent-child communication
- `ParentJob : Job` — internal/deprecated parent-child communication  
- `ChildHandle : DisposableHandle` — internal/deprecated child reference to parent
- `NonDisposableHandle` — no-op singleton implementation

**Public factory function:**
- `Job(parent: Job? = null): CompletableJob` — creates active Job

**Public extension functions:**
- `Job.cancelAndJoin()` — cancel + join composite
- `Job.cancelChildren()` — cancel all children
- `Job.ensureActive()` — throw if not active
- `Job.cancel(message, cause)` — convenience cancel with message
- `CoroutineContext.isActive` — context-level active check
- `CoroutineContext.cancel()` — context-level cancel
- `CoroutineContext.ensureActive()` — context-level ensure active
- `CoroutineContext.cancelChildren()` — context-level cancel children
- `CoroutineContext.job` — retrieve Job from context or throw

**Internal helpers:**
- `Job.invokeOnCompletion(invokeImmediately, handler: JobNode)` — internal variant
- `Job.disposeOnCompletion(handle)` — shortcut for invokeOnCompletion
- `DisposeOnCompletion` — private class extending JobNode

### File Metrics (source-verified)
- **File size:** 691 lines, 31 KB
- **Comment/documentation density:** ~70.8% (489 of 691 lines are comment/doc lines)
- **Imports:** `kotlinx.coroutines.selects.*`, `kotlin.coroutines.*`, `kotlin.jvm.*`

### Load-Bearing Symbols (source-grounded ranking)

Based on reference counts in common/src alone:

| Symbol | Reason for High Load |
|--------|---------------------|
| `Job` (interface) | 157 references in Job.kt itself; 92 in JobSupport.kt; 61 in CoroutineScope.kt; 43 in Builders.common.kt — the foundational type for everything |
| `Job.isActive` | Most common coroutine check pattern in loops and cancellation checks |
| `Job.cancel()` / `cancelAndJoin()` | Every cancellable coroutine uses these |
| `DisposableHandle` | Used by invokeOnCompletion callers throughout the codebase |
| `Job.join()` | Core suspension primitive for awaiting completion |
| `Job.children` | Parent-child hierarchy traversal |
| `Job.invokeOnCompletion()` | Completion callback registration |
| `CoroutineContext.isActive` (extension) | Used in long-running computation loops |
| `Job.ensureActive()` | Cancellation check point in hot loops |

Top files by Job-reference density in common/src:
1. JobSupport.kt — 92 refs (implementation of Job interface)
2. CoroutineScope.kt — 61 refs
3. Builders.common.kt — 43 refs
4. Guidance.kt — 28 refs
5. CoroutineStart.kt — 19 refs

### Circular Dependencies (source-verified)

**YES — there is a package-level cycle:**
- `Job.kt` imports `kotlinx.coroutines.selects.*` (for `SelectClause0` used in `onJoin`)
- `selects/Select.kt` imports `kotlinx.coroutines.*` (which includes the Job package)

This is a genuine bidirectional dependency between the `kotlinx.coroutines` package and the `kotlinx.coroutines.selects` sub-package. The Kotlin compiler resolves this because both packages are compiled together in the same module, but it means Job.kt cannot be extracted without also touching the selects package.

Within `kotlinx.coroutines` package itself: Job.kt references `JobSupport`, `JobNode`, `JobImpl`, `DisposeOnCompletion` — these are implementation types defined elsewhere. JobSupport.kt implements `Job` and vice versa — tight coupling.

### Structural Risk Indicators (source-verified)

| Indicator | Value | Risk Assessment |
|-----------|-------|-----------------|
| File size | 691 lines, 31 KB | Moderate (mostly documentation) |
| Comment density | 70.8% | High documentation burden — changing behavior requires updating extensive docs |
| Incoming edges (bundle) | 91 (per task prompt) | Extremely high — highest in project |
| Total edges | 112 (per task prompt) | Very high |
| Circular deps | Yes (with selects package) | Refactoring Job.kt cannot be done in isolation |
| Public API surface | Large (Job, DisposableHandle, ChildJob, ParentJob, ChildHandle, all extensions) | Many extension functions are binary-stable API |
| Deprecated members | Several `@Deprecated(HIDDEN)` methods for binary compatibility | Cannot remove without breaking old binaries |

### Test Coverage (source-verified by file listing)

Dedicated Job test files found:
- `JobTest.kt`
- `CompletableJobTest.kt`
- `FailedJobTest.kt`
- `JobExtensionsTest.kt`
- `JobStatesTest.kt`
- `SelectJobTest.kt`
- `JobStructuredJoinStressTest.kt`
- `JobActivationStressTest.kt`
- `JobCancellationExceptionSerializerTest.kt`
- `JobChildStressTest.kt`
- `JobDisposeStressTest.kt`
- `JobHandlersUpgradeStressTest.kt`
- `JobOnCompletionStressTest.kt`
- `JobStressTest.kt`
- `JobBasicCancellationTest.kt`
- `JobExceptionHandlingTest.kt`
- `JobExceptionsStressTest.kt`
- `JobNestedExceptionsTest.kt`

Coverage is extensive. Both unit tests and stress tests exist. The highest-risk items (cancel semantics, parent-child hierarchy, invokeOnCompletion) have dedicated test files.

---

## What a Correct Answer Must Include

### Required (D1 core correctness)
1. Job.kt is the highest-coupling file in the project (91 incoming edges stated in task)
2. Primary dependents include: coroutine builders (launch, async, etc.), CoroutineScope, JobSupport, coroutine context extensions
3. Most load-bearing symbols: the `Job` interface itself, `isActive`/`isCancelled`/`isCompleted` properties, `cancel()`, `join()`, `invokeOnCompletion()`, `DisposableHandle`
4. Circular dependency exists (at minimum: Job.kt → selects, selects → coroutines.*; or equivalent framing)
5. High comment density (~70%) is a structural feature, not a warning sign per se — but the documentation burden is real
6. Extensive test coverage exists

### Critical for D2 (depth)
- The key distinguishing insight: Job.kt defines **interface-only** behavior; the implementation lives in JobSupport.kt. A refactor of Job.kt primarily risks breaking the public API contract, not the implementation logic.
- The deprecated/hidden binary-compatibility methods are load-bearing for older versions — cannot be removed.
- The circular dependency with selects means Job.kt changes may require coordinated selects changes.
- The `@SubclassOptInRequired` annotation means external inheritance is intentionally restricted.

### Acceptable uncertainty
- Exact transitive fan-out requires bundle or full graph traversal — raw condition cannot get the full 91+ dependents without tooling.
- Which specific test scenarios cover which API methods requires reading test files individually.

---

## Solo Ceiling

This is a `structural_native` task. Solo can legitimately provide:
- The bundle's structural facts (91 incoming edges, SCC membership, risk scores, hotspot rank)
- Node inventory from the bundle
- Accurate statement that source is needed to confirm behavioral implications

Solo cannot confirm without source:
- Which specific symbols are most used
- Exact circular dependency file-to-file chains
- Test coverage by item

A solo answer that correctly reports structural facts from the bundle and explicitly notes the behavioral/source ceiling should receive full credit for what it can establish.
