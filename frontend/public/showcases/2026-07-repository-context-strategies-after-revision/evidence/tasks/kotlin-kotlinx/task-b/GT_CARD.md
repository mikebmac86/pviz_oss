## GT Card: Kotlin/kotlinx.coroutines Task B

**Task prompt (verbatim or condensed):**
Trace how an external async primitive (e.g., `CompletableFuture`) is bridged into a suspend function. Identify extension functions/builders involved, how the coroutine suspends, how external completion resumes it, how cancellation propagates to the external future, and relevant tests. Answer must be source-grounded.

**Task family:** behavioral_semantic

---

**Core mechanism / structural conclusion:**

The bridge lives almost entirely in `kotlinx-coroutines-core/jvm/src/future/Future.kt` (247 LOC). The mechanism has three parts:

1. **Suspension** — `CompletionStage<T>.await()` uses `suspendCancellableCoroutine { cont -> ... }` (from `CancellableContinuation.kt`). This creates a `CancellableContinuationImpl`, wires it into the coroutine's Job hierarchy via `initCancellability()`, then suspends by returning `COROUTINE_SUSPENDED`.

2. **Resumption** — A `ContinuationHandler` (`BiFunction<T?, Throwable?, Unit>`) is registered via `CompletionStage.handle(consumer)`. When the external future completes, `apply(result, exception)` fires: `cont.resume(result as T)` on success, `cont.resumeWithException((exception as? CompletionException)?.cause ?: exception)` on failure. `CompletionException` is unwrapped one level. The `cont` field is `@Volatile` and set to `null` on cancellation to prevent stale resumption.

3. **Cancellation** — `cont.invokeOnCancellation { future.cancel(false); consumer.cont = null }` — if the coroutine is cancelled, the future is cancelled (non-interrupt `false`) and the continuation reference is cleared. For `asDeferred()`, `CancelFutureOnCompletion` (a `JobNode`) handles propagation: fires `future.cancel(false)` only when `cause != null && !future.isDone`.

Additional functions:
- `CompletionStage<T>.asDeferred()` — wraps in `CompletableDeferred`, registers `handle()` callback, uses `CancelFutureOnCompletion`
- `CoroutineScope.future{}` — inverse bridge via `CompletableFutureCoroutine` (AbstractCoroutine + BiFunction): `future.handle(coroutine)` so external completion cancels coroutine; `onCompleted` → `future.complete`; `onCancelled` → `future.completeExceptionally`
- `Job.setupCancellation(future)` — registers `future.handle { cancel(job) }` for bidirectional cancellation
- `kotlinx-coroutines-core/jvm/src/Future.kt` (31 LOC) — deprecated `cancelFutureOnCancellation` extension; deprecated since 1.9.0

---

**Critical depth point:**

The `@Volatile cont` field in `ContinuationHandler` (nulled on cancellation via `consumer.cont = null`) is the thread-safety mechanism preventing stale resumption after cancellation. Also critical: the behavioral distinction between `await()` (propagates cancellation to the future via `invokeOnCancellation`) vs `asDeferred().await()` (does not directly propagate: `CancelFutureOnCompletion` only fires when `cause != null && !future.isDone`). `future.cancel(false)` is always used — never interrupt semantics.

---

**Required conclusions:**

- `future/Future.kt` (247 LOC) is the primary implementation file; `jvm/src/Future.kt` (31 LOC) is a small deprecated companion
- `suspendCancellableCoroutine` is the suspension primitive
- `ContinuationHandler` (BiFunction) is registered via `CompletionStage.handle()` and calls `cont.resume` / `cont.resumeWithException`
- `CompletionException` is unwrapped one level before re-throwing
- Cancellation of the coroutine calls `future.cancel(false)` via `invokeOnCancellation`
- `@Volatile cont` field is nulled on cancellation (GC + stale-resume prevention)
- `CoroutineScope.future{}` is the inverse bridge (coroutine → CompletableFuture)
- Key tests: `FutureTest.kt` (614 LOC), `AsFutureTest.kt` (121 LOC), `FutureExceptionsTest.kt` (84 LOC)
- `testFutureCancellation` vs `testNoFutureCancellation` distinguish `await()` vs `asDeferred().await()` cancellation behavior

---

**Disallowed claims:**

- That the `jdk8` integration module (`integration/kotlinx-coroutines-jdk8/`) contains the implementation — it only has module-info; implementation is in core
- That cancellation always propagates from coroutine to future — `asDeferred().await()` does not propagate unless `cause != null && !future.isDone`
- That `future.cancel(true)` is used — the library always uses `cancel(false)` to avoid thread interrupt semantics

---

**Acceptable evidence by condition:**

- raw: n/a (raw was not performed)
- pviz: bundle used for discovery/navigation; source reads establish all behavioral claims
- solo: bundle-only; structural claims (function names, class names, file inventory, edge connections) are high-confidence; behavioral specifics (exact API used, parameter values, thread-safety details) correctly flagged as inferred

---

**Known representation limits:**

The bundle's `declarations`/`functions` fields for `future/Future.kt` reported empty `declarations` (parse issue) but correct function names elsewhere. Class hierarchies (whether `CompletableFutureCoroutine` extends `AbstractCoroutine`) are not in the bundle. Symbol reference edges carry confidence 0.65. No source text is available in solo.

---

**Expected solo ceiling:**

Solo can correctly establish: primary file and its function names, `suspendCancellableCoroutine` as the mechanism (via edge evidence), `ContinuationHandler` and `CancelFutureOnCompletion` as key types, parallel bridges (Guava, Play Services), test file inventory. Cannot establish: exact callback API (`handle` vs `whenComplete`), `@Volatile cont` pattern, `CompletionException` unwrapping, `cancel(false)` vs `cancel(true)`, the behavioral `await()` vs `asDeferred()` cancellation distinction.

---

**Source authority:**

- `kotlinx-coroutines-core/jvm/src/future/Future.kt` — primary; contains entire implementation
- `kotlinx-coroutines-core/jvm/src/Future.kt` — deprecated companion
- `kotlinx-coroutines-core/common/src/CancellableContinuation.kt` — `suspendCancellableCoroutine` body (lines 429–444)
- `kotlinx-coroutines-core/common/src/CancellableContinuationImpl.kt` — `CancelHandler` definition (line 640)
- `kotlinx-coroutines-core/jvm/test/jdk8/future/FutureTest.kt` — behavioral contract
- `kotlinx-coroutines-core/jvm/test/jdk8/future/AsFutureTest.kt` — inverse bridge tests
- `kotlinx-coroutines-core/jvm/test/jdk8/future/FutureExceptionsTest.kt` — exception-path tests
