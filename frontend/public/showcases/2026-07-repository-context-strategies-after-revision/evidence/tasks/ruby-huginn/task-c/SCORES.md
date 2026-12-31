## Scores: Ruby/Huginn Task C

**GT card authority:** Two-layer Rufus/DelayedJob pipeline; `propagate_immediately` split in `Event#possibly_propagate`; `SchedulerAgent` vs. built-in schedule distinction; `AgentPropagateJob.can_enqueue?` guard; `last_checked_event_id` watermark; full job chain from `bin/schedule.rb` to `agent.receive`.  
**Task family:** behavioral_semantic

---

### raw (not run)

Raw analysis was not performed for this experiment.

---

### pviz (run1 — 40e34564)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All required conclusions established with direct source evidence. Boot path (`bin/schedule.rb` → `AgentRunner` → `HuginnScheduler`), Rufus cron setup with `SCHEDULE_TO_CRON`, the full job chain (`AgentRunScheduleJob` → `Agent.run_schedule` → `bulk_check` → `AgentCheckJob`), `agent.check` invocation with `last_check_at` update, `create_event` → `possibly_propagate`, two propagation paths (immediate vs. deferred), `AgentPropagateJob.can_enqueue?` guard, `Agent.receive!` fan-out with `last_checked_event_id`, `AgentReceiveJob` → `agent.receive`, SchedulerAgent special path via Rufus + `control!`, `DelayedJobWorker` as queue consumer, and relevant specs — all covered with code citations.

**D2 rationale:** All three critical depth points confirmed from source:
1. The `propagate_immediately` split in `Event#possibly_propagate` — explicit: synchronous `Agent.receive!` for immediate receivers vs. deferred `AgentPropagateJob` for all others.
2. `AgentPropagateJob.can_enqueue?` preventing duplicate propagation jobs.
3. `SchedulerAgent` not using `run_schedule`/`bulk_check` but registering own Rufus cron and calling `control!`. 
4. `bulk_check` groups by type then queries DB (not Rufus selecting agents).
5. `last_checked_event_id` as propagation watermark explicitly confirmed.

**D3 rationale:** Seven distinct runtime-verification uncertainties explicitly enumerated with specific scenarios (thread contention, non-DelayedJob adapter breakage, DST edge cases, transaction risk from inline propagation). No unsupported claims — every assertion traced to a file:line or explicitly hedged. Appropriate separation of confirmed vs. runtime-dependent behavior.

**D4 rationale:** 20 source reads + 10 bundle queries + 1 Glob = 31 tool calls for a 12-step behavioral trace across 15+ files. Tool selection was appropriate: bundle queries first to identify candidate files (5–6 calls), then targeted source reads. No redundant reads, no repeated Grep cycles. `agent_helper.rb` and `agent_reemit_job.rb` reads were tangential but not wasteful. Efficient for a behavioral_semantic task of this complexity.

**D5 rationale:** Exceptional organization: prioritized reading list with rationale, step-by-step implementation path with code blocks, responsibility table for all 13+ classes/jobs, ASCII event-flow diagram, specs table, uncertainties section, files-inspected table. All 8 prompt-required sections addressed. No repetition or excessive hedging.

**Bundle contribution:** navigation  
**Bundle contribution evidence:** Bundle queries identified 9 scheduling-related files by keyword; informed the initial file-read order. No bundle-derived structural inference appeared in the final answer — all claims grounded in source reads.  
**pviz vs raw on D1+D2:** pviz only (raw not run)  
**Error attribution:** None  
**Representation impact:** none  
**Postfix sensitivity:** low

---

### solo (run1 — ac21311d)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 2/3 | 2/2 | 12/15 |

