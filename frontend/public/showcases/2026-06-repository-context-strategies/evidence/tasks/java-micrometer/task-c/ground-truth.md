# GT Card — Java / Micrometer Task C
## Trace Scheduled Metric Publishing

**Written from:** task prompt + source code inspection (before reading any condition answer)  
**Task family:** `behavioral_semantic` — requires method-body semantics, call ordering, scheduling internals, concurrency mechanisms, and rollover behavior

---

## Task Prompt Summary

Trace how a `StepMeterRegistry`-style periodic publisher:
1. Configures a schedule (step/interval duration)
2. Triggers a publish cycle (scheduled task/timer)
3. Reads/snapshots registered meters during a publish cycle
4. Hands off snapshotted data for actual publishing
5. Resets or rolls over meter state between publish cycles
6. Tests that clarify this behavior

---

## Ground Truth Facts (Source-Verified)

### Class Hierarchy

```
MeterRegistry (abstract)
  └── PushMeterRegistry (abstract) — io.micrometer.core.instrument.push
        └── StepMeterRegistry (abstract) — io.micrometer.core.instrument.step
              └── <concrete implementations> (Datadog, Prometheus pushgateway, etc.)
```

### Configuration

- **`PushRegistryConfig`** (interface, `push/PushRegistryConfig.java`):
  - `step()` → `Duration`, default 1 minute — the publish interval
  - `enabled()` → boolean, default true
  - `batchSize()` → int, default 10,000
- **`StepRegistryConfig`** (interface, extends `PushRegistryConfig`) — adds no new config fields in this codebase version; just re-exposes `PushRegistryConfig.validate()`

### Two Schedulers — Critical Architectural Fact

`StepMeterRegistry` uses **two separate `ScheduledExecutorService` instances** running in parallel:

1. **Publish scheduler** (in `PushMeterRegistry.start()`):
   - Single-thread executor
   - Runs `publishSafelyOrSkipIfInProgress()` → calls abstract `publish()`
   - Initial delay: `offsetToStartOfNextStep + 2 + randomOffset` (at least 2ms after step boundary)
   - Period: `config.step().toMillis()`

2. **Meter-polling / rollover scheduler** (in `StepMeterRegistry.start()`):
   - Single-thread executor named `step-meter-registry-poller-for-<ClassName>`
   - Runs `pollMetersToRollover()`
   - Initial delay: `stepMillis - (clock.wallTime() % stepMillis) + 1` (1ms after step boundary)
   - Period: `config.step().toMillis()`

**Key ordering:** The meter-poller fires at +1ms after step boundary; the publisher fires at +2ms (plus random offset). This ensures rollover precedes publishing.

### `pollMetersToRollover()` — The Rollover Trigger

```java
void pollMetersToRollover() {
    this.lastMeterRolloverStartTime = clock.wallTime();
    this.getMeters().forEach(m -> m.match(
        gauge -> null,
        Counter::count,       // triggers StepCounter.count() → StepDouble.poll()
        Timer::count,         // triggers StepTimer.count() → StepLong.poll()
        DistributionSummary::count,
        meter -> null,
        meter -> null,
        FunctionCounter::count,
        FunctionTimer::count,
        meter -> null));
}
```

- Calls `.count()` (or equivalent) on each step-aware meter
- This triggers `StepValue.poll()` → `rollCount()` → atomically swaps `previous` with `current.sumThenReset()`
- Gauges and custom meters: no-op (return null)

### `StepValue<V>` — The Windowed State Machine

