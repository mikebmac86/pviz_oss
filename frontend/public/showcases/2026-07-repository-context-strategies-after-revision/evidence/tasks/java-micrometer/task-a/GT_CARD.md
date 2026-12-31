## GT Card: Java / Micrometer Task A

**Task prompt (condensed):** Trace how calling a recording method (e.g. `Timer.record(...)`, `Counter.increment()`) results in a measurement being stored/aggregated in a `MeterRegistry`. Identify key types, the registration/deduplication mechanism, concurrency handling, relevant abstractions, and tests.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
When a client calls `registry.counter("name", tags)`, `MeterRegistry` looks up or creates a `Meter` keyed by a `Meter.Id` (name + sorted tags) in an internal `ConcurrentHashMap`. The returned `Counter` (or Timer, etc.) holds implementation-specific atomic state (`DoubleAdder`/`LongAdder`/`AtomicLong`). Calling `counter.increment()` on that object updates that atomic state directly — the registry is not involved in recording, only in lookup. `StepCounter`/`StepTimer` variants use a time-windowed `StepDouble`/`StepLong` accumulator that resets per polling interval. Gauge is exceptional: it holds a weak reference to an observable supplier and samples on demand rather than accumulating.

**Critical depth point:**
The deduplication mechanism lives in `MeterRegistry.getOrCreateMeter()` (or `registerMeterIfAbsent()`): the key is a fully-resolved `Meter.Id` that incorporates common tags and any configured `MeterFilter` transformations before the map lookup. A second call with identical name+tags returns the existing meter. Additionally, the split between `newCounter()` / `newTimer()` (abstract factory in `MeterRegistry`) and the cumulative/step concrete implementations is the primary extension point for custom registries.

**Required conclusions:**
- `MeterRegistry` maintains an internal map (likely `ConcurrentHashMap`) keyed by `Meter.Id` for deduplication.
- `Meter.Id` encodes name + immutable sorted `Tags`; equality and hashCode are derived from these fields.
- Concrete implementations: `CumulativeCounter` uses `DoubleAdder`; `StepCounter` uses `StepDouble` (a time-windowed accumulator).
- Abstract factory methods (`newCounter()`, `newTimer()`, `newGauge()`) allow per-registry implementation; the base class handles registration/caching logic.
- Gauge does NOT aggregate: it holds a weak-referenced `Supplier<Number>` and is sampled at collection time.
- `MeterFilter` (and common tags) are applied during ID resolution at registration time, not at recording time.
- Concurrency: recording is lock-free via atomic primitives; the registry's deduplication is thread-safe via `ConcurrentHashMap.computeIfAbsent` or equivalent.

**Disallowed claims:**
- That `MeterRegistry` participates in individual recording calls (it does not; recording goes directly to meter's internal state).
- That `Gauge` stores/accumulates values.
- That deduplication uses synchronized blocks rather than concurrent map operations.
- That `Meter.Id` uses unsorted tags (tags are sorted by key for stable equality).

**Acceptable evidence by condition:**
- raw: Source reads of `MeterRegistry.java`, `Meter.java`, `CumulativeCounter.java`, `StepCounter.java`, `Tags.java`, and related tests confirm the core mechanism.
- pviz: Bundle queries identifying the key classes and their relationships; may navigate to files for spot-verification.
- solo: Should establish the registration pattern, Id-based deduplication, and the cumulative/step split from bundle data; cannot confirm exact atomic types without source reads.

**Known representation limits:**
Bundle may not expose full method bodies; step-related flush/polling logic and `MeterFilter` interactions may not be representable without source reads.

**Expected solo ceiling:**
Solo can correctly identify the key classes (MeterRegistry, Meter.Id, CumulativeCounter, StepCounter), the general registration/deduplication pattern, and the abstract factory design. It should explicitly defer on exact internal field types (DoubleAdder vs AtomicLong), concurrency primitives, and step-window flush behavior.

**Source authority:**
- `micrometer-core/src/main/java/io/micrometer/core/instrument/MeterRegistry.java` — registration, deduplication, filter application
- `micrometer-core/src/main/java/io/micrometer/core/instrument/Meter.java` — Id class, Tag interface
- `micrometer-core/src/main/java/io/micrometer/core/instrument/Tags.java` — sorted tag immutability
- `micrometer-core/src/main/java/io/micrometer/core/instrument/cumulative/CumulativeCounter.java` — concrete recording
- `micrometer-core/src/main/java/io/micrometer/core/instrument/step/StepCounter.java` — windowed recording
- `micrometer-core/src/main/java/io/micrometer/core/instrument/simple/SimpleMeterRegistry.java` — simple implementation
- Tests: `MeterRegistryTest.java`, `CounterTest.java`, `TimerTest.java`
