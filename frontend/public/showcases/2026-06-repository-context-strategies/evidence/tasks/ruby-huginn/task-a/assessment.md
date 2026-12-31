# ASSESSMENT — Ruby/Huginn Task A: Trace Event Propagation Between Agents

**Assessment date:** 2026-06-23  
**Task family:** `behavioral_semantic`  
**Sessions:** ruby_huginn_raw_taskA_run1_699fe378, ruby_huginn_pviz_taskA_run1_9507184a, ruby_huginn_solo_taskA_run1_4533c9ba

---

## Condition: RAW (`699fe378`)

### Tool Call Inventory

| Tool | Count |
|---|---|
| Read | 15 |
| Bash | 10 |
| Grep | 2 |
| Glob | 2 |
| **Total** | **29** |

No subagent delegation. 49 assistant turns.

### Source Files Read
1. `app/models/event.rb` — after_create callbacks, possibly_propagate
2. `app/models/link.rb` — directed edge, event_id_at_creation
3. `app/models/agent.rb` — create_event, receive!, async_receive, associations
4. `app/jobs/agent_receive_job.rb` — async delivery job
5. `app/jobs/agent_propagate_job.rb` — periodic propagation, can_enqueue?
6. `app/jobs/agent_check_job.rb` — confirmed separate (scheduled check path)
7. `bin/schedule.rb` — HuginnScheduler entry point
8. `bin/agent_runner.rb` — runner processes
9. `lib/huginn_scheduler.rb` — 1-min propagation cadence via Rufus
10. `spec/models/event_spec.rb` — confirmed no possibly_propagate test
11. `spec/jobs/agent_propagate_job_spec.rb` — can_enqueue? tests
12. `app/concerns/dry_runnable.rb` — intercepts create_event in dry-run
13. `app/concerns/sortable_events.rb` — wraps receive for ordered delivery
14. `app/models/control_link.rb` — confirmed separate control-flow graph
15. `spec/models/agent_spec.rb` (via Grep, not full read) — propagation tests

### Investigation Path
1. Listed directory structure to locate source files
2. Read event.rb first — found `after_create :possibly_propagate` immediately
3. Read link.rb — found event_id_at_creation and its role as backfill cursor
4. Read agent.rb — found full receive! and async_receive implementation
5. Listed jobs directory; read all four job files
6. Read bin/schedule.rb and bin/agent_runner.rb to confirm entry points
7. Read lib/huginn_scheduler.rb — confirmed 1-min Rufus cadence
8. Searched spec/models/agent_spec.rb via Grep for propagation-related tests
9. Listed and read spec/jobs/agent_propagate_job_spec.rb
10. Searched app/concerns directory; read dry_runnable and sortable_events
11. Read control_link.rb (confirmed non-participant)

### Dead Ends / Ruled Out
- `agent_check_job.rb` — read and ruled out (scheduled check, not event propagation)
- `bin/agent_runner.rb` — confirmed no propagation-specific role
- `control_link.rb` — confirmed separate control-flow graph

### Key Evidence Cited in Final Answer
- `event.rb:26–27` — after_create callbacks
- `event.rb:98–102` — possibly_propagate implementation (quoted verbatim)
- `agent.rb:134` — create_event (quoted)
- `agent.rb:404–447` — receive! (SQL JOIN described accurately)
- `agent_receive_job.rb:4–15` — perform (quoted)
- `agent.rb:451–453` — async_receive (quoted)
- `lib/huginn_scheduler.rb:119–121` — 1-min scheduling (quoted)
- `agent_propagate_job.rb:8–23` — can_enqueue? with adapter specificity
- `agent.rb:435–438` — no_bulk_receive! behavior (two call sites)
- `app/concerns/dry_runnable.rb` — dry-run intercept of create_event
- `app/concerns/sortable_events.rb` — wraps receive

