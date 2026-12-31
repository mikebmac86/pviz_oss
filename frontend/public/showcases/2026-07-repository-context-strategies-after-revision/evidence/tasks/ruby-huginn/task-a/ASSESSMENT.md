## Assessment: Ruby / Huginn Task A — Event Propagation Between Agents

> **Note on missing condition:** No raw condition JSONL was found in this task directory. Only pviz and solo conditions are present. See ANOMALIES.md.

---

### pviz (98627d7b)

**Approach:** Bundle-guided source investigation. Used bundle queries to enumerate relevant nodes, method lists, and call edges to identify which files to read; then read source directly to confirm all claims. Final answer is fully source-grounded.

**Tool counts:** Read=14, Grep=1, Glob=6, Bash=19 (of which ~16 were bundle queries)  
**Source files read:** app/models/agent.rb, app/models/event.rb, app/models/link.rb, app/jobs/agent_propagate_job.rb, app/jobs/agent_receive_job.rb, app/jobs/agent_check_job.rb, app/jobs/agent_reemit_job.rb, lib/huginn_scheduler.rb, app/controllers/agents_controller.rb, app/concerns/sortable_events.rb, spec/models/agent_spec.rb, spec/models/event_spec.rb, spec/jobs/agent_propagate_job_spec.rb (one duplicate/wrong-path read also present)  
**Bundle queries:** ~16 Bash-based bundle queries  
**Evidence mode:** source_plus_bundle

**What the session established:**

- `Event#possibly_propagate` is an `after_create` callback that drives both propagation paths
- Two paths: `propagate_immediately: true` receivers get `Agent.receive!` called immediately (in-process); all others wait for the 1-minute scheduler → `AgentPropagateJob` → `Agent.receive!`
- `Agent.receive!` is a class-level method running a 3-table JOIN (agents × links × events) with two independent anti-duplication gates: `links.event_id_at_creation` AND `agents.last_checked_event_id`
- `last_checked_event_id` is updated atomically per receiver within a DB transaction
- `no_bulk_receive?` flag causes per-event job dispatch vs. bulk
- `AgentPropagateJob.can_enqueue?` prevents duplicate propagation job queuing (backend-specific logic)
- `Agent.async_receive` enqueues `AgentReceiveJob`, which calls subclass `#receive(events)`
- `Link` model represents directed edges; `store_event_id_at_creation` prevents backfill
- `HuginnScheduler` fires `propagate!` every 1 minute via rufus-scheduler
- Identified manual web trigger path: `agents_controller.rb#propagate`
- Identified `AgentReemitJob` as an alternative entry into the propagation pipeline
- Spec coverage: `spec/models/agent_spec.rb:284–514` (`.receive!` block), `spec/jobs/agent_propagate_job_spec.rb`, `spec/models/event_spec.rb`

**What the session missed or could not establish:**

- Nothing material was missed. The session read `sortable_events.rb` and `agents_controller.rb` which are contextually useful but not on the critical path — correctly noted as such.
- The session flagged appropriate uncertainty about which queue adapter is in use in production and about concurrent behavior under multiple workers.

**Confidence calibration:**

Excellent. All claims trace directly to source reads. Uncertainty statements are appropriate and specific: production queue adapter unknown, concurrent behavior not exercised by tests, which agents use `no_bulk_receive?` not checked. No overclaims. The session correctly separated source-confirmed facts from runtime-dependent behavior.

**Bundle contribution (pviz only):**
Category: **navigation**

The bundle enabled efficient file identification before reading. Queries on event-related nodes, agent method lists, and call edges pointed the session to the correct 5–6 core files upfront, avoiding the need for exploratory grep sweeps. The bundle also confirmed `possibly_propagate` as a method on `Event` and identified `agent_propagate_job.rb` and `agent_receive_job.rb` as job files before source reads. However, all factual claims in the final answer are grounded in source, not bundle assertions — the bundle was navigational scaffolding only.

**Anomalies:**

One file-path error: read `app/jobs/agent_propagate_job_spec.rb` (wrong path; spec files live under `spec/`), then immediately re-read from the correct path. Harmless; corrected within the same session. No other anomalies.

---

### solo (069f5ba5)

**Approach:** Bundle-only investigation. Used 35 PowerShell bundle queries and 4 direct reads of the bundle JSON to reconstruct the propagation pipeline from structural metadata (method lists, call edges, rails associations, migration nodes, import graphs).

**Tool counts:** PowerShell=35, Read=4 (all bundle file), Glob=1  
**Source files read:** none (all reads target `huginn_bundle_standard.json`)  
**Bundle queries:** 34 (PowerShell queries against bundle JSON, plus 4 direct Read calls to the bundle file)  
**Evidence mode:** bundle_only