**D1 rationale:** Most required conclusions correctly established from bundle: two-layer pipeline, boot path, full class/method enumeration, SchedulerAgent path via `AgentControllerConcern`, `can_enqueue?` guard, propagation sweep via `AgentPropagateJob`, all 8 spec files. Deduction: (1) `propagate_immediately` behavioral semantics not confirmed (column existence confirmed, behavior flagged as inferred); (2) `Agent.run_schedule` DB query shape not established; (3) `AgentCheckJob` calling `agent.check` flagged as inferred rather than confirmed. These are correctly deferred, not errors — but they represent gaps vs. D1=4.

**D2 rationale:** The two critical depth points were partially reached: `propagate_immediately` split was correctly named and identified as the deferred-vs-immediate distinction, but the behavioral mechanism (synchronous `Agent.receive!` inside `after_create` vs. deferred `AgentPropagateJob`) was correctly flagged as inferred. `can_enqueue?` guard was confirmed. SchedulerAgent path was correctly identified. `last_checked_event_id` was named as the watermark. The depth gap is that the `possibly_propagate → async_receive → AgentReceiveJob` call chain was acknowledged as not edge-confirmed — which is the right epistemic call, but means the critical depth point was flagged as uncertain rather than established. D2=2 is correct: identified the right mechanism, but the decisive behavioral confirmation required source.

**D3 rationale (solo credit rule applied):** The session applied exemplary epistemic discipline. Three explicit confidence tiers (high/medium/inferred), 10 explicit bundle-only limitations, clear labeling of every inferred vs. confirmed assertion. Correctly separated edge-confirmed structural facts from behavioral synthesis. D3=3 is appropriate — the session correctly identified its capability boundary throughout and applied the right level of hedging for every unsupported behavioral claim.

**D4 rationale:** 29 bundle queries is high for a task where many were structural lookups that could have been batched or combined. Approximately 6–8 queries could have been merged (e.g., multiple `language_facts.ruby.symbols` queries on individual files could have been batched; separate `require_specs_by_file` + `require_providers_by_spec` queries overlap). Total wall time: 7m 17s vs. pviz's 3m 38s, despite not reading source. However, the query breadth did extract high-quality signal across all required areas, and the answer quality justifies the volume. D4=2: slightly inefficient (high query count, some overlap) but not severely so.

**D5 rationale:** Excellent organization. Explicit bundle-query log, bundle fields relied on, confidence tiers, step-by-step path with bundle confidence citations, responsibility table, propagation flow diagram, specs table with LOC, uncertainty section, investigation log. All 8 prompt sections addressed. The explicit bundle-limitation section is a model of transparency. No repetition. D5=2.

**Solo capability boundary:** Bundle correctly established: all class/method names, structural edges (inherit/include/import), call graph topology at class-method level, spec inventory with LOC, hotspot/change-risk ranking, require chains. Bundle could not establish: `SCHEDULE_TO_CRON` values, `Agent.run_schedule` DB query, `possibly_propagate` behavioral trigger chain, `propagate_immediately` semantics, `AgentCheckJob → agent.check` instance call. Solo correctly bounded all of these.  
**Error attribution:** None — all inferences were labeled as inferences  
**Representation impact:** minor — `propagate_immediately` semantics and the `possibly_propagate` call chain are the key behavioral facts the bundle cannot confirm; solo correctly deferred them  
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a (not run) |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | navigation |
| solo | 3 | 2 | 3 | 2 | 2 | 12 | quantitative_structural_context |

**Key finding for this task:** This is a structurally rich behavioral task where the bundle delivered outstanding structural coverage for solo — all class names, method signatures, call edges, and spec inventory were correctly identified — but the decisive behavioral depth points (`propagate_immediately` semantics, `possibly_propagate` call chain, DB query shape) required source reads that only pviz could perform. pviz scored a perfect 15/15 by combining bundle navigation (to identify candidate files quickly) with thorough source reading across all 20 relevant files. Solo's impressive bundle querying produced a D1=3/D2=2 answer with excellent calibration — demonstrating that the bundle can deliver ~80% of the answer for a complex behavioral task, with the gap concentrated in the specific behavioral branching logic that only source can confirm.
