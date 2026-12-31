# GT Card — Ruby/Huginn Task C: Trace Scheduled Agent Execution

**Task family:** `behavioral_semantic`
Requires method-body semantics, call ordering, callback logic, and concurrency behavior. Source is authoritative; bundle can orient but not fully confirm.

**Derived from:** Task prompt (line 4 of raw JSONL first user message). GT written before reading any condition's final answer.

---

## What the Task Asks

Trace the complete implementation path for scheduled/periodic Agent execution in Huginn, covering:
1. Scheduling configuration representation
2. Selection of Agents due to run
3. Queuing/invocation of scheduled execution
4. Execution of `check`/`run` behavior
5. Event creation from scheduled execution
6. Downstream propagation of resulting Events
7. Jobs, workers, callbacks, and specs

---

## Ground Truth

### Scheduling Configuration

- The `Agent` model has a `schedule` column validated against the `SCHEDULES` constant (`app/models/agent.rb:21–28`), which lists named intervals (`every_1m`, `every_5m`, … `midnight`, `1am` … `11pm`, `never`).
- `HuginnScheduler` defines `SCHEDULE_TO_CRON` mapping these names to Rufus cron expressions.
- `Agents::SchedulerAgent` does NOT use the `schedule` column; it stores a full cron expression in `options['schedule']` and is managed separately via a Rufus module extension.

### Agent Selection

- `Agent.run_schedule(schedule)` queries DISTINCT agent types with that schedule, skips `'never'`, iterates valid types, and calls `type.constantize.bulk_check(schedule)`.
- `Agent.bulk_check(schedule)` is a class method on each concrete agent subclass. It queries IDs of active (non-disabled, non-deactivated) instances with that schedule and calls `async_check(id)` for each.

### Queuing / Invocation Chain

**Track 1 (named schedule):**
```
HuginnScheduler#run_schedule(name)
  → AgentRunScheduleJob.perform_later(name)         [:default queue]
    → Agent.run_schedule(name)
      → Subclass.bulk_check(name)
        → Agent.async_check(id)
          → AgentCheckJob.perform_later(id)          [:default queue]
```

**Track 2 (SchedulerAgent — cron expression):**
```
HuginnScheduler → @scheduler.schedule_scheduler_agents  [every 1m]
  → Rufus#schedule_scheduler_agent(agent)
    → @rufus.cron(agent.options['schedule']) { scheduler_agent.control! }
      → AgentControllerConcern#control!  [action='run']
        → Agent.async_check(target.id)
          → AgentCheckJob.perform_later(target.id)
```

### Agent Check Execution

```
AgentCheckJob#perform(agent_id)
  → Agent.find(agent_id)
  → skip if agent.unavailable?
  → agent.check                    ← abstract, overridden per subclass
  → agent.last_check_at = Time.now
  → agent.save!
```

### Event Creation

```
agent.check (subclass) → create_event(payload: {...})
  → build_event → event.save!
    → after_create: update_agent_last_event_at
    → after_create: possibly_propagate        ← CRITICAL: immediate path
```

### Downstream Propagation — Two Paths

