## Assessment: Ruby/Huginn Task C — Trace Scheduled Agent Execution

---

### pviz (run1 — 40e34564)

**Approach:** Bundle-first navigation (Glob + Bash/Node bundle queries to identify scheduling-related files), then deep source reading. Used 10 Bash calls to query `huginn_bundle_standard.json` (bundle structure, folder keys, scheduling file names, node declarations), then pivoted to reading 20 source files.

**Tool counts:** Read=20, Bash=10, Glob=1  
**Source files read:**
- `lib/huginn_scheduler.rb`
- `app/jobs/agent_run_schedule_job.rb`
- `app/jobs/agent_check_job.rb`
- `app/jobs/agent_propagate_job.rb`
- `app/jobs/agent_receive_job.rb`
- `app/models/agent.rb`
- `lib/agent_runner.rb`
- `bin/schedule.rb`
- `app/concerns/long_runnable.rb`
- `app/models/agents/scheduler_agent.rb`
- `app/concerns/agent_controller_concern.rb`
- `app/models/event.rb`
- `spec/lib/huginn_scheduler_spec.rb`
- `spec/jobs/agent_propagate_job_spec.rb`
- `spec/models/agents/scheduler_agent_spec.rb`
- `lib/delayed_job_worker.rb`
- `app/helpers/agent_helper.rb`
- `config/initializers/delayed_job.rb`
- `app/jobs/agent_reemit_job.rb`
- `spec/jobs/agent_reemit_job_spec.rb`

**Bundle queries:** 10 (bundle structure, folder/index inspection, scheduling-keyword file filter)  
**Evidence mode:** source_plus_bundle

**What the session established:**

All required conclusions were established with direct source evidence:

1. **Boot path**: `bin/schedule.rb:4` calls `AgentRunner.new(only: HuginnScheduler).run`; `HuginnScheduler` is a `LongRunnable::Worker`; `AgentRunner` manages it in a thread.
2. **Rufus cron setup**: `HuginnScheduler` initializes `Rufus::Scheduler` and registers cron jobs for each schedule slot via `SCHEDULE_TO_CRON`; plus 24 time-of-day jobs; plus 1-minute propagation and SchedulerAgent refresh sweeps.
3. **Queue path**: Cron fires → `run_schedule(time)` → `AgentRunScheduleJob.perform_later(time)` → `Agent.run_schedule(time)` → `type.constantize.bulk_check(schedule)` (grouped by agent type) → `async_check(agent_id)` → `AgentCheckJob.perform_later(agent_id)`.
4. **Execution**: `AgentCheckJob#perform` finds agent, checks `unavailable?`, calls `agent.check`, sets `last_check_at = Time.now`, saves.
5. **Event creation**: `Agent#create_event` → `build_event` → `event.save!` (assigns `user`, `agent`, `expires_at`).
6. **Propagation split**: `Event#after_create :possibly_propagate` — receivers with `propagate_immediately: true` are propagated synchronously via `Agent.receive!(only_receivers: propagate_ids)`; all others wait for `AgentPropagateJob`.
7. **Deferred propagation**: `AgentPropagateJob` guarded by `can_enqueue?` (avoids queue pile-up); calls `Agent.receive!`; SQL join finds `(receiver_agent_id, event_id)` pairs newer than `last_checked_event_id`; `no_bulk_receive?` determines per-event vs. batch delivery.
8. **AgentReceiveJob**: loads agent + events, calls `agent.receive(events)`.
9. **SchedulerAgent**: registers own Rufus cron entries via `schedule_scheduler_agent`; fires `control!` (from `AgentControllerConcern`) to run/enable/disable/configure other agents.
10. **DelayedJobWorker**: the queue consumer; `config/initializers/delayed_job.rb` sets retry count, max runtime, sleep delay.
11. **Specs**: covered `spec/lib/huginn_scheduler_spec.rb`, `agent_propagate_job_spec.rb`, `scheduler_agent_spec.rb`. Noted absent specs for `AgentCheckJob`, `AgentRunScheduleJob`, `AgentReceiveJob`.

