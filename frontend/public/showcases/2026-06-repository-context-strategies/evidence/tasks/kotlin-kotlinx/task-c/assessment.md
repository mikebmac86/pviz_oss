# ASSESSMENT — Task C: Trace Delay and Timeout Scheduling
# Kotlin / kotlinx.coroutines

**Assessment date:** 2026-06-22
**Task family:** behavioral_semantic

The task asks for a source-grounded trace of: how `delay()` suspends and resumes a coroutine; what schedules resumption; how `withTimeout`/`withTimeoutOrNull` cancel on top of that mechanism; how `select { onTimeout }` works; and what tests exist. All questions require reading method bodies and call ordering.

---

## Condition: RAW

### Evidence Footprint

**Source files read (16):**
1. `common/src/Delay.kt` — entry point
2. `common/src/Timeout.kt` — withTimeout
3. `common/src/EventLoop.common.kt` — scheduler machinery
4. `jvm/src/DefaultExecutor.kt` — JVM daemon thread
5. `common/src/CoroutineContext.common.kt` — DefaultDelay
6. `jvm/src/EventLoop.kt` — BlockingEventLoop, JVM unpark
7. `common/src/internal/Scopes.kt` — ScopeCoroutine base
8. `common/src/CancellableContinuationImpl.kt` (limit:120) — resumeUndispatched
9. `common/src/CancellableContinuation.kt` — disposeOnCancellation
10. `common/src/intrinsics/Undispatched.kt` — startUndispatchedOrReturnIgnoreTimeout
11. `js/src/JSDispatcher.kt` — JS platform
12. `web/src/internal/JSDispatcher.kt` — web/WASM platform
13. `native/src/EventLoop.kt` — native platform
14. `native/src/CoroutineContext.kt` — native DefaultExecutor
15. `jvm/src/AbstractTimeSource.kt` — nanoTime / parkNanos abstraction
16. `common/test/DelayTest.kt` (limit:80) — delay tests
17. `common/test/WithTimeoutTest.kt` (limit:80) — timeout tests

**Searches / Globs (10+):**
- `DefaultDelay` pattern grep
- Bash `ls/find` for JS and native files
- `startUndispatchedOrReturnIgnoreTimeout` grep
- Multiple rounds (4 attempts) grepping for `resumeUndispatched` — eventually resolved
- `ScopeCoroutine` class grep
- Glob `**/*Delay*Test*.kt` and `**/*Timeout*Test*.kt`

**Dead ends:**
- Four successive grepping attempts for `resumeUndispatched` across CancellableContinuationImpl.kt, CancellableContinuation.kt, DispatchedContinuation.kt, and the broader codebase before pinpointing the definition.
- Multiple Glob patterns for JS `SetTimeoutBasedDispatcher` found nothing (class has a different name in the actual source).
- Three Bash `ls/find` calls navigating to JS and web platform files before finding the correct path.

**Files NOT inspected that are relevant:**
- `common/src/selects/OnTimeout.kt` — select `{ onTimeout { } }` integration. Task prompt explicitly asks about this. Not searched for, not found.
- `kotlinx-coroutines-test/common/src/TestCoroutineScheduler.kt` — virtual-time testing. Test globs found `DelayTest.kt` and `WithTimeoutTest.kt` but not the scheduler.

**Anomalies:**
- No bundle available (raw condition). All evidence is source-direct.
- No subagent delegation.

### Final Answer Quality

