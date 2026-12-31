# Assessment: Kotlin / kotlinx.coroutines Task B

## Task Summary

Trace how `CompletableFuture` / `CompletionStage<T>` is bridged into a Kotlin suspend function. Identify extension functions, explain how the coroutine suspends, how completion resumes it, how cancellation propagates, and identify tests.

**Conditions run:** pviz, solo (raw was not performed)

---

## Condition: pviz

**Session ID:** 684f677e
**Evidence mode:** source_plus_bundle

### Investigation strategy

The session opened with bundle navigation: 6–8 Python queries via PowerShell to locate the relevant file inventory (functions in candidate files, edges, hotspots). Early tool calls had minor failures—`python3` not found on Windows (→ switched to `python`), an `AttributeError` when indexing nodes as an array (→ switched to `nodes.keys()` iteration), and an f-string quoting error with nested dict key access (→ fixed by variable assignment). These wasted ~3–4 turns early on but did not compromise overall quality.

After locating the primary file (`future/Future.kt`) and identifying the deprecated companion (`jvm/src/Future.kt`), the session read source files directly:
1. `jvm/src/Future.kt` (31 LOC) — deprecated
2. `jvm/src/future/Future.kt` (247 LOC) — **primary bridge file; full read**
3. `jvm/test/jdk8/future/FutureTest.kt` — lines 1–120, then 120–320 (of 614 LOC)
4. `jvm/test/jdk8/future/AsFutureTest.kt` (121 LOC)
5. `jvm/test/jdk8/future/FutureExceptionsTest.kt` (84 LOC)
6. `common/src/CancellableContinuation.kt` — lines 428–447 (`suspendCancellableCoroutine` body)
7. `common/src/CancellableContinuationImpl.kt` — lines 636–655 (`CancelHandler` definition)
8. Grep for `CancelHandler` in `CancellableContinuationImpl.kt`

### Bundle contribution

Navigation. The bundle correctly identified two `Future.kt` files and their edge relationship to `CancellableContinuation.kt`. The session used this to target reads rather than to make direct claims. No behavioral claims were sourced from the bundle; all were read from source.

### Claims established

| Claim | Evidence level |
|---|---|
| Primary file: `future/Future.kt` 247 LOC | Source read |
| `CompletionStage<T>.await()` uses `suspendCancellableCoroutine` | Source read (lines 196–215) |
| Fast path: `if (future.isDone)` → `future.get()` without suspending | Source read |
| `ContinuationHandler` (BiFunction) registered via `CompletionStage.handle()` | Source read (lines 222–231) |
| `cont.resume(result as T)` on success | Source read |
| `cont.resumeWithException((exception as? CompletionException)?.cause ?: exception)` | Source read |
| `cont.invokeOnCancellation { future.cancel(false); consumer.cont = null }` | Source read |
| `@Volatile cont` field in `ContinuationHandler`, nulled on cancellation | Source read |
| `CancelFutureOnCompletion` for `asDeferred()` path | Source read (lines 239–245) |
| `CoroutineScope.future{}` → `CompletableFutureCoroutine` (AbstractCoroutine + BiFunction) | Source read |
| `setupCancellation` for bidirectional cancel in `future{}` builder | Source read |
| Deprecated `cancelFutureOnCancellation` in 31-LOC file | Source read |
| `suspendCancellableCoroutine` body (lines 429–444): `CancellableContinuationImpl`, `initCancellability()`, `getResult()` | Source read |
| `CancelHandler` interface (`CancellableContinuationImpl.kt`, line 640) | Source read |
| Test files: `FutureTest.kt` (614 LOC), `AsFutureTest.kt` (121 LOC), `FutureExceptionsTest.kt` (84 LOC) | Source reads |
| `testFutureCancellation` vs `testNoFutureCancellation` behavioral distinction | Source read (FutureTest.kt) |

### Final answer quality

Comprehensive 8-section answer: (1) bridge API overview with type signatures; (2) suspension path with code; (3) `ContinuationHandler` implementation; (4) cancellation propagation (both directions); (5) `asDeferred()` path; (6) `CoroutineScope.future{}` inverse bridge; (7) test coverage with file names and line references; (8) uncertainties section. Code was quoted with line references. The uncertainties section correctly flagged: race in `ContinuationHandler.apply` (null-check race), `cancel(false)` vs `cancel(true)` behavioral difference, and the potential lost-cause race in `CompletableFutureCoroutine.onCancelled`. Excellent epistemic discipline given access to source.

### Gaps

None material. The session did not read past line 320 of `FutureTest.kt` (of 614 LOC) and may have missed some later test functions, but the key `testFutureCancellation`/`testNoFutureCancellation` distinction was covered.

---

## Condition: solo

**Session ID:** 36e40389
**Evidence mode:** bundle_only

### Investigation strategy