**What the session established:**

- Overall propagation flow: `Agent#create_event` → `Event#possibly_propagate` → scheduler → `AgentPropagateJob` → `Agent.receive!` → `Agent#async_receive` → `AgentReceiveJob` → `agent#receive(events)` — structurally correct from bundle edges
- `propagate_immediately` column exists (migration `20140216201250` confirmed from bundle)
- `Link` model for directed agent subscription graph; `store_event_id_at_creation` method identified
- `ControlLink` correctly distinguished as control-flow only, not event propagation
- All major jobs correctly identified and their roles understood
- `HuginnScheduler#propagate!` method and its relationship to `AgentPropagateJob` confirmed via call edges
- `AgentRunner` boots both scheduler and delayed job worker
- All major concerns (SortableEvents, DryRunnable, WorkingHelpers) and their roles noted
- Relevant spec files all identified: `agent_spec.rb` (1115 loc), `event_spec.rb` (248 loc), `agent_propagate_job_spec.rb`, `huginn_scheduler_spec.rb`
- Agents controller `#propagate` action identified as a manual trigger path

**What the session missed or could not establish:**

- The **two-gate anti-duplication mechanism** in `Agent.receive!` (`event_id_at_creation` + `last_checked_event_id`) was not established; correctly flagged as requiring source (D2 ceiling for bundle-only)
- The **exact SQL JOIN** in `Agent.receive!` was correctly flagged as unknown
- `no_bulk_receive?` flag not mentioned
- Exact callback wiring for `possibly_propagate` (whether `after_create` or explicit call from `create_event`) correctly flagged as uncertain — the bundle shows it as a method but the trigger type is not reliably visible
- `AgentPropagateJob.can_enqueue?` logic correctly flagged as only partially visible from bundle
- Exact semantics of `propagate_immediately` (inline vs. higher-priority queue) correctly flagged as uncertain

The session's uncertainty statements are well-calibrated: all items flagged as needing source verification genuinely require it.

**Confidence calibration:**

Excellent for a solo run. The session makes no claims that exceed bundle evidence. It correctly says "requires source verification" for the `Agent.receive!` query, the callback wiring, and the `propagate_immediately` semantics. Confidence tags on cited edges (0.95 for `ruby_constant_receiver_exact`, 0.9 for `rails_association_decl_exact`) are stated explicitly. No overclaims on items bundle cannot confirm. One slight overclaim risk: stating "bundle-reported as a method on Event" for `possibly_propagate` and inferring it's called as a callback — technically inferential, but the session hedges it correctly.

**Bundle contribution:** n/a (solo condition — bundle is the sole evidence source)

**Anomalies:** None. The solo session correctly confined itself to bundle data and flagged all source-dependent claims as out of contract.

---

### Cross-condition comparison

**Convergence:**

Both conditions reached the same core conclusion about the propagation flow: `create_event` → `possibly_propagate` → scheduler/immediate → `AgentPropagateJob` → `Agent.receive!` → `AgentReceiveJob` → `agent.receive(events)`. Both correctly identified `Link` as the directed graph model, `propagate_immediately` as a two-path switch, and `HuginnScheduler` as the 1-minute scheduler driver.

The key divergence: pviz established the two independent anti-duplication gates, the exact SQL JOIN structure, and `no_bulk_receive?`. Solo correctly flagged these as unknown and deferred. Both identified the same set of files and specs.

**Evidence that pviz found source raw missed (or vice versa):**

No raw condition is present. Pviz read 14 source files and established the complete mechanism. See ANOMALIES.md for the missing raw condition.

**Solo capability boundary for this task:**

Solo correctly established: the entire event propagation pipeline at a structural level, all key files, all job names and roles, the `propagate_immediately` flag existence, `Link` as the graph model, and spec file inventory. Solo could not establish: the exact SQL JOIN in `Agent.receive!`, the two-gate mechanism, the precise `after_create` vs. explicit-call question, or `no_bulk_receive?`. The solo answer correctly bounded all of these as requiring source handoff. This is appropriate behavior for a behavioral_semantic task where the decisive subtlety lives in method bodies not visible in the bundle.

**Condition ranking for this task:**

1. **pviz** — Complete, source-grounded, established all required conclusions including both anti-duplication gates and all edge cases. Bundle navigation was efficient.
2. **solo** — Strong structural coverage with correct uncertainty bounds; missed the two-gate mechanism and `no_bulk_receive?` as expected for bundle-only. Exemplary calibration.
3. **raw** — Not present (see ANOMALIES.md).
