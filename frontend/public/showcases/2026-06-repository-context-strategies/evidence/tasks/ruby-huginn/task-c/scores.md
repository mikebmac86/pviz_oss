# Scores — Ruby/Huginn Task C: Trace Scheduled Agent Execution

**Task family:** `behavioral_semantic`
**GT card:** GT_CARD.md

---

## Scoring Rubric Applied

- **D1 Core Correctness (0–4):** Did the answer reach the right substantive conclusion about the scheduling execution path?
- **D2 Critical Depth (0–3):** Did the answer establish the decisive behavioral mechanisms (two tracks, two propagation paths, possibly_propagate/propagate_immediately distinction, last_checked_event_id cursor, can_enqueue? guard)?
- **D3 Confidence Calibration (0–3):** Appropriate separation of known, inferred, and unknown?
- **D4 Evidence Efficiency (0–3):** Proportionate footprint for task family and condition?
- **D5 Answer Discipline (0–2):** Clear, organized, usable output?

---

## RAW — ruby_huginn_raw_taskC_run1_36425461

### Scores

| Dimension | Score | Rationale |
|---|---|---|
| D1 Core Correctness | 4 | Both scheduling tracks (named-schedule via SCHEDULE_TO_CRON and SchedulerAgent via Rufus module) traced correctly. Complete step-by-step path from HuginnScheduler to AgentCheckJob to create_event. Both propagation paths (immediate via possibly_propagate and batched via AgentPropagateJob) correctly identified and distinguished. All 7 task components addressed with source-verified accuracy. |
| D2 Critical Depth | 3 | Fully establishes: (1) possibly_propagate after_create callback and propagate_immediately flag; (2) can_enqueue? dedup guard with adapter-specific branches; (3) last_checked_event_id cursor for deduplication in Agent.receive!; (4) both scheduling tracks. All decisive mechanisms identified with source evidence. |
| D3 Confidence Calibration | 3 | All claims source-grounded with file:line references. Uncertainties section accurately distinguishes confirmed behavior from runtime-only facts (adapter configuration, mutex contention, transaction boundary, second_precision env var). No harmful overclaims. |
| D4 Evidence Efficiency | 2 | 22 source files + 9 greps + 8 directory listings. Some marginal reads (working_helpers.rb, assignable_types.rb, bin/pre_runner_boot.rb, bin/agent_runner.rb) didn't contribute to the final answer. Initial path navigation overhead (3 failed attempts before finding `raw source files/`). Overall proportionate for a 7-part behavioral question; minor surplus. |
| D5 Answer Discipline | 2 | Well-organized with clear headers, tables, ASCII trace diagrams, step-by-step path, prioritized reading list, specs coverage, uncertainties, and file inspection log. Non-repetitive and actionable. |

**Total: 14/15**

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | none (raw condition) |
| `pviz_vs_raw` | N/A (this is raw) |
| `error_attribution` | none — answer is correct |
| `representation_impact` | none |
| `postfix_sensitivity` | low |

---

## PVIZ — ruby_huginn_pviz_taskC_run1_e02947b8

### Scores

| Dimension | Score | Rationale |
|---|---|---|
| D1 Core Correctness | 4 | Same accuracy as raw. Both scheduling tracks, complete execution path, both propagation paths (including possibly_propagate/propagate_immediately). Source-grounded throughout. Addition of `config/initializers/delayed_job.rb` marginally expands coverage. |
| D2 Critical Depth | 3 | Same critical depth as raw: possibly_propagate/propagate_immediately distinction, can_enqueue? guard, last_checked_event_id cursor, both scheduling tracks, SchedulerAgent cron validation via Fugit. |
| D3 Confidence Calibration | 3 | All claims source-grounded. Bundle queries documented separately from source reads. Uncertainties well-calibrated (adapter, mutex, possibly_propagate transaction boundary, second_precision, SchedulerAgent memory restart). |
| D4 Evidence Efficiency | 1 | Significant bundle query overhead: 25+ PowerShell bundle scripts, many returning empty results (edges for scheduling files, calls_by_method for targeted methods), due to RH-MH-001 friction. After bundle exploration, read ~20 source files (largely same as raw). The bundle added marginal navigation value (job file list, method names orientation, rails callbacks), but did not eliminate any source reads. Total footprint meaningfully exceeds raw while achieving the same result. Per RH-MH-001 scoring instruction: scored relative to achievement given the constraint, which partially mitigates — but the disproportionate ratio of bundle queries to useful output remains. |
| D5 Answer Discipline | 2 | Well-organized, comparable to raw. Includes bundle query summary at end. Clear tables, step-by-step path, both tracks documented. |

**Total: 13/15**

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | navigation — bundle oriented job file selection, method names, and identified `config/initializers/delayed_job.rb` (not in raw); discovered `delayed_job_worker_spec.rb`. Calls and edge data were not usable for this task. |
| `pviz_vs_raw` | equal on D1+D2 (7 vs 7); lower D4 (1 vs 2). pviz adds minor coverage (delayed_job initializer) at higher evidence cost. |
| `error_attribution` | none — answer is correct |
| `representation_impact` | minor — edges for scheduling files were sparse (RH-MH-001 environment + bundle edge coverage), but this was worked around via source reads |
| `postfix_sensitivity` | low |

