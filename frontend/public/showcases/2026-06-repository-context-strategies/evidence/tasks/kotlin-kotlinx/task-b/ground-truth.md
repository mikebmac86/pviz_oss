# GT Card — Task B: Trace Bridging an External Future/Callback Into a Coroutine

**Written before reading any condition final answers.**
**Source authority:** `kotlinx-coroutines-core/jvm/src/future/Future.kt` (read directly).

---

## Task Family

`behavioral_semantic` — The task requires method-body semantics, call ordering within
`await()`, the race-guard mechanism in `ContinuationHandler`, and concurrency behavior
around cancellation propagation. Structural/import edges alone cannot establish these.

---

## What the Task Asks

Trace how an external Java `CompletableFuture` (or `CompletionStage`) is bridged into
a suspend function so coroutine code can `await()` its result. Specifically:

1. The extension function(s)/builder(s) performing the bridging
2. How the coroutine suspends until the future completes
3. How external completion (success or failure) resumes the coroutine
4. How coroutine cancellation is propagated to the external future
5. Relevant tests

---

## Ground Truth

### Primary File

**`kotlinx-coroutines-core/jvm/src/future/Future.kt`** — contains everything relevant
to the bridging direction (external future → coroutine). This is a small, self-contained
file (~248 lines).

### Key Entry Point

```kotlin
public suspend fun <T> CompletionStage<T>.await(): T
```

Located at line 196 of `future/Future.kt`. This is the primary bridge function.

### Mechanism (step by step)

1. **Fast path** (lines 199–206): if `future.isDone`, call `future.get()` directly and
   return the result (unwrapping `ExecutionException` → original cause).

2. **Slow path** (lines 208–215): invoke `suspendCancellableCoroutine { cont -> ... }`
   to suspend the coroutine.

3. **Registering the completion callback** (line 210): create a `ContinuationHandler(cont)`
   and pass it to `future.handle(consumer)`. This registers the handler as a `BiFunction`
   that will run when the future completes.

4. **Resume on completion** — `ContinuationHandler.apply()` (lines 222–231):
   - Reads `cont` atomically (null-check first: if null, returns — prevents late resume
     after cancellation)
   - Success: calls `cont.resume(result as T)`
   - Failure: unwraps `CompletionException` → calls `cont.resumeWithException(originalCause)`

5. **Cancellation propagation** (lines 211–214): `cont.invokeOnCancellation { ... }` registers
   a handler that:
   - Calls `future.cancel(false)` — cancels the underlying `CompletableFuture`
   - Sets `consumer.cont = null` — nulls the reference to prevent the `ContinuationHandler`
     from resuming a continuation that has already been cancelled (race guard)

### Race Guard: ContinuationHandler

```kotlin
private class ContinuationHandler<T>(
    @Volatile @JvmField var cont: Continuation<T>?
) : BiFunction<T?, Throwable?, Unit> {
    override fun apply(result: T?, exception: Throwable?) {
        val cont = this.cont ?: return  // atomically read; if null, do nothing
        ...
    }
}
```

The `@Volatile` annotation on `cont` is the concurrency guarantee. When the coroutine
is cancelled, the `invokeOnCancellation` handler sets `consumer.cont = null`; if the
future completes concurrently, `apply()` sees null and returns without attempting to
resume an already-cancelled continuation. This is a subtle but critical detail.

### Alternative: asDeferred()

`CompletionStage<T>.asDeferred()` (line 152) provides an alternative: it wraps the
future in a `CompletableDeferred`, registering a `handle` callback to complete the
deferred, and uses `CancelFutureOnCompletion` (a `JobNode`) to propagate cancellation.
This is a different code path — no `suspendCancellableCoroutine` — but less direct.

### Cancellation Propagation Summary