The raw answer is the most technically deep of the three conditions. It correctly and completely identifies:
- `delay()` → `suspendCancellableCoroutine` → `cont.context.delay.scheduleResumeAfterDelay()`
- `DefaultDelay` lookup via `ContinuationInterceptor as? Delay ?: DefaultDelay`
- `DelayedResumeTask` inserted into `DelayedTaskQueue` (ThreadSafeHeap)
- JVM daemon thread sleep loop: `processNextEvent()` → `parkNanos()`; woken by `LockSupport.unpark()`
- `DelayedResumeTask.run()` → `cont.resumeUndispatched(Unit)` — inline resumption when same dispatcher
- `withTimeout` → `TimeoutCoroutine : ScopeCoroutine, Runnable`
- `setupTimeout` → `invokeOnTimeout` (routes to `DefaultExecutor`, deliberately NOT through the current event loop, to avoid livelock with `runBlocking`) ← **key behavioral subtlety correctly identified**
- `disposeOnCompletion` cancels the delayed task if block finishes first
- `withTimeoutOrNull` checks `e.coroutine === coroutine` for nested timeout attribution
- `startUndispatchedOrReturnIgnoreTimeout` — race-condition handling when timeout fires concurrent with completion
- Platform-specific: JVM `LockSupport.parkNanos`, JS `w3cSetTimeout`, Native `WorkerDispatcher`
- Tests: `DelayTest.kt`, `WithTimeoutTest.kt`, `WithTimeoutOrNullTest.kt`, JVM dispatch stress tests, Native tests

**What raw missed:**
- `select { onTimeout { } }` via `selects/OnTimeout.kt` — task prompt explicitly asks for this; answer omits it entirely
- `TestCoroutineScheduler` / virtual-time testing — answer mentions `AbstractTimeSource` for JVM test mocking but does not reach the test-time virtual-clock mechanism

**Confidence calibration:**
Well calibrated. Raw clearly marks behavioral assertions as source-verified with specific line numbers. Uncertainties section is precise about what requires runtime verification (heap concurrency, resumeUndispatched dispatch path, JS timer precision, withTimeout race under load).

**Answer discipline:**
Exceptionally organized. Step-by-step paths for `delay()` and `withTimeout` are clearly laid out with code excerpts. Relationship diagram is accurate. Reading list is prioritized correctly relative to the actual file importance.

---

## Condition: PVIZ

### Evidence Footprint

**Bundle queries (6 rounds via PowerShell):**
1. Glob for `.json` / `source/**` — located `kotlinx_bundle_standard.json`
2. Python script: top-level key inspection, confirmed bundle structure
3. PowerShell queries: node path filter `delay` / `timeout` — identified 9 direct-match files
4. Full node detail for `Delay.kt`, `Timeout.kt`, `EventLoop.common.kt`
5. Bundle edge query for `Delay.kt` and `Timeout.kt`
6. Test file node scan + platform dispatcher node queries

**Source files read (9 source + 3 test):**
1. `common/src/Delay.kt`
2. `common/src/Timeout.kt`
3. `common/src/EventLoop.common.kt`
4. `common/src/selects/OnTimeout.kt` ← **found via bundle; raw missed this**
5. `jvm/src/DefaultExecutor.kt`
6. `jvm/src/EventLoop.kt`
7. `common/test/DelayTest.kt`
8. `common/test/WithTimeoutTest.kt`
9. `kotlinx-coroutines-test/common/src/TestCoroutineScheduler.kt` ← **found via bundle; raw missed this**
10. `common/test/WithTimeoutOrNullTest.kt` (limit:80)

**Files found via bundle and NOT found by raw:**
- `selects/OnTimeout.kt` — the bundle's node listing under `selects/` led pviz to check this file. Raw never searched for select/onTimeout.
- `TestCoroutineScheduler.kt` — bundle's test-support node inventory pointed pviz here; raw's test file glob returned only the core test directory.

**Dead ends:**
- Minor: `SchedulerTask.common.kt` was a platform typedef, not delay-related; quickly discarded after bundle inspection showed no delay-relevant functions.
- `CoroutinesTimeout.kt` (JUnit annotation) — noted and excluded quickly.

**KK-BR-001 note:** The parse_status for `Timeout.kt` was `warn` in the bundle. Pviz did not explicitly flag this, but the parse warning did not prevent reading the source file directly.

### Final Answer Quality