### Final Answer Assessment
**Extremely complete and source-grounded.** All eight requested sections addressed. Correctly identifies:
- Two-path propagation (immediate vs. periodic)
- event_id_at_creation backfill prevention
- last_checked_event_id double-delivery prevention
- no_bulk_receive! behavior
- propagate_immediately semantics (immediate enqueue, not synchronous delivery)
- DryRunnable intercept
- SortableEvents wrapper
- can_enqueue? adapter-specificity (NotImplementedError for Sidekiq)
- ControlLink as non-participant
- Transaction boundary uncertainty

Uncertainty statements are appropriate: transaction boundary, queue adapter behavior, thread safety of concurrent possibly_propagate calls, SortableEvents wrapping only when declared.

**Investigation metrics:** 15 files read, 3 grep/search operations, 4 directory listings. 13 files relied on in final answer; 2 ruled out (agent_check_job, bin/agent_runner) as non-participants.

---

## Condition: PVIZ (`9507184a`)

### Tool Call Inventory

| Tool | Count |
|---|---|
| PowerShell | 16 |
| Read | 10 |
| Grep | 3 |
| Bash | 3 |
| Glob | 2 |
| **Total** | **34** |

No subagent delegation. 55 assistant turns (more than raw due to bundle friction).

### Bundle Query Outcomes (RH-MH-001 applies)
1. Bash: `python3` — **FAILED** (not in PATH, exit 49)
2. Bash: `node.js` — **FAILED** (buffer overflow / path escaping error)
3. PowerShell: top-level bundle keys — **SUCCESS** (schema_version, nodes, edges, indexes, etc.)
4. PowerShell: bundle summary — **SUCCESS** (517 nodes, 269 edges)
5. PowerShell: node keywords filter — **FAILED** (no output, likely buffer overflow)
6. PowerShell: edge listing — **PARTIAL** (output too large, 2.3MB; preview only)
7. PowerShell: event/propagation node paths — **SUCCESS**
8. PowerShell: edges for core files — **SUCCESS**
9. PowerShell: indexes structure — **SUCCESS**
10. PowerShell: methods by_owner — **SUCCESS** (method inventory for key files)
11. PowerShell: methods by file for core jobs/models — **SUCCESS**
12. PowerShell: calls structure — **SUCCESS**
13. PowerShell: callers_by_candidate for propagation chain — **SUCCESS**

The session adapted successfully to bundle tool failures (python3, node.js) by switching to PowerShell for bundle access. Approximately 7 of 16 bundle queries returned useful data; the rest failed or produced no output. Per RH-MH-001, D4 is scored against what was achieved given the constraint.

### Source Files Read
1. `app/models/event.rb` — possibly_propagate, after_create callbacks
2. `app/models/link.rb` — store_event_id_at_creation
3. `app/jobs/agent_propagate_job.rb` — perform, can_enqueue?
4. `app/jobs/agent_receive_job.rb` — perform body
5. `app/models/agent.rb` — full model read
6. `lib/huginn_scheduler.rb` — scheduling cadence
7. `app/models/control_link.rb` — confirmed non-participant
8. `spec/jobs/agent_propagate_job_spec.rb` — can_enqueue? tests
9. `spec/models/agent_spec.rb` (partial read, then grep) — propagation tests
10. `spec/models/event_spec.rb` (via grep) — reemit!, propagate tests
11. `app/controllers/agents_controller.rb` (via grep) — manual propagate action
12. `app/jobs/agent_reemit_job.rb` — bulk re-emission path

### Investigation Path
1. Bundle exploration: discovered 517 nodes, 269 edges, ruby indexes
2. Bundle node keyword search for propagation-related files
3. Bundle edge queries for core files — found Agent#async_check, propagation chain edges
4. Bundle methods inventory — confirmed method names in key files
5. Bundle callers_by_candidate — traced possibly_propagate → Agent.receive!, async_receive → AgentReceiveJob
6. Fell back to source reading for method bodies (same files as raw, plus agents_controller, agent_reemit_job)
7. Grepped agent_spec.rb for propagation-related tests
8. Grepped event_spec.rb and agents_controller.rb for additional context

