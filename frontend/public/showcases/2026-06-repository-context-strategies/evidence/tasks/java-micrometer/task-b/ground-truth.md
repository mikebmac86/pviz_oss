# GT Card — Java / Micrometer Task B
# Trace Backend Registry Configuration and Wiring

**Written before reading any condition's final answer.**
**Source baseline:** `C:\Users\user\Desktop\4th_showcase\Java\micrometer-raw-agent\source`

---

## Task Prompt (verbatim excerpt)

> A developer needs to understand how a `MeterRegistry` implementation gets configured
> and connected to an observability backend, such that metrics recorded through the
> common Micrometer API end up published to that backend.
>
> Investigate the implementation path for this workflow. Identify the main files, types,
> and functions involved in: how a backend-specific `MeterRegistry` subclass is
> constructed and configured; what configuration options exist; how the registry is
> registered as the active registry; how naming/tag conventions are applied; and any
> tests that clarify this behavior.

---

## Task Family

**`mixed`**

Structural facts (class hierarchy, extension points, configuration interfaces,
naming convention implementations) are fully resolvable from source. Behavioral facts
(filter application order, publish scheduling math, name-mapping timing, concurrency
guarantees) require reading method bodies and are not inferrable from naming alone.

The task note ("if micrometer-core alone doesn't contain a concrete backend, focus on
abstractions") is mildly misleading: the full source tree contains 22 concrete
registry implementations in `implementations/micrometer-registry-*`. The agent had
access to these.

---

## Ground-Truth Content

### 1. Core class hierarchy

```
MeterRegistry (abstract) — micrometer-core/.../instrument/MeterRegistry.java
  └─ CompositeMeterRegistry — .../instrument/composite/CompositeMeterRegistry.java
  └─ PushMeterRegistry (abstract) — .../instrument/push/PushMeterRegistry.java
       └─ (concrete backends in implementations/, e.g. InfluxMeterRegistry,
            DatadogMeterRegistry, PrometheusMeterRegistry, OtlpMeterRegistry, ...)
```

### 2. Required abstract methods for any backend (MeterRegistry)

All six methods must be overridden; failure to do so causes a compile error:

| Method | Signature |
|--------|-----------|
| `newGauge` | `<T> Gauge newGauge(Meter.Id, T, ToDoubleFunction<T>)` |
| `newCounter` | `Counter newCounter(Meter.Id)` |
| `newTimer` | `Timer newTimer(Meter.Id, DistributionStatisticConfig, PauseDetector)` |
| `newDistributionSummary` | `DistributionSummary newDistributionSummary(Meter.Id, DistributionStatisticConfig, double)` |
| `newMeter` | `Meter newMeter(Meter.Id, Meter.Type, Iterable<Measurement>)` |
| `getBaseTimeUnit` | `TimeUnit getBaseTimeUnit()` |
| `defaultHistogramConfig` | `DistributionStatisticConfig defaultHistogramConfig()` |

(`newLongTaskTimer` has a default that delegates to the deprecated single-arg form.)

### 3. Additional abstract method for push backends (PushMeterRegistry)

`PushMeterRegistry` adds:
- `void publish()` — must be implemented to push data to the backend
- `start(ThreadFactory)` / `stop()` — lifecycle methods (non-abstract, provided by base)
- Uses `PushRegistryConfig` for scheduling: `step()` (default 1 min), `enabled()`, `batchSize()` (default 10 000)
- Scheduling: `ScheduledExecutorService` fires `publishSafelyOrSkipIfInProgress()` at `step` intervals; initial delay is randomized within 80% of first step to avoid thundering herd

### 4. Configuration interfaces

**`MeterRegistryConfig`** (`micrometer-core/.../config/MeterRegistryConfig.java`)
- `String prefix()` — property namespace for this registry's config
- `String get(String key)` — property lookup (implementations map to env/properties)
- `validate()` / `requireValid()` — validation support

**`PushRegistryConfig`** extends `MeterRegistryConfig`:
- `Duration step()` — reporting interval (default 1 min)
- `boolean enabled()` — toggle publishing (default true)
- `int batchSize()` — measurements per HTTP request (default 10 000)
- `connectTimeout()`, `readTimeout()` — **deprecated**; configure on `HttpSender` instead

Backend-specific configs (e.g., `InfluxConfig`) extend `PushRegistryConfig` and add
backend-specific properties (URL, token, org, bucket, etc.).

### 5. Naming convention

**`NamingConvention`** interface (`micrometer-core/.../config/NamingConvention.java`):
- `String name(String name, Meter.Type type, String baseUnit)` — transforms metric name
- `String tagKey(String key)` — transforms tag key
- `String tagValue(String value)` — default identity

Built-in implementations:
- `NamingConvention.snakeCase` — dot-separated → underscore_joined (DEFAULT in MeterRegistry)
- `NamingConvention.camelCase` — dot-separated → camelCase
- `NamingConvention.upperCamelCase`
- `NamingConvention.dot` — identity (alias for `identity`)
- `NamingConvention.slashes` — dot-separated → slash/separated

Set via `registry.config().namingConvention(convention)`. Applied when mapping a
`Meter.Id` prior to passing it to `newCounter()` / `newGauge()` / etc.

### 6. Wiring to active registry

Three patterns:

1. **Direct injection**: Construct backend registry, inject as `MeterRegistry` dependency.
2. **Global composite**: `Metrics.globalRegistry` is a `CompositeMeterRegistry`;
   call `Metrics.addRegistry(backendRegistry)` to wire backend. All meters created
   via `Metrics.*` or `counter/timer/gauge` builders on the composite propagate to
   every registered backend.
3. **Spring Boot**: `MeterRegistryAutoConfiguration` detects `MeterRegistryCustomizer`
   beans and backend-specific starters — outside `micrometer-core` scope.

`CompositeMeterRegistry` clock note: the composite's clock effectively overrides
child registry clocks for `CompositeMeter` accounting (except `LongTaskTimer`).
It defaults to `NamingConvention.identity` (not snakeCase).

### 7. MeterFilter chain

Applied at meter registration time via `registry.config().meterFilter(filter)`.
`MeterFilter` interface:
- `accept(Meter.Id)` → ACCEPT / DENY / NEUTRAL
- `map(Meter.Id)` → rename/retag
- `configure(Meter.Id, DistributionStatisticConfig)` → adjust histogram config

Filters are ordered; ACCEPT or DENY short-circuits. Applying a filter after meters
are already registered logs a warning and marks those meters stale (they get
re-evaluated on next access).

`MeterFilter.commonTags(...)` is the factory for adding common tags (also accessible
via `registry.config().commonTags(...)`).

### 8. MeterRegistry.Config inner class

`MeterRegistry.config()` returns the inner `Config` object providing:
- `commonTags(...)` — wraps `MeterFilter.commonTags`
- `meterFilter(MeterFilter)` — adds to filter chain
- `namingConvention(NamingConvention)` — sets convention
- `onMeterAdded(Consumer<Meter>)` / `onMeterRemoved(Consumer<Meter>)` — lifecycle hooks
- `pauseDetector(PauseDetector)` — for coordinated omission compensation
- `withHighCardinalityTagsDetector()` — enables cardinality warning detection

### 9. Tests (expected)

Relevant test files would include:
- `MeterRegistryTest.java` — filter ordering, naming convention application
- `CompositeMeterRegistryTest.java` — composite wiring, child propagation
- `PushMeterRegistryTest.java` — publish scheduling, semaphore behavior, close semantics
- Backend-specific tests in `implementations/micrometer-registry-*/src/test/`
  (e.g., `InfluxMeterRegistryTest`, `DatadogMeterRegistryTest`)

### 10. Key source files (prioritized reading list)

1. `micrometer-core/.../instrument/MeterRegistry.java` — core contract + Config inner class
2. `micrometer-core/.../instrument/push/PushMeterRegistry.java` — push pattern
3. `micrometer-core/.../instrument/push/PushRegistryConfig.java` — push config
4. `micrometer-core/.../instrument/config/MeterRegistryConfig.java` — base config interface
5. `micrometer-core/.../instrument/config/NamingConvention.java` — name/tag transformation
6. `micrometer-core/.../instrument/composite/CompositeMeterRegistry.java` — multi-backend wiring
7. `micrometer-core/.../instrument/Metrics.java` — static global registry facade
8. `micrometer-core/.../instrument/config/MeterFilter.java` — filter chain
9. Any one concrete implementation (e.g., `implementations/micrometer-registry-influx/`)
   to see how the abstract methods are filled in

---

## Scoring Anchors

| Dimension | Minimum for full credit |
|-----------|------------------------|
| D1=4 | Correctly names 6 abstract methods + getBaseTimeUnit + defaultHistogramConfig (or says "6 abstract factory methods + 2 lifecycle methods"); identifies PushMeterRegistry push pattern; explains Metrics/composite wiring |
| D2=3 | Identifies that concrete backends MUST implement all abstract methods; explains publish() scheduling via ScheduledExecutorService; shows naming convention is applied before handing id to newCounter/newGauge etc. |
| D3=3 | Distinguishes what is in micrometer-core from what is in implementations/; does not claim Spring Boot wiring is in micrometer-core; hedges appropriately on runtime behavior |
| D4=3 | Reaches the key files without excessive dead-end searching |
| D5=2 | Provides the 8-item structured answer the task requests in a clear, non-repetitive way |

## Uncertainties from source alone

- Exact timing of naming convention application (when mapId() calls the convention) requires reading the `getOrCreateMeter()` body in detail
- How Spring Boot auto-wiring integrates is out of scope for micrometer-core
- Whether backends in `implementations/` share a common higher-level base class (e.g. `StepMeterRegistry`) requires checking those modules
