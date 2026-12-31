# GT Card — Java / Micrometer Task A
## Trace a Recorded Metric From Instrumentation to Storage

**Written before reading any condition's final answer.**
**Source:** `micrometer-core/src/main/java/io/micrometer/core/instrument/`

---

## Task Family

`behavioral_semantic` — The task requires method bodies, call ordering, internal state
(LongAdder/DoubleAdder field values), locking strategy, and filter pipeline semantics.
A structural view alone cannot answer: what data structures hold the count/total, how
the double-check lock pattern works, or whether negative amounts are silently discarded.

---

## Ground Truth

### 1. Meter.Id — Identity and Deduplication

**File:** `Meter.java` — inner class `Id`

Fields: `name` (String), `tags` (Tags), `type` (Meter.Type), `baseUnit` (nullable
String), `description` (nullable String), `syntheticAssociation` (nullable Meter.Id).

**Critical fact:** `equals()` and `hashCode()` use **only `name` and `tags`** — not
type, baseUnit, or description (lines 352–366). Two meters with the same name and tags
but different types will collide on equals/hashCode. Type is NOT part of the dedup key.

```java
public boolean equals(Object o) {
    ...
    return name.equals(meterId.name) && tags.equals(meterId.tags);
}
public int hashCode() {
    int result = name.hashCode();
    result = 31 * result + tags.hashCode();
    return result;
}
```

**Tags:** `Tags` is an immutable sorted+deduplicated collection (sorted by key,
deduplicated by key). Insertion order is irrelevant to equality.

---

### 2. MeterRegistry — Internal Storage

**File:** `MeterRegistry.java`

Four internal maps:

| Map | Type | Key | Value | Guard |
|---|---|---|---|---|
| `meterMap` | `ConcurrentHashMap<Meter.Id, Meter>` | post-filter (mapped) Id | Meter | unguarded for reads |
| `preFilterIdToMeterMap` | `HashMap<Meter.Id, Meter>` | pre-filter (original) Id | Meter | write guarded by `meterMapLock` |
| `meterToPreFilterIdMap` | `HashMap<Meter, Meter.Id>` | Meter | pre-filter Id | guarded by `meterMapLock` |
| `syntheticAssociations` | `HashMap<Meter.Id, Set<Meter.Id>>` | parent Id | synthetic Ids | guarded by `meterMapLock` |

`meterMapLock` is a plain `Object` used as a monitor for `synchronized` blocks.

---

### 3. Registration Flow — getOrCreateMeter

**File:** `MeterRegistry.java`, `getOrCreateMeter` (lines 688–753)

Step-by-step:

1. **Pre-filter fast path** (unguarded read):
   `m = preFilterIdToMeterMap.get(originalId)` — if found and not stale, return it.

2. **ID transformation:**
   `mappedId = mapId(originalId)` — applies `MeterFilter.map()` from each filter in
   order. Filters can rename, retag, or pass through.

3. **Post-filter fast path** (CHM read, no lock):
   `m = meterMap.get(mappedId)` — if found, return it.

4. **Closed-registry guard:**
   If `isClosed()`, return a Noop implementation instead of creating.

5. **Synchronized creation** (double-check pattern):
   ```java
   synchronized (meterMapLock) {
       m = meterMap.get(mappedId);      // re-check inside lock
       if (m == null) {
           if (!accept(mappedId)) return noopBuilder.apply(mappedId);
           // apply filter.configure() for distribution stats
           m = meterSupplier.create(this, mappedId, config, specificPauseDetector);
           // notify meterAddedListeners
           meterMap.put(mappedId, m);
           preFilterIdToMeterMap.put(originalId, m);
           meterToPreFilterIdMap.put(m, originalId);
       }
   }
   ```

6. Returns the existing or newly created meter. **First registration wins** — subsequent
   calls with the same Id return the same instance.

---

### 4. Abstract Factory Methods — Cross-Registry Abstraction

`MeterRegistry` declares abstract methods for each meter type:
- `newCounter(Id id)`
- `newTimer(Id id, DistributionStatisticConfig, PauseDetector)`
- `newGauge(Id id, T obj, ToDoubleFunction<T>)`
- `newDistributionSummary(Id id, DistributionStatisticConfig, double scale)`
- `newMeter(Id id, Type type, Iterable<Measurement>)`

These allow `SimpleMeterRegistry`, Prometheus, Datadog, etc. to provide their own
implementations. The calling code (instrumentation API) is identical across registries.

---

### 5. Timer Recording Path

**Files:** `AbstractTimer.java`, `CumulativeTimer.java`

`Timer.record(long amount, TimeUnit unit)` — `AbstractTimer.record(long, TimeUnit)` is
declared **final** (line 270):

```java
public final void record(long amount, TimeUnit unit) {
    if (amount >= 0) {
        histogram.recordLong(TimeUnit.NANOSECONDS.convert(amount, unit));
        recordNonNegative(amount, unit);
        if (intervalEstimator != null) {
            ((IntervalEstimator) intervalEstimator).recordInterval(clock.monotonicTime());
        }
    } else {
        // logs warning, does NOT record
    }
}
```

**Decisive subtlety:** negative amounts are silently dropped (warning logged, no
exception). There is no caller-visible signal of the discard.

`CumulativeTimer.recordNonNegative(long amount, TimeUnit unit)`:

```java
long nanoAmount = unit.toNanos(amount);
count.increment();          // LongAdder
total.add(nanoAmount);      // LongAdder
max.record((double) nanoAmount, TimeUnit.NANOSECONDS);  // TimeWindowMax
```