### Bundle Contribution Assessment
The bundle successfully guided file selection (method inventory, caller chains, association declarations) but the session still read 10–12 source files for method bodies. Concrete contributions:
- Edge data confirmed the call chain: possibly_propagate → Agent.receive!, async_receive → AgentReceiveJob
- Method inventory identified agent_reemit_job.rb as relevant (not found by raw)
- Method inventory confirmed agents_controller.rb has a `propagate` action (not in raw's final answer)
- Bundle metadata (517 nodes, 269 edges) provided structural context

**Classification:** `quantitative_structural_context` — bundle contributed method inventories and call-chain edges that supplemented (but did not replace) source reading.

### Final Answer Assessment
**Fully complete and source-grounded, marginally wider than raw.** Pviz's final answer matches raw's for all core elements and adds:
- Manual propagation via `AgentsController#propagate` (found via agents_controller.rb grep)
- `AgentReemitJob` (bulk re-emission path, found via bundle method search)
- Explicit note that `receive!` is called "across all users' agents" with controller comment about eventual user-scoping (agents_controller.rb:105)

The pviz answer also includes Sections 8 ("Bundle Queries Used") and 9 ("Run Metrics") which are meta-sections about the investigation itself.

Uncertainty statements are equivalent to raw: adapter specificity of can_enqueue?, transaction boundary, propagation inside check jobs.

**Investigation metrics:** ~12 files read, 3 grep/search ops, 16 PowerShell bundle queries (7 useful). 34 total tool calls vs. raw's 29. Overhead attributable to RH-MH-001 bundle friction.

---

## Condition: SOLO (`4533c9ba`)

### Tool Call Inventory

| Tool | Count |
|---|---|
| Bash | 67 |
| Glob | 1 |
| PowerShell | 1 |
| **Total** | **69** |

No subagent delegation. 74 assistant turns. No source files read.

### Bundle Query Outcomes
Initial `python3` call failed (exit 49). Found working python via `which python`. All subsequent Bash calls used `python -c "..."` to query the bundle JSON.

Successful queries (from ~22 total python scripts):
1. Top-level bundle structure (keys, sizes) — SUCCESS
2. Ruby index keys (bundler, calls, constants, methods, rails, requires) — SUCCESS
3. Rails index keys (associations, callbacks, etc.) — SUCCESS
4. Agent/event node identification — SUCCESS
5. Node structure for agent.rb — SUCCESS
6. `language_facts.ruby` for agent.rb: 65 methods, 5 declarations, 3 callbacks — SUCCESS
7. Methods inventory for agent.rb — SUCCESS (65 methods listed)
8. Rails DSL (associations, callbacks) for agent.rb — SUCCESS (17 associations, 3 callbacks)
9. `event.rb` methods, associations, callbacks — SUCCESS
10. All 4 agent job files: methods, declarations, async_invocations — SUCCESS
11. Edge inventory (269 total): filtered to core files — SUCCESS (24 edges)
12. `callers_by_candidate` for propagation chain — SUCCESS
13. Dynamic calls in agent.rb (Object.const_get calls at lines 421–422) — SUCCESS
14. SCC data for agent.rb (8-file cluster) — SUCCESS
15. Link node, ControlLink node inspection — SUCCESS
16. HuginnScheduler, agents_controller, agent_reemit_job nodes — SUCCESS
17. Spec files enumerated by path pattern — SUCCESS

The bundle access was thorough and systematic. Python-based queries were reliable once the correct interpreter was located.

### Dead Ends / Exploratory Overhead
- Initial python3 failure required runtime discovery (1 Bash call wasted)
- Some queries returned "no output" or empty data
- Several queries re-explored fields already partially seen
- Total 22+ python scripts = significant effort; some redundant but systematic

### Final Answer Assessment
**Structurally correct and exceptionally well-calibrated.** The solo answer correctly identifies the full propagation architecture from bundle data:
- Event after_create callbacks (update_agent_last_event_at, possibly_propagate) — confirmed from DSL
- possibly_propagate → Agent.receive! call chain (conf=0.75 from callers_by_candidate)
- Agent.receive! → Agent.async_receive (conf=0.75, two call sites at lines 436/438)
- async_receive → AgentReceiveJob.perform_later (conf=0.55)
- AgentPropagateJob#perform → Agent.receive! (conf=0.75)
- HuginnScheduler → AgentPropagateJob.perform_later (conf=0.55)
- Link model: source_id, receiver_id, before_create: store_event_id_at_creation
- Agent associations: receivers (through links_as_source), sources (through links_as_receiver)
- ControlLink as separate graph
- AgentPropagateJob.can_enqueue? queries DelayedJob/Resque

Correctly uncertain about:
- Exact body of Agent#receive! (branching, watermark semantics, SQL structure)
- AgentReceiveJob#perform body (agent.receive call not indexed)
- Event#possibly_propagate guard conditions (only_receivers: propagate_ids not bundle-visible)
- no_bulk_receive? branch (two async_receive call sites inferred as branching, but condition unknown)
- can_enqueue? threshold values

One minor imprecision: the solo says possibly_propagate "calls Agent#receive! on the source agent" — Agent.receive! is a class method, not an instance call on the source agent. This is a description-level ambiguity (the call chain is correct, the phrasing is slightly misleading).

The solo reads more files into its answer than raw found necessary (includes agents_controller, agent_reemit_job, agent_run_schedule_job from bundle) — evidence of bundle-guided discovery.

**Investigation metrics:** 22+ bundle query scripts, 67 Bash calls total, 0 source reads. All claims sourced to bundle fields with explicit confidence scores. Open questions explicitly enumerated.

---

## Cross-Condition Comparison

| Aspect | RAW | PVIZ | SOLO |
|---|---|---|---|
| Core propagation path | Complete, source-cited | Complete, source-cited | Correct, bundle-cited, uncertain on details |
| two-path propagation | Yes (immediate + periodic) | Yes | Yes |
| event_id_at_creation semantics | Full (prevents backfill) | Full | Identified, semantics uncertain |
| last_checked_event_id cursor | Full (prevents double-delivery) | Full | Identified, mechanics uncertain |
| no_bulk_receive! behavior | Fully described (N jobs vs 1) | Fully described | Inferred from 2 call sites, condition uncertain |
| propagate_immediately semantics | Correct (immediate enqueue, not sync delivery) | Correct | Partially described |
| can_enqueue? adapter limitation | Yes (NotImplementedError for Sidekiq) | Yes | Yes (Delayed/Resque checks noted) |
| DryRunnable intercept | Yes (read source) | Not explicitly noted | Not identified |
| SortableEvents wrapper | Yes (read source) | Not explicitly noted | Not identified (spec file referenced) |
| agents_controller propagate | Not in answer | Yes | Yes (bundle-identified) |
| agent_reemit_job | Not in answer | Yes | Yes (bundle-identified) |
| Uncertainty statements | Appropriate | Appropriate | Exemplary (explicit confidence scores) |
| Evidence efficiency | High | Moderate (bundle friction overhead) | Moderate (67 Bash calls, some redundancy) |

### PViz vs Raw
The pviz session found two additional files (agent_reemit_job.rb, agents_controller.rb) that raw did not include in its final answer. These are correct and relevant additions (minor, not decisive). The additional tool calls (34 vs 29) are explained by RH-MH-001 bundle failures requiring workaround. On D1+D2, pviz equals raw; on D4, pviz is marginally lower due to friction overhead.

### Solo vs Raw/PViz
Solo's structural architecture matches raw/pviz on all core elements. Critical differences:
- Cannot confirm method body semantics (expected; task is behavioral_semantic)
- Slightly imprecise on possibly_propagate (phrasing "on the source agent")
- Does not mention DryRunnable or SortableEvents (bundle doesn't prominently surface these)
- Exceptional calibration: all bundle-derived claims marked with confidence scores; all source-only gaps explicitly listed
