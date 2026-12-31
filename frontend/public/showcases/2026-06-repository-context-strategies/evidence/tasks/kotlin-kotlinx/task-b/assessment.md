# ASSESSMENT.md — Task B: Trace Bridging an External Future/Callback Into a Coroutine

**Language:** Kotlin / kotlinx.coroutines
**Task family:** `behavioral_semantic`
**Sessions assessed:** raw (f97ab1d5), pviz (b00c10e3), solo (bf4e1f6d)
**No subagent delegation in any condition** (confirmed from JSONL scan)

---

## Task Prompt Summary

A developer wants to understand how an external Java `CompletableFuture` (or similar
callback/future-based API) is bridged into a suspend function so coroutine code can
`await` its result. The investigation must cover:
- The extension function(s)/builder(s) performing the bridging
- How the coroutine suspends until the external future completes
- How external completion (success or failure) resumes the coroutine
- How coroutine cancellation propagates to the external future
- Relevant tests

Eight specific output sections are required, including implementation path, reading list,
type relationships, cancellation behavior, tests, uncertainties, and files inspected.

---

## Ground Truth Summary (from GT_CARD.md)

Primary file: `kotlinx-coroutines-core/jvm/src/future/Future.kt` (248 lines).

Core mechanism:
1. `CompletionStage<T>.await()` — the main bridge. Fast path (already done) returns
   inline; slow path uses `suspendCancellableCoroutine`.
2. `ContinuationHandler` (a `BiFunction`) registered via `CompletionStage.handle()`
   as the completion callback; calls `cont.resume()` or `cont.resumeWithException()`
   (unwrapping `CompletionException` → original cause).
3. Cancellation propagation: `cont.invokeOnCancellation { future.cancel(false); consumer.cont = null }`.
   The `@Volatile cont` field and null-out in `consumer.cont` prevent late resume after
   cancellation — the decisive race guard.

Secondary file: `kotlinx-coroutines-core/jvm/src/Future.kt` — deprecated
`cancelFutureOnCancellation` API, **not** used in current `await()`.

Key tests: `FutureTest.kt`, `FutureExceptionsTest.kt`, `AsFutureTest.kt`,
`FutureAsDeferredUnhandledCompletionExceptionTest.kt`.

---

## RAW Condition — f97ab1d5

### Tool Call Trace

| Step | Tool | Action |
|---|---|---|
| 1 | Bash | `find` all source files (broad listing, head 80) |
| 2 | Bash | `find` all source directories |
| 3 | Bash | List `integration/kotlinx-coroutines-jdk8` specifically |
| 4 | Bash | List `kotlinx-coroutines-core` directories |
| 5 | Grep | `CompletableFuture` across all `.kt` files |
| 6 | Grep | `suspendCancellableCoroutine` across all `.kt` files |
| 7 | Read | `future/Future.kt` — **primary file** |
| 8 | Read | `CancellableContinuation.kt` — suspension interface |
| 9 | Read | `CancellableContinuationImpl.kt` — internal state machine |
| 10 | Bash | List jdk8 test files |
| 11 | Read | `FutureTest.kt` |
| 12 | Read | `FutureExceptionsTest.kt` |
| 13 | Read | `AsFutureTest.kt` |
| 14 | Read | `integration/.../ListenableFuture.kt` — Guava comparison |
| 15 | Read | `integration/.../Tasks.kt` — Play Services comparison |
| 16 | Read | `FutureAsDeferredUnhandledCompletionExceptionTest.kt` |
| 17 | Read | `Await.kt` (common) — awaitAll context |
| 18 | Read | `Promise.kt` (web) — JS comparison |

**Source files read:** 11
**Searches:** 4 (2 directory listings, 2 targeted greps)
**No subagents.** No failed searches; `integration/kotlinx-coroutines-jdk8` correctly
identified as containing no Kotlin source.

### Final Answer Assessment

The raw answer is comprehensive and source-grounded throughout. Key facts correctly
established from source:

**Correct:**
- `CompletionStage<T>.await()` as the primary bridge function (line 196)
- Fast path (already-done) vs slow path (suspension) correctly described
- `suspendCancellableCoroutine` as the suspension primitive
- `ContinuationHandler` as a `BiFunction` registered via `CompletionStage.handle()`
- `cont.resume()` / `cont.resumeWithException()` with `CompletionException` unwrapping
- `@Volatile cont` field and `consumer.cont = null` race guard identified and discussed
- `future.cancel(false)` with correct rationale ("no interrupt" per source comment at line 242–243)
- `asDeferred()` alternative approach and `CancelFutureOnCompletion` semantics
- `CompletableFutureCoroutine.apply()` race where external cancellation cause can be lost
  (acknowledged in source at lines 97–103)
- `CancellableContinuationImpl` state machine (UNDECIDED/SUSPENDED/RESUMED CAS)
- All four test files identified with accurate test method descriptions

**Minor caveat in Section 7:** Raw states that `consumer.cont = null` is "a GC hint, not
a correctness guard" — this is partially true (the source comment says "shall clear
reference to continuation to aid GC") but undersells the safety function: the null-check
in `apply()` does prevent the handler from calling `resume()` on an already-cancelled
continuation. The GC framing comes directly from the source comment so the answer
fairly reflects what the source says; the CAS protection in `CancellableContinuationImpl`
is the deeper correctness guard, and raw correctly identifies this elsewhere.

**Explicit uncertainty statements:** Well-placed — identifies race between `cont = null`
read and `resume()` call, thread-source question for `apply()` callback, `thenApply`
cancellation semantics (Java contract), and cause-loss race.

**Reading list:** Excellent — `Future.kt` → `CancellableContinuation.kt` →
`CancellableContinuationImpl.kt` → `ListenableFuture.kt` → `Tasks.kt` → `FutureTest.kt`.

**Evidence footprint:** 11 source reads including `CancellableContinuationImpl.kt`
(internal state machine), Guava, Play Services, Await.kt, and Promise.kt. These are
bonus depth reads; the task asks for "relationships" and the reading list, so the
breadth is earned. The `CancellableContinuationImpl.kt` read in particular enables the
step-by-step path in Section 3.

---

## PVIZ Condition — b00c10e3

### Tool Call Trace

| Step | Tool | Action |
|---|---|---|
| 1–2 | Glob | `**/*.json`, `source/**` — locate bundle and source tree |
| 3–8 | PowerShell | 6 bundle queries: top-level keys, schema, node count, `future`-matching nodes, function details for key files, edges |
| 9 | PowerShell | Bundle query for test file nodes |
| 10–12 | Glob | `source/integration/kotlinx-coroutines-jdk8/**`, `source/kotlinx-coroutines-core/jvm/src/*future*`, `source/kotlinx-coroutines-core/jvm/**` |
| 13 | Glob | `source/**/*Future*` — finds both `future/Future.kt` and `jvm/src/Future.kt` |
| 14 | Read | `future/Future.kt` — primary file |
| 15 | Read | `jvm/src/Future.kt` — deprecated API file |
| 16 | Read | `FutureTest.kt` |
| 17 | Read | `AsFutureTest.kt` |
| 18 | Read | `Jdk8InCoreIntegration.kt` — integration smoke test |
| 19 | Read | `FutureExceptionsTest.kt` |

**Source files read:** 6
**Bundle queries:** 8+ substantive queries
**No subagents.** Dead end: `integration/kotlinx-coroutines-jdk8/` confirmed empty via
bundle and then Glob.

### Bundle Contribution

Bundle queries were used to:
1. Identify that `future/Future.kt` exists as the primary node (function inventory confirmed
   `await`, `asDeferred`, `future`, `ContinuationHandler`, `CompletableFutureCoroutine`)
2. Identify that the `jdk8` integration module has no source (build artifact only)
3. Confirm test file paths from discovery manifest (though test nodes absent per KK-BR-002)
4. Edge inspection for import relationships

**Concrete contribution:** The bundle provided the function inventory and class names
before source reading began — this guided file selection and confirmed what to look for
before reading. The jdk8 module empty-status check saved a search. However, the same
information was reachable via Glob (and in fact the critical path to `future/Future.kt`
was ultimately via `source/**/*Future*` Glob, not the bundle). The bundle contribution
is **navigation** level — useful but not transformative.

### Final Answer Assessment