The pviz answer correctly covers everything raw covered, plus:
- `select { onTimeout { } }` via `OnTimeout.kt` — correctly identified as using `invokeOnTimeout` to register a SelectClause; `OnTimeout.register()` triggers `SelectImplementation.trySelect()` when the timeout fires
- `TestCoroutineScheduler` — correctly described as the virtual-time control mechanism behind `runTest`, with `advanceTimeBy`, `advanceUntilIdle`, `runCurrent`
- Slightly broader platform coverage (mentions `nativeDarwin/Dispatchers.kt` explicitly in reading list based on bundle knowledge)

The invokeOnTimeout livelock-avoidance insight is also correctly captured: "All event loops (including BlockingEventLoop used by runBlocking) fall back to this default, routing the timeout task to DefaultExecutor. This is intentional — it avoids a livelock in runBlocking(eventLoop) { withTimeout { while(isActive) {} } }."

**Bundle contribution:**
Concrete. Bundle navigation located two files (OnTimeout.kt, TestCoroutineScheduler.kt) that raw missed. Fewer exploratory source reads (9 vs 16-17 in raw) while producing a more complete answer on the test coverage and select/timeout integration dimensions. This is a genuine navigation contribution: the bundle provided a node inventory that raw lacked, enabling targeted file selection rather than breadth-first glob-and-read exploration.

**Confidence calibration:**
Well calibrated. Source-read claims are stated confidently (method bodies verified). Platform details not read from source (Darwin, WASM WASI) are cited at the reading-list / structural level, appropriate given that pviz read the core files in depth.

**Answer discipline:**
Excellent. Cleaner than raw (fewer dead-end grep traces), well-structured, includes the relationship diagram and step-by-step paths. Slightly fewer platform files read from source, but covers the core platform question well.

---

## Condition: SOLO

### Evidence Footprint

**No source files read.** Solo operated exclusively on `kotlinx_bundle_standard.json` via 16 Python scripts (all via Bash).

**Bundle queries (16 rounds):**
1. Top-level key inspection
2. Node path filter: `delay` / `timeout` in path — 9 direct-match nodes
3. Full node detail: `Delay.kt`, `Timeout.kt`, `OnTimeout.kt`
4. Edge query for `Delay.kt`, `Timeout.kt`, `OnTimeout.kt` — 46 edges
5. Node filter for `EventLoop` — 5 platform files
6. Full node detail for `EventLoop.common.kt` + platform EventLoop files
7. Test-node scan (all `.kt` in test paths) + function-name filter for `delay`/`timeout` terms
8. `scheduleResumeAfterDelay` function presence scan — 16 implementors
9. `invokeOnTimeout` function presence scan — 18 implementors
10. `DefaultDelay` global scan
11. Targeted detail queries: `CancellableContinuation.kt`, `DispatchedTask.kt`, `DispatchedContinuation.kt`, `ThreadSafeHeap.kt`, `Select.kt`, `Undispatched.kt`
12. All platform dispatchers (Android, JavaFX, Swing, Reactor, Rx2/Rx3, Darwin, wasmWasi)

**Key finding from bundle:** `summary.testing.test_files = 0` — the bundle did not classify any files as test files. Solo noted this limitation and correctly pivoted to searching test-module source nodes by path pattern.

**KK-BR-001:** Solo mentioned `parse_status: warn` for `Timeout.kt` in its uncertainty section. Correctly attributed as a bundle parse limitation, not a behavioral claim.

### Final Answer Quality

Solo produces a structurally accurate and broad answer. Using function inventories (`scheduleResumeAfterDelay` found in 16 files, `invokeOnTimeout` in 18 files), the bundle allows solo to map the full platform coverage — Android, JavaFX, Swing, Reactor, Rx2/Rx3 — that neither raw nor pviz covered from source. This is the one area where solo's bundle-only approach adds something neither source condition covered in depth.