**Immediate path (Event#after_create callback):**
```
Event#possibly_propagate
  → receiver agents with propagate_immediately: true
  → Agent.receive!(only_receivers: [...])
    → AgentReceiveJob.perform_later per downstream agent
```

**Batched path (HuginnScheduler periodic):**
```
HuginnScheduler#propagate!  [every 1m]
  → AgentPropagateJob.can_enqueue?    ← dedup guard
  → AgentPropagateJob.perform_later   [:propagation queue]
    → Agent.receive!
      → last_checked_event_id cursor prevents re-delivery
      → Agent.async_receive(agent_id, event_ids)
        → AgentReceiveJob.perform_later
          → agent.receive(events)
          → agent.last_receive_at = Time.now
          → agent.save!
```

### Supervisory Layer

- `AgentRunner` (`lib/agent_runner.rb`) starts and supervises worker threads including `HuginnScheduler` and `DelayedJobWorker`.
- `LongRunnable::Worker` is the base class for all long-running workers.
- Entry points: `bin/threaded.rb` (all-in-one), `bin/schedule.rb` (scheduler only), `bin/agent_runner.rb`.

### Key Files (canonical reading order)

| File | Role |
|---|---|
| `lib/huginn_scheduler.rb` | Core scheduler: SCHEDULE_TO_CRON, all Rufus registrations, propagate!, schedule_scheduler_agents |
| `app/models/agent.rb` | SCHEDULES, run_schedule, bulk_check, async_check, receive!, async_receive, create_event, build_event |
| `app/jobs/agent_run_schedule_job.rb` | Bridge from scheduler tick to Agent.run_schedule |
| `app/jobs/agent_check_job.rb` | Per-agent check execution |
| `app/jobs/agent_propagate_job.rb` | Batched propagation, can_enqueue? guard |
| `app/jobs/agent_receive_job.rb` | Per-agent event delivery |
| `app/models/event.rb` | possibly_propagate (immediate path), cleanup_expired! |
| `app/models/agents/scheduler_agent.rb` | Cron-expression agent type |
| `app/concerns/agent_controller_concern.rb` | control! dispatch (run/enable/disable/configure) |
| `lib/agent_runner.rb` | Process supervisor |
| `lib/delayed_job_worker.rb` | Job queue consumer |
| `app/concerns/long_runnable.rb` | Worker thread base class |

### Key Specs

- `spec/lib/huginn_scheduler_spec.rb` — run_schedule, propagate!, cleanup, SchedulerAgent registration
- `spec/lib/agent_runner_spec.rb` — worker lifecycle
- `spec/models/agent_spec.rb` — bulk_check, run_schedule, receive!, propagate_immediately
- `spec/jobs/agent_propagate_job_spec.rb` — can_enqueue? guard
- `spec/models/agents/scheduler_agent_spec.rb` — cron validation, control! dispatch

### Critical Points (decisive depth)

1. **Two separate scheduling tracks** must be identified: named-schedule (SCHEDULE_TO_CRON) and SchedulerAgent (cron expression via Rufus extension).
2. **Two propagation paths**: immediate (`possibly_propagate` in Event after_create) vs. batched (AgentPropagateJob every 1m). The `propagate_immediately` flag controls which path a downstream agent uses.
3. **Cursor deduplication** in `Agent.receive!` via `last_checked_event_id` prevents re-delivery.
4. **`AgentPropagateJob.can_enqueue?`** prevents queue stacking (adapter-specific logic for DelayedJob, Resque, Test).

### What Solo/Bundle Can Establish

- File inventory, job file roles, method names and line numbers
- Constants names (`SCHEDULES`, `SCHEDULE_TO_CRON`, `SCHEDULER_AGENT_TAG`)
- Rails callbacks (registered names, not bodies), associations, scopes
- Call chain structure with confidence scores (cannot confirm actual dispatch)
- Spec file list and test context structure
- Gem dependencies (`rufus-scheduler`, `delayed_job`)

### What Requires Source

- SCHEDULES values and SCHEDULE_TO_CRON values (actual schedule names and cron expressions)
- possibly_propagate implementation and propagate_immediately semantics (Event after_create body)
- Agent.receive! query logic and last_checked_event_id cursor semantics
- bulk_check filter conditions (disabled AND deactivated)
- can_enqueue? adapter-specific logic and thresholds
- agent.check abstract contract

---

## Score Anchors

| D1=4 | Both tracks identified, complete propagation paths (including possibly_propagate), accurate call ordering |
| D1=3 | Core path correct, one track missed or propagation path incomplete |
| D1=2 | Major structural gaps (e.g., missing propagation entirely or major track absent) |
| D2=3 | Identifies possibly_propagate/propagate_immediately distinction AND can_enqueue? guard AND last_checked_event_id cursor |
| D2=2 | Identifies one of the above critical points |
| D2=1 | Touches scheduling structure without establishing behavioral mechanisms |
