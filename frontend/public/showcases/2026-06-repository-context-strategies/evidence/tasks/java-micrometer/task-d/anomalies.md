# ANOMALIES — Java / Micrometer — Task D

## Pre-Documented Anomalies (from task CLAUDE.md)

### JM-BR-001 — Importer count granularity gap
**Status:** Confirmed during assessment.
**Observed values:** raw=214 file-level importers (grep), pviz/solo=162 bundle `importers_count`.
**Gap:** 52 files. Consistent with the expected ~55/~47 noted in the task CLAUDE.md.
**Resolution:** Not penalized. Both figures are correct at their measurement granularity.

### JM-BR-002 — Annotation processor importers not captured
**Status:** Confirmed absent from all three condition answers.
**Attribution:** `bundle_representation` — annotation-driven instrumentation (@Timed, @Counted processors) does not appear in bundle import edges.
**Scoring impact:** None — all conditions omitted this; attributing to bundle/task design rather than reasoning failure.

---

## New Anomaly Found During Assessment

### JM-D-WCI-001 — Wildcard import resolved as direct class dependency
**Category:** `bundle_representation`
**Observed:** The PViz bundle records an edge from `MeterFilter.java` to `MeterRegistry.java`, which both pviz and solo conditions cite as a "direct back-edge" in the Search/MeterFilter cycle description.
**Source check:** `MeterFilter.java` uses `import io.micrometer.core.instrument.*` (wildcard). Grepping `MeterFilter.java` for `MeterRegistry` yields only 2 Javadoc comment references; the class never uses `MeterRegistry` as a code-level type. There is no compile-time dependency from MeterFilter to MeterRegistry.
**Bundle behavior:** The bundle appears to resolve wildcard imports as direct edges to all files in the imported package, creating a spurious `MeterFilter → MeterRegistry` edge. This places MeterFilter in the SCC via this edge.
**Impact on SCC-26:** The SCC-26 finding itself is valid — the 26 files are mutually reachable via the bundle's edge model, and the bundle's wildcard resolution is a consistent model choice. However, the specific claim "MeterFilter creates a direct compile-time cycle with MeterRegistry" is not supported at the Java language level.
**Attribution:** `bundle_representation`
**Scoring impact:** D3 penalized -1 for pviz (presented without caveat as confirmed fact). Solo receives no penalty under the solo credit rule (explicitly declines source confirmation for the mechanism; bundle-level cycle path is the appropriate claim).
**Raw behavior:** raw correctly identified this as NOT a true code-level cycle by grepping MeterFilter for `MeterRegistry` references and finding only Javadoc matches. This is a positive example of source validation catching a bundle representation artifact.
