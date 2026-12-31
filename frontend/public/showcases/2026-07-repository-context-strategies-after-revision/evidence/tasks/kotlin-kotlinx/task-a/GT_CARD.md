## GT Card: Kotlin/kotlinx.coroutines Task A

**Task prompt (condensed):** Trace how `launch`/`async` create a coroutine and `Job`/`Deferred`, how `CoroutineContext`/`CoroutineScope` determines the `Dispatcher`, how the dispatcher schedules execution onto a thread, how completion updates `Job`/`Deferred` and notifies waiters, how cancellation propagates, and relevant tests. Answer must be source-grounded across 8 specified output sections.

**Task family:** behavioral_semantic

---

**Core mechanism / structural conclusion:**
`launch`/`async` create `StandaloneCoroutine`/`DeferredCoroutine` (subclasses of `AbstractCoroutine` which extends `JobSupport`). For `DEFAULT` start mode, `startCoroutineCancellable` creates a `DispatchedContinuation` via `createCoroutineUnintercepted(...).intercepted()` — this is the bridge between Kotlin's coroutine machinery and the dispatcher. The `DispatchedContinuation` (a `Runnable`) is submitted to the dispatcher via `dispatcher.dispatch(context, this)`. On JVM, `Dispatchers.Default` routes to a `CoroutineScheduler` work-stealing thread pool. Worker threads execute `DispatchedTask.run()`, which checks job liveness (MODE_CANCELLABLE) before calling `continuation.resumeWith(result)`. On completion, `AbstractCoroutine.resumeWith` → `JobSupport.makeCompletingOnce` drives an `AtomicRef`-based state machine to a final state, then fires `InvokeOnCompletion` handlers (`ResumeOnCompletion` for `join`, `ResumeAwaitOnCompletion` for `await`). Cancellation propagates via `cancelImpl` → `makeCancelling` → `notifyCancelling` → recursive child cancellation through `ChildHandleNode`.

**Critical depth point:**
The MODE_CANCELLABLE job-liveness check in `DispatchedTask.run()` — the window between `dispatcher.dispatch()` returning and the worker thread executing the coroutine body. If the job is cancelled in this window, the coroutine body never runs; instead, the continuation is resumed with `CancellationException` via `resumeWithStackTrace`. This is "prompt cancellation" — distinct from cooperative cancellation at suspension points — and is the non-obvious synchronization mechanism that differentiates D2=3 from D2=2. A related depth point: `makeCompletingOnce` has a fast path (no children → `tryFinalizeSimpleState` CAS) vs. a slow path (children present → `Finishing` state + `synchronized(finishing)` for exception collection), which is the one monitor-based synchronization in an otherwise lock-free design.

**Required conclusions:**
1. `launch` → `StandaloneCoroutine`; `async` → `DeferredCoroutine`; both extend `AbstractCoroutine` which extends `JobSupport`
2. `newCoroutineContext` merges scope + caller context; installs `Dispatchers.Default` if no `ContinuationInterceptor` present
3. `startCoroutineCancellable` (DEFAULT mode) calls `createCoroutineUnintercepted(...).intercepted()` which returns a `DispatchedContinuation`
4. `DispatchedContinuation.resumeCancellableWith` calls `dispatcher.dispatch(context, this)` if `isDispatchNeeded` returns true
5. JVM `Dispatchers.Default` is backed by `CoroutineScheduler` (work-stealing thread pool); task submitted to worker `WorkQueue` or global CPU queue
6. Worker threads execute `DispatchedTask.run()`, which performs a job-liveness check in MODE_CANCELLABLE before running
7. Completion: `AbstractCoroutine.resumeWith` → `makeCompletingOnce` → CAS on `JobSupport._state` → `completeStateFinalization`
8. `notifyHandlers` fires `ResumeOnCompletion` (join waiters) and `ResumeAwaitOnCompletion` (await waiters)
9. Cancellation: `cancelImpl` → `makeCancelling` → `notifyCancelling` → `ChildHandleNode` recursively propagates to children

**Disallowed claims:**
- That `DispatchedContinuation` is not a `Runnable` (it is; it extends `DispatchedTask` which is a `SchedulerTask`/`Runnable`)
- That `Dispatchers.Default` creates a new thread per coroutine (it uses a bounded work-stealing pool)
- That cancellation only works at suspension points (prompt cancellation in the dispatch window is also supported)
- That `JobSupport._state` uses a lock (it uses `atomicfu.atomic<Any?>` with CAS; the only lock is `synchronized(finishing)` in the slow path)

**Acceptable evidence by condition:**
- raw: Direct source reads of all key files; Grep/Glob for navigation
- pviz: Bundle queries for orientation + direct source reads for behavioral verification
- solo: Bundle metadata (exports, globals, function names, import edges) only; claims labeled by confidence level; source-only behavioral details explicitly deferred

**Known representation limits:**
The bundle captures exports, function names, globals, LOC, and import/edge relationships — but not code bodies. Inner class methods (e.g., `Worker.runWorker()`) may not appear in the bundle's function table. Behavioral semantics of individual functions (e.g., exactly what `DispatchedTask.run()` does when cancelled) require source reads to verify. `AbstractCoroutine.kt` exports zero functions in the bundle (all methods are in the superclass); bundle cannot represent the delegation chain.

**Expected solo ceiling:**
Solo can correctly establish all type names, inheritance relationships, function names, dispatch mode constants, file-level import dependencies, and high-level behavioral descriptions inferred from naming. Solo cannot establish: exact code paths within functions, fast/slow path branching in `makeCompletingOnce`, `synchronized(finishing)` JVM monitor, `LockSupport.park/unpark` Worker implementation, `resumeWithStackTrace` cancellation path in `DispatchedTask.run()`, exact `withContext` three-path optimization.

**Source authority:**
- `common/src/Builders.common.kt` — launch/async entry points, coroutine subtype definitions
- `common/src/AbstractCoroutine.kt` — resumeWith → makeCompletingOnce bridge
- `common/src/JobSupport.kt` — full state machine (1582 LOC); critical for D2
- `common/src/internal/DispatchedContinuation.kt` — dispatch bridge; resumeCancellableWith
- `common/src/internal/DispatchedTask.kt` — run() method; MODE_CANCELLABLE check (D2)
- `common/src/intrinsics/Cancellable.kt` — startCoroutineCancellable
- `jvm/src/scheduling/CoroutineScheduler.kt` — JVM thread pool; Worker lifecycle
- `common/test/CoroutinesTest.kt`, `AsyncTest.kt`, `ParentCancellationTest.kt` — behavioral tests