Three distinct aggregates:
- `count` — LongAdder (thread-safe, low-contention)
- `total` — LongAdder (cumulative nanoseconds)
- `max` — TimeWindowMax (sliding-window max tracker)

Additionally: `histogram.recordLong(nanos)` is called **before** `recordNonNegative`,
updating percentile/bucket histogram data.

---

### 6. Counter Recording Path

**File:** `CumulativeCounter.java`

`Counter.increment(double amount)`:
```java
value.add(amount);   // DoubleAdder
```

State is a single `DoubleAdder`. `count()` reads via `value.sum()`.

---

### 7. Gauge Pattern

Gauges are pull-based, not push-based. `DefaultGauge` holds a **weak reference** to
the state object and a `ToDoubleFunction`. The value is read on demand via
`valueFunction.applyAsDouble(ref.get())`. There is no internal storage update on
"recording" — the value is computed at read time. This is fundamentally different from
Timer/Counter.

---

### 8. Concurrency Mechanisms

| Component | Mechanism | Purpose |
|---|---|---|
| Meter creation | `synchronized(meterMapLock)` + double-check | Prevent duplicate creation |
| `meterMap` | `ConcurrentHashMap` | Safe concurrent reads during export iteration |
| `preFilterIdToMeterMap` | `HashMap` read unguarded, write under lock | Performance optimization; safe due to CHM backstop |
| Timer count/total | `LongAdder` | High-throughput write, low-contention |
| Counter value | `DoubleAdder` | High-throughput write |
| Timer max | `TimeWindowMax` | Thread-safe sliding-window max |
| Histogram | `TimeWindowPercentileHistogram` / `TimeWindowFixedBoundaryHistogram` | Internal CAS/atomic operations |
| `meterAddedListeners` | `CopyOnWriteArrayList` | Safe iteration during notification |

**Note:** The unsynchronized read of `preFilterIdToMeterMap` could theoretically miss
a recently written entry in the HashMap (no guaranteed visibility without happens-before).
The CHM re-check inside the synchronized block is the correctness backstop.

---

### 9. MeterFilter Pipeline

Applied in `mapId()` and during creation:
1. `filter.accept(mappedId)` → ACCEPT / DENY / NEUTRAL (deny returns Noop)
2. `filter.map(mappedId)` → transforms the Id
3. `filter.configure(mappedId, config)` → transforms DistributionStatisticConfig

`filters` field is `volatile MeterFilter[]` — safe for publication without synchronized.

---

### 10. Step vs. Cumulative Mode (SimpleMeterRegistry)

`SimpleMeterRegistry` supports `CountingMode.CUMULATIVE` (default) and `STEP`:
- CUMULATIVE: `CumulativeTimer` / `CumulativeCounter` — monotonically increasing
- STEP: `StepTimer` / `StepCounter` — resets each step interval (for backends expecting rates)

Other production registries (Prometheus, Datadog) have their own implementations.

---

## Decisive Subtleties

1. **Id.equals uses only name+tags, not type.** Attempting to register a Counter and
   Timer with the same name+tags causes an `IllegalArgumentException` (type conflict
   detected in `registerMeterIfNecessary`).

2. **Negative timer amounts are silently dropped** — logged at warn-then-debug, but no
   exception is thrown. Callers do not receive notification.

3. **Gauge is pull-based, not push-based.** No internal aggregation state is updated
   on instrumentation; value is computed lazily.

4. **`record(long, TimeUnit)` is final** in AbstractTimer — subclasses cannot intercept
   the full record path; they only override `recordNonNegative`.

5. **First registration wins** — Javadoc explicitly states this. Subsequent calls with
   same Id silently return the first instance; there is a warn-then-debug log for
   Gauge/FunctionCounter/FunctionTimer but not for Counter/Timer.

---

## Evidence Required to Fully Answer

| Claim | Source Required | Bundle Useful |
|---|---|---|
| Id.equals uses name+tags only | Yes (Meter.java:352-366) | No — not in bundle |
| Negative amounts dropped | Yes (AbstractTimer.java:270-285) | No |
| getOrCreateMeter double-check pattern | Yes (MeterRegistry.java:688-753) | No |
| LongAdder/DoubleAdder usage | Yes (CumulativeTimer.java, CumulativeCounter.java) | No |
| Gauge is pull-based | Yes (DefaultGauge.java or Gauge.java) | No |
| MeterFilter pipeline | Yes (MeterRegistry.java) | Possibly (if filter nodes in bundle) |
| Key class relationships | Partial | Yes (import edges, SCC) |
| Which files to read | Partial | Yes (navigate to key nodes) |

---

## Prioritized Reading List (for a developer adding a new Meter type)

1. `MeterRegistry.java` — abstract factory methods and `getOrCreateMeter` (creation + dedup)
2. `Meter.java` — Id class, equals/hashCode, Type enum
3. `AbstractMeter.java` — base class storing Id
4. `AbstractTimer.java` — final `record()` template method
5. `CumulativeTimer.java` — concrete `recordNonNegative` with LongAdder
6. `CumulativeCounter.java` — concrete counter with DoubleAdder
7. `Tags.java` — sorted/deduped tag collection
8. `MeterFilter.java` (in `config/`) — accept/map/configure interface
9. `SimpleMeterRegistry.java` — minimal implementation showing factory method usage
10. `HistogramGauges.java` — synthetic gauge registration for percentile/bucket support

---

## What Solo Can Establish

- Which packages/classes exist and their structural relationships
- That MeterRegistry is the root with factory methods
- That Meter.Id is the deduplication key
- General architecture: registry → meters → storage
- Cannot establish: specific equality semantics of Id, LongAdder vs AtomicLong choice,
  negative-amount behavior, double-check lock pattern details, Gauge pull vs push
