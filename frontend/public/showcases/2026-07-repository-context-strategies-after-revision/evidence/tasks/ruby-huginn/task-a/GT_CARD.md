## GT Card: Ruby / Huginn Task A

**Task prompt (condensed):** Trace how Huginn propagates Events from one Agent to downstream Agents in its directed graph. Identify files, classes, and methods involved in creating/storing Events, representing agent-to-agent subscriptions, selecting downstream receivers, delivering Events, triggering receiver execution, and relevant jobs/callbacks/specs.

**Task family:** behavioral_semantic

---

**Core mechanism / structural conclusion:**

Event propagation in Huginn is a two-path, job-queue-based pipeline driven by ActiveRecord callbacks and a periodic scheduler:

1. An Agent subclass calls `Agent#create_event` (agent.rb:134), which calls `build_event` and saves the Event to the DB.
2. `Event#after_create` triggers two callbacks: `update_agent_last_event_at` (touches `agent.last_event_at`) and `possibly_propagate` (event.rb:98–102).
3. `possibly_propagate` queries `agent.receivers.where(propagate_immediately: true)`. If any exist, it calls `Agent.receive!(only_receivers: propagate_ids)` **inline** (i.e., synchronously within the same process, though dispatch is still async via job queuing).
4. For all other receivers (those without `propagate_immediately`), `HuginnScheduler#propagate!` fires `AgentPropagateJob.perform_later` every 1 minute (huginn_scheduler.rb:119–121, 171–176).
5. `AgentPropagateJob#perform` calls `Agent.receive!` (agent_propagate_job.rb:4).
6. `Agent.receive!` (agent.rb:404–447) executes a 3-table JOIN across `agents`, `links`, and `events`. It uses **two independent anti-duplication gates**:
   - `events.id > links.event_id_at_creation` — events pre-dating the link are excluded forever
   - `events.id > agents.last_checked_event_id` — already-dispatched events are excluded
   It updates each receiver's `last_checked_event_id` watermark, then calls `Agent.async_receive(agent_id, event_ids)`.
7. If `agent.no_bulk_receive?`, it dispatches one `AgentReceiveJob` per event; otherwise one per receiver.
8. `Agent.async_receive` enqueues `AgentReceiveJob.perform_later(agent_id, event_ids)` (agent.rb:451–453).
9. `AgentReceiveJob#perform` loads the agent, checks `unavailable?`, calls `agent.receive(events)` (the subclass override), and updates `last_receive_at`.

The `Link` model (link.rb) represents directed edges (source_id → receiver_id) and stores `event_id_at_creation` via a `before_create` callback to prevent backfill.

`AgentPropagateJob.can_enqueue?` prevents queue buildup by checking whether a propagation job is already pending (varies by backend: DelayedJob, Resque, or test adapter).

---

**Critical depth point:**

The decisive subtlety is the **dual propagation path** (`propagate_immediately` triggers inline `Agent.receive!` vs. scheduler → `AgentPropagateJob` → `Agent.receive!`) AND the **two independent gates** inside `Agent.receive!`: `links.event_id_at_creation` (per-link anti-backfill watermark set at link creation) AND `agents.last_checked_event_id` (per-receiver delivery watermark updated atomically per propagation pass). A complete answer must name both gates and explain that `possibly_propagate` immediately calls `Agent.receive!` for `propagate_immediately` receivers while the scheduler batches the rest. The `no_bulk_receive?` flag as a third variant (per-event vs. bulk dispatch) is bonus depth.

---

**Required conclusions:**

1. `Event#possibly_propagate` is an `after_create` ActiveRecord callback that drives both propagation paths.
2. Two distinct paths exist: `propagate_immediately: true` → `Agent.receive!` called immediately (inline, in-process) vs. scheduler (1-min interval) → `AgentPropagateJob` → `Agent.receive!`.
3. `Agent.receive!` performs a 3-table JOIN with two independent anti-duplication gates (`event_id_at_creation` on Link and `last_checked_event_id` on Agent).
4. `last_checked_event_id` is updated atomically per receiver within a DB transaction.
5. `Agent.async_receive` enqueues `AgentReceiveJob` which calls the subclass `#receive(events)` method.
6. `Link` model represents directed edges; `store_event_id_at_creation` sets `event_id_at_creation` on `before_create` to prevent backfilling pre-link events.
7. `AgentPropagateJob.can_enqueue?` prevents duplicate propagation job queuing.
8. `HuginnScheduler` (lib/huginn_scheduler.rb) schedules `propagate!` every 1 minute.
9. Key spec coverage: `spec/models/agent_spec.rb` (lines ~284–514 cover `Agent.receive!` exhaustively).

---

**Disallowed claims:**

- That `possibly_propagate` enqueues a job for immediate receivers (it calls `Agent.receive!` directly, which then enqueues `AgentReceiveJob`).
- That propagation uses only one gate (only `last_checked_event_id` without `event_id_at_creation`, or vice versa).
- That `AgentReceiveJob` directly calls `Agent.receive!` (it calls `agent.receive(events)` — the instance method on the subclass).
- That propagation is entirely synchronous.
- That the `HuginnScheduler` directly calls `agent.receive`.

---

**Acceptable evidence by condition:**

- raw: N/A (no raw condition present in this task directory)
- pviz: Source reads of agent.rb, event.rb, link.rb, jobs, scheduler; bundle used for navigation and method enumeration. Full mechanism traceable to source.
- solo: Bundle-derived structural picture of the flow; method names and file paths confirmed via bundle edges. Core flow correctly reconstructed. Exact SQL JOIN in `Agent.receive!` and the two-gate mechanism cannot be fully established from bundle alone — correct to flag as uncertain.

---

**Known representation limits:**

The bundle can represent method names, file associations, and call edges but typically cannot reproduce the body of `Agent.receive!` SQL query or the exact `after_create` callback declaration order. Solo cannot establish `no_bulk_receive?` or the two-gate details without source.

---

**Expected solo ceiling:**

A correct solo answer can establish the overall flow (create → possibly_propagate → scheduler → propagate job → receive! → receive_job → receive), identify all key files, note `propagate_immediately` flag, confirm `Link` as the directed graph model, and correctly bound uncertainty around `Agent.receive!` internals and the exact callback wiring. It cannot reliably establish the two-gate anti-duplication mechanism or `no_bulk_receive?` from bundle alone.

---

**Source authority:**

- `app/models/agent.rb`: `create_event`, `build_event`, `receive!`, `async_receive`, associations
- `app/models/event.rb`: `after_create` callbacks, `possibly_propagate` body
- `app/models/link.rb`: `store_event_id_at_creation`
- `app/jobs/agent_propagate_job.rb`: `perform`, `can_enqueue?`
- `app/jobs/agent_receive_job.rb`: `perform` body
- `lib/huginn_scheduler.rb`: `propagate!`, 1-minute schedule
- `spec/models/agent_spec.rb`: lines ~284–514 (`.receive!` test block)
