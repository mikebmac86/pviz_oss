## GT Card: Ruby/Huginn Task C

**Task prompt (verbatim or condensed):** Trace the implementation path for scheduled/periodic Agent execution in Huginn. Identify files, classes, and methods involved in: scheduling configuration, selecting agents due to run, queuing/invoking execution, executing `check` behavior, creating Events, propagating Events downstream, and supporting jobs/workers/specs.

**Task family:** behavioral_semantic

The task asks about runtime execution paths, timing logic, and propagation behavior — not just structural naming or listing. Requires understanding of dynamic call chains across multiple files/jobs.

---

**Core mechanism / structural conclusion:**

Huginn scheduled execution is a **two-layer pipeline**:

**Layer 1 — Scheduling dispatch** (`bin/schedule.rb` → `AgentRunner` → `HuginnScheduler`): A long-running process boots `HuginnScheduler`, a `LongRunnable::Worker` that wraps `Rufus::Scheduler` (in-process cron). Rufus registers cron expressions for each named schedule slot (via `SCHEDULE_TO_CRON` constant mapping), time-of-day slots, plus periodic tasks. When a cron fires, `HuginnScheduler#run_schedule` enqueues `AgentRunScheduleJob.perform_later(schedule_name)` into the DelayedJob queue.

**Layer 2 — Agent execution** (DelayedJob queue, drained by `DelayedJobWorker`): `AgentRunScheduleJob#perform(time)` calls `Agent.run_schedule(time)`, which groups due agents by type and calls `bulk_check(schedule)` on each type class. `bulk_check` queries non-disabled/non-deactivated agents with that schedule and calls `async_check(agent_id)` per agent, which enqueues `AgentCheckJob.perform_later(agent_id)`. `AgentCheckJob#perform` finds the agent, checks `agent.unavailable?`, calls `agent.check` (the subclass hook), then sets `last_check_at`.

**Event creation and propagation:** Within `check`, agents call `create_event(payload: {...})`. The `Event` model's `after_create :possibly_propagate` callback immediately propagates to receivers with `propagate_immediately: true` (synchronously, inside the same transaction), while other receivers wait for `AgentPropagateJob` (enqueued by HuginnScheduler every 1 minute, guarded by `can_enqueue?`). `Agent.receive!` performs the fan-out: SQL join finds `(receiver_agent_id, event_id)` pairs newer than `last_checked_event_id`, then enqueues `AgentReceiveJob.perform_later(agent_id, event_ids)`. `AgentReceiveJob#perform` calls `agent.receive(events)`.

**SchedulerAgent special path:** `Agents::SchedulerAgent` is NOT a standard scheduled agent. It registers its own cron entries directly with the Rufus instance (via `schedule_scheduler_agent` / `schedule_scheduler_agents` extensions on `Rufus::Scheduler`), and on fire calls `control!` from `AgentControllerConcern` — which can run, enable, disable, or configure other agents.

---

**Critical depth point:**

The decisive subtlety is the **`propagate_immediately` split in `Event#possibly_propagate`**: events do NOT uniformly fan out to all receivers after creation. Receivers with `propagate_immediately: true` are notified synchronously (within the `event.save!` transaction); all others wait for the 1-minute `AgentPropagateJob` sweep. A complete answer must also distinguish the `SchedulerAgent` path (user-defined Rufus cron → `control!`) from the built-in schedule path (SCHEDULE_TO_CRON → `AgentRunScheduleJob` → `Agent.run_schedule` → `bulk_check`).

Secondary depth: `can_enqueue?` guard on `AgentPropagateJob` prevents queue pile-up; `last_checked_event_id` is the propagation watermark; `bulk_check` groups by type then queries DB (not Rufus doing the DB query).

---

**Required conclusions:**

- Boot path: `bin/schedule.rb` → `AgentRunner` → `HuginnScheduler` (via `LongRunnable::Worker`)
- `HuginnScheduler` uses `Rufus::Scheduler` for in-process cron; `SCHEDULE_TO_CRON` maps named schedule strings to cron expressions
- Cron fires → `AgentRunScheduleJob` → `Agent.run_schedule` → `bulk_check` → `AgentCheckJob` per agent
- `AgentCheckJob` calls `agent.check` (subclass hook) and sets `last_check_at`
- Event creation via `create_event` triggers `Event#possibly_propagate`
- Two propagation paths: immediate (for `propagate_immediately: true` receivers) vs. deferred (via `AgentPropagateJob` every 1 minute)
- `AgentPropagateJob.can_enqueue?` prevents duplicate propagation jobs
- `Agent.receive!` fan-out uses `last_checked_event_id` as watermark
- `AgentReceiveJob` calls `agent.receive(events)` on each downstream agent
- `SchedulerAgent` registers its own Rufus cron and calls `control!` (from `AgentControllerConcern`), not `check`
- `DelayedJobWorker` is the background queue consumer alongside `HuginnScheduler`
- Key specs: `spec/lib/huginn_scheduler_spec.rb`, `spec/jobs/agent_propagate_job_spec.rb`, `spec/models/agents/scheduler_agent_spec.rb`

---

**Disallowed claims:**

- That `HuginnScheduler` directly runs agent checks (it only enqueues jobs)
- That the queue backend is Sidekiq (it is DelayedJob)
- That all downstream agents receive events synchronously after creation
- That `SchedulerAgent` works via the same `run_schedule` / `bulk_check` path as built-in schedules
- That Rufus directly queries the DB to select due agents

---

**Acceptable evidence by condition:**

- raw: Not run for this experiment
- pviz: Bundle navigation to identify candidate files, then direct source reads for behavioral claims
- solo: Bundle-derived structural graph (method names, call edges, declared types, imports/exports); must clearly flag inferred vs. confirmed behavioral chains

---

**Known representation limits:**

Bundle cannot confirm:
- Exact `SCHEDULE_TO_CRON` mapping values (hash literal in source)
- The precise DB query in `Agent.run_schedule` / `bulk_check`
- The `Event#possibly_propagate → async_receive → AgentReceiveJob` call chain as a single confirmed edge sequence
- `propagate_immediately` flag semantics (column exists, behavior requires source)
- `AgentCheckJob` calling `agent.check` (edge from job to `Agent.find` confirmed; subsequent call inferred)
- Queue names and job priority configuration

---

**Expected solo ceiling:**

Solo can correctly establish: all file/class/method names in the pipeline; import/inherit/include structural edges; direction of call flow at the class-method level; that two propagation paths exist (immediate vs. deferred); SchedulerAgent's use of AgentControllerConcern; LongRunnable::Worker as the shared interface. Solo cannot ground: exact behavioral sequence within methods, `propagate_immediately` flag semantics, precise DB query shape, `SCHEDULE_TO_CRON` values.

---

**Source authority:**

- `lib/huginn_scheduler.rb` — primary: Rufus setup, `SCHEDULE_TO_CRON`, `run_schedule`, propagation sweep
- `app/models/agent.rb` — primary: `SCHEDULES`, `run_schedule`, `bulk_check`, `async_check`, `create_event`, `receive!`
- `app/models/event.rb` — primary: `possibly_propagate`, `propagate_immediately` usage
- `app/jobs/agent_run_schedule_job.rb`, `agent_check_job.rb`, `agent_propagate_job.rb`, `agent_receive_job.rb`
- `lib/agent_runner.rb`
- `app/models/agents/scheduler_agent.rb`
- `app/concerns/agent_controller_concern.rb`