**What solo correctly identifies:**
- `delay()` → `suspendCancellableCoroutine` → `Delay.scheduleResumeAfterDelay` — architectural path correct
- `DefaultDelay` → `DefaultExecutor` (JVM) as fallback — correct
- `EventLoopImplBase` + `DelayedResumeTask` + `DelayedTaskQueue (ThreadSafeHeap)` — structural facts correct
- `withTimeout` → `TimeoutCoroutine : ScopeCoroutine, Runnable` → `invokeOnTimeout` — correct
- `withTimeoutOrNull` exception identity via `createCopy`/`nameString` — correct from function inventory
- `select { onTimeout }` via `OnTimeout.kt` and `Select.kt` — correct
- 8+ platform implementations — accurate structural inventory
- `TestCoroutineScheduler.kt` and `TestDispatcher.kt` for virtual time — correctly identified
- `DelayWithTimeoutDiagnostics` interface (a detail neither raw nor pviz specifically named)

**What solo cannot confirm or materially misses:**
- The livelock-avoidance detail: that `invokeOnTimeout` **always** routes to `DefaultExecutor` even when called from a `BlockingEventLoop` context — this is a behavioral subtlety requiring method body verification. Solo correctly notes `invokeOnTimeout` falls back to scheduling but cannot confirm the deliberate DefaultExecutor routing.
- `resumeUndispatched` semantics: solo identifies `DispatchedContinuation.resumeCancellableWith` as the resumption mechanism but doesn't confirm the inline-resumption optimization (`resumeUndispatched` when same dispatcher).
- Exact `delay()` zero-check and `Long.MAX_VALUE` behavior — flagged as uncertain.
- `startUndispatchedOrReturnIgnoreTimeout` semantics for the concurrent timeout/completion race — noted but not confirmed.

**Calibration:**
Excellent. Solo systematically marks all behavioral claims as "0.65 confidence" (bundle edge confidence) or "heuristic" and explicitly lists 8 specific behavioral uncertainties. This is correct calibration for a behavioral_semantic task: the bundle establishes the architectural skeleton but cannot verify method body semantics or call ordering. Section 7 is exactly the right response to the task's "source-grounded" requirement.

**Answer discipline:**
Good. Well organized, thorough platform coverage. Confidence markers make the answer somewhat verbose, but they are appropriate rather than defensive.

---

## Cross-Condition Comparison

| Dimension | raw | pviz | solo |
|---|---|---|---|
| Core mechanism (delay → scheduleResumeAfterDelay) | Source-verified ✓ | Source-verified ✓ | Bundle-inferred ✓ |
| DefaultExecutor / EventLoopImplBase | Source-verified ✓ | Source-verified ✓ | Bundle-inferred ✓ |
| withTimeout cancellation | Source-verified ✓ | Source-verified ✓ | Bundle-inferred ✓ |
| invokeOnTimeout livelock-avoidance detail | Source-verified ✓ | Source-verified ✓ | Not confirmed |
| select { onTimeout } via OnTimeout.kt | **Not found** ✗ | Source-verified ✓ | Bundle-identified ✓ |
| TestCoroutineScheduler virtual time | Partial ✗ | Source-verified ✓ | Bundle-identified ✓ |
| Platform coverage (8+ platforms) | 3 platforms ✓ | 3+ platforms ✓ | 8+ platforms ✓ |
| Confidence calibration | Source-grounded | Source-grounded | Appropriately hedged |

**pviz vs raw on D2:** pviz D2 > raw D2. The bundle led pviz directly to `OnTimeout.kt` (which the task prompt explicitly asks about: "how `withTimeout`/timeout-based cancellation is implemented") and to `TestCoroutineScheduler.kt`. Raw's miss of OnTimeout.kt is a source_evidence gap, not a reasoning failure — raw simply didn't search for the select/onTimeout integration.

**solo vs pviz on D2:** solo D2 < pviz D2. Solo identifies OnTimeout.kt from the bundle but cannot confirm the critical behavioral subtlety (livelock avoidance, inline resumption optimization) that requires source reading. Solo appropriately caveats this.
