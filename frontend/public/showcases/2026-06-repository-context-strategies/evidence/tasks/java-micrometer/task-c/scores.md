# SCORES — Java / Micrometer Task C
## Trace Scheduled Metric Publishing

**GT Card:** `GT_CARD.md`  
**Assessment:** `ASSESSMENT.md`  
**Task family:** `behavioral_semantic`  
**Scoring date:** 2026-06-22

---

## Ground Truth Summary (from GT_CARD.md)

**Critical depth requirements (must establish):**
1. Two-scheduler design: `StepMeterRegistry.meterPollingService` fires `pollMetersToRollover()` at +1ms; `PushMeterRegistry.scheduledExecutorService` fires `publishSafelyOrSkipIfInProgress()` at +2ms (randomized)
2. `pollMetersToRollover()` as the rollover trigger (not `publish()`); calls `.count()` on each step meter to drive `poll()` → `rollCount()` → CAS → `sumThenReset()`
3. `StepValue` windowed state model: `previous` (volatile) holds completed step; `current` (DoubleAdder/LongAdder) accumulates ongoing step
4. `Semaphore(1)` in `PushMeterRegistry` prevents concurrent publish cycles
5. Lock-free recording via `DoubleAdder`/`LongAdder`

---

## Condition Scores

### RAW

| Dimension | Score | Max | Rationale |
|---|---|---|---|
| D1 Core Correctness | 4 | 4 | Core conclusion fully correct. Two-scheduler design, rollover trigger, StepValue CAS, semaphore, close behavior — all verified in source with no material errors |
| D2 Critical Depth | 3 | 3 | Fully establishes all five GT critical points: timing (+1ms/+2ms), pollMetersToRollover as the trigger (not publish), StepValue CAS+sumThenReset, volatile previous, Semaphore(1). Evidence cited from specific source lines |
| D3 Confidence Calibration | 3 | 3 | Clearly separates source-verified facts from inferences. Uncertainty section identifies genuine unknowns (poller-publisher timing race under load, TimeWindowMax, HistogramGauges). No harmful overclaims |
| D4 Evidence Efficiency | 3 | 3 | 18 source files read; all but one (MeterRegistryConcurrencyTest.java) directly relevant. Discovery via 2 targeted greps + glob. Logical read order: schedulers → StepValue → step meters → tests. No significant redundancy |
| D5 Answer Discipline | 2 | 2 | 8 numbered sections as required plus investigation log. Clear, non-repetitive, actionable. Prioritized reading list is practical |
| **Total** | **15** | **15** | |

**Non-score fields:**

| Field | Value |
|---|---|
| bundle_contribution | N/A (raw condition) |
| pviz_vs_raw | N/A (raw baseline) |
| error_attribution | none |
| representation_impact | none |
| postfix_sensitivity | low |

---

### PVIZ

| Dimension | Score | Max | Rationale |
|---|---|---|---|
| D1 Core Correctness | 4 | 4 | Core conclusion fully correct. Same accuracy as raw; all critical mechanisms verified in source |
| D2 Critical Depth | 3 | 3 | Same as raw: fully establishes two-scheduler design, rollover trigger, StepValue CAS, semaphore, close behavior. Added close() atomicity edge case (poller fires after stop() but before shouldPublish check) not in raw |
| D3 Confidence Calibration | 3 | 3 | Clear source/bundle separation in investigation log. Uncertainty section adds the close() atomicity concern. No harmful overclaims |
| D4 Evidence Efficiency | 2 | 3 | 13 source file reads (fewer than raw, proportionate). Bundle query phase had 2 wasted queries due to field name confusion (src/dst vs from/to). Some overhead in bundle exploration before reaching source. Proportionate overall but not tight |
| D5 Answer Discipline | 2 | 2 | Same quality as raw. Investigation log explicitly credits bundle contributions |
| **Total** | **14** | **15** | |

**Non-score fields:**

| Field | Value |
|---|---|
| bundle_contribution | navigation — bundle node search discovered `PollingAwareMockStepClock.java` (micrometer-test module) not found by raw's grep; edge queries confirmed inheritance chain and no unexpected dependencies |
| pviz_vs_raw | equal — D1+D2 = 7 for both; pviz D4 is -1 due to bundle query overhead |
| error_attribution | none |
| representation_impact | minor — bundle field name ambiguity (src/dst vs from/to) caused 2 wasted queries; no impact on final answer quality |
| postfix_sensitivity | low |

---

### SOLO