Code excerpts with file:line citations were provided for every key step.

**What the session missed or could not establish:**

Nothing substantive was missed. Minor: `spec/models/agent_spec.rb` was not read (though mentioned as covering `Agents::CannotBeScheduled`); `spec/lib/agent_runner_spec.rb` and `spec/concerns/long_runnable_spec.rb` not read. These are tangential to the core path.

**Confidence calibration:**

Excellent. Seven distinct runtime-verification uncertainties were explicitly flagged:
- `can_enqueue?` behavior for non-DelayedJob adapters
- `with_mutex` thread contention under high load
- SchedulerAgent DB connection management in Rufus thread
- `propagate_immediately` synchronous call within `event.save!` transaction risk
- `no_bulk_receive?` explosion under high event volume
- Second-precision SchedulerAgent DST edge cases
- DST interaction between DelayedJob `run_at` timestamps and Rufus timezone config

No overclaims. Source citations accurate at line level.

**Bundle contribution (pviz):** navigation  
Bundle was used to identify scheduling-related files by keyword (10 Bash/Node queries). The structural file list helped prioritize which files to read. All answer depth came from source reads — the bundle did not contribute any structural inference that appeared in the final answer. Classic navigation use.

**Anomalies:** None.

---

### solo (run1 — ac21311d)

**Approach:** Pure bundle-only. Read only the `pviz-bundle-only-querying.md` skill file, then ran 29 PowerShell/Python scripts querying `huginn_bundle_standard.json` across 9 distinct query strategies: top-level structure, path-keyword search, `language_facts.ruby.symbols` for key files, `indexes.ruby.declaration_owner_by_fq`, edge filtering, `require_specs_by_file`, `summary.hotspots`/`change_risk`, `require_providers_by_spec`, and facts exports/imports.

**Tool counts:** PowerShell=29, Glob=2, Read=1 (skill file)  
**Source files read:** none (source files not available in solo working directory)  
**Bundle queries:** 29  
**Evidence mode:** bundle_only

**What the session established:**

1. **Architecture**: Two-layer pipeline — `HuginnScheduler` (Rufus in-process cron) dispatches to DelayedJob queue, `DelayedJobWorker` drains it. Correctly identified.
2. **Boot path**: `bin/schedule.rb` / `bin/agent_runner.rb` → `AgentRunner` → workers. Correctly identified.
3. **All class/method names**: `HuginnScheduler`, `SCHEDULE_TO_CRON`, `run_schedule`, `bulk_check`, `async_check`, `AgentRunScheduleJob`, `AgentCheckJob`, `AgentPropagateJob`, `AgentReceiveJob`, `possibly_propagate`, `can_enqueue?`, `control!`, `AgentControllerConcern` — all correctly named from bundle `methods_fq` and `declared_types_fq`.
4. **SchedulerAgent path**: correctly identified as registering own Rufus cron via `schedule_scheduler_agent` / `schedule_scheduler_agents`; includes `AgentControllerConcern` for `control!`.
5. **`propagate_immediately` flag**: correctly identified (migration name cited) and noted that the behavioral semantics require source verification.
6. **`can_enqueue?` guard**: correctly identified from bundle.
7. **`last_checked_event_id` watermark**: correctly named (inferred from the fan-out description).
8. **Structural edges**: All import, include, inherit, and call edges correctly cited with confidence levels.
9. **Specs**: Correctly identified all 8 relevant spec files with LOC from bundle; correctly noted absence of dedicated specs for `AgentCheckJob`, `AgentRunScheduleJob`, `AgentReceiveJob`.
10. **Explicit `propagate_immediately` call chain gap**: explicitly flagged that the `possibly_propagate → async_receive → AgentReceiveJob` chain is inferred, not confirmed by a single call edge.