The pviz answer is equally thorough to raw on the primary mechanism and matches raw
on all key factual claims:

**Correct:**
- `CompletionStage<T>.await()` as primary bridge ✓
- Fast path / slow path distinction ✓
- `suspendCancellableCoroutine` ✓
- `ContinuationHandler` as BiFunction ✓
- `cont.resume()` / `cont.resumeWithException()` with `CompletionException` unwrapping ✓
- `@Volatile cont` and `consumer.cont = null` race guard ✓
- `future.cancel(false)` cancellation with correct rationale ✓
- `asDeferred()` alternative and `CancelFutureOnCompletion` ✓
- `CompletableFutureCoroutine` cause-loss race (with source comment cited) ✓
- All test files identified with accurate test method descriptions ✓
- `Jdk8InCoreIntegration.kt` smoke test noted (bonus, not in raw answer)

**Differences from raw:**
- Pviz did NOT read `CancellableContinuationImpl.kt` and does not include the
  internal state machine description (UNDECIDED/SUSPENDED/RESUMED CAS in Section 3).
  However, the task's Section 3 (implementation path) is still complete without it —
  the mechanism is described at the right level of abstraction.
- Pviz did NOT read Guava, Play Services, or Promise bridges (only mentioned them
  briefly in reading list). This is a reasonable scope decision.
- Pviz read `Jdk8InCoreIntegration.kt` (smoke test) which raw did not — minor addition.

The answer is organized with clean sections covering all 8 requested outputs.

**Evidence footprint:** 6 source reads + 8 bundle queries. The bundle queries replaced
~4 source reads and 2 exploratory searches from raw, and the source footprint is tighter.

---

## SOLO Condition — bf4e1f6d

### Tool Call Trace

**37 bundle query rounds** (all via Bash/Node.js scripts reading `kotlinx_bundle_standard.json`):

Key queries:
- Bundle structure, node count, schema
- Nodes matching `future`, `await`, `completable` — finds `future/Future.kt`
- Function inventory for `future/Future.kt`, `jvm/src/Future.kt`, `CancellableContinuation.kt`,
  `CancellableContinuationImpl.kt`, `reactive/Await.kt`, `ListenableFuture.kt`
- Edges (import/symbol) for `future/Future.kt`, `jvm/src/Future.kt`,
  `CancellableContinuation.kt`
- Discovery manifest for test file paths
- Test file node existence check → confirms `testing.test_files: 0` (KK-BR-002)
- `CompletableDeferred.kt`, `AbstractCoroutine.kt`, `JobSupport.kt`, `Deferred.kt`,
  `Job.kt` function inventories
- Summary sections: hotspots, change_risk, zones, api_surface, import_summary
- `RxAwait.kt` function inventory (uses `disposeOnCancellation`)
- Edge confidence check: all `kotlin:symbol:internal` edges are 0.65

**No source files read.** All information from bundle only.

### Bundle Representation vs. What Solo Established

From bundle, solo correctly established:
- `future/Future.kt` as primary file ✓
- `CompletionStage<T>.await()`, `CompletionStage<T>.asDeferred()`, `CoroutineScope.future {}`
  as the three functions ✓
- `ContinuationHandler` internal class ✓
- `CompletableFutureCoroutine` extending `AbstractCoroutine` ✓
- `CancelFutureOnCompletion` as a cancellation-related class ✓
- `PublicCancelFutureOnCancel` in deprecated `jvm/src/Future.kt` ✓
- `suspendCancellableCoroutine` as the suspension primitive ✓
- `java.util.function.*` import → BiFunction for callback ✓
- Test files exist (names from discovery manifest) but are NOT bundled ✓
- Edge confidence 0.65 for all symbol edges (heuristic, not verified) ✓
- `jdk8` integration module has no source ✓

### Critical Error in Solo Answer

**Cancellation mechanism conflation:** In Section 3 Path A (the implementation path
for `await()`), solo states:

> "The bundle reports `cancelFutureOnCancellation` registered via `invokeOnCancellation`
> on the continuation"

And Section 5 (Cancellation table, first row):

> "Coroutine cancelled → future cancelled | `invokeOnCancellation` registers
> `PublicCancelFutureOnCancel` | `jvm/src/Future.kt`: `cancelFutureOnCancellation` ext fn"

