# GT_CARD — Ruby/Huginn Task A: Trace Event Propagation Between Agents

**Written:** 2026-06-23  
**Source authority:** Raw source files in `huginn-raw-agent/raw source files/` (read by raw condition; independently verifiable)  
**Task family:** `behavioral_semantic` — requires method bodies, callback semantics, cursor logic, job behavior

---

## Task Prompt Summary

> Investigate how Huginn propagates Events from one Agent to downstream Agents. Identify files, classes, and methods involved in: creating/storing Events, representing which Agents receive Events from others, selecting downstream Agents, delivering Events, triggering receiver execution, background jobs/callbacks/specs.

The task requires a source-grounded, step-by-step account of the propagation implementation — not a README-level summary.

---

## Ground Truth: Core Mechanism

### Step 1 — Event Creation
`Agent#create_event(event)` (agent.rb ~line 134):
- Guards via `can_create_events?`
- Calls `build_event` (stamps user, agent, expires_at)
- Calls `event.save!`, triggering after_create callbacks

### Step 2 — After-Create Callbacks on Event (event.rb lines 26–27)
```ruby
after_create :update_agent_last_event_at   # touches agent.last_event_at
after_create :possibly_propagate           # propagation entry point
```

### Step 3 — Immediate Path (`possibly_propagate`, event.rb ~line 98–102)
```ruby
def possibly_propagate
  propagate_ids = agent.receivers.where(propagate_immediately: true).pluck(:id)
  Agent.receive!(only_receivers: propagate_ids) unless propagate_ids.empty?
end
```
Receivers with `propagate_immediately: true` receive immediately without waiting for the scheduler. `Agent.receive!` is called as a class method filtered to those receiver IDs.

### Step 4 — Periodic Path
`HuginnScheduler` (lib/huginn_scheduler.rb, Rufus-based) enqueues `AgentPropagateJob` every 1 minute, gated by `AgentPropagateJob.can_enqueue?`. `AgentPropagateJob#perform` calls `Agent.receive!` with no filter.

### Step 5 — `Agent.receive!` (agent.rb lines 404–447)
Core SQL JOIN across: agents (receivers) → links → source agents → events  
Filter conditions:
- `events.id > links.event_id_at_creation` — prevents backfill for newly-created links
- `events.id > agents.last_checked_event_id` — prevents double-delivery
- Not disabled/deactivated
- Both source and receiver types must be resolvable via `Object.const_get` (guards renamed/deleted classes)

For each receiver group:
1. Updates `last_checked_event_id` to max event ID seen
2. Calls `async_receive(agent_id, event_ids)` — or one call per event if `no_bulk_receive?` is declared

### Step 6 — `Agent.async_receive` (agent.rb ~line 451)
Calls `AgentReceiveJob.perform_later(agent_id, event_ids)`

### Step 7 — `AgentReceiveJob#perform` (agent_receive_job.rb)
```ruby
def perform(agent_id, event_ids)
  agent = Agent.find(agent_id)
  return if agent.unavailable?
  agent.receive(Event.where(:id => event_ids).order(:id))
  agent.last_receive_at = Time.now
  agent.save!
end
```

### Step 8 — Subclass `#receive(events)`
Each Agent subclass overrides `receive(events)`. May call `create_event(...)` to emit downstream events, re-entering the cycle.

---

## Key Structural Relationships

| Model | Role |
|---|---|
| `Link` | Directed edge: source_id → receiver_id. `event_id_at_creation` set via `before_create :store_event_id_at_creation` to current max event ID; prevents backfill. |
| `Agent` | has_many :receivers (through: links_as_source), has_many :sources (through: links_as_receiver); `last_checked_event_id` cursor; `propagate_immediately` flag |
| `Event` | belongs_to :agent; after_create triggers propagation |
| `ControlLink` | Separate model for agent schedule control; **not part of event data propagation** |

---

## Background Jobs

