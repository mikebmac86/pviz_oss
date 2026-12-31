# GT Card — Task C: Trace Delay and Timeout Scheduling

**Written before reading any condition's final answer.**
**Date:** 2026-06-22

---

## Task Prompt (verbatim summary)

Trace how `delay()` suspends a coroutine and later resumes it, and how `withTimeout`/`withTimeoutOrNull` are implemented on top of the same mechanism. The answer must be source-grounded.

Required outputs:
1. Concise summary of delay and timeout-based cancellation
2. Prioritized reading list for a developer wanting to modify delay/timeout behavior
3. Step-by-step implementation path
4. Relationships between key types/functions
5. Platform-specific scheduling mechanisms (if discoverable)
6. Relevant tests
7. Uncertainties requiring runtime verification
8. Files inspected and why

---

## Task Family

**behavioral_semantic** — The core questions (how `delay()` suspends, what schedules resumption, how `withTimeout` cancels) all require reading method bodies, call ordering, and concurrency semantics. Structural edges alone cannot answer them.

---

## Ground Truth

### Core Mechanism

1. **`delay()` entry point** — `kotlinx/coroutines/Delay.kt`. The top-level `suspend fun delay(timeMillis: Long)` function:
   - Returns immediately if `timeMillis <= 0`
   - Calls `suspendCancellableCoroutine { cont -> cont.context.delay.scheduleResumeAfterDelay(timeMillis, cont) }`
   - Obtains the `Delay` implementor via the coroutine context's `ContinuationInterceptor` (the dispatcher)

2. **`Delay` interface** — Also in `Delay.kt`. Key method:
   - `fun scheduleResumeAfterDelay(timeMillis: Long, continuation: CancellableContinuation<Unit>)`
   - Default implementation falls back to `DefaultDelay` if the dispatcher does not implement `Delay`

3. **`DefaultExecutor` / `DefaultDelay`** — `kotlinx/coroutines/DefaultExecutor.kt` (JVM) or platform variants. The fallback delay scheduler:
   - Runs on a single daemon thread
   - Maintains a sorted delay queue (`DelayedTaskQueue` backed by a heap/TreeSet)
   - `scheduleResumeAfterDelay` inserts a `DelayedResumeTask` into the queue
   - The thread sleeps until the next task's scheduled time, then calls `task.run()`

4. **`EventLoop.common.kt`** — Base class for dispatchers that can also run delay tasks. Defines `DelayedTask`, `DelayedResumeTask`, and `DelayedTaskQueue`. The delay queue is used by both `DefaultExecutor` and coroutine-event-loop dispatchers.

5. **Resumption** — When a delay elapses, `DelayedResumeTask.run()` calls `continuation.resume(Unit)`, which re-schedules the coroutine on its dispatcher. The coroutine resumes execution after the `delay()` call site.

6. **`withTimeout` / `withTimeoutOrNull`** — `kotlinx/coroutines/Timeout.kt`:
   - Creates a `TimeoutCoroutine` child coroutine that inherits the parent's context
   - Calls `scheduleResumeAfterDelay(time, ...)` on a special `TimeoutContinuation` (or directly on the `Delay`)
   - When the timeout fires, it calls `cancel(TimeoutCancellationException)` on the `TimeoutCoroutine`, which propagates cancellation to the block running inside it
   - `withTimeoutOrNull` catches `TimeoutCancellationException` and returns `null` instead of re-throwing

7. **`select { onTimeout { } }`** — `selects/OnTimeout.kt`. Registers a timeout clause in a select expression using the same `scheduleResumeAfterDelay` mechanism. This file is relevant to the full picture of how timeout integrates with `select`.

8. **`TestCoroutineScheduler`** — Used in tests to simulate virtual time advancement, confirming the delay/timeout contract without real wall-clock sleeping.

### Decisive Subtleties

- **Dispatcher as `Delay` implementor**: The coroutine's own dispatcher may implement `Delay` directly (e.g., `Dispatchers.IO`, event-loop dispatchers), bypassing `DefaultExecutor`. Only when the dispatcher does NOT implement `Delay` does it fall back to `DefaultExecutor`. This is the critical structural branch that must be understood.

- **Cancellation propagation in `withTimeout`**: The block runs inside a child coroutine; timeout fires by cancelling that child. The `TimeoutCancellationException` is a subclass of `CancellationException` but is treated as an error (not normal cancellation) at the `withTimeout` level. `withTimeoutOrNull` converts it to `null`. This is a nuance a developer modifying this behavior must understand.

- **`scheduleResumeAfterDelay` vs `invokeOnTimeout`**: The `Delay` interface has two methods; some dispatchers may override `invokeOnTimeout` (for the cancel-without-resume path used by `withTimeout`) differently from `scheduleResumeAfterDelay`.

### Key Files (Prioritized Reading List)

| Priority | File | Reason |
|---|---|---|
| 1 | `kotlinx/coroutines/Delay.kt` | Entry point: `delay()` function body, `Delay` interface |
| 2 | `kotlinx/coroutines/Timeout.kt` | `withTimeout` / `withTimeoutOrNull` implementation |
| 3 | `kotlinx/coroutines/EventLoop.common.kt` | Delay queue structures: `DelayedTask`, `DelayedResumeTask`, `DelayedTaskQueue` |
| 4 | `kotlinx/coroutines/DefaultExecutor.kt` | Fallback delay scheduler (JVM daemon thread) |
| 5 | `selects/OnTimeout.kt` | `select { onTimeout { } }` integration |
| 6 | Test files (`DelayTest.kt`, `TimeoutTest.kt`, virtual-time tests) | Behavioral contracts |

### Platform-Specific Mechanisms

- **JVM**: `DefaultExecutor` uses a daemon thread + sorted heap queue
- **JS**: Delegates to `window.setTimeout` / `clearTimeout`
- **Native**: Platform-specific thread + delay queue

### Tests That Should Appear

- `DelayTest.kt` — basic delay behavior
- `TimeoutTest.kt` — `withTimeout` / `withTimeoutOrNull` cancellation behavior
- Tests using `TestCoroutineScheduler` or `runTest` with `advanceTimeBy()` — virtual time

### Uncertainties (expected to be flagged)

- Exact behavior when a `withTimeout` fires while the block is suspended on an unrelated `suspendCancellableCoroutine` (platform-specific cancellation delivery timing)
- Whether platform dispatchers (e.g., `Dispatchers.Main` on Android) implement `Delay` themselves or delegate to `DefaultExecutor`
- Internal implementation of `DelayedTaskQueue` (heap vs TreeSet — may be platform-specific)

---

## Scoring Notes

A complete answer must:
- Identify `delay()` calling `scheduleResumeAfterDelay` via the `Delay` interface (**critical path**)
- Identify `DefaultExecutor` as the fallback scheduler (**critical depth**)
- Explain `withTimeout` cancellation mechanism (child coroutine + `TimeoutCancellationException`) (**critical depth**)
- Mention the dispatcher-as-`Delay` branch vs `DefaultExecutor` fallback (**critical subtlety**)

An answer that correctly names the files but does not describe the `Delay` interface dispatch mechanism fails D2.
An answer that omits `withTimeout`'s cancellation via child coroutine fails D2.
