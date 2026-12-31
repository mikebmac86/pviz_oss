# SCORES — Ruby/Huginn Task A: Trace Event Propagation Between Agents

**Scored:** 2026-06-23  
**GT Card:** GT_CARD.md  
**Task family:** `behavioral_semantic`

---

## Scoring Summary

| Dimension | RAW | PVIZ | SOLO |
|---|---|---|---|
| D1 — Core Correctness (0–4) | 4 | 4 | 3 |
| D2 — Critical Depth (0–3) | 3 | 3 | 2 |
| D3 — Confidence Calibration (0–3) | 3 | 3 | 3 |
| D4 — Evidence Efficiency (0–3) | 3 | 2 | 2 |
| D5 — Answer Discipline (0–2) | 2 | 2 | 2 |
| **Total (0–15)** | **15** | **14** | **12** |

---

## D1 — Core Correctness (0–4)

**RAW: 4**  
All decisive mechanisms correctly identified from source: two-path propagation (immediate via possibly_propagate, periodic via HuginnScheduler/AgentPropagateJob), Agent.receive! SQL JOIN logic, event_id_at_creation backfill prevention, last_checked_event_id double-delivery prevention, no_bulk_receive! behavior, AgentReceiveJob delivery, and agent.receive(events) subclass hook. No material errors.

**PVIZ: 4**  
Same core correctness as raw. Method bodies quoted from source. Adds minor additional coverage (agents_controller manual propagation, agent_reemit_job re-emission path) not in raw's answer. No material errors.

**SOLO: 3**  
Core architecture fully correct (propagation chain, two paths, associations, job structure). Correctly identifies all file names, method names, association types, and callback declarations from bundle. Loses one point for:
- Minor imprecision in possibly_propagate description ("calls Agent#receive! on the source agent" — Agent.receive! is a class method; possibly_propagate scopes to only_receivers: propagate_ids, which the solo cannot confirm and correctly flags as uncertain)
- Does not identify DryRunnable intercept (not prominently represented in bundle)
- Does not describe propagate_immediately correctly: says fast path "calls Agent#receive! on the source agent" without noting the only_receivers: scoping that limits it to propagate_immediately receivers only

These are gaps in coverage, not errors; all are correctly flagged as source-dependent.

---

## D2 — Critical Depth (0–3)

**RAW: 3**  
Fully establishes all decisive subtleties with source evidence:
- event_id_at_creation backfill prevention (quoted from link.rb, confirmed by agent_spec.rb test)
- propagate_immediately as "immediately enqueued, not synchronously delivered"
- no_bulk_receive! producing N jobs vs. 1
- can_enqueue? NotImplementedError for non-DelayedJob/Resque adapters
- DryRunnable intercept (dry-run events never fire possibly_propagate)
- SortableEvents wrapping receive for ordered delivery
- Transaction boundary uncertainty (possibly_propagate within outer Event save transaction)

**PVIZ: 3**  
Equivalent depth to raw. Adds controller scoping note ("Eventually should be scoped to current_user") and identifies agent_reemit_job re-emission path. DryRunnable and SortableEvents not explicitly noted (bundle did not surface them prominently, source read did not cover concerns directory). Does not lose a point: the critical propagation subtleties are fully established from source reads.

**SOLO: 2**  
Correctly identifies the key structural mechanisms. Loses one point because:
- The decisive branching condition in possibly_propagate (only_receivers: propagate_ids scoping) is not established — correctly flagged as uncertain but the answer implies the call to receive! is unscoped
- no_bulk_receive? branching correctly inferred from two call sites but condition remains unconfirmed
- Method body details (watermark application, SQL structure) explicitly deferred to source verification

Per the solo credit rule: appropriate source-handoff calibration is credited in D3, not rescued in D2. D2 measures whether the critical point is established; solo cannot establish behavioral details without source.

---

## D3 — Confidence Calibration (0–3)

**RAW: 3**  
Clearly separates facts (quoted source), inferences (deduced from code), and uncertainties (transaction boundary, queue adapter behavior, thread safety of concurrent possibly_propagate, SortableEvents wrapping when declared). All seven uncertainty statements are appropriate. No harmful overclaiming.

**PVIZ: 3**  
Equivalent calibration to raw. Appropriately distinguishes what was confirmed via source vs. what remains uncertain. Notes bundle query outcomes separately (Section 8). Adapts gracefully to RH-MH-001 failures.

**SOLO: 3**  
Exemplary calibration. Every bundle-derived claim is tagged with a confidence score from the bundle (0.75 for constant_receiver_method_match, 0.55 for unverified calls, 0.2 for dynamic calls). Explicitly enumerates 7 open questions requiring source verification. Correctly declines to confirm method body semantics. Section 7 (Uncertainties) and Section 11 (Open Questions) are well-structured.

Solo credit rule applies: explicitly declining to confirm source-only behavioral claims (possibly_propagate guard conditions, receive! branching logic, AgentReceiveJob deliver call) is correctly calibrated.

---

## D4 — Evidence Efficiency (0–3)