| Job | Queue | Trigger | Effect |
|---|---|---|---|
| `AgentPropagateJob` | propagation | HuginnScheduler every 1 min | Calls Agent.receive! |
| `AgentReceiveJob` | default | Agent.async_receive | Calls agent.receive(events) |
| `AgentCheckJob` | default | HuginnScheduler per schedule | Calls agent.check (separate path) |
| `AgentReemitJob` | default | UI action | Calls event.reemit! (separate path) |

`AgentPropagateJob.can_enqueue?` prevents queue flooding. **Only works for DelayedJob/Resque/Test adapters — raises NotImplementedError for Sidekiq.**

---

## Key Behavioral Subtleties (Decisive for Full Credit)

1. **Two-path propagation**: immediate (`propagate_immediately: true`) vs. periodic (1-min scheduler)
2. **`event_id_at_creation` on Link**: prevents newly-linked receivers from backfilling old events
3. **`last_checked_event_id` cursor on Agent**: prevents double-delivery across propagation runs
4. **`no_bulk_receive!`**: agents declaring this receive one `AgentReceiveJob` per event instead of one per batch
5. **`propagate_immediately` does not mean synchronous delivery**: jobs are still enqueued via AgentReceiveJob; "immediate" means enqueued in the same request, not that receive runs inline
6. **`DryRunnable` concern**: intercepts `create_event` in dry-run mode; events are not persisted, so `possibly_propagate` never fires
7. **`SortableEvents::AutomaticSorter#receive`**: wraps `receive` for agents declaring `can_order_created_events!` — processes events one at a time per `events_order` option
8. **Manual propagation path**: `AgentsController#propagate` calls `Agent.receive!` directly (UI trigger)

---

## Key Files

| File | Role |
|---|---|
| `app/models/event.rb` | Propagation entry point (`after_create :possibly_propagate`) |
| `app/models/agent.rb` | Core: create_event, receive!, async_receive, all associations |
| `app/models/link.rb` | Directed edge; event_id_at_creation watermark |
| `app/jobs/agent_receive_job.rb` | Async delivery to each receiver agent |
| `app/jobs/agent_propagate_job.rb` | Periodic propagation driver; can_enqueue? guard |
| `lib/huginn_scheduler.rb` | Rufus scheduler; 1-min propagation cadence |
| `app/models/control_link.rb` | Separate control-flow graph (confirmed non-participant) |
| `app/concerns/dry_runnable.rb` | Intercepts create_event in dry-run mode |
| `app/concerns/sortable_events.rb` | Wraps receive for ordered event delivery |
| `app/controllers/agents_controller.rb` | Manual propagate action |
| `app/jobs/agent_reemit_job.rb` | Re-emission path |

---

## Relevant Specs

- `spec/models/agent_spec.rb` — `.receive!` block tests backfill prevention, propagate_immediately, no_bulk_receive!, disabled/deactivated/unknown-type filtering, double-delivery prevention
- `spec/jobs/agent_propagate_job_spec.rb` — can_enqueue? guard, perform → Agent.receive!
- `spec/models/event_spec.rb` — event lifecycle; does not directly test possibly_propagate

---

## Solo Ceiling for This Task Family

Task family is `behavioral_semantic`. A solo answer can correctly identify:
- File names, class names, association declarations, callback declarations, method names
- Edge data showing call chains (with confidence scores)
- Which methods exist in each file
- Association types (has_many, belongs_to, through:)

A solo answer cannot confirm:
- Method body logic (branching conditions, SQL query structure, watermark semantics)
- The exact `possibly_propagate` guard condition (only_receivers scoping)
- Whether `AgentReceiveJob#perform` calls `agent.receive` once vs. iterates
- `no_bulk_receive?` branching logic
- `can_enqueue?` threshold values and adapter-specificity

A solo answer that explicitly declines to confirm these and flags them as source-only claims is correctly calibrated.
