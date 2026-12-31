## GT Card: Java/Micrometer Task C

**Task prompt (condensed):** Trace how a `StepMeterRegistry`-style periodic publisher triggers a publish cycle, snapshots meters, hands off data, and resets state between cycles. Identify key files, types, functions, tests, and concurrency considerations. Answer must be source-grounded.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
`StepMeterRegistry` extends `PushMeterRegistry`, which owns a `ScheduledExecutorService` that fires `publishSafelyOrSkipIfInProgress()` at each step interval. A separate poller thread in `StepMeterRegistry` fires first (1 ms into each step boundary) to drive lazy rollover in step-based meters via `StepValue.rollCount()` — a CAS-based operation that atomically moves the current accumulator into a `volatile previous` field and resets the accumulator via `sumThenReset()`. The publisher thread then fires (2+ ms into the step) and reads the now-stable `previous` values from each meter. Concurrent publish cycles are blocked by a `Semaphore(1)`. On close, `_closingRollover()` captures partial-step data before a final flush.

**Critical depth point:**
The **two-thread architecture**: `StepMeterRegistry` creates a *separate* poller scheduled executor (`meterPollingService`) that fires 1 ms into each step boundary to call `pollMetersToRollover()`. This deliberately precedes the publisher (which fires at 2+ ms) so that rollover has already committed the `previous` snapshot before `publish()` reads meter values. This ordering is not a coincidence — it is explicitly designed into the initial-delay calculations. An answer that describes only one scheduled thread or conflates rollover with publishing misses this critical design point.

**Required conclusions:**
1. `PushRegistryConfig.step()` provides the publish interval; `StepRegistryConfig` extends it.
2. `PushMeterRegistry.start()` creates a single-thread `ScheduledExecutorService` and schedules `publishSafelyOrSkipIfInProgress()` via `scheduleAtFixedRate`.
3. `StepMeterRegistry.start()` creates a *second* executor (`meterPollingService`) that calls `pollMetersToRollover()` at 1 ms after each step boundary.
4. `pollMetersToRollover()` iterates all registered meters and calls each one's count/read method, triggering `StepValue.rollCount()`.
5. `StepValue.rollCount()` uses `AtomicLong.compareAndSet` on `lastInitPos` to ensure exactly one thread wins the rollover; the winner calls `sumThenReset()` on the `LongAdder`/`DoubleAdder` accumulator and writes the result to `volatile previous`.
6. `publish()` is abstract in `PushMeterRegistry`; concrete registries implement it to read meter values via the standard Meter API (which returns `previous` after rollover).
7. `Semaphore(1)` in `PushMeterRegistry` prevents concurrent publish cycles; a second fire skips rather than queues.
8. On close, `StepMeterRegistry` calls `closingRolloverStepMeters()` which invokes `_closingRollover()` on each `StepMeter` — sets `lastInitPos = Long.MAX_VALUE` and captures partial-step data for a final `publish()`.
9. `StepCounter`, `StepTimer`, `StepDistributionSummary` use `StepDouble` / `StepTuple2` internally. Gauges are not step meters.
10. Tests use `MockClock` and `PollingAwareMockStepClock` to advance time and trigger rollovers deterministically; `StepMeterRegistryTest` and `PushMeterRegistryTest` cover the scheduling and close-time scenarios.

**Disallowed claims:**
- That `StepMeterRegistry` alone owns all scheduling (it shares with `PushMeterRegistry`).
- That rollover is triggered by the publisher thread rather than the poller thread.
- That step meters reset immediately after each `publish()` call (reset is lazy, triggered on first read in the new step or by the poller).
- That `publish()` creates a separate snapshot object (values are read inline via the meter API).

**Acceptable evidence by condition:**
- raw: Not present in this showcase.
- pviz: Bundle for orientation; source reads required to confirm the two-thread timing (1ms/2ms), CAS mechanism in `rollCount()`, `Semaphore(1)`, and `_closingRollover()` details.
- solo: Bundle can establish the class hierarchy, function-name inventory (poller vs. publisher distinction), and import structure. Cannot confirm specific timing values, CAS algorithm body, or Semaphore vs. AtomicBoolean for publish guard.

**Known representation limits:**
The bundle records `language_facts.java.functions` (name-only) and imports, not method bodies. The poller/publisher timing split (1ms vs. 2ms) requires source to confirm. The distinction between `AtomicBoolean`, `Lock`, and `Semaphore` as the publish guard requires source.

**Expected solo ceiling:**
Solo can correctly identify: the class hierarchy, both scheduled function names (`pollMetersToRollover` and `publishSafelyOrSkipIfInProgress`), `StepValue` with `AtomicLong` rollover, `LongAdder`/`DoubleAdder` accumulators, the `_closingRollover()` interface, and the high-level two-thread structure. Solo cannot confirm the 1ms/2ms timing, the exact concurrency primitive for publish guarding, or the `sumThenReset()` mechanism by name.

**Source authority:**
- `micrometer-core/.../push/PushMeterRegistry.java` — scheduling, semaphore, `calculateInitialDelay()`
- `micrometer-core/.../step/StepMeterRegistry.java` — poller thread, `getInitialDelay()`, close logic
- `micrometer-core/.../step/StepValue.java` — `rollCount()`, `poll()`, `_closingRollover()`
- `micrometer-core/.../step/StepTuple2.java` — two-value rollover
- Test files: `StepMeterRegistryTest.java`, `PushMeterRegistryTest.java`, `PollingAwareMockStepClock.java`
