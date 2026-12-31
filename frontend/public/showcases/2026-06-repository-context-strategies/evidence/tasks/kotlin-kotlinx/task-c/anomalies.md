# ANOMALIES — Task C: Trace Delay and Timeout Scheduling
# Kotlin / kotlinx.coroutines

**Assessment date:** 2026-06-22

---

## KK-BR-001 — parse_status:warn for Timeout.kt (pviz and solo sessions)

**Source:** kotlin_kotlinx CLAUDE.md (language-level), task_C CLAUDE.md (task-level)
**Attribution:** bundle_representation (parser warning, minor)
**Impact:** none / minor

The PViz bundle reports `parse_status: warn` for `kotlinx-coroutines-core/common/src/Timeout.kt`.

**Observed behavior in each condition:**

- **pviz:** Did not explicitly flag the warning. Read `Timeout.kt` from source directly. The source read succeeded normally and produced accurate, complete information about `withTimeout`, `withTimeoutOrNull`, `setupTimeout`, and `TimeoutCoroutine`. The parse warning had no observable impact on the pviz answer.

- **solo:** Explicitly noted `parse_status: warn` in the uncertainty section (Section 7, point 3): "setupTimeout internals — Timeout.kt has parse_status: warn. The exact relationship between TimeoutCoroutine, ScopeCoroutine, and how setupTimeout disposes the timeout handle on normal completion is not confirmed." Solo correctly treated this as a calibration flag for bundle-derived claims about Timeout.kt internals, not as a behavioral finding. This is appropriate.

- **raw:** No bundle available; unaffected.

**Conclusion:** The parse warning was minor and correctly handled. Timeout.kt is not the primary analysis target for Task C (which focuses primarily on `Delay.kt`, `EventLoop.common.kt`, and `DefaultExecutor.kt`). The warning did not mislead any condition's answer. Solo's handling was a model of correct calibration under parse uncertainty.

---

## KK-SCORE-001 — Raw D2 constrained below pviz D2 (confirmed)

**Source:** task_C CLAUDE.md (KEY SCORING FINDING)
**Attribution:** scoring_constraint
**Impact:** material to D2 scores

The task-level CLAUDE.md records a pre-assessment finding from direct JSONL inspection that pviz found two files raw did NOT read: `selects/OnTimeout.kt` and `TestCoroutineScheduler.kt`. The assessment confirms:

1. **selects/OnTimeout.kt:** Confirmed absent from raw's evidence footprint. Raw never searches for `onTimeout` or `select` integration. Pviz found this file via bundle node inventory. Solo identified it via bundle path filter. This gap reduces raw's D2 score — the task prompt explicitly includes "how `withTimeout`/timeout-based cancellation is implemented" which encompasses the select/onTimeout integration.

2. **TestCoroutineScheduler.kt:** Confirmed absent from raw's evidence footprint. Raw reads `AbstractTimeSource.kt` for JVM nanoTime mocking but does not reach the test-module virtual-time scheduler. Pviz reads `TestCoroutineScheduler.kt` directly. Solo identifies it from bundle node inventory.

**Score consequence:** raw D2=2; pviz D2=3. These scores are consistent with the pre-assessment finding. The constraint is applied, not overridden.

---

## KK-SOLO-001 — Bundle summary.testing.test_files = 0

**Source:** Solo condition self-report
**Attribution:** bundle_representation (test classification gap)
**Impact:** minor — solo worked around it

The bundle's `summary.testing.test_files` field reports 0 test files. Solo noted this and correctly pivoted to scanning for test-module source nodes by path pattern (`**/test/**/*.kt`). The workaround succeeded: solo identified `DelayTest.kt`, `WithTimeoutTest.kt`, `TestCoroutineScheduler.kt`, `TestDispatcher.kt`, `TestScope.kt`, and `MainDispatcherTestBase.kt` through path-based filtering.

This is a bundle classification gap (test nodes exist but are not flagged as `test_files` in the summary). It did not prevent solo from finding the relevant test files. Minor representation impact.

**Attribution:** bundle_representation (metadata classification, not a structural gap).

---

## No harness anomalies for this task

- No subagent delegation observed in any condition (no `has_subagents` flag, no Task tool calls in any JSONL).
- No cache-read token summing issues (this is kotlin_kotlinx, not go_caddy).
- No skill-vocabulary asymmetry noted between conditions — task prompt was identical across raw/pviz/solo (confirmed from first user message in raw JSONL: same text, with solo/pviz receiving a "NOTE FOR THIS CONDITION" framing prefix as expected harness behavior, not a vocabulary asymmetry).
