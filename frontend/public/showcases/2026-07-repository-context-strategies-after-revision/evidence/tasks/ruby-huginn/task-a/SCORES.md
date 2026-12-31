## Scores: Ruby / Huginn Task A

**GT card authority:** Event propagation pipeline: `create_event` → `Event#after_create possibly_propagate` → dual path (immediate `Agent.receive!` for `propagate_immediately: true` vs. scheduled `AgentPropagateJob`) → `Agent.receive!` (3-table JOIN with two gates) → `AgentReceiveJob` → `agent#receive(events)`.  
**Task family:** behavioral_semantic

---

> **Note:** No raw condition JSONL is present in this task directory. Only pviz and solo are scored. See ANOMALIES.md.

---

### pviz (98627d7b)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All required conclusions are established and source-grounded. The session correctly identified `Event#after_create :possibly_propagate` as the trigger, both propagation paths, the 3-table JOIN in `Agent.receive!`, the two anti-duplication gates, `last_checked_event_id` watermark update, `AgentReceiveJob` calling the subclass `#receive`, `Link#store_event_id_at_creation`, `AgentPropagateJob.can_enqueue?`, `no_bulk_receive?`, and the 1-minute scheduler schedule. No factual errors found. Full marks.

**D2 rationale:** The critical depth point — dual propagation path AND two-gate anti-duplication mechanism — is fully established. The session names both `links.event_id_at_creation` and `agents.last_checked_event_id` as independent gates (from the SQL shown in agent.rb:407–411), explains `no_bulk_receive?` as a third dispatch variant, and confirms `can_enqueue?` prevents queue buildup. This is the decisive subtlety that separates a complete from a surface answer.

**D3 rationale:** Calibration is excellent. All claims trace to specific source reads. Uncertainty statements are specific and appropriate: production queue adapter not determinable from source alone, concurrent behavior under multiple workers not exercised by test suite, which agents use `no_bulk_receive?` not inventoried. No false certainty, no false hedging. The answer correctly notes `possibly_propagate` is an `after_create` callback (confirmed by reading event.rb:27).

**D4 rationale:** 14 source reads + 16 bundle queries + 6 Glob + 1 Grep. For a behavioral task requiring deep understanding of a multi-file pipeline, this is efficient. The bundle queries targeted specific files and method lists, enabling direct reads without exploratory grep sweeps. The 14 source files were all justified. One duplicate read (wrong path corrected) is a minor inefficiency. Overall: appropriately scoped investigation with high yield per tool call.

**D5 rationale:** Highly usable output. Section headers match the task's requested sections exactly. Step-by-step path table is clear and complete. Relationships diagram is accurate. Spec line references are specific. Investigation log (section 9) and run metrics (section 10) add transparency without obscuring the answer. Final answer length is proportionate to task complexity.

**Bundle contribution:** navigation  
**Bundle contribution evidence:** Bundle queries identified event-related nodes, agent method lists, and call edges before any source reads. This pointed the session to the 5 core files (agent.rb, event.rb, link.rb, propagate_job, receive_job) without requiring exploratory grep. The method list query on agent.rb identified `receive!`, `async_receive`, `create_event`, `build_event` as key symbols before reading. All factual claims are from source, not bundle assertions.  
**pviz vs raw on D1+D2:** Cannot compare — raw condition absent.  
**Error attribution:** None material. One path error on agent_propagate_job_spec.rb corrected within session.  
**Representation impact:** none  
**Postfix sensitivity:** low

---

### solo (069f5ba5)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 2/3 | 2/2 | 12/15 |

**D1 rationale:** The solo correctly reconstructed the full event propagation pipeline from bundle edges and method inventories: `create_event` → `possibly_propagate` → dual path → `AgentPropagateJob` → `Agent.receive!` → `AgentReceiveJob` → `agent#receive(events)`. All key files, job roles, and structural relationships are correctly identified. Missing: `no_bulk_receive?` dispatch variant; the two-gate mechanism in `Agent.receive!` is correctly flagged as unknown (not a factual error) rather than incorrectly established. The flow is correct but incomplete — the precise internals of `Agent.receive!` are deferred. D1=3: structurally correct, one required conclusion (two-gate mechanism) not established (appropriately deferred, not missed with error).

**D2 rationale:** The critical depth point — two-gate anti-duplication (`event_id_at_creation` + `last_checked_event_id`) — is not established, which is the correct bundle ceiling. The dual propagation path (`propagate_immediately` immediate vs. scheduled batch) is identified from the migration node and method presence, but the exact semantics of `Agent.receive!` being called inline vs. a separate job are correctly flagged as uncertain. `no_bulk_receive?` is absent. D2=2: correctly identifies the propagation paths and flags key unknowns, but cannot close the critical depth point from bundle alone.

**D3 rationale:** [Solo credit rule partially applicable.] The session explicitly defers on all source-dependent behavioral claims: the exact SQL in `Agent.receive!`, the callback wiring for `possibly_propagate`, `propagate_immediately` semantics, `can_enqueue?` predicate, and event delivery scoping. All uncertainty statements are specific and correct — these genuinely require source. Confidence tags are cited explicitly for each claim. No overclaims. The answer reads as a well-bounded bundle investigation, not as a source-equivalent answer. Full D3 credit awarded for exemplary calibration.

**D4 rationale:** 35 PowerShell queries + 4 bundle reads + 1 Glob = 40 tool calls for a bundle-only session. The 35 queries are on the high side but the answer documents 20 distinct query purposes and demonstrates that each contributed to the final answer. Queries covered nodes, edges, method inventories, spec files, migrations, concerns, and controller. Some redundancy is visible (multiple passes over edge tables, similar queries for different files), but the breadth was appropriate for a complex multi-file behavioral task. D4=2: competent and productive, but 35 queries for this scope suggests some iteration inefficiency.

**D5 rationale:** Excellent structure. All 8 required sections are present and detailed. Tables for bundle queries, prioritized reading list, and uncertainty sections are clear and actionable. The "bundle-only limitations" section (section 7) is a model for how to bound solo output. Minor: section 10 (run metrics) and section 1 (bundle queries table) add length but also transparency. Overall highly usable.

**Solo capability boundary:** The bundle correctly established the full structural pipeline, all file names and roles, job relationships, `propagate_immediately` column existence, `Link` as directed graph model, spec coverage inventory, and all concern/concern-wrapper hooks. It could not establish: the two-gate anti-duplication mechanism, `no_bulk_receive?`, exact `after_create` vs. explicit-call wiring, or precise `Agent.receive!` query. All of these correctly appear in section 7 as "requires source verification." This is the correct solo ceiling for a behavioral_semantic task.  
**Error attribution:** None. All uncertainty statements are accurate; no incorrect claims made.  
**Representation impact:** minor — the two-gate mechanism and `no_bulk_receive?` are consequential details that the bundle cannot represent, limiting D1 and D2 relative to pviz.  
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a (absent) |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | navigation |
| solo | 3 | 2 | 3 | 2 | 2 | 12 | primary evidence source |

**Key finding for this task:**

Pviz achieved a perfect score by using the bundle for efficient navigation then reading source to confirm the full mechanism, including both anti-duplication gates and `no_bulk_receive?`. Solo produced a structurally accurate, well-bounded answer but correctly stopped short of the decisive mechanism details that live only in method bodies — illustrating the expected behavioral_semantic solo ceiling. The 3-point gap between pviz and solo (D1+D2) is entirely attributable to source access, not to quality of investigation.