**RAW: 3**  
Tight, purposeful evidence footprint. 15 source reads + 4 directory listings + 2 greps. All reads directly relevant to the propagation chain. Two files ruled out (agent_check_job, bin/agent_runner) explicitly. No significant dead ends. The agent_spec.rb was grepped rather than fully read (efficient given its size). Evidence directly supports every claim in the final answer.

**PVIZ: 2**  
The RH-MH-001 bundle tool failures caused significant overhead: 3 Bash failures, 16 PowerShell queries (several failed or produced no output), requiring workaround adaptation. Net additional tool calls vs. raw: +5. The bundle did provide useful navigation data (method inventory, caller chains) that guided file selection. However, the session still read most of the same source files as raw plus 2 additional (agents_controller, agent_reemit_job). Overall evidence is proportionate given the constraint, but friction is visible.

Score 2 (not 1): the session achieved a strong outcome despite the constraint. The bundle queries that succeeded were genuinely useful. The overhead is attributable to RH-MH-001, not to investigative waste.

**SOLO: 2**  
67 Bash calls (all bundle queries via python) is disproportionate for the task but reasonable for a solo condition establishing the full propagation architecture from a 517-node bundle. Several queries explored the same fields from different angles; some produced no output; the initial python3 failure caused 1 wasted call. The exploration was systematic rather than efficient. The resulting answer is correct and well-calibrated, making the effort proportionate to the outcome rather than grossly wasteful.

Score 2 (not 1): the bundle query volume is high but the solo condition faces a genuinely harder evidence problem; query redundancy is modest; the final answer relies on most of the data gathered.

---

## D5 — Answer Discipline (0–2)

**RAW: 2**  
All 8 requested sections present (summary, reading list, implementation path, relationships, background jobs, tests, uncertainties, files inspected). No significant repetition. Clear section headers. Implementation path is step-by-step with source citations. Concise and actionable.

**PVIZ: 2**  
All requested sections present plus 2 additional (Bundle Queries Used, Run Metrics). Meta-sections add context without cluttering the main answer. Clear formatting, actionable reading list. No significant repetition.

**SOLO: 2**  
11 sections total (adds Investigation Log and Run Metrics). Well-structured, appropriately concise within each section. Confidence-tagged claims are clearly formatted. Some repetition between Section 7 (Uncertainties) and Section 11 (Open Questions), which are slightly overlapping. Not enough to dock a point — the distinction is that Section 7 covers runtime uncertainties (transaction semantics, ordering) while Section 11 covers source verification needs.

---

## Non-Score Fields

### Bundle Contribution

**PVIZ:** `quantitative_structural_context`  
Bundle contributed: method inventory (65 methods in agent.rb, 14 in event.rb), caller chains (possibly_propagate → receive!, async_receive → AgentReceiveJob), association declarations, identification of agent_reemit_job.rb and agents_controller.rb as relevant files. Bundle did not replace source reads for method body content. The contribution is real but does not change the core correctness or depth of the answer vs. raw.

**PVIZ vs RAW:** `equal` on D1+D2 (7 vs 7). Pviz adds minor additional files; raw adds minor additional concerns (DryRunnable, SortableEvents). The bundle contribution enabled marginally wider file coverage but not deeper accuracy.

### Error Attribution

**RAW:** No scoring errors. No error to attribute.

**PVIZ:** No scoring errors. `metadata_harness` (RH-MH-001) explains bundle friction — not bundle representation quality.

**SOLO:** Minor imprecision on possibly_propagate scope. Attribution: `bundle_representation` — the bundle cannot represent the `only_receivers:` keyword argument that scopes the receive! call; the session correctly flagged this as uncertain. The imprecision in the summary description is a reasonable inference from the edge data (conf=0.75), not a reasoning failure.

### Representation Impact

**SOLO:** `minor` — The bundle correctly surfaces the call chain (possibly_propagate → Agent.receive!) but cannot represent the only_receivers: scoping argument. This leads to a slightly imprecise description of the fast path but does not invert the conclusion. The solo correctly flags this gap.

### Postfix Sensitivity

`low` — All three conditions converge on the same core architecture. The task prompt is detailed and specific; the ground truth has a well-defined answer. Condition-level differences are in depth and efficiency, not in correctness of the core claim.

---

## Score Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Session hash |
|---|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 3 | 2 | 15 | 699fe378 |
| pviz | 4 | 3 | 3 | 2 | 2 | 14 | 9507184a |
| solo | 3 | 2 | 3 | 2 | 2 | 12 | 4533c9ba |

---

## Notes

- **RH-MH-001** (pviz bundle tool failure) is confirmed for this session: python3 failed (exit 49), node.js failed (buffer overflow). PowerShell bundle queries partially succeeded. D4 scored against what was achieved given the constraint, not against an expected bundle-efficient baseline.
- The solo condition achieved D3=3 despite D1=3 and D2=2, consistent with the solo credit rule: declining to confirm behavioral details is correct calibration for a bundle-only session on a behavioral_semantic task.
- The raw condition achieved a perfect score (15/15), making this task a strong demonstration of what source-grounded investigation can accomplish.
- The solo's 67 Bash calls for bundle exploration is the highest tool-call count in this session set; the overhead is explained by the need to reconstruct architecture from structured metadata rather than reading source directly.
