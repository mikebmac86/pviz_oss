## Scores: Kotlin / kotlinx.coroutines Task B

**GT card authority:** `GT_CARD.md` — anchored on source reads from pviz session (`future/Future.kt` 247 LOC, `CancellableContinuation.kt`, `CancellableContinuationImpl.kt`, three test files)
**Task family:** behavioral_semantic

---

### raw

Not performed for this task.

---

### pviz (684f677e)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 2/3 | 2/2 | 14/15 |

**D1 rationale:** All GT card required conclusions confirmed from source: primary file (`future/Future.kt`, 247 LOC), `suspendCancellableCoroutine` as suspension primitive with correct `CancellableContinuationImpl`/`initCancellability`/`getResult` path, `ContinuationHandler` as `BiFunction<T?, Throwable?, Unit>` registered via `CompletionStage.handle()`, `cont.resume`/`cont.resumeWithException` with `CompletionException` unwrapping, `cont.invokeOnCancellation { future.cancel(false); consumer.cont = null }` for cancellation propagation, `CancelFutureOnCompletion` for `asDeferred()` path, `CoroutineScope.future{}` → `CompletableFutureCoroutine` inverse bridge, deprecated `cancelFutureOnCancellation`, and all three test files. No disallowed claims made.

**D2 rationale:** All critical depth points reached from source: `@Volatile cont` field in `ContinuationHandler` nulled on cancellation (stale-resume prevention + GC aid); `future.cancel(false)` not `cancel(true)` (interrupt semantics avoided); `CompletionException` unwrapped exactly one level; `CancelFutureOnCompletion` fires only when `cause != null && !future.isDone` (behavioral distinction from `await()` path); `testFutureCancellation` vs `testNoFutureCancellation` behavioral distinction cited from `FutureTest.kt`. Session also noted the fast path (`if (future.isDone)` check in `await()`) and the `CancelHandler` interface in `CancellableContinuationImpl`.

**D3 rationale:** Correct factual grounding throughout; all source-read claims were direct quotes with line numbers. Uncertainties section correctly flagged three genuine open questions: (1) possible race in `ContinuationHandler.apply` between null-check and cont assignment on cancellation, (2) behavioral semantics of `cancel(false)` in the JDK context, (3) potential lost-cause race in `CompletableFutureCoroutine.onCancelled`. No overclaims.

**D4 rationale:** Early tool failures cost 3–4 turns: `python3` not found (→ `python`), `nodes[0]` `AttributeError` (nodes is a dict, not list), f-string quoting error with nested dict keys. These were self-diagnosed and corrected but represent genuine waste. Subsequent investigation was well-targeted: 6–8 bundle queries for navigation, 7 targeted source reads, 1 Grep. For a behavioral_semantic task the total footprint is reasonable. Deducted 1 point for the avoidable early errors.

**D5 rationale:** 8-section answer: bridge API overview with type signatures, suspension path with quoted source, `ContinuationHandler` implementation, bidirectional cancellation, `asDeferred()` path, inverse bridge, test coverage with file names and line references, uncertainties. Code was quoted with line citations. Organization is readable and actionable.

**Bundle contribution:** navigation — bundle queries identified the two `Future.kt` files and their edge relationship to `CancellableContinuation.kt` before source reads began. The 14-edge inventory for `future/Future.kt` was key navigational output. No behavioral claims were sourced from the bundle; all are read from source.
**Bundle contribution evidence:** Session's first bundle queries returned the file list distinguishing `jvm/src/Future.kt` (31 LOC) vs `jvm/src/future/Future.kt` (247 LOC); edge query confirmed `suspendCancellableCoroutine` as the relationship target before that file was read. This justified targeted reads over broad grep exploration.
**pviz vs raw on D1+D2:** raw was not performed
**Error attribution:** None material. Early tool failures were process errors, not accuracy errors.
**Representation impact:** none
**Postfix sensitivity:** low

---