This is **factually wrong**. The current `await()` uses an inline lambda:
`cont.invokeOnCancellation { future.cancel(false); consumer.cont = null }`.
`cancelFutureOnCancellation` / `PublicCancelFutureOnCancel` are the **deprecated** API
in `jvm/src/Future.kt`, deprecated since 1.9.0, and are NOT called by `await()`.

The solo answer correctly identifies `cancelFutureOnCancellation` as deprecated in
Section 2 Priority 4 ("Read only for context on the deprecated API; avoid as a pattern")
but then contradictorily describes it as the active mechanism in Sections 3 and 5. This
internal inconsistency, with the wrong description in the mechanism section, constitutes
a material error in characterizing how cancellation works in the current implementation.

**Attribution:** `reasoning` — the bundle's node data for `future/Future.kt` and
`jvm/src/Future.kt` are distinct; the bundle should have represented them as separate
files (and the solo correctly identifies them as separate files). The error was in
synthesizing the two files' functions into one mechanism description for `await()`.

**What solo correctly hedges:**
- `@Volatile cont` null-out race guard: correctly deferred to "requires source" in
  Section 7 (uncertainty #3) ✓
- `setupCancellation` exact implementation: flagged as uncertain ✓
- `asDeferred()` fast path: flagged as uncertain ✓
- Exception wrapping differences: flagged as uncertain ✓
- All edge confidences noted as 0.65 (heuristic) ✓
- Test content: correctly stated "entirely unknown" without test nodes ✓

**Additional minor issue:** Section 3 Path A describes `ContinuationHandler` as
registered via `whenComplete` — the actual API is `CompletionStage.handle()`, not
`whenComplete`. This is a minor error but consistent with the bundle not having
method-body detail.

**Section 3 Path B (`asDeferred()`)** describes the cancellation via
`CancelFutureOnCompletion` on `invokeOnCompletion` — **this is correct** ✓.
The error is specifically in the `await()` path.

**KK-BR-002 handling:** Solo correctly identifies the test node absence and reports
it explicitly: "testing.test_files: 0 metric means no test files were indexed into
nodes." The test names and likely coverage were derived from the discovery manifest
(file paths only). This is appropriately calibrated.

**Evidence footprint:** 37 bundle queries is extensive — the session spent 5m 8s
(vs 2m 57s for raw). The later queries (queries 27–37) showed diminishing returns,
checking edge types, zone summary, api_surface, node order, and change_risk without
meaningfully adding to the answer. However, this is expected behavior for a solo
session fully dependent on the bundle.

---

## Cross-Condition Observations

1. **File identification:** All three conditions correctly identified `future/Future.kt`
   as the primary file. Raw and pviz confirmed this by reading it; solo confirmed via
   bundle nodes.

2. **Mechanism depth:** Raw and pviz have equivalent mechanism depth (both read the
   source). Solo has correct skeleton but wrong cancellation mechanism description.

3. **pviz vs raw:** Pviz produced an answer of equivalent quality to raw with 6 source
   reads vs 11, because bundle navigation replaced exploratory searches and comparison
   reads. Neither answer required fewer high-value reads; pviz traded Guava/Play Services/
   CancellableContinuationImpl reads for bundle queries.

4. **Solo test coverage (KK-BR-002):** Solo correctly identified and flagged the test
   node absence — this is exemplary solo calibration. However, the test file names and
   expected coverage were inferred from discovery manifest paths, which was correctly
   hedged.

5. **The cancellation race guard (`@Volatile` / `consumer.cont = null`):** Only raw
   and pviz established this from source. Solo flagged it as unverifiable and did not
   attempt to describe it — appropriate under the solo credit rule.

---

## Session Metrics Summary

| Metric | raw | pviz | solo |
|---|---|---|---|
| Total JSONL lines | 94 | 103 | 154 |
| Source files read | 11 | 6 | 0 |
| Bundle queries | 0 | 8 | 37 |
| Has subagents | No | No | No |
| Cost | $0.68 | $0.64 | $1.13 |
| Duration (wall) | 3m 22s | 3m 57s | 5m 36s |
| Status | valid | valid | valid |
