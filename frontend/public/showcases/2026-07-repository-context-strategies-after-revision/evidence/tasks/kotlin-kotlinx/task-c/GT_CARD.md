## GT Card: Kotlin/kotlinx.coroutines Task C

**Task prompt (verbatim or condensed):** Trace the implementation of `delay()` (how it suspends, what schedules resumption, how the coroutine is resumed) and `withTimeout`/`withTimeoutOrNull` (how they build on that mechanism for cooperative cancellation). The prompt explicitly requests source-grounded investigation, a prioritized reading list, platform-specific mechanisms, relevant tests, and stated uncertainties.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**

`delay()` suspends the coroutine via `suspendCancellableCoroutine`, obtaining a `CancellableContinuation<Unit>`. It then delegates to `context.delay.scheduleResumeAfterDelay(timeMillis, continuation)`, where `context.delay` is an extension function returning the `ContinuationInterceptor` cast to `Delay`, or falling back to `DefaultDelay` (JVM: `DefaultExecutor`). The primary implementation is `EventLoopImplBase.scheduleResumeAfterDelay` (in `EventLoop.common.kt`), which creates a `DelayedResumeTask` and enqueues it in `_delayed` — a `DelayedTaskQueue` min-heap keyed by nanosecond wake-up time. The event loop (or `DefaultExecutor` daemon thread on JVM) services the heap via `processNextEvent()` → `enqueueDelayedTasks()` → `run()`, where `DelayedResumeTask.run()` calls `continuation.resumeUndispatched(Unit)`.

`withTimeout` / `withTimeoutOrNull` (in `Timeout.kt`) work via `setupTimeout`, which creates a `TimeoutCoroutine` (a `ScopeCoroutine<T>` that also implements `Runnable`), then calls `context.delay.invokeOnTimeout(timeMillis, coroutine, context)` to schedule that `TimeoutCoroutine` as a `DelayedRunnableTask` into the same `DelayedTaskQueue`. When the timeout fires, `TimeoutCoroutine.run()` calls `cancelCoroutine(TimeoutCancellationException(...))`, causing cooperative cancellation. The `disposeOnCompletion` handle ensures the pending timer is removed if the block finishes first. `withTimeoutOrNull` adds a catch layer that returns `null` iff the `TimeoutCancellationException` belongs to the current coroutine.

**Critical depth point:**

The decisive subtlety is that `delay()` and `withTimeout` share the same `DelayedTaskQueue` scheduling path — `withTimeout` does not use a separate timeout mechanism, it schedules the `TimeoutCoroutine` (itself a `Runnable`) as a `DelayedRunnableTask` in the identical min-heap. A complete answer must establish: (a) both mechanisms converge on `EventLoopImplBase._delayed` (the min-heap); (b) `DelayedTask` is both a `Runnable` and a `DisposableHandle`, coupling heap management directly to `CancellableContinuation.disposeOnCancellation`; (c) resumption uses `resumeUndispatched` (not the dispatcher), meaning it fires inline on the event loop thread; (d) the `context.delay` extension (not a simple null check) governs which Delay implementation is used, with `DefaultExecutor` as the JVM fallback when no event loop is active.

**Required conclusions:**

- `delay()` calls `suspendCancellableCoroutine` + `context.delay.scheduleResumeAfterDelay`
- `EventLoopImplBase.scheduleResumeAfterDelay` creates `DelayedResumeTask` in `_delayed` min-heap
- `processNextEvent()` / `enqueueDelayedTasks()` drain due tasks; `DelayedResumeTask.run()` calls `resumeUndispatched(Unit)`
- JVM `DefaultExecutor` is a daemon thread looping with `parkNanos`; JVM `runBlocking` uses `BlockingEventLoop` (caller thread)
- `withTimeout` → `setupTimeout` → `invokeOnTimeout` → `DelayedRunnableTask` in same heap; fires `TimeoutCoroutine.run()` → `cancelCoroutine(TimeoutCancellationException)`
- `disposeOnCompletion` cancels the pending timeout task if the block finishes first
- Platform mechanisms: JS = `w3cSetTimeout`, Native = `Worker.executeAfter`, JVM ScheduledExecutor = `ScheduledExecutorService`
- Relevant tests: `DelayTest.kt`, `WithTimeoutTest.kt`, `WithTimeoutOrNullTest.kt`, `DelayJvmTest.kt`, `SelectTimeoutTest.kt`

**Disallowed claims:**

- That `delay()` uses a separate thread (it uses cooperative scheduling via the event loop)
- That `withTimeout` uses a different scheduling mechanism from `delay()`
- That the coroutine is dispatched normally on resumption from `DelayedResumeTask.run()` — `resumeUndispatched` skips the dispatcher
- That `DefaultExecutor` is involved in all cases — `ExecutorCoroutineDispatcherImpl` uses `ScheduledExecutorService` directly

**Acceptable evidence by condition:**

- raw: Not performed for this task — no raw condition to assess.
- pviz: Source reads of key files plus bundle for navigation/cross-reference. Full source-grounded answer acceptable. Expected to confirm exact function names and code structures.
- solo: Bundle-only queries. Expected to correctly identify files, class names, and functions from bundle metadata. Should flag precise behavioral claims (e.g., `resumeUndispatched` vs `resume`) as uncertain. Solo credit rule applies for explicit uncertainty.

**Known representation limits:**

The bundle cannot represent exact function body logic (loop conditions, atomic state transitions), thread-safety guarantees, or the precise condition that selects `DefaultExecutor` vs. `EventLoopImplBase`. It cannot show the nanoTime wrap-safe logic in `DelayedTaskQueue` or the `MAX_DELAY_NS` guard behavior.

**Expected solo ceiling:**

A correct solo answer can identify the key files (`Delay.kt`, `EventLoop.common.kt`, `Timeout.kt`, `DefaultExecutor.kt`), the class names (`DelayedResumeTask`, `DelayedRunnableTask`, `DelayedTaskQueue`, `TimeoutCoroutine`), the function names (`scheduleResumeAfterDelay`, `invokeOnTimeout`, `processNextEvent`, `enqueueDelayedTasks`), the platform dispatch table, and the relevant test files. It cannot confirm exact implementation bodies — specifically `resumeUndispatched` vs. `resume`, the exact `disposeOnCancellation` hookup, or the precise `TimeoutCoroutine.run()` body.

**Source authority:**

- `kotlinx-coroutines-core/common/src/Delay.kt` — `delay()` entry, `Delay` interface, `context.delay` extension
- `kotlinx-coroutines-core/common/src/EventLoop.common.kt` — `EventLoopImplBase`, `DelayedResumeTask`, `DelayedRunnableTask`, `DelayedTaskQueue`, `scheduleResumeAfterDelay`, `scheduleInvokeOnTimeout`, `processNextEvent`, `enqueueDelayedTasks`
- `kotlinx-coroutines-core/common/src/Timeout.kt` — `withTimeout`, `withTimeoutOrNull`, `setupTimeout`, `TimeoutCoroutine`, `TimeoutCancellationException`
- `kotlinx-coroutines-core/jvm/src/DefaultExecutor.kt` — JVM daemon thread loop, `parkNanos`, `invokeOnTimeout`
- `kotlinx-coroutines-core/jvm/src/EventLoop.kt` — `EventLoopImplPlatform`, `unpark`, `BlockingEventLoop`
