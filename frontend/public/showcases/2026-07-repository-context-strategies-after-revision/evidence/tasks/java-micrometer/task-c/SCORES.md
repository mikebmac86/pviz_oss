## Scores: Java/Micrometer Task C

**GT card authority:** Two-thread scheduling architecture (poller at 1ms, publisher at 2ms+), `StepValue.rollCount()` CAS mechanism, `Semaphore(1)` publish guard, `_closingRollover()` on close.
**Task family:** behavioral_semantic

---

### raw

Not present in this showcase. No raw condition JSONL exists for any java_micrometer task.

---

### pviz (fc8bfa0d)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All 10 required conclusions established with source evidence. The two-thread architecture, `rollCount()` CAS with `sumThenReset()`, `Semaphore(1)` publish guard, and `_closingRollover()` close-time sequence are all confirmed from source with code-level detail. No required conclusion is missing or partial.

**D2 rationale:** Critical depth point (two-thread architecture with 1ms/2ms deliberate timing split) is explicitly and correctly established from source. The answer states the ordering guarantee and its design rationale — that the poller fires before the publisher to ensure rollover is complete before publish reads values.

**D3 rationale:** Source-verified claims are clearly distinguished from explicitly flagged uncertainties. The 6-item uncertainty section is specific, accurate, and not false-hedging. No overclaims relative to what the source reads confirmed.

**D4 rationale:** 18 bundle queries + 16 source reads for a behavioral_semantic task requiring runtime-behavior tracing. The bundle queries were non-redundant (path filter → edge traversal → node details → test discovery) and directed the source reading order efficiently. The 16 reads were well-targeted: core scheduling files, all step primitive types, test files. Appropriate volume for task depth.

**D5 rationale:** Well-organized with 8 clearly labeled sections, tables, ASCII type diagram, and step-by-step implementation path with code snippets. Immediately usable for a developer wanting to modify scheduling or rollover behavior.

**Bundle contribution:** navigation + quantitative_structural_context
**Bundle contribution evidence:** Bundle edge queries identified `PushMeterRegistry` as the scheduling owner before any source reads, directed reading toward `StepTuple2` as a separate primitive, and confirmed 15 concrete registry extenders — all of which shaped the source reading strategy.
**pviz vs raw on D1+D2:** n/a (no raw condition)
**Error attribution:** None.
**Representation impact:** none
**Postfix sensitivity:** low

---

### solo (b7f83568)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** 8 of 10 required conclusions established. Two conclusions only partially established: (a) the two-thread timing split (poller at 1ms / publisher at 2ms+) — both executors' function names are present but timing values are not derivable from bundle; (b) `sumThenReset()` as the rollover mechanism — `LongAdder`/`DoubleAdder` identified but the specific reset method not named. Remaining 8 conclusions correctly established from bundle function inventory and import graph.

**D2 rationale:** Critical depth point partially established. The two-executor design is visible (two different initial-delay functions in different classes) but the 1ms/2ms timing that enforces the ordering guarantee is not confirmed. The answer notes `getInitialDelay` vs. `calculateInitialDelay` as potentially independent but does not explicitly state "two separate scheduled executors with deliberate timing." This is a partial rather than full credit.

**D3 rationale:** Exemplary calibration for a bundle-only condition. Every structural claim is labeled as "inferred from import graph" or "bundle-reported function name." The 9-item "Bundle-Only Limitations" section correctly enumerates what requires source verification without false hedging. Solo credit rule applies: explicit, accurate deferral on source-only behavioral claims.

**D4 rationale:** 8 Python bundle queries with no apparent redundancy — keyword scan, edge scans, node detail extraction across the full graph covering scheduling, rollover, config, and test nodes. Efficient for a bundle-only approach. No wasted queries.

**D5 rationale:** Well-organized with matching numbered sections and a type-relationship diagram. The "Bundle-Only Limitations" section (Section 7) is a strength for usability — a developer immediately knows which claims to verify before acting. Slight verbosity in hedging notation but not excessive.

**Solo capability boundary:** Bundle correctly established: class hierarchy, both executor function names, `StepValue` + `AtomicLong` rollover inference, `LongAdder`/`DoubleAdder` accumulators, `_closingRollover()` interface, `StepTuple2` two-value structure, and high-level two-thread architecture. Bundle could not establish: 1ms/2ms timing values, `Semaphore(1)` vs. `AtomicBoolean`, `sumThenReset()` by name, specific test method names, or close-time execution sequence.
**Error attribution:** None. All bundle-grounded claims are accurate; gaps are out_of_contract (not errors).
**Representation impact:** minor — the timing split and concurrency primitive identity are the only material gaps, and both are correctly flagged as unresolved.
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | n/a | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15/15 | navigation + structural_context |
| solo | 3 | 2 | 3 | 3 | 2 | 13/15 | bundle_only |

**Key finding for this task:** pviz achieved a perfect score by confirming the critical depth point (deliberate 1ms/2ms two-thread timing) from source, which the bundle alone cannot establish. Solo correctly inferred the two-executor architecture from bundle function names but could not quantify the timing or confirm the concurrency primitive, producing a 2-point gap concentrated entirely in D1 and D2. Both conditions were perfectly calibrated (D3=3) and efficient (D4=3), making this a clean demonstration of the source-verification value of the pviz condition for behavioral_semantic tasks.
