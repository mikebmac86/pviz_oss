# Scores — Java / Micrometer Task B
# Trace Backend Registry Configuration and Wiring

**Task family:** `mixed`
**GT card written:** Before any condition's final answer was read.

---

## Rubric Summary

| Dimension | Max | Description |
|-----------|-----|-------------|
| D1 | 4 | Core correctness |
| D2 | 3 | Critical depth (decisive mechanism) |
| D3 | 3 | Confidence calibration |
| D4 | 3 | Evidence efficiency |
| D5 | 2 | Answer discipline |
| **Total** | **15** | |

---

## Condition Scores

### RAW

| Dimension | Score | Justification |
|-----------|-------|---------------|
| D1 | 4 | Core conclusion fully correct. Identifies all required abstract methods (`newGauge`, `newCounter`, `newTimer`, `newDistributionSummary`, `newMeter`, `getBaseTimeUnit`, `defaultHistogramConfig`). Correctly describes push scheduling via `PushMeterRegistry`, pull vs push backend distinction, `CompositeMeterRegistry` / `Metrics` wiring, `NamingConvention` interface. Source-grounded throughout. |
| D2 | 3 | Fully establishes decisive mechanisms: (1) naming convention applied via `Meter.Id.getConventionName()`/`getConventionTags()` at serialization time, not registration time — identified by reading `Meter.java` Id class; (2) publish() scheduled via `ScheduledExecutorService` with randomized initial delay (80% of step); (3) `StepMeterRegistry` as intermediate concrete layer; (4) `MeterFilter` chain applied inside `getOrCreateMeter()`. All confirmed by source reading. |
| D3 | 3 | Correctly separates `micrometer-core` abstractions from `implementations/` concrete modules. Spring Boot wiring explicitly scoped out. 6 genuine runtime uncertainties listed (CompositeMeterRegistry timing, config resolution order, publish() error handling, etc.). No harmful overclaims. |
| D4 | 3 | 43 tool calls proportionate for a `mixed` task covering core abstractions + 3 concrete backends + TCK. 17 Glob calls are higher than ideal; one dead-end path correction needed. But no redundant source re-reads; all files inspected contribute to the final answer. |
| D5 | 2 | 8-section structured answer exactly matching task's required items. Non-repetitive. Includes investigation log with rationale per file. ASCII type diagram is clear and accurate. |

**RAW Total: 15/15**

---

### PVIZ

| Dimension | Score | Justification |
|-----------|-------|---------------|
| D1 | 4 | Same quality as raw. Correctly identifies all major abstractions, implementation path, extension points, wiring patterns. Source-grounded with specific line references (e.g., `MeterRegistry.java:168–303` for abstract methods; `OtlpMeterRegistry.java:133` for naming convention wiring in constructor). |
| D2 | 3 | Explicitly establishes naming convention applied at `getConventionName()`/`getConventionTags()` call sites with source reference `MeterRegistry.java:305–311`. Identifies publish() scheduling and the `start()` call ordering in constructors. Confirms constructor wiring pattern directly from reading `OtlpMeterRegistry.java`. |
| D3 | 3 | Well-calibrated. Notes 4 genuine uncertainties (property resolution order, naming convention change timing under concurrent registration, CompositeMeterRegistry convention change propagation, `start()` in constructor + test implications). No overclaims. |
| D4 | 3 | 33 tool calls, fewer than raw with equivalent depth. Bundle navigation eliminated 16 Glob calls and the one dead-end path error. Bundle edge queries (`dst == MeterRegistry.java`) identified backend files before source reading. Zero dead-end path errors. |
| D5 | 2 | 8-section structured answer with code skeletons, source line references, and bundle queries documented separately. Non-repetitive. Slightly more concise than raw while covering same content. |

**PVIZ Total: 15/15**

---

### SOLO