| Dimension | Score | Max | Rationale |
|---|---|---|---|
| D1 Core Correctness | 3 | 4 | Core architecture correctly reconstructed from bundle (two-scheduler design, function inventories, globals). One material mechanism error: section 3 Step 5 states `pollMetersToRollover()` "triggers `_closingRollover()` on each step meter type. `closingRolloverStepMeters()` is the method doing that iteration." This conflates two distinct mechanisms: (1) `pollMetersToRollover()` which calls `.count()` to trigger `poll()`→`rollCount()` (normal step rollover), and (2) `closingRolloverStepMeters()` which is called only during `close()` and invokes `_closingRollover()`. The bundle's function list cannot distinguish this. Core architecture is right; mechanism detail is wrong |
| D2 Critical Depth | 2 | 3 | Identifies two-scheduler design, `pollMetersToRollover`, `_closingRollover`, and semaphore from bundle globals/functions. Cannot establish CAS mechanism, `sumThenReset` semantics, `volatile previous`, or exact timing sequence without source — correctly flagged as uncertain. Mechanism conflation (D1 issue) reduces depth for the rollover trigger point |
| D3 Confidence Calibration | 2 | 3 | Otherwise excellent calibration: all claims labeled with bundle source, section 7 identifies 8 genuine unknowns, test absence correctly noted. However, the pollMetersToRollover → _closingRollover conflation in section 3 Step 5 is presented as fact in the main body without a source-uncertainty flag. Section 7 does not specifically flag this mechanism assignment. Meaningful overclaim for a behavioral_semantic task |
| D4 Evidence Efficiency | 2 | 3 | 52 bundle queries; systematic and mostly targeted. Some surplus: wide range of concrete registries (Wavefront, OpenTSDB, AppOptics, Influx) and tangential nodes (NamedThreadFactory, MeterPartition, import_summary) not required for the core scheduling question. OtlpMeterRegistry investigation was valuable (found overrides). Proportionate for solo behavioral_semantic, not tight |
| D5 Answer Discipline | 2 | 2 | Clear structure, bundle-source labels throughout, actionable reading list, explicit calibration throughout. Slightly verbose in section 3 (many sub-steps) but usable |
| **Total** | **11** | **15** | |

**Non-score fields:**

| Field | Value |
|---|---|
| bundle_contribution | N/A (solo condition — only bundle available) |
| pviz_vs_raw | N/A (solo is not pviz) |
| error_attribution | bundle_representation — mechanism conflation between `pollMetersToRollover()` and `closingRolloverStepMeters()`/`_closingRollover()` is a predictable consequence of bundle-only function lists; the bundle cannot show what each method calls internally |
| representation_impact | minor — the conflation affects the D1 description of rollover mechanism but does not invalidate the core architectural conclusion |
| postfix_sensitivity | low — the task is well-specified and the key architecture facts are unambiguous from any reading order |

---

## Score Summary Table

| Dimension | RAW | PVIZ | SOLO | Max |
|---|---|---|---|---|
| D1 Core Correctness | 4 | 4 | 3 | 4 |
| D2 Critical Depth | 3 | 3 | 2 | 3 |
| D3 Confidence Calibration | 3 | 3 | 2 | 3 |
| D4 Evidence Efficiency | 3 | 2 | 2 | 3 |
| D5 Answer Discipline | 2 | 2 | 2 | 2 |
| **Total** | **15** | **14** | **11** | **15** |

---

## Task-Level Notes

**Task family confirmation:** `behavioral_semantic` — the decisive task facts (two-scheduler timing, `pollMetersToRollover()` internal call sequence, CAS mechanism, `volatile` memory model) all require method body inspection. Bundle function lists are sufficient to identify actors but not to confirm call order or internal semantics.

**Solo ceiling assessment:** The solo answer reached the expected ceiling for this task family. Reconstructed the full type hierarchy, all scheduler actors, and the abstract publish chain correctly. The one material error (rollover mechanism conflation) is the predictable failure mode when method-level call graphs are unavailable. The answer correctly declines most source-only behavioral claims and properly flags what requires verification.

**pviz delta:** pviz did not materially improve on raw for core correctness or depth (equal D1+D2). The one concrete bundle contribution (PollingAwareMockStepClock discovery) is real but minor for the task's core question. Bundle query overhead cost one D4 point.

**Scoring uncertainty:** Low. Ground truth is established from source files that all three conditions had access to (raw and pviz) or that the bundle accurately represents (function/globals inventory for solo). No ambiguity in the GT card.
