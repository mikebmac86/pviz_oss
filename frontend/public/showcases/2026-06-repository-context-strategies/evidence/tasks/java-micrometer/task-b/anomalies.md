# Anomaly Register — Java / Micrometer Task B

---

## JM-TB-A001 — Solo high tool count (75 calls, 7m 46s API time)

**Source:** CLAUDE.md task-level note; confirmed by JSONL inspection.

**Observation:** Solo Task B had 75 total tool calls and the highest API time of any solo session in the java_micrometer set. The CLAUDE.md flagged this for verification as scoring_followup (D4 assessment).

**Investigation:** 72 of the 75 calls are PowerShell bundle-query commands. Each command re-loads the full bundle JSON from disk because PowerShell state does not persist between tool calls in this harness. The 72 calls correspond to 32 semantically distinct queries examining 30+ bundle node objects (function inventories, declared types, import edges, language_facts, importer counts, edges from/to each key file). All 32 queries produced output used in the final answer. There are no wasted or repeated queries at the semantic level.

**Resolution:** The high tool count reflects:
1. The solo condition's harness constraint (no state persistence between calls → each query reloads bundle).
2. The depth required: Task B covers 7 abstract methods, 3 config interface levels, 5 concrete backends, 1 TCK, and naming convention mechanics — a wide structural surface for bundle-only investigation.
3. The final answer covers 29 files, has a 20-item reading list, 9-step implementation path, and correctly examines 30 bundle nodes. This depth is proportionate to the task.

**Classification:** `navigational_depth` — not waste. The volume produced proportionate depth.

**D4 impact:** Solo D4=2 (not D4=1). The procedural overhead of repeated bundle loading is real, but it is a harness artifact of the solo/bundle-only condition, not a reasoning or navigation failure. The "some surplus" deduction in D4=2 acknowledges the loading overhead without treating it as avoidable navigational error.

**Attribution:** `metadata_harness` (PS state non-persistence) + `scoring_followup` (resolved here).

---

## JM-TB-A002 — DatadogNamingConvention importer count discrepancy

**Source:** Solo session bundle query; confirmed by bundle data.

**Observation:** The solo session queried `DatadogNamingConvention` and found `importers_count = 0` — meaning no file in the bundle's import graph imports it directly. The solo agent correctly flagged this as evidence that naming convention wiring in the constructor "cannot be confirmed without reading the constructor body."

**Investigation:** Source verification (raw/pviz sessions) confirms that `DatadogMeterRegistry` does wire a naming convention (`NamingConvention`) in its constructor — but it may do so via a different naming class, an anonymous implementation, or by calling `NamingConvention.snakeCase` (a static constant on the interface), none of which would create a direct import of `DatadogNamingConvention.java` in the bundle's import graph.

**Bundle authority:** The `importers_count = 0` is a correct bundle fact. The solo agent's inference ("cannot confirm constructor wiring") is correctly calibrated.

**Classification:** `bundle_representation` — minor. The bundle correctly reports import-graph facts; the gap is that the wiring mechanism bypasses a direct import edge (e.g., uses a built-in constant or anonymous implementation rather than importing the class by name).

**Impact:** `minor` — the solo answer correctly hedged this rather than asserting incorrect wiring. No score impact.

---

## JM-TB-A003 — newFunctionCounter/newFunctionTimer listed as abstract (raw/pviz)

**Source:** Raw and pviz condition final answers, implementation path Step 3.

**Observation:** Both raw and pviz listed `newFunctionCounter` and `newFunctionTimer` among the abstract methods a backend must implement. In `MeterRegistry.java`, these methods have non-abstract default implementations — they are not abstract.

The strictly abstract methods (compile-enforced) are: `newGauge`, `newCounter`, `newTimer`, `newDistributionSummary`, `newMeter`, `getBaseTimeUnit`, `defaultHistogramConfig`.

**Impact:** Minor imprecision, not a core correctness error. The listed methods should still be overridden for backend-specific behavior; listing them alongside the abstract methods does not mislead the reader. D1 is not affected.

**Classification:** `reasoning` — minor; both source-equipped conditions read MeterRegistry.java but did not catch the distinction between abstract and default-implemented methods.
