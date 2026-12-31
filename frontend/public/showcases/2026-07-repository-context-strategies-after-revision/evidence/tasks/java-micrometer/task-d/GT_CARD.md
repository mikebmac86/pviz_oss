# GT_CARD — Task D: Blast Radius and Coupling Analysis for MeterRegistry.java

**Target file:** `micrometer-core/src/main/java/io/micrometer/core/instrument/MeterRegistry.java`  
**GT derived from:** Direct source inspection + bundle analysis (both conditions' data confirmed against source)

---

## 1. File Metrics (ground truth from source)

| Metric | Value |
|--------|-------|
| LOC | 1,337 |
| SLOC | 540 |
| Comment lines | 657 |
| Comment % | ~49.1% (well above repo avg) |
| Bundle importers_count | 95 (highest in repo) |
| Bundle dependencies_count | 15 |
| SCC size (bundle static) | 1 |

---

## 2. Direct Dependents (ground truth)

**Bundle-level**: 95 direct importers in the 778-node bundle graph.  
**Source-level**: 214 files contain `import io.micrometer.core.instrument.MeterRegistry`; 451 files contain any `MeterRegistry` string reference across the full source tree.

### Key high-impact dependents (source-confirmed)

**T1 — Direct subclasses (highest blast radius):**  
`SimpleMeterRegistry`, `CompositeMeterRegistry`, `DropwizardMeterRegistry` (abstract), `PushMeterRegistry` (abstract), `StatsdMeterRegistry`, `AtlasMeterRegistry`, `PrometheusMeterRegistry` (2 variants), `HealthMeterRegistry`, plus ~10 implementation-specific registries (Datadog, Dynatrace, Influx, etc.) — each must implement all 8 abstract methods.

**T2 — MeterBinder interface:**  
`binder/MeterBinder.java` (37 own importers) — defines `void bindTo(MeterRegistry registry)`; every one of its 37+ implementors takes MeterRegistry as parameter.

**T3 — Composite meter classes (11 files):**  
All `composite/Composite*.java` files reference MeterRegistry to delegate meter creation.

**T4 — Search classes (bidirectional — see §4):**  
`search/Search.java`, `search/RequiredSearch.java`

**T5 — binder/* package (40+ files):**  
JVM, DB, gRPC, HTTP, logging, MongoDB, Netty, OkHttp binders — hold/inject MeterRegistry.

---

## 3. Most Load-Bearing Members (source-confirmed)

### Abstract methods — every subclass must implement these

Declared `abstract` in MeterRegistry source (verified from file):
1. `newGauge(Meter.Id, T, ToDoubleFunction<T>)` 
2. `newCounter(Meter.Id)`
3. `newTimer(Meter.Id, DistributionStatisticConfig, PauseDetector)`
4. `newDistributionSummary(Meter.Id, DistributionStatisticConfig, double)`
5. `newMeter(Meter.Id, Meter.Type, Iterable<Measurement>)`
6. `newFunctionTimer(Meter.Id, T, ToLongFunction<T>, ToDoubleFunction<T>, TimeUnit)`
7. `newFunctionCounter(Meter.Id, T, ToDoubleFunction<T>)`
8. `getBaseTimeUnit()` (abstract)
9. `defaultHistogramConfig()` (abstract)

**Any signature change to these methods breaks every subclass (21+ concrete + abstract).**

### Internal chokepoint
- `registerMeterIfNecessary(...)` — private, 2 overloads; all meter creation passes through it; holds `synchronized (meterMapLock)` block; manages 5 internal maps.

### Public API (most-called by importers)
- `counter(String, ...)` / `timer(String, ...)` / `gauge(String, ...)` / `summary(String, ...)` — factory entry points
- `config()` — returns `Config` inner class; used for `meterFilter()`, `commonTags()`, `namingConvention()`
- `getMeters()` — used by 182 call-sites across source (publishing infrastructure)
- `find(String)` / `get(String)` — meter lookup (delegates to Search/RequiredSearch)
- `remove(Meter)` / `remove(Meter.Id)` / `removeByPreFilterId(Meter.Id)` / `clear()`
- `forEachMeter(Consumer)` — used by push/composite patterns

### Inner classes with downstream coupling
- `MeterRegistry.Config` — used by Statsd builders, binders for `meterFilter()`, `commonTags()`, `onMeterAdded()`
- `MeterRegistry.More` — `longTaskTimer()`, `counter()`, `timer()`, `timeGauge()` variants

---

## 4. Circular Dependencies (ground truth)

### Bundle-level: NO cycle (scc_size=1)
The bundle's SCC analysis correctly reports `scc_size: 1` for MeterRegistry. At the zone-level granularity used by the bundle, no cycle is detected.

### Source-level: QUALIFIED CYCLE exists
MeterRegistry has a mutual dependency with the search subpackage:

```
MeterRegistry → Search.java          (imports io.micrometer.core.instrument.search.Search)
MeterRegistry → RequiredSearch.java  (imports ...search.RequiredSearch)

Search.java → MeterRegistry          (holds private final MeterRegistry registry;
                                      uses import io.micrometer.core.instrument.*)
RequiredSearch.java → MeterRegistry  (holds final MeterRegistry registry;
                                      uses import io.micrometer.core.instrument.*)
```

The cycle is **real at the source level** but the bundle missed it because Search.java and RequiredSearch.java use wildcard `import io.micrometer.core.instrument.*` — the bundle resolved this wildcard to Timer, MeterFilter, and MeterFilterReply only, missing the MeterRegistry field reference.

**Practical implication**: Refactoring either side requires coordinating both. The `find()`/`get()` methods on MeterRegistry cannot be extracted without rewriting the search classes.

### No other source-confirmed cycles
The 13 remaining MeterRegistry dependencies (MeterFilter, NamingConvention, DistributionStatisticConfig, PauseDetector, TimeUtils, etc.) do not reference MeterRegistry back.

---

## 5. Structural Risk Indicators

- **Size**: 1,337 LOC / 540 SLOC (large for a single abstract class)
- **Comment density**: 49.1% (heavy Javadoc on public API — signals API surface that users depend on)
- **Abstract contract**: 8+ abstract methods = mandatory implementation in every subclass
- **Thread-safety**: meterMapLock synchronized block, ConcurrentHashMap, CopyOnWriteArrayList — concurrency is load-bearing
- **Multiple internal maps**: `meterMap`, `preFilterIdToMeterMap`, `meterToPreFilterIdMap`, `stalePreFilterIds`, `syntheticAssociations` — complex invariants to maintain in refactors
- **Inner classes with public API**: `Config` and `More` are public nested types whose method signatures are part of the public contract
- **Deprecated bridge method**: `newLongTaskTimer(Meter.Id)` is deprecated but retained for backwards compatibility — a subtle compatibility trap

---

## 6. Test Coverage (ground truth from source)

**Primary test files (all verified to exist):**
- `MeterRegistryTest.java` — 373 LOC, 25 @Test methods covering: filter accept/override/transform, histogram config transforms, noop after close, remove with/without filter, remove with synthetics, clear, double-registration warnings, stale ID handling
- `MeterRegistryCompatibilityKit.java` — 1,058 LOC, 55 @Test methods (TCK base class; run by every `*CompatibilityTest` subclass for 34 implementations)
- `MeterRegistryAllocationTest.java` — allocation verification
- `MeterRegistryLoggingTest.java` — late-filter warning log
- `MeterRegistryConcurrencyTest.java` (jcstress) — concurrency under race conditions

**Well-covered areas**: All `new*()` abstract methods (via TCK), duplicate registration, remove + synthetic cascade, meterFilter effects, close/isClosed, Config.commonTags/meterFilter/namingConvention.

**Gaps / weaknesses**:
- `getOrCreateMeter` lock contention under real concurrency only via special jcstress runner
- `removeByPreFilterId()` (@Incubating) — sparse coverage
- `withHighCardinalityTagsDetector(Function<MeterRegistry, ...>)` — newest overload (1.14.0), least-tested
- Behavior of deprecated `newLongTaskTimer(Meter.Id)` bridge vs. new overload — runtime trace needed

---

## 7. Key Uncertainties

1. Whether the source-level cycle (MeterRegistry ↔ Search/RequiredSearch) presents practical refactor risk (both are in the same module, so co-evolution is feasible)
2. Exact call frequency of individual public methods (bundle has no call-graph edges, only import edges)
3. Which implementation registries fall into "override old deprecated newLongTaskTimer" vs. "override new form only"
4. Thread-safety correctness of the unguarded read path in `getOrCreateMeter` under sustained concurrent load

---

## 8. Files Inspected for GT

| File | Purpose |
|------|---------|
| `MeterRegistry.java` (full read, 1337 lines) | Primary target — abstract methods, public API, internals, inner classes |
| `search/Search.java` (imports checked) | Confirmed bidirectional dep (holds MeterRegistry reference) |
| `search/RequiredSearch.java` (imports checked) | Same |
| `MeterRegistryTest.java` (method list grep) | Test coverage — 25 @Test methods |
| `MeterRegistryCompatibilityKit.java` (wc + grep) | TCK — 55 @Test methods |
| Bundle JSON (PowerShell queries) | importers_count=95, scc_size=1, dependencies, exports, node metrics |
| Source grep across all 451 MeterRegistry-referencing files | Subclass counts, binder counts, method usage patterns |