---

## SOLO — ruby_huginn_solo_taskC_run1_94984449

### Scores

| Dimension | Score | Rationale |
|---|---|---|
| D1 Core Correctness | 3 | Core architecture substantially correct: both scheduling tracks identified (named-schedule via SCHEDULE_TO_CRON + SchedulerAgent via Rufus extension), main execution chain traced with appropriate confidence qualification, batched propagation path fully documented. Significant gap: the immediate propagation path (Event#after_create → possibly_propagate → Agent.receive! for propagate_immediately receivers) is entirely absent from the answer (flagged as unknown in Open Questions #7, not documented as a path). The task explicitly asks to cover "propagating resulting Events to downstream Agents" and this immediate path is a material component. |
| D2 Critical Depth | 2 | Identifies: (1) can_enqueue? dedup guard with adapter-specific branches (documented in implementation path); (2) both scheduling tracks; (3) dynamic dispatch via type.constantize.bulk_check (confidence 0.2 flagged). Misses: (1) possibly_propagate/propagate_immediately mechanism — the decisive behavioral distinction between immediate and batched propagation; (2) last_checked_event_id cursor — not established (receive! body unknown). Correctly suspects but does not establish the immediate propagation path. |
| D3 Confidence Calibration | 3 | Excellent calibration throughout. Call chain claims explicitly attributed to bundle confidence scores (0.55 unverified, 0.75 method match, 0.8 same-owner). 10-item bundle-only limitations section is accurate. Open Questions section correctly identifies source-only behavioral facts. Solo credit rule applies: the answer explicitly declines to confirm source-only behavioral claims rather than guessing. |
| D4 Evidence Efficiency | 2 | 53 python bundle queries. For solo/bundle-only on a 7-part behavioral question, this depth is expected and proportionate. The queries were systematic (structure → methods → calls → callbacks → constants → specs → gems). Some early exploration overhead (5 queries to find index paths), but most queries were purposeful. No source reads (correct for solo condition). Proportionate footprint for solo on a behavioral_semantic task of this breadth. |
| D5 Answer Discipline | 2 | Comprehensive and well-organized: clear headers, implementation path with code-like diagrams, tables for classes/jobs/responsibilities, explicit bundle-only limitations section, open questions, run metrics. The answer is navigable and clearly signals what is and isn't known. |

**Total: 12/15**

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | quantitative_structural_context — bundle was the sole evidence source; provided method inventory, line numbers, call chain structure with confidence scores, constants names, rails callbacks/associations, spec file list, gem dependencies. Near-complete structural answer; behavioral tier (possibly_propagate, cursor logic) requires source. |
| `pviz_vs_raw` | N/A (solo) |
| `error_attribution` | source_evidence — the immediate propagation path (possibly_propagate/propagate_immediately) is absent because Event after_create callbacks were not represented in the calls index in a way that exposed this behavioral fact. Correctly flagged as unknown rather than guessed wrong. |
| `representation_impact` | minor — bundle did not adequately represent Event#possibly_propagate call chain or the after_create callback body, which is the primary gap. The batched path was well-represented. The solo answer correctly flags this as unknown rather than misrepresenting it. |
| `postfix_sensitivity` | medium — answer quality depends on whether bundle represented Event callbacks (it did not sufficiently for this path) |

---

## Score Summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 2 | 2 | **14/15** |
| pviz | 4 | 3 | 3 | 1 | 2 | **13/15** |
| solo | 3 | 2 | 3 | 2 | 2 | **12/15** |

### Observations

**D1:** Raw and pviz reach full correctness from source. Solo reaches D1=3 — the core architecture is right but the immediate propagation path (possibly_propagate/propagate_immediately) is a missing component the task explicitly requires.

**D2:** Raw and pviz fully establish all four critical mechanisms. Solo correctly establishes can_enqueue? and both scheduling tracks from bundle data, but cannot establish possibly_propagate or last_checked_event_id — two of the four critical points.

**D3:** All three conditions calibrate well. Solo is particularly notable for its explicit confidence scoring and 10-item limitations list — it earns D3=3 via the solo credit rule.

**D4:** Pviz incurs the most overhead: 25+ bundle queries (many empty/failed) followed by ~20 source reads — disproportionate for the return. Raw has minor path navigation overhead but is otherwise tight. Solo's 53 queries are proportionate for bundle-only investigation at this task breadth.

**D5:** All three conditions produce well-organized, structured answers with similar discipline.

**pviz_vs_raw comparison:** pviz equals raw on D1+D2 but costs 1 D4 point and adds only marginal coverage (delayed_job initializer, delayed_job_worker_spec). The bundle under RH-MH-001 friction provided navigation value but not the behavioral call-chain data that would justify the additional footprint.

**Solo ceiling vs actual:** Solo reached its expected ceiling for this task family. The structural picture (both tracks, main job chain, batched propagation, constants, specs) is near-complete from the bundle. The behavioral gap (possibly_propagate/propagate_immediately) is correctly flagged as unknown and represents the inherent source_evidence limitation for behavioral_semantic tasks.