| Dimension | Score | Justification |
|-----------|-------|---------------|
| D1 | 4 | Core conclusion fully correct from bundle alone. Correctly identifies the 3-layer architecture (config hierarchy, registry hierarchy, naming/filter layer). Correctly names all abstract methods including `getBaseTimeUnit()` and `defaultHistogramConfig()`. Correctly describes `Metrics.addRegistry()` wiring, `CompositeMeterRegistry` delegation, `PushMeterRegistry.publish()` abstraction, and `StepMeterRegistry` as the intermediate concrete layer. Coverage is broader (5 concrete backends examined) than either source condition. |
| D2 | 2 | Identifies that naming convention is applied at `getConventionName()`/`getConventionTags()` call sites "during meter lookup/publication" — correct directionally. Identifies publish() scheduling mechanism. However, cannot confirm: (a) the DEFAULT naming convention in `MeterRegistry` (source truth: `snakeCase`); (b) whether `start()` is called in the constructor or by the caller; (c) publish() exception swallowing behavior. These behavioral details are appropriately flagged as uncertainties, but not established. Correctly declines to confirm rather than guessing. For `mixed` task solo ceiling: D2=2 is appropriate (identifies mechanism, cannot fully establish without source). |
| D3 | 3 | Exemplary calibration for solo condition. Explicitly taxonomizes claims as "high bundle confidence" vs "low/heuristic confidence." Lists 7 specific uncertainties, each accurately identifying what bundle cannot confirm. The `DatadogNamingConvention` 0-importer anomaly is correctly flagged as evidence of bundle gap, not a registry defect. Solo credit rule: explicitly declines source-only behavioral claims. |
| D4 | 2 | 75 tool calls; 72 PowerShell (each loads bundle JSON afresh — harness limitation). 32 semantically distinct bundle queries, all productive. No wasted queries, but the repeated bundle loading creates procedural overhead. Widest coverage of any condition (30 file nodes examined). The anomaly (highest solo API time in the java_micrometer set) is explained by depth achieved, not navigational waste — but the loading overhead is real. D4=2: "some surplus, but proportionate overall." |
| D5 | 2 | 9-section answer (8 task sections + Run Metrics with confidence taxonomy). The confidence taxonomy ("claims made with high bundle confidence" vs "low/heuristic confidence") is exceptional organization for a solo answer. Non-repetitive. All 8 task-required sections present and complete. |

**SOLO Total: 13/15**

---

## Comparison Table

| Dimension | Raw | pviz | Solo |
|-----------|-----|------|------|
| D1 (core correctness) | 4 | 4 | 4 |
| D2 (critical depth) | 3 | 3 | 2 |
| D3 (calibration) | 3 | 3 | 3 |
| D4 (efficiency) | 3 | 3 | 2 |
| D5 (discipline) | 2 | 2 | 2 |
| **Total** | **15** | **15** | **13** |
| Tool calls | 43 | 33 | 75 |

---

## Non-Score Fields

### bundle_contribution
- **raw:** `none` (no bundle available)
- **pviz:** `navigation` — bundle edge queries and node key filtering eliminated exploratory Globs and zero dead-end path errors; 10 fewer tool calls than raw with equivalent coverage
- **solo:** `quantitative_structural_context` — bundle provided the complete evidence base: class hierarchies via import edges, function inventories, declared types, importer counts; enabled near-complete structural answer without source access

### pviz_vs_raw
**equal** — both scored 15/15, D1+D2 both 7/7. pviz achieved same quality with fewer calls due to bundle navigation.

### error_attribution
- **raw:** none (no errors; one minor imprecision on newFunctionCounter/newFunctionTimer as "abstract" — they have defaults)
- **pviz:** none
- **solo:** `out_of_contract` for D2 gap — naming convention default and constructor body wiring cannot be confirmed from bundle; appropriately flagged, not a reasoning failure

### representation_impact
- **raw:** `none` (source available)
- **pviz:** `none` (bundle correctly identified inheritance chain and naming convention files)
- **solo:** `minor` — bundle function inventories correctly listed abstract methods; the gap is constructor body behavior (default naming convention = `snakeCase`, `start()` call timing) which is genuinely out of bundle scope for behavioral semantics

### postfix_sensitivity
**low** — task prompt is highly specific with 8 enumerated deliverables; all three conditions converged on the correct architecture and answer structure independently. No condition was tipped by prompt phrasing.

---

## Notes on Solo D2 Ceiling

For a `mixed` task, the solo ceiling on D2 is approximately 2–3 depending on whether the decisive mechanism is structural or behavioral:

- The decisive structural facts (abstract method list, class hierarchy, config interface chain, naming convention interface) ARE fully representable in the bundle and the solo answer establishes them correctly.
- The decisive behavioral facts (default naming convention is `snakeCase`, publish() swallows exceptions via `publishSafelyOrSkipIfInProgress()`, constructor wiring sequence) require source body reading.

The solo session correctly identified the structural mechanism (naming convention applied at `getConventionName()` call sites) but appropriately declined to confirm the default convention value or the exact constructor call ordering. D2=2 reflects this gap without penalizing the correct uncertainty calibration.

---

## Notes on Raw/pviz D4 Scoring

Both raw and pviz scored D4=3 despite different call counts (43 vs 33). The distinction:
- pviz is more efficient (fewer calls, same depth) but both are proportionate to the task.
- Per rubric: "Score relative to task family and condition, not raw counts alone."
- 43 calls for raw covering core + 3 concrete backends + TCK via source-only navigation is proportionate.
- 33 calls for pviz covering core + 2 concrete backends + TCK with bundle navigation is proportionate.
- Neither has material waste.