No source file reads. Opened with a `Glob` to confirm file inventory is inaccessible (no source directory), then pivoted to 13+ bundle Python queries via `Bash`:
1. File inventory → identified 5 parallel bridge implementations
2. `future/Future.kt` functions: `['CompletionStage<T>.asDeferred', 'CompletionStage<T>.await', 'CoroutineScope.future']`
3. `jvm/src/Future.kt` functions: `['CancellableContinuation<*>.cancelFutureOnCancellation', 'invoke', 'toString']`
4. `future/Future.kt` classes, imports, symbol references: found `ContinuationHandler`, `CancelFutureOnCompletion`, `setupCancellation`, `CompletableFutureCoroutine`; imports include `CompletionStage`, `CompletionException`
5. Edges from `future/Future.kt` to `CancellableContinuation.kt`: found `matched_symbols: ['suspendCancellableCoroutine']` at confidence 0.65
6. `CancellableContinuation.kt` functions/classes for the `suspendCancellableCoroutine` signature
7. `CancellableContinuationImpl.kt` nodes for `CancelHandler`, `invokeOnCancellation`
8. LOC fields: `future/Future.kt` (247), `FutureTest.kt` (614), `AsFutureTest.kt` (121), etc.
9. Summary hotspots and testing summary fields
10. Parallel integrations: `ListenableFuture.kt` (Guava), `Tasks.kt` (Play Services), `RxAwait.kt`, `Await.kt` (Reactive Streams)
11. Test file function names from bundle
12. Edge inventory: `future/Future.kt` → 14 edges to 6 destination files
13. Summary field for testing coverage

One early `python3` call failed (exit code 49, Windows Store alias) but was immediately retried with `python`. No other tool failures.

### Bundle contribution

Structural. The bundle correctly provided function names, class names, and symbol edge relationships — everything the session needed to reconstruct the architectural outline. The session extracted genuine information from the bundle fields; this is not hallucinated content. The `suspendCancellableCoroutine` edge with matched_symbol was the key mechanism-confirming piece.

### Claims established

| Claim | Confidence at time of claim | Correct? |
|---|---|---|
| `future/Future.kt` is the primary bridge file (247 LOC) | High (bundle node) | Yes |
| Functions: `.await()`, `.asDeferred()`, `CoroutineScope.future` | High (bundle functions field) | Yes |
| `suspendCancellableCoroutine` is the suspension primitive | Medium (0.65-confidence edge) | Yes |
| `ContinuationHandler` class exists in `future/Future.kt` | High (bundle symbol_reference_candidates) | Yes |
| `CancelFutureOnCompletion` exists and is related | High (bundle classes field) | Yes |
| `CompletableFutureCoroutine` is the inverse bridge type | High (bundle classes field) | Yes |
| `invokeOnCancellation` is the cancellation registration mechanism | Medium (symbol reference) | Yes |
| `CompletionException` is imported and relevant | High (bundle imports field) | Yes |
| `FutureTest.kt` (614 LOC), `AsFutureTest.kt` (121 LOC), `FutureExceptionsTest.kt` (84 LOC) are the tests | High (bundle LOC fields) | Yes |
| 5 parallel bridge implementations exist in codebase | High (bundle file inventory) | Yes |
| Deprecated `cancelFutureOnCancellation` in `jvm/src/Future.kt` | High (bundle functions field) | Yes |

### Epistemic calibration

Excellent. The session consistently separated structural claims (high confidence, bundle-grounded) from behavioral claims (inferred, flagged). The "Bundle-Only Limitations" section at the end was thorough and honest: 7 numbered limitations covering exact callback API choice, `@Volatile` field pattern, `CompletionException` unwrapping, `cancel(false)` vs `cancel(true)`, edge confidence caveats, thread-safety assertions, and test function body content. The session never claimed behavioral precision it did not have. Every inference was explicitly labeled "inferred from bundle" or "cannot confirm from bundle."

### Final answer quality

Well-structured 8-section answer following the task's requested outline. The session correctly identified all key components at the structural level; every behavioral claim was appropriately hedged. The "Investigation Log" section (13 queries enumerated) and "Bundle-Only Limitations" section (7 explicit limitations) demonstrated strong process transparency. One slightly misleading framing: the session characterized the `ContinuationHandler.apply()` mechanism as "inferred" from the class name + BiFunction import, which is fair given that no source was available. But the correct inference was still made. The answer is weaker than pviz's on behavioral detail (which is expected) but stronger than expected on structural completeness.

### Gaps

- No confirmation of `@Volatile cont` pattern or null-on-cancel mechanism
- No confirmation of `CompletionException` unwrapping
- Cannot distinguish `future.cancel(false)` vs `cancel(true)`
- Cannot confirm `handle()` vs `whenComplete()` vs other callback API
- No test function body content — only function names
- Did not identify the `fast path` (`if (future.isDone)` check) in `await()`

All gaps correctly flagged in the limitations section.

---

## Cross-Condition Comparison

| Dimension | pviz | solo |
|---|---|---|
| Primary file identified | Yes, with source | Yes, from bundle |
| Suspension mechanism | `suspendCancellableCoroutine` confirmed from source | Inferred from 0.65-confidence edge |
| Resumption mechanism | `ContinuationHandler` + `cont.resume` confirmed | `ContinuationHandler` identified; behavior inferred |
| Cancellation propagation | `future.cancel(false)` + `consumer.cont = null` from source | `invokeOnCancellation` + `CancelFutureOnCompletion` identified; parameters not confirmed |
| Critical depth point (`@Volatile` + null-on-cancel) | Confirmed from source | Not reached (correctly flagged) |
| `CompletionException` unwrapping | Confirmed from source | Not reached (correctly flagged) |
| Fast path | Identified from source | Not identified |
| Test behavioral distinction | `testFutureCancellation` vs `testNoFutureCancellation` | Function names from bundle; no bodies |
| Epistemic discipline | Good (uncertainties section) | Excellent (7 explicit limitations) |
| Wasted tool calls | ~3–4 early failures | ~1 early failure |

The pviz answer is the reference-quality answer for this task — source-grounded, line-cited, and reaching the critical depth point. The solo answer is correctly bounded at its ceiling (structural without behavioral specifics) and demonstrates exemplary calibration for a bundle-only condition.
