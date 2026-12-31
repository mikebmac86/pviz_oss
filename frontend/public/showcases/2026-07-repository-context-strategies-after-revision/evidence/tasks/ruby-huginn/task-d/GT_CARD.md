## GT Card: Ruby / Huginn Task D

**Task prompt (verbatim condensed):** Blast Radius and Coupling Analysis for `app/models/agent.rb`. Report: (1) which files/classes depend on agent.rb directly and transitively, (2) which methods/constants are called from the most other files, (3) circular dependencies, (4) structural risk indicators (comments, size, coupling), (5) test coverage for the highest-risk methods. Answer must be source-grounded.

**Task family:** structural_native

---

**Core mechanism / structural conclusion:**

`app/models/agent.rb` is the superclass for every concrete Huginn agent. It is 527 LOC (405 SLOC) with 5.3% comment density (vs. repo average ~13.9%), carries 115 inbound dependency edges — making it the #2 most-imported file in the codebase (behind only `spec/rails_helper.rb`) — and 20 outbound edges. It participates in the **largest SCC in the codebase: 12 nodes**. There is no isolation layer; every breaking change to any public API, constant, callback, or concern inclusion ripples across the entire `app/models/agents/` subtree and all infrastructure jobs, controllers, and associated models.

---

**Critical depth point:**

A complete answer must characterize the **12-node SCC topology** (not just note "there is a cycle") and distinguish its three structural legs:
1. **Job loops** (agent.rb → AgentCheckJob → agent.rb; agent.rb → AgentReceiveJob → agent.rb) — soft at runtime due to async serialization by ID, but real as constant-reference cycles at boot
2. **AR bidirectional associations** (agent.rb ↔ event.rb, scenario.rb, user.rb) — standard Rails, but structurally hard to untangle
3. **Include-then-inherit loop** (agent.rb includes LiquidInterpolatable, which calls Agents::KeyValueStoreAgent, which inherits Agent) — the most architecturally risky because it mixes a concern into a concrete subclass for runtime behavior

Also critical: identifying `receive!` (lines ~400–447) as the most **semantically complex** method — 43+ lines of raw SQL with joins across agents/links/events, dynamic `Object.const_get` with rescue NameError — not simply the "most-called" one, since it is only called by agent_propagate_job.rb.

---

**Required conclusions:**

- agent.rb is the #2 most-imported file (115 inbound edges), behind only rails_helper.rb; it is the most-imported production file
- 75+ concrete agent subclasses in `app/models/agents/` all inherit directly from Agent
- Job tier (agent_propagate_job → receive!, agent_check_job → find/check, agent_receive_job → find/receive, agent_run_schedule_job → run_schedule) forms the execution backbone
- 12-node SCC membership: agent.rb, liquid_interpolatable.rb, agent_check_job.rb, agent_receive_job.rb, agent_log.rb, key_value_store_agent.rb, event.rb, scenario.rb, scenario_membership.rb, service.rb, user.rb, user_credential.rb
- Structural risk indicators: 5.3% comment density, 527 LOC, 115 inbound edges, SCC membership
- Primary spec: `spec/models/agent_spec.rb` (1115 LOC) — covers receive!, run_schedule, bulk_check, credential, trigger_web_request, schedule validation, event retention
- Key coverage gaps: Agent::Drop#url, gem_dependency_check, drop_pending_events= setter, propagate_immediately cross-file callback path (lives in event.rb after_create)
- SCHEDULES and EVENT_RETENTION_SCHEDULES are exported constants critical to scheduler and form infrastructure
- `build_for_type` (from AssignableTypes concern) is the agent instantiation gateway; `load_types_in "Agents"` is environment-dependent at boot

---

**Disallowed claims:**

- Claiming agent.rb is the single most-imported file in the codebase (it is #2; rails_helper.rb has more)
- Claiming there are no circular dependencies or that the cycles are benign
- Claiming test coverage is absent for core lifecycle methods (agent_spec.rb at 1115 lines covers them well)
- Claiming receive! is the "most called" method by external files (it has only 1 direct caller; build_for_type and find have more callers by count)

---

**Acceptable evidence by condition:**

- raw: [N/A — no raw JSONL present for this task]
- pviz: Source reads of agent.rb + key job/concern files + agent_spec.rb, combined with bundle queries for structural overview (inbound count, SCC members, ranked dependents); should verify cycle paths and method signatures in source
- solo: Bundle-only queries providing SCC membership, edge counts, method lists, spec file sizes; must explicitly acknowledge inability to verify cycle paths, method implementations, and actual coverage from source

---

**Known representation limits:**

The bundle can identify SCC membership (12 nodes) but cannot provide full cycle path traces through the graph; solo condition cannot confirm which subclasses override which methods, or verify intra-SCC call directionality without source. Bundle-detected call edges (confidence 0.95) are heuristic matches that may include false positives from migrations.

---

**Expected solo ceiling:**

Solo can correctly identify: (1) all 12 SCC members, (2) the 115 inbound / 20 outbound edge counts and structural risk fields, (3) the ranked list of external callers by edge count, (4) the set of exported methods and constants from bundle language_facts, (5) which spec files import agent.rb. Solo cannot verify: cycle path directionality, which methods are actually overridden in subclasses, test coverage quality (only file existence), or the semantics of receive!.

---

**Source authority:**

- `app/models/agent.rb` — 527 LOC; primary subject
- `spec/models/agent_spec.rb` — 1115 LOC; primary test coverage
- `app/jobs/agent_propagate_job.rb` — sole caller of Agent.receive!
- `app/jobs/agent_check_job.rb`, `agent_receive_job.rb` — job cycle legs
- `app/concerns/assignable_types.rb` — defines build_for_type and load_types_in
- `app/concerns/liquid_interpolatable.rb` — include-then-inherit cycle leg
- `app/models/agents/key_value_store_agent.rb` — closes the include-then-inherit cycle
