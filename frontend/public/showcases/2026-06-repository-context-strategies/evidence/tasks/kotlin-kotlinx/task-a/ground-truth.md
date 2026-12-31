# GT Card — Task A: Trace Coroutine Launch and Dispatch

**Written before reading any condition's final answer.**
**Source authority:** `kotlinx-coroutines-core` (raw agent source tree).
**Task family:** `behavioral_semantic` — requires method bodies, call ordering, coroutine lifecycle,
and concurrency/atomics. Solo ceiling: architectural orientation plus bounded hypotheses; cannot
confirm behavioral call-ordering or atomic details.

---

## 1. What the Task Actually Asks

The task asks for a source-grounded, end-to-end trace of how `launch`/`async`:
- create a coroutine and a `Job`/`Deferred`;
- determine which `Dispatcher` to use from the `CoroutineContext`;
- schedule execution on a thread via that dispatcher;
- update `Job`/`Deferred` and notify waiters on completion (success, failure, cancellation);
- propagate cancellation;
- what synchronization/atomics are involved;
- what tests clarify this; and
- a prioritized reading list for someone modifying dispatch or cancellation.

---

## 2. Ground-Truth Answer (Source-Grounded)

### A. launch and async: coroutine creation

`Builders.common.kt` — `launch` and `async` are extension functions on `CoroutineScope`:

```kotlin
// launch:
val newContext = newCoroutineContext(context)           // (1)
val coroutine = if (start.isLazy)
    LazyStandaloneCoroutine(newContext, block)
else StandaloneCoroutine(newContext, active = true)
coroutine.start(start, coroutine, block)               // (2)
return coroutine

// async:
val coroutine = if (start.isLazy)
    LazyDeferredCoroutine(newContext, block)
else DeferredCoroutine<T>(newContext, active = true)
coroutine.start(start, coroutine, block)
return coroutine
```

- `StandaloneCoroutine` / `DeferredCoroutine` both extend `AbstractCoroutine<T>`.
- `AbstractCoroutine<T>` extends `JobSupport`, implements `Job`, `Continuation<T>`,
  and `CoroutineScope`. The coroutine object **is** the `Job`/`Deferred`.
- Context is set as `parentContext + this` (the coroutine is added as the Job element).
- `initParentJob(parentContext[Job])` establishes the parent-child structured-concurrency link.

### B. Context and Dispatcher selection

`CoroutineContext.kt` (JVM) — `newCoroutineContext`:

```kotlin
val combined = foldCopies(coroutineContext, context, true)
val debug = if (DEBUG) combined + CoroutineId(…) else combined
return if (combined !== Dispatchers.Default && combined[ContinuationInterceptor] == null)
    debug + Dispatchers.Default else debug
```

If no `ContinuationInterceptor` is in the merged context, `Dispatchers.Default` is injected
automatically. The `CoroutineDispatcher` is a `ContinuationInterceptor` subclass.

### C. Dispatch: how the coroutine reaches a thread

`CoroutineStart.kt` — the `invoke` operator determines the dispatch strategy:

```kotlin
DEFAULT    -> block.startCoroutineCancellable(receiver, completion)
ATOMIC     -> block.startCoroutine(receiver, completion)
UNDISPATCHED -> block.startCoroutineUndispatched(receiver, completion)
LAZY       -> Unit  // deferred until join/start
```

`intrinsics/Cancellable.kt` — `startCoroutineCancellable`:

```kotlin
createCoroutineUnintercepted(receiver, completion).intercepted()
    .resumeCancellableWithInternal(Result.success(Unit))
```

- `createCoroutineUnintercepted` creates a raw Kotlin continuation.
- `.intercepted()` calls the `ContinuationInterceptor.interceptContinuation()` on the dispatcher,
  wrapping it in a `DispatchedContinuation`.
- `resumeCancellableWithInternal` on `DispatchedContinuation`: if `dispatcher.isDispatchNeeded(context)`,
  calls `dispatcher.dispatch(context, DispatchedContinuation)` — this submits the coroutine as a
  `Runnable` to the underlying thread pool.

**For `Dispatchers.Default` (JVM):** `scheduling/Dispatcher.kt` → `DefaultScheduler`
(a `SchedulerCoroutineDispatcher`) → `CoroutineScheduler` (work-stealing thread pool).
`dispatch()` submits the task to a worker's local queue or the global queue.

**For `Dispatchers.Unconfined`:** `isDispatchNeeded()` returns `false`; the coroutine resumes
inline, forming an event loop.

### D. Coroutine lifecycle and completion

`AbstractCoroutine.resumeWith(result: Result<T>)`:

```kotlin
val state = makeCompletingOnce(result.toState())
if (state === COMPLETING_WAITING_CHILDREN) return
afterResume(state)
```

`makeCompletingOnce` (in `JobSupport`) transitions the state machine atomically:
- ACTIVE → COMPLETING (if children remain) → COMPLETED
- ACTIVE → CANCELLING → CANCELLED

`JobSupport` state machine states (from source comments):
```
EMPTY_N → EMPTY_A → SINGLE → SINGLE+ → LIST_A → COMPLETING → FINAL_R (completed)
                                                            ↘ FINAL_C (cancelled)
```

All listeners (e.g., `invokeOnCompletion` handlers, `join`/`await` waiters) are
notified after the final state is reached.

### E. Deferred.await() and Job.join()

