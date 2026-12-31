## Assessment: Ruby / Huginn Task D

**Note:** Only two conditions are present for this task — `pviz` and `solo`. No raw JSONL exists. Scoring is limited to those two conditions.

---

### pviz (9cb9fa07)

**Approach:** Began with bundle queries to orient the structural landscape (inbound edges, SCC membership, method lists, call-edge ranking), then read source files to verify cycle paths, method implementations, and test coverage details. Hybrid evidence mode with source reads driving the final conclusions.

**Tool counts:** Read=16 (agent_spec.rb read 5 times in sections), Bash=20, Glob=3

**Source files read:**
- `app/models/agent.rb` (primary subject)
- `spec/models/agent_spec.rb` (5 separate reads across the 1115-line file)
- `app/jobs/agent_propagate_job.rb`
- `app/jobs/agent_check_job.rb`
- `app/jobs/agent_receive_job.rb`
- `app/jobs/agent_run_schedule_job.rb`
- `app/controllers/agents_controller.rb`
- `app/concerns/agent_controller_concern.rb`
- `app/concerns/assignable_types.rb`
- `app/importers/scenario_import.rb`
- `lib/huginn_scheduler.rb`
- `lib/agents_exporter.rb`

**Bundle queries:** 20 (all Bash calls were node/js-powered bundle queries against `huginn_bundle_standard.json`)

**Evidence mode:** source_plus_bundle

---

**What the session established:**

1. **Coupling profile**: agent.rb is #2 most-imported file (115 inbound edges); every agent subclass inherits directly. Correctly identified Tier 1 (75 production subclasses), Tier 2 (job files), Tier 3 (controllers/concerns), Tier 4 (AR model associations), and Tier 5 (scheduler/helpers).

2. **Most-used methods**: Ranked table with 14 entries distinguishing external class-method callers from universal subclass-API methods. Correctly identified `receive!` as the most **semantically complex** (not most-called) due to its 43-line raw SQL join with `Object.const_get`. Correctly noted `build_for_type`, `find`, and `async_check` have more distinct file-level callers.

3. **Cycle topology**: 12-node SCC identified from bundle, then cycle **path legs verified in source**: (a) job loops (propagate, check, receive jobs → call back to Agent.find), (b) AR bidirectional associations (event.rb, scenario.rb, user.rb ↔ agent.rb), (c) include-then-inherit loop through liquid_interpolatable.rb → KeyValueStoreAgent. Distinguished "soft at runtime" (job loops) from the more architecturally problematic include-then-inherit leg.

4. **Structural risk**: Comment density 5.3% (28/527 lines), 527 LOC, 115 inbound edges, SCC membership, no isolation layer. All risk indicators correctly identified and framed.

5. **Test coverage**: Full read of agent_spec.rb yielded concrete coverage table (14 rows). Correctly identified gaps: Drop#url, gem_dependency_check, propagate_immediately cross-file path (lives in event.rb after_create), drop_pending_events= setter.

6. **Uncertainties**: Well-scoped section with 7 items including STI type column rename risks, load_types_in environment-dependence, Object.const_get silent drop behavior, concern MRO ordering, and job adapter branching.

---

**What the session missed or could not establish:**

- Did not read `app/concerns/liquid_interpolatable.rb` directly to verify the `Agents::KeyValueStoreAgent.merge` call that closes the include-then-inherit cycle leg; relied on bundle edge for this
- Did not note that `working?` is declared as `raise "Implement me in your subclass"` in agent.rb (an abstract method constraint), which is a significant refactor risk not mentioned explicitly
- `agents_exporter.rb` was read but noted as "no direct Agent.* class calls" — correct call, though it does use AR associations; no material gap

These are minor omissions. The answer is essentially complete.

---

**Confidence calibration:**

Excellent. The session explicitly separated bundle-derived structural facts from source-verified behavioral claims. Uncertainty section appropriately flags runtime-only behaviors. No overclaims observed. One minor note: the claim that `receive!` is called by "the propagation system" is directly verified from source (agent_propagate_job.rb). The cycle topology claims are similarly source-verified.

---

**Bundle contribution (pviz only):**

**quantitative_structural_context** — the bundle provided decisive structural orientation:
- Identified 115 inbound edges and SCC membership before any source reads
- Ranked the file as #2 most-imported (enabling immediate risk framing)
- Provided complete SCC membership list (12 nodes) that would otherwise require manual graph traversal
- Call-edge data identified which job files call which class methods, guiding source reads to the right files

The bundle did not replace source reads — it directed them efficiently. Source reads then verified cycle paths, method semantics, and test coverage in detail that bundle alone cannot provide.

---

**Anomalies:**

Initial bundle query attempt used Python3 but failed (tool availability issue); session pivoted to Node.js for all subsequent queries — harness artifact, no impact on result quality. Edge field names required one correction (to/from → src/dst). Agent_spec.rb was read in 5 passes (large file), which inflated Read count but was appropriate for a 1115-line file.

---

### solo (80975c01)

**Approach:** Bundle-only. Read two skill files (pviz-bundle-only-querying.md and investigation-audit-bundleonly.md) as setup, then executed 29 Bash + 2 PowerShell bundle queries against `huginn_bundle_standard.json`. No source file reads.

**Tool counts:** Read=2 (skill files only), Bash=29, PowerShell=2