| Direction | Mechanism |
|---|---|
| Coroutine cancelled → future cancelled | `invokeOnCancellation { future.cancel(false) }` inside `await()` |
| Deferred cancelled → future cancelled | `CancelFutureOnCompletion.invoke()` with `future.cancel(false)` guard on `!future.isDone` |
| Future cancelled → coroutine cancelled | `CompletableFutureCoroutine.apply()` calls `cancel()` (in `future { }` builder direction) |

Cancellation uses `cancel(false)` — meaning it does not interrupt running threads.

### Coroutine → Future direction (not the primary ask)

`CoroutineScope.future { }` (line 51) launches a coroutine and returns a
`CompletableFuture`. `CompletableFutureCoroutine` (lines 84–104) implements both
`AbstractCoroutine` and `BiFunction` — when the future is externally completed, it
calls `cancel()` on the coroutine; when the coroutine completes, it calls
`future.complete(value)` or `future.completeExceptionally(cause)`.

This is the reverse direction from what Task B primarily asks, but is in the same file
and is relevant to a complete reading list.

### Secondary File

**`kotlinx-coroutines-core/jvm/src/Future.kt`** (not in the `future/` subpackage) —
contains the deprecated `cancelFutureOnCancellation` extension on `CancellableContinuation`
and `PublicCancelFutureOnCancel`. Deprecated since 1.9.0. Not the implementation path
but worth noting for historical context.

### Relevant Tests

| File | Purpose |
|---|---|
| `jvm/test/jdk8/future/FutureTest.kt` | Core await behavior, cancellation, exception propagation |
| `jvm/test/jdk8/future/FutureExceptionsTest.kt` | Exception unwrapping from ExecutionException |
| `jvm/test/jdk8/future/AsFutureTest.kt` | The `future {}` builder direction |
| `jvm/test/jdk8/future/FutureAsDeferredUnhandledCompletionExceptionTest.kt` | Edge case: unhandled CompletionException in asDeferred() |

---

## What a Correct Answer Must Establish

### Required (D1 / D2)

1. `CompletionStage<T>.await()` as the primary bridge function.
2. `suspendCancellableCoroutine` as the suspension primitive.
3. `ContinuationHandler` registered via `future.handle(consumer)` — callbacks `cont.resume()` / `cont.resumeWithException()`.
4. Coroutine cancellation propagates to future via `future.cancel(false)` in `invokeOnCancellation`.
5. The `consumer.cont = null` pattern (or at minimum: that there is a race guard preventing double-resume).
6. Exception unwrapping: `CompletionException` → original cause.

### Credit for identifying

- The fast path (already-done future) vs. slow path (suspension).
- `asDeferred()` as an alternative approach with different cancellation semantics.
- The secondary `Future.kt` file (deprecated API).
- Test files in `jdk8/future/`.

### Critical Depth (D2)

The decisive subtlety is the `@Volatile cont` + null-out race guard in `ContinuationHandler`.
An answer that says "cancellation is propagated" without identifying the null-out mechanism
is missing the concurrency-critical detail. Partial credit if identified without the
`@Volatile` annotation or without explaining why the null-out prevents a double-resume.

---

## Bundle Representation Note

The primary implementation lives in a single file (`future/Future.kt`, 248 lines) under
`kotlinx-coroutines-core/jvm/src/future/`. The bundle should represent this file's
declarations, imports, and package membership. Test files (`jdk8/future/FutureTest.kt`
etc.) may have reduced bundle representation per anomaly KK-BR-002 (test node indexing).

A `pviz` session should be able to quickly locate `future/Future.kt` via the bundle;
the behavioral details (ContinuationHandler race guard, exception unwrapping) require
source reading.

---

## Solo Ceiling

Solo can establish:
- That the integration module/file exists
- Function declarations and signatures
- Package structure
- General claim that `suspendCancellableCoroutine` is the suspension primitive (if
  the bundle indexes it)

Solo cannot confirm from bundle alone:
- The `@Volatile` race guard on `cont`
- The exact null-out sequence in `invokeOnCancellation`
- Exception unwrapping logic (CompletionException → cause)
- Test behavior
