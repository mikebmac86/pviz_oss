# GT_CARD — Java / Micrometer — Task D
## Blast Radius and Coupling Analysis for MeterRegistry.java

**Written before reading any condition answer.**
**Source authority:** `micrometer-core/src/main/java/io/micrometer/core/instrument/MeterRegistry.java`
(confirmed accessible at `C:\Users\user\Desktop\4th_showcase\Java\micrometer-raw-agent\source\`)

---

## Task Family: `mixed`

The task is primarily structural (importer count, cycles, risk indicators, file size/comment density) but
also behavioral (which methods are most load-bearing, whether tests cover high-risk items). A raw or pviz
agent reading source can answer both tiers. A solo agent can answer the structural tier and partially the
behavioral tier, but cannot confirm method-body semantics without source.

---

## 1. File Profile

| Property | Value |
|---|---|
| Path | `micrometer-core/src/main/java/io/micrometer/core/instrument/MeterRegistry.java` |
| Lines | 1337 |
| Size | ~59 KB |
| Comment lines | ~657 (~49.1%) — unusually high; very well-documented |
| Type | `public abstract class` |
| Abstract methods | 8 (newCounter, newGauge, newTimer, newDistributionSummary, newMeter, newFunctionTimer, newFunctionCounter, getBaseTimeUnit, defaultHistogramConfig) |
| Inner classes | `Config` (configuration access) and `More` (less common meter types) |
| Private interface | `NewMeterSupplier<M>` |

---

## 2. Direct Dependents (Importers)

**Source-confirmed counts:**
- **214 Java files** contain `import io.micrometer.core.instrument.MeterRegistry`
- **315 Java files** use `MeterRegistry` as a field, parameter, or local variable
- **451 Java files** contain any reference to `MeterRegistry` (class name mention)
- **79 Java files** contain `extends.*MeterRegistry` (direct subclass declarations, including test/compat subclasses)

**Bundle anomaly note (JM-BR-001):** PViz bundle reports package-level importers (~47 packages), not
file-level. Both raw (~214 file-level) and pviz/solo (~47 package-level) figures are correct at their
respective granularities. Neither is wrong.

**Highest-impact direct dependents:**
1. `micrometer-core/.../composite/CompositeMeterRegistry.java` — delegates to multiple registries; breaks if MeterRegistry contract changes
2. `micrometer-core/.../push/PushMeterRegistry.java` — base for all push-based implementations
3. `micrometer-core/.../dropwizard/DropwizardMeterRegistry.java` — adapter implementation
4. `micrometer-core/.../simple/SimpleMeterRegistry.java` — primary testing/development implementation
5. All 20+ vendor registry implementations: Atlas, Prometheus (×2), Datadog, Statsd, Dynatrace, CloudWatch2, Elastic, Ganglia, Graphite, Humio, Influx, JMX, Kairos, NewRelic, OpenTSDB, OTLP, SignalFx, Stackdriver, Wavefront, AppOptics, AzureMonitor
6. Meter builder classes (Counter, Timer, Gauge, DistributionSummary builders): all call `register(MeterRegistry)` which routes to package-private methods on MeterRegistry

**Transitive reach:** All micrometer-binders, micrometer-observations, micrometer-test, docs, samples,
and concurrency-tests modules reference MeterRegistry directly or through the above intermediaries. The
entire micrometer multi-module codebase flows through MeterRegistry.

---

## 3. Most Load-Bearing Members

Ranked by file-reference count (source-confirmed):

| Rank | Member | Reference file count | Notes |
|---|---|---|---|
| 1 | `MeterRegistry` as field/param | 315 files | Constructor injection pattern |
| 2 | `.register(MeterRegistry)` method (builder) | ~166 files | All meter builders call this |
| 3 | `counter()` | 82 files | Primary counter factory |
| 4 | `close()` | 84 files | Lifecycle; registry teardown |
| 5 | `gauge()` | 78 files | Primary gauge factory |
| 6 | `timer()` | 69 files | Primary timer factory |
| 7 | `getMeters()` | 40 files | Iteration for exporters |
| 8 | `config()` → `Config` inner class | 37 files | Filtering, naming, listeners |
| 9 | `find()` | 30 files | Search initiation |
| 10 | Abstract method contract | 41 implementations | Must implement newCounter, newTimer, etc. |

**Key behavioral insight:** The package-private `counter(Meter.Id)`, `timer(Meter.Id,...)`, `gauge(Meter.Id,...)`,
`summary(...)`, `register(Meter.Id, Meter.Type, ...)` methods are the internal call targets from all meter
builders. Changing their signatures would break every meter builder — these are the most load-bearing methods
even though they don't appear in public API.

---

## 4. Cycles

**Confirmed cycles (source-verified):**

### Cycle A — MeterRegistry ↔ search subpackage
- MeterRegistry imports `Search` and `RequiredSearch` from `io.micrometer.core.instrument.search`
  (`MeterRegistry.find()` calls `Search.in(this)`, `MeterRegistry.get()` calls `RequiredSearch.in(this)`)
- `Search.java` and `RequiredSearch.java` both hold a `MeterRegistry registry` field and import
  `io.micrometer.core.instrument.*`
- **Nature:** Bidirectional class dependency: `instrument.MeterRegistry` → `instrument.search.Search` → `instrument.MeterRegistry`
- **Risk:** Any change to MeterRegistry constructor or identity semantics ripples through search

### Cycle B — MeterRegistry ↔ HighCardinalityTagsDetector (same-package)
- `MeterRegistry.Config.withHighCardinalityTagsDetector()` creates `new HighCardinalityTagsDetector(MeterRegistry.this)`
- `HighCardinalityTagsDetector.java` (same package) holds a `MeterRegistry` reference and calls `getMeters()`
- **Nature:** Same-package mutual dependency; not a compilation concern, but entangled design

### Cycle C — Same-package meter type builders (implicit)
- Meter types (Counter, Gauge, Timer, etc.) in the same package all have builders that call
  `register(MeterRegistry)`, which calls back into package-private methods on MeterRegistry
- **Nature:** Architectural design choice; all meter construction routes back through MeterRegistry

No simple circular import cycle at the package level between `instrument` and any parent package.
The `instrument.search` ↔ `instrument` cycle is the most architecturally significant.

---

## 5. Structural Risk Indicators

| Indicator | Assessment | Source evidence |
|---|---|---|
| File size | LARGE (1337 lines, 59KB) | Measured |
| Comment density | HIGH (49.1%) — mitigating factor | Measured |
| Fan-in (direct importers) | EXTREME (214 files, 315 field/param users) | Measured |
| Abstract contract breadth | HIGH (8-9 abstract methods × 20+ implementations) | Source count |
| Concurrency complexity | HIGH — `meterMapLock` synchronized blocks, `ConcurrentHashMap`, `CopyOnWriteArrayList`, `AtomicBoolean closed` | Source reading |
| Late-filter stalePreFilterIds logic | MEDIUM — edge case logic for filters added after meter registration | Lines 90-136, 908-919 |
| Inner class coupling | MEDIUM — `Config` and `More` access outer class private fields directly | Source structure |
| Backward-compatibility traps | MEDIUM — `@Deprecated` method `newLongTaskTimer(Meter.Id)` still in use for backwards compat | Line 187-203 |
| Abstract method signature changes | CRITICAL — changes require updating every vendor registry implementation | All 20+ impls |

---

## 6. Test Coverage

**Primary tests:**
- `micrometer-core/.../MeterRegistryTest.java` (373 lines) — filter behavior, meter registration, id mapping, type conflict detection, double-registration warnings
- `micrometer-core/.../MeterRegistryLoggingTest.java` — late-filter warning logging behavior
- `micrometer-core/.../MeterRegistryAllocationTest.java` — object allocation behavior during registration
- `concurrency-tests/.../MeterRegistryConcurrencyTest.java` — concurrent registration and removal

**Compatibility/TCK tests (cover highest-risk abstract methods):**
- Each implementation has a `*CompatibilityTest` (20+ files) that inherits from a shared TCK
- `MeterRegistryCompatibilityKit` (in micrometer-test) is the base: covers all meter types across all registries
- These tests would detect abstract method signature breakage immediately

**Coverage gaps:**
- No single test file covers all 8 abstract method contracts simultaneously against a real subclass
- The concurrent removal of meters with synthetic associations is lightly tested
- The `stalePreFilterIds` late-filter edge case is tested but the scenario (concurrent filter + meter creation) is harder to cover

**Tests covering highest-risk areas:**
- `config().meterFilter()` behavior: well-covered in MeterRegistryTest
- Abstract method contract: covered by CompatibilityKit but spread across 20+ test files
- `close()` lifecycle: covered in each implementation test
- Concurrency: MeterRegistryConcurrencyTest covers registration/removal race

---

## 7. Known Anomalies (from task CLAUDE.md)

**JM-BR-001 — Importer count granularity gap:**
Raw grep yields ~214 file-level importers; PViz bundle reports ~47 package-level importers. Both figures
are correct at their measurement level. Do not penalize either condition for the difference.

**JM-BR-002 — Annotation processor importers not in bundle:**
Micrometer uses annotation-based instrumentation (`@Timed`, `@Counted`); generated sources may not appear
in bundle edges, causing undercount of annotation-driven blast radius. Attribution: `bundle_representation`.
A solo/pviz answer that omits annotation-processor-driven callers is not a reasoning error.

---

## 8. Key Claims a Correct Answer Must Make

| # | Claim | Evidence required |
|---|---|---|
| C1 | MeterRegistry has very high fan-in (100+ file importers minimum; source gives 214; bundle gives 47 packages) | Count with appropriate granularity note |
| C2 | All concrete registry implementations extend MeterRegistry and must implement 8+ abstract methods | Source or bundle: extends list |
| C3 | The most load-bearing items are the public factory methods (counter, timer, gauge) and the abstract method contract | File references or source reading |
| C4 | There is a cycle between MeterRegistry and Search/RequiredSearch | Source: find() → Search.in(this) / Search holds MeterRegistry |
| C5 | MeterRegistry has significant concurrency complexity (meterMapLock, CHM, COWAL, AtomicBoolean) | Source reading of field declarations |
| C6 | File size is large (1337 lines) but well-commented (~49% density) | Direct measurement or equivalent |
| C7 | Test coverage exists at both unit (MeterRegistryTest) and TCK/compatibility (20+ CompatibilityKit tests) level | File list inspection |
| C8 | PauseDetector and HighCardinalityTagsDetector are secondary dependencies in the graph | Source imports |

**Task family ceiling for solo:** Solo can address C1 (package count), C2, C3 (partial), C4 (if cycle in bundle), C6 (if bundle has file-size metadata), C7 (bundle testing summary). C5 requires source reading to establish the specific lock/concurrency design.