- Holds two logical slots: `current` (DoubleAdder/LongAdder, accumulating) and `previous` (volatile V)
- `lastInitPos` (AtomicLong): tracks last completed step index (wallTime / stepMillis)
- **`poll()`**: calls `rollCount(wallTime)` which — if a new step has started — atomically CAS-updates `lastInitPos` and calls `valueSupplier().get()` (which does `sumThenReset()` on the adder), storing the result in `previous`
- Returns `previous` (the completed step's value)
- **`_closingRollover()`**: sets `lastInitPos` to `Long.MAX_VALUE` (prevents future rollovers) and forces `valueSupplier().get()` into `previous`

### `StepDouble` / `StepCounter`

- `StepDouble.valueSupplier()` returns `current::sumThenReset` — atomically reads and resets the DoubleAdder
- `StepCounter.count()` delegates to `StepDouble.poll()` — returns the previous step's count
- Incrementing (`Counter.increment()`) hits `StepDouble.getCurrent().add(amount)` — no synchronization needed (DoubleAdder is lock-free)

### Publish Path

1. `PushMeterRegistry.publishSafelyOrSkipIfInProgress()`:
   - Tries `publishingSemaphore.tryAcquire()` — skips with a warning if already publishing
   - Records `lastScheduledPublishStartTime = clock.wallTime()`
   - Calls abstract `publish()` (implemented by concrete registry)
   - Releases semaphore in `finally`
2. Concrete `publish()` iterates `getMeters()`, calls `.count()` / `.totalAmount()` etc. on step meters — reading the `previous` values that were rolled over by `pollMetersToRollover()` moments earlier

### Close Behavior

- `StepMeterRegistry.close()` checks `shouldPublishDataForLastStep()`:
  - If meter polling happened but publishing didn't yet → calls `publish()` directly
  - If publishing is in progress → waits via `waitForInProgressScheduledPublish()`
  - Then calls `closingRolloverStepMeters()` → iterates meters implementing `StepMeter`, calls `_closingRollover()` on each
- `PushMeterRegistry.close()` calls `publishSafelyOrSkipIfInProgress()` first, then waits

### Concurrency

- **Recording threads** (application): `DoubleAdder.add()` / `LongAdder.add()` — lock-free, contention-free
- **Rollover thread** (`meterPollingService`): calls `poll()` → `rollCount()` which CAS on `lastInitPos` to win the rollover atomically; only one thread wins
- **Publish thread** (`scheduledExecutorService`): protected by `Semaphore(1)` — skips if already running
- **Race window**: rollover (+1ms) and publish (+2ms) run on different threads; the gap is by design but not a strict happens-before guarantee. The `volatile` on `previous` provides visibility.
- No explicit lock protecting the read of `previous` against concurrent recording into `current` — this is by design (recording writes current; publishing reads previous)

### Relevant Tests

- `StepMeterRegistryTest.java` — tests rollover behavior, short-lived publish, close semantics
- `PushMeterRegistryTest.java` — tests scheduling, initial delay, skip-if-in-progress semantics
- `StepValueTest.java` (if present) — tests rollover timing
- `StepCounterTest.java` (if present) — unit-level rollover tests

### Key Files (Reading Priority Order)

| Priority | File | Reason |
|---|---|---|
| 1 | `push/PushMeterRegistry.java` | Publish scheduler, semaphore guard, `publishSafelyOrSkipIfInProgress()` |
| 2 | `step/StepMeterRegistry.java` | Rollover scheduler, `pollMetersToRollover()`, meter factory methods |
| 3 | `step/StepValue.java` | Core windowed state: `poll()`, `rollCount()`, `_closingRollover()` |
| 4 | `step/StepDouble.java` | `DoubleAdder`-based current accumulator |
| 5 | `step/StepCounter.java` | Concrete step counter wiring |
| 6 | `push/PushRegistryConfig.java` | `step()` and `enabled()` config |
| 7 | `step/StepMeterRegistryTest.java` | Behavioral tests |
| 8 | `push/PushMeterRegistryTest.java` | Scheduling tests |

---

## Critical Depth Requirements

A complete answer must establish:

1. **Two schedulers** — the meter-polling executor (StepMeterRegistry) and the publish executor (PushMeterRegistry) are separate, with the poller firing 1ms before the publisher
2. **`pollMetersToRollover()` is the rollover trigger** — not the `publish()` method itself; calling `.count()` on meters initiates rollover via `StepValue.poll()`
3. **`StepValue` state model** — `previous` stores the last complete step's value; `current` (DoubleAdder) accumulates the ongoing step
4. **Semaphore guard** — `publishSafelyOrSkipIfInProgress()` uses `Semaphore(1)` to prevent concurrent publishes
5. **DoubleAdder** for lock-free recording concurrency

Partial credit: correctly describing the step/rollover concept without identifying the two-scheduler split or the explicit `pollMetersToRollover()` mechanism.

---

## What Solo Can Fairly Establish

- The `StepMeterRegistry` / `PushMeterRegistry` class relationship (structural)
- That `PushRegistryConfig.step()` controls the interval (structural/declaration)
- Candidate method signatures for rollover and publish (structural)
- Cannot confirm: ordering semantics between the two schedulers, DoubleAdder specifics, `volatile previous` memory model, `_closingRollover()` semantics without reading method bodies
