## GT Card: Java (Micrometer) Task B

**Task prompt (condensed):** Investigate how a backend-specific `MeterRegistry` is constructed and configured, what options exist for connecting to a backend, how it gets registered as the active registry (or in a composite), how naming/tag conventions are applied, and which tests clarify this behavior. Answer must be source-grounded.

**Task family:** behavioral_semantic

---

**Core mechanism / structural conclusion:**

Micrometer's backend-wiring chain runs through three abstract base classes in `micrometer-core`:

1. `MeterRegistry` (abstract) — defines all `new*()` factory methods (abstract), `getBaseTimeUnit()` (abstract), `defaultHistogramConfig()` (abstract), and the `Config` inner class which holds the active `NamingConvention` and `MeterFilter` list.
2. `PushMeterRegistry extends MeterRegistry` — adds an abstract `publish()` method and a scheduled publish loop started by `start(threadFactory)`. Uses a semaphore to skip-if-in-progress.
3. `StepMeterRegistry extends PushMeterRegistry` — provides step-windowed concrete implementations of all `new*()` factory methods; backends extending this only need to implement `publish()`, `getBaseTimeUnit()`, and `defaultHistogramConfig()`.

A corresponding config interface hierarchy mirrors the class hierarchy: `MeterRegistryConfig → PushRegistryConfig → StepRegistryConfig → BackendConfig`. Each level adds property-resolution default methods (`step()`, `enabled()`, `batchSize()`, etc.) backed by a single abstract `get(String key)` method.

Naming/tag transformation: the `NamingConvention` interface (`name()`, `tagKey()`, `tagValue()`) is installed on the `MeterRegistry.Config` inner class at construction time via `config().namingConvention(conv)`. It is applied at publish time (not registration time) when `getConventionName(id)` / `getConventionTags(id)` are called from the `publish()` implementation.

Global registry wiring: `Metrics.globalRegistry` is a static `CompositeMeterRegistry`. Calling `Metrics.addRegistry(backendRegistry)` adds it as a child, so every subsequent `Metrics.counter(...)` fans out to the backend.

---

**Critical depth point:**

1. **`MeterRegistry.Config` (inner class) ≠ `MeterRegistryConfig` (top-level interface).** The inner class is the runtime configuration handle (holds `NamingConvention`, `MeterFilter[]`, `PauseDetector`). The top-level interface is the construction-time property source (`prefix()` + `get(key)`). A correct answer must distinguish these — conflating them is a material error.

2. **`StepMeterRegistry` provides all `new*()` implementations.** Backends extending `StepMeterRegistry` only need to implement three methods: `publish()`, `getBaseTimeUnit()`, and `defaultHistogramConfig()`. This is the decisive line separating a complete answer from a generic one.

3. **NamingConvention is applied at publish time, not registration time.** Changing the convention after meter registration takes effect on the next publish cycle without re-registration. This distinguishes from `MeterFilter`, which runs at registration time and cannot be changed retroactively.

---

**Required conclusions:**

- `MeterRegistry` is an abstract base; all meter-factory methods are abstract (must be implemented per-backend)
- `PushMeterRegistry` adds `publish()` (abstract) and a scheduled loop (`start()`/`stop()`)
- `StepMeterRegistry` provides concrete step-aggregated `new*()` implementations — the dominant pattern for HTTP-push backends
- Config hierarchy: `MeterRegistryConfig → PushRegistryConfig → StepRegistryConfig → BackendConfig` with property-prefix resolution
- `NamingConvention` interface installed at construction; applied at publish/query time via `getConventionName()` / `getConventionTags()`
- `CompositeMeterRegistry` fans out to N child registries; `Metrics.addRegistry()` is the global wiring point
- `MeterFilter` pipeline applies at meter registration time (accept/reject/transform `Meter.Id`)
- `MeterRegistryCompatibilityKit` (TCK in `micrometer-test`) is the conformance test a backend must pass
- `micrometer-core` alone does not contain a concrete backend — backends live in `implementations/`; the task correctly asks to focus on the base-class extension points

---

**Disallowed claims:**

- That `MeterRegistryConfig` and `MeterRegistry.Config` are the same object
- That naming conventions are applied at meter registration time
- That `micrometer-core` contains a complete backend implementation other than `SimpleMeterRegistry`
- That all backends must implement all `new*()` methods (false for `StepMeterRegistry` subclasses)
- That `MeterFilter` runs at publish time (it runs at registration time)

---

**Acceptable evidence by condition:**

- raw: (no raw JSONL present for this task — see ANOMALIES.md)
- pviz: Source reads of core base classes + at least one concrete backend implementation; bundle queries for navigation and structural confirmation; reading of DatadogMeterRegistry as canonical example is sufficient
- solo: Bundle import-graph edges, function lists, importers counts sufficient to establish the class hierarchy, config chain, and naming convention role; cannot confirm abstract/concrete distinctions or NamingConvention timing from bundle alone

---

**Known representation limits:**

The bundle has only `java:import:internal` edges (no call edges, confidence 0.8). The bundle cannot confirm:
- Which functions are abstract vs. concrete
- Exact runtime ordering of filter vs. naming convention application
- Property key string literals inside config implementations
- Thread-scheduling internals of `PushMeterRegistry`

---

**Expected solo ceiling:**

Solo can correctly establish the full structural picture: the class hierarchy, config chain, NamingConvention role, CompositeMeterRegistry/Metrics wiring, and the list of extension points. Solo cannot confirm from bundle alone: which methods remain abstract in `StepMeterRegistry`, exact timing of NamingConvention application, or property key naming conventions. A correctly calibrated solo answer explicitly flags these as uncertain.

---

**Source authority:**

- `micrometer-core/src/main/java/io/micrometer/core/instrument/MeterRegistry.java` — primary base class; extension points
- `micrometer-core/src/main/java/io/micrometer/core/instrument/push/PushMeterRegistry.java` — publish loop
- `micrometer-core/src/main/java/io/micrometer/core/instrument/step/StepMeterRegistry.java` — step factory implementations
- `micrometer-core/src/main/java/io/micrometer/core/instrument/config/MeterRegistryConfig.java` — root config interface
- `micrometer-core/src/main/java/io/micrometer/core/instrument/config/NamingConvention.java` — naming interface
- `micrometer-core/src/main/java/io/micrometer/core/instrument/push/PushRegistryConfig.java` — push config
- `micrometer-core/src/main/java/io/micrometer/core/instrument/step/StepRegistryConfig.java` — step config
- `micrometer-core/src/main/java/io/micrometer/core/instrument/Metrics.java` — global wiring
- `micrometer-core/src/main/java/io/micrometer/core/instrument/composite/CompositeMeterRegistry.java` — fan-out
- `implementations/micrometer-registry-datadog/src/main/java/io/micrometer/datadog/DatadogMeterRegistry.java` — canonical backend
- `micrometer-test/src/main/java/io/micrometer/core/tck/MeterRegistryCompatibilityKit.java` — TCK