**What the session missed or could not establish:**

- **`SCHEDULE_TO_CRON` exact mapping**: correctly flagged as not in bundle.
- **`Agent.run_schedule` DB query shape**: correctly flagged as not determinable.
- **`AgentCheckJob` calling `agent.check`** (instance call): correctly flagged as inferred, not directly edge-confirmed.
- **`propagate_immediately` flag semantics**: correctly flagged as requiring source.
- **`bulk_check` vs. `async_check` selection logic**: correctly flagged as uncertain.
- **Queue names/priorities**: correctly flagged.
- **LongRunnable `cron`/`every` → Rufus wiring**: correctly flagged as requiring source.

The solo session correctly identified its own capability boundary in every case. No missed conclusions that weren't explicitly deferred.

**Confidence calibration:**

Excellent for a solo/bundle-only session. The answer distinguishes:
- **High bundle confidence** (structural/deterministic): file existence, LOC, method names, inherit/include/import edges
- **Medium bundle confidence** (call edges, 0.95 heuristic): class-method calls confirmed by constant-receiver pattern
- **Low/inferred confidence** (synthesis): behavioral chains requiring source

Ten explicit bundle-only limitations stated. No overclaims — every unsupported behavioral assertion was labeled as inferred. Applied the correct epistemic discipline for a bundle-only condition.

**Solo capability boundary:** The bundle correctly established all structural facts (names, edges, LOC, specs) and the high-level architecture. What required source: exact `SCHEDULE_TO_CRON` values, `Agent.run_schedule` DB query, `possibly_propagate` trigger chain semantics, `propagate_immediately` behavioral split.

**Anomalies:** None.

---

### Cross-condition comparison

**Convergence:** Both sessions reached the same core conclusions — the two-layer Rufus/DelayedJob pipeline, the job chain from cron to `agent.check`, the two propagation paths, the SchedulerAgent special path, and the main supporting classes. High convergence on architecture and class-level structure.

**Evidence that pviz found source raw missed (or vice versa):**

Raw was not run. Comparing pviz vs. solo:
- pviz read `app/models/event.rb` and confirmed the exact `possibly_propagate` implementation with `propagate_immediately` flag semantics; solo correctly inferred this but flagged it as uncertain
- pviz read `app/models/agent.rb` and confirmed `bulk_check` queries non-disabled/non-deactivated agents grouped by type; solo correctly identified `bulk_check` as a method but could not confirm the query shape
- pviz read `lib/huginn_scheduler.rb` and confirmed `SCHEDULE_TO_CRON` existence and all 24 time-of-day job registrations; solo identified the constant but correctly flagged the values as unknown
- pviz confirmed `AgentCheckJob#perform` calls `agent.check` with `last_check_at` update; solo flagged this as inferred

The core architecture and class topology were equally established in both conditions. The behavioral gap (what each method does internally) required source in pviz and was correctly deferred in solo.

**Solo capability boundary for this task:**

The bundle gave solo: complete class/method enumeration, structural edges, call graph topology, spec file inventory with LOC, require chains, and change-risk ranking. This is a structurally rich task where the bundle delivered excellent coverage of the what and where. The bundle could not deliver: exact DB query shapes, method body behavior, `propagate_immediately` split semantics, or `SCHEDULE_TO_CRON` values. Solo correctly bounded itself on all of these.

**Condition ranking for this task:**

1. **pviz** — most complete and source-grounded; code-level evidence for every behavioral claim; 20 source reads across the full pipeline
2. **solo** — nearly as comprehensive structurally; correctly identified the same components and correctly bounded uncertainty; impressively thorough for bundle-only
3. **raw** — not run

Both conditions produced high-quality answers. The main pviz advantage was confirming behavioral specifics (exact DB query, `propagate_immediately` semantics, code-level call chains) that solo correctly flagged as inferred.