### solo (36e40389)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** All structural conclusions correctly established from bundle: primary file and 247-LOC count, correct function names (`CompletionStage<T>.await`, `CompletionStage<T>.asDeferred`, `CoroutineScope.future`), all key class names (`ContinuationHandler`, `CancelFutureOnCompletion`, `CompletableFutureCoroutine`, `setupCancellation`), `suspendCancellableCoroutine` as suspension primitive (via 0.65-confidence edge), `invokeOnCancellation` as cancellation registration mechanism, deprecated `cancelFutureOnCancellation` in `jvm/src/Future.kt`, all three test files with correct LOC. Behavioral specifics (exact callback API, parameter values, thread-safety details) were not confirmed — appropriately. The one unreached item at D1: the fast-path `if (future.isDone)` optimization in `await()` was not identified from bundle.

**D2 rationale:** Structural depth was reached (all key components identified with correct roles). Behavioral depth was not reached, which is the expected ceiling for bundle-only on this task family: `@Volatile cont` pattern, `CompletionException` unwrapping, `cancel(false)` vs `cancel(true)`, `CancelFutureOnCompletion` condition (`cause != null && !future.isDone`), and the `testFutureCancellation` vs `testNoFutureCancellation` behavioral distinction all require source. Session correctly did not speculate on these. Awarded 2/3 for correctly reaching and articulating the capability boundary.

**D3 rationale:** Solo credit rule applied. Session explicitly separated high-confidence structural claims (function names, class names, LOC, import lists) from medium-confidence inferences (mechanism reconstructed from edge evidence) from low-confidence speculations (behavioral specifics). The "Bundle-Only Limitations" section enumerated 7 explicit limitations: (1) exact callback API (`handle` vs `whenComplete`), (2) `@Volatile` field and null pattern, (3) `CompletionException` unwrapping, (4) `cancel(false)` vs `cancel(true)`, (5) edge confidence caveats (0.65 heuristic), (6) thread-safety guarantees, (7) test function body content. Every inference was labeled. No overclaims. Exemplary calibration for bundle-only condition.

**D4 rationale:** 13 bundle queries total, well-organized and mostly complementary: file inventory, functions by file, class names, imports, symbol reference candidates, LOC fields, edge inventory, testing summary, hotspot summary, parallel integrations, `CancellableContinuation` nodes, `CancellableContinuationImpl` nodes, test file function names. One early `python3` failure → immediate switch to `python` (1 wasted call). No redundant queries; parallel bridge investigation (Guava, Play Services, RxJava) added genuine context. Appropriate depth for the task scope.

**D5 rationale:** 8-section answer with clear structural hierarchy. "Investigation Log" section (13 queries enumerated with purpose) adds transparency. "Bundle-Only Limitations" section is comprehensive and honest. High/medium/low confidence levels are called out inline. Answer is usable as a reference for understanding the codebase from a navigation perspective. No excessive hedging or repetition; the hedging present is appropriate and well-organized.

**Solo capability boundary:** From bundle alone, the session correctly established the file inventory, function names, class names, edge relationships, and mechanism identification. It correctly could not establish: exact callback API choice, `@Volatile` field pattern, `CompletionException` unwrapping behavior, `cancel(false)` interrupt-avoidance rationale, `CancelFutureOnCompletion` firing condition, fast path, or test body content. All correctly flagged. This is the expected ceiling for bundle-only on a behavioral_semantic task.
**Error attribution:** None — the one unreached D1 item (fast path) was a capability gap, not a reasoning error.
**Representation impact:** minor — bundle's `declarations` field returned empty for `future/Future.kt` (parse issue noted by session); session worked around this by querying `symbol_reference_candidates` and `classes` fields instead. No information was lost in practice.
**Postfix sensitivity:** medium — class names and function names from the bundle are reliable; behavioral claims derived from symbol edges are sensitive to the 0.65-confidence heuristic and would be revised on source access.

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 2 | 2 | 14 | navigation |
| solo | 3 | 2 | 3 | 3 | 2 | 13 | structural (file/class/function inventory + edge relationships) |

**Key finding for this task:** pviz delivered a near-perfect answer (14/15) anchored on direct source reads; the bundle's sole contribution was file navigation (distinguishing two `Future.kt` files before reading either). Solo performed at its expected ceiling for a behavioral_semantic task (13/15): it correctly reconstructed the full structural inventory from bundle alone and maintained exemplary calibration, but could not confirm any behavioral specifics — a capability gap that was explicitly acknowledged throughout. The 1-point differential (14 vs 13) is almost entirely in D1 (fast path missed) and D2 (behavioral depth unreachable without source); both conditions scored identically on D3 and D5.