**Source files read:** None (skill files only)

**Bundle queries:** 31

**Evidence mode:** bundle_only

---

**What the session established:**

1. **Coupling profile**: Correctly identified agent.rb as #2 most-imported (115 inbound edges, risk_score 383.5), 20 outbound edges, 527 LOC / 405 SLOC, 5.3% comment density vs. 13.9% repo average. Framed as "most-imported production file" (correctly distinguishing from rails_helper.rb which is test infrastructure).

2. **Dependents**: Complete breakdown — 86 inherit edges (subclasses), 23 call edges (job files, controllers, scheduler, helpers), 6 rails_association edges (model associations). Named all critical callers with correct method-level detail extracted from bundle edge reason fields. Correctly distinguished migration call edges as historical vs. current-runtime.

3. **Most-used methods**: Ranked table by external call-edge frequency. Correctly noted these are class-method callers only, and that all 86 subclasses depend on every instance method. Included full 57-method declared list from bundle language_facts.

4. **Cycle topology**: Correctly identified 12-node SCC from bundle, listed all 12 members, and described the three structural legs using bundle edge data. Explicitly noted confidence levels (1.0 for inherit/include edges, 0.95 for call edges).

5. **Test coverage**: Correctly identified agent_spec.rb (1115 LOC) as primary, plus job specs, concern specs, and per-agent specs. Correctly flagged gaps in Drop coverage and inability to assess actual branch coverage from bundle data alone.

6. **Uncertainties / bundle limits**: Exceptionally well-scoped. Section 6 lists 7 items with clear "source or runtime verification required" framing. Section 7 ("Bundle-Only Limitations") is explicit about what the bundle cannot represent.

---

**What the session missed or could not establish:**

- Cannot verify cycle path directionality (which specific line in which file closes which cycle leg) — correctly acknowledged
- Cannot confirm which of the 86 subclasses actually override check/receive vs. rely on the stub — correctly acknowledged  
- Method ranking in §3 reflects external-caller edges only, not internal call frequency — correctly acknowledged
- `SCHEDULES` and `EVENT_RETENTION_SCHEDULES` constants: bundle found zero constant-reference edges, so session correctly noted this as a gap rather than overclaiming

These are inherent bundle limitations, not session errors.

---

**Confidence calibration:**

Excellent. The solo session is a model of bundle-only epistemics — it consistently tags claims with their evidence source (`bundle field: X`, `confidence: 0.95`, `heuristic matches, not verified`). Every limitation is explicitly named. No overclaims. The working? method is declared as abstract (raise "Implement me") which solo cannot see from bundle, but the session does not wrongly characterize it. Solo credit rule applies: the session correctly deferred on source-only behavioral claims throughout.

---

**Bundle contribution (solo only — not applicable as pviz comparison):**

Solo used the bundle extensively and correctly. 31 queries covered: summary hotspots, change_risk, cycles data, individual node fields, edge filtering by src/dst, SCC membership, language_facts methods/constants, spec file sizes. No redundant queries observed after initial orientation.

---

**Anomalies:**

None. Clean execution. The 29 Bash queries are all distinct bundle lookups — no retry loops or failed patterns observed in final answer.

---

### Cross-condition comparison

**Convergence:** Both conditions reached the same core conclusions — 115 inbound edges, #2 most-imported, 12-node SCC with the same 12 members, correct identification of job tier/subclass tier/model tier, similar method ranking rationale, same primary spec identification. No material divergence on any factual claim.

**Evidence that pviz found source raw missed (or vice versa):**

This is a pviz-vs-solo comparison (no raw). Pviz found — via source reads — additional verified detail that solo correctly bounded:
1. **receive! semantics**: pviz read the actual 43-line SQL method body (lines 404–447) and verified Object.const_get behavior. Solo reported "complex SQL" from bundle description but could not verify.
2. **Cycle path verification**: pviz confirmed exact line numbers where cycle legs close (e.g., agent.rb line 481 → AgentCheckJob.perform_later). Solo reported bundle-derived SCC membership without path verification.
3. **working? as abstract**: pviz's source read of agent.rb showed `raise "Implement me in your subclass"` — this was not mentioned in either answer explicitly, but pviz would have seen it; solo could not.
4. **assignable_types.rb**: pviz read this to verify what `build_for_type` and `load_types_in` actually do. Solo named them from call edge reason fields but acknowledged it could not see the implementation.

These pviz-exclusive source findings improve D2 but do not change D1 — solo reached the same conclusions.

**Solo capability boundary for this task:**

Solo correctly established all structural facts (edge counts, SCC membership, method lists, spec file sizes, comment density, risk rankings). Solo correctly bounded its uncertainty on: cycle path details, method implementation semantics, actual test coverage quality, and constant-reference behavior. This is textbook solo performance for a structural_native task — the bundle was well-suited.

**Condition ranking for this task:**

1. **pviz** — most complete, source-verified answer with cycle path confirmations, method semantics from source, and concrete test coverage table with line numbers. Efficient (20 bundle + 16 source reads, no wasted calls).
2. **solo** — near-equivalent on D1; weaker only on D2 due to bundle-only evidence. Excellent calibration and bundle utilization. Well-suited task for bundle-only analysis.
3. **raw** — not present (N/A).