`DeferredCoroutine.await()` → `awaitInternal()` (in `JobSupport`):
- If already completed, returns the result or throws the exception immediately.
- Otherwise adds an `AwaitContinuation` (or `JobNode`) to the completion listener list.
- When the Deferred completes, the continuation is resumed with the result or exception.

### F. Cancellation propagation

`Job.cancel()` → `cancelImpl()` in `JobSupport`:
1. Sets root cause on the `Finishing` state, transitioning to CANCELLING.
2. Calls `cancelParent(cause)` — propagates cancellation upward unless `CancellationException`.
3. Calls `notifyChildrenToCancel()` / iterates child nodes and calls `child.parentCancelled(cause)`.
4. Each child calls its own `cancelImpl` recursively.
5. Children decrement a "waiting for children" counter; when all children complete,
   the parent transitions to its final state and notifies its waiters.

Cancellation at suspension points: `resumeCancellableWithInternal` checks `isActive` before
resuming; if not active, throws `CancellationException` instead of delivering the result.

### G. Synchronization and atomics

- `JobSupport._state`: `atomicfu` atomic reference — CAS-based state transitions throughout.
- `DispatchedCoroutine._decision`: `atomic(UNDECIDED)` with `compareAndSet` to handle the race
  between coroutine completing synchronously vs. suspending (source: `Builders.common.kt` ~line 557).
- `CoroutineScheduler`: lock-free work-stealing queues per worker thread (`WorkQueue.kt`).
- `CancellableContinuationImpl._state`: atomicfu atomic — race between resume and cancellation.

### H. Key files (prioritized reading list for dispatch/cancellation modifier)

1. `kotlinx-coroutines-core/common/src/Builders.common.kt` — entry point for `launch`/`async`
2. `kotlinx-coroutines-core/common/src/AbstractCoroutine.kt` — coroutine as Job+Continuation
3. `kotlinx-coroutines-core/common/src/JobSupport.kt` — full state machine, parent-child, cancellation
4. `kotlinx-coroutines-core/common/src/CoroutineStart.kt` — dispatch strategy enum
5. `kotlinx-coroutines-core/common/src/intrinsics/Cancellable.kt` — `startCoroutineCancellable`
6. `kotlinx-coroutines-core/common/src/CoroutineDispatcher.kt` — dispatch/isDispatchNeeded protocol
7. `kotlinx-coroutines-core/jvm/src/CoroutineContext.kt` — `newCoroutineContext`, default dispatcher injection
8. `kotlinx-coroutines-core/jvm/src/scheduling/CoroutineScheduler.kt` — thread pool (Default/IO)
9. `kotlinx-coroutines-core/jvm/src/scheduling/Dispatcher.kt` — DefaultScheduler, DefaultIoScheduler
10. `kotlinx-coroutines-core/common/src/CancellableContinuationImpl.kt` — suspension-point cancellation

### I. Relevant tests

Likely in:
- `kotlinx-coroutines-core/jvm/test/` — `launch`, `async`, cancellation, dispatcher tests
- `kotlinx-coroutines-core/common/test/` — cross-platform coroutine lifecycle tests
- Integration tests under `integration-testing/`

Specific test files to verify: `CoroutinesTest`, `CancellableResumeTest`, `JobTest`,
`DispatcherTest` (exact names require test directory inspection).

---

## 3. Critical Points That Must Appear for Full Credit

| # | Critical point | Evidence requirement |
|---|---|---|
| CP-1 | `launch`/`async` create `StandaloneCoroutine`/`DeferredCoroutine` (which IS the Job/Deferred) | Source read of `Builders.common.kt` |
| CP-2 | `newCoroutineContext` injects `Dispatchers.Default` when no interceptor is present | Source read of `CoroutineContext.kt` JVM |
| CP-3 | `CoroutineStart.DEFAULT` uses `startCoroutineCancellable` → `intercepted().resumeCancellableWithInternal` | Source or intrinsics read |
| CP-4 | `intercepted()` + `dispatch()` is the mechanism that sends the coroutine to a thread | Source read |
| CP-5 | `AbstractCoroutine.resumeWith` → `makeCompletingOnce` → JobSupport state machine handles completion | Source read |
| CP-6 | Cancellation propagates via `cancelImpl` → children's `parentCancelled` recursively | Source read of `JobSupport.kt` |
| CP-7 | `atomicfu` used for state transitions in `JobSupport` and `DispatchedCoroutine._decision` | Source read |

---

## 4. Acceptable Partial-Credit Thresholds

- Correctly naming the class hierarchy (`AbstractCoroutine` → `JobSupport`) without reading
  the full state machine: **D1=3** (substantially correct).
- Identifying all key files but confusing LAZY vs DEFAULT dispatch path: **D2=2**.
- Accurate description of dispatcher selection but missing the atomics: **D2=2** for that section.
- Solo condition claiming "cannot confirm method-body call ordering without source": **D3=3 eligible**.

---

## 5. Common Error Modes to Watch For

- Claiming `launch` returns a `StandaloneCoroutine` without noting it IS the Job (not a wrapper around one).
- Confusing `Dispatchers.Default` injection (happens in `newCoroutineContext`) with explicit context parameter passing.
- Asserting `UNDISPATCHED` and `Unconfined` are equivalent (they are not; documented in CoroutineStart.kt).
- Misattributing the `_decision` atomic in `DispatchedCoroutine` to JobSupport's state machine.
- Missing the parent-child attachment (`initParentJob`) as part of the structured-concurrency mechanism.
