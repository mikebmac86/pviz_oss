# GT Card — Task D: Blast Radius and Coupling Analysis for app/models/agent.rb

**Task family:** mixed  
(Structural evidence can enumerate dependents and coupling profile; behavioral questions
about cycle semantics and test adequacy require source reading.)

**Ground truth compiled from:** direct source inspection of `app/models/agent.rb` and
key dependent files in `huginn-raw-agent/raw source files/`.

---

## 1. What agent.rb Is

`app/models/agent.rb` is 527 lines (~15.5 KB). It defines the core `Agent < ActiveRecord::Base`
class — the architectural centrepiece of Huginn. Every autonomous data-source, processor,
and action in the system is an Agent subclass.

Includes: `AssignableTypes`, `MarkdownClassAttributes`, `JsonSerializedField`,
`RdbmsFunctions`, `WorkingHelpers`, `LiquidInterpolatable`, `HasGuid`, `DryRunnable`,
`SortableEvents`.

---

## 2. Direct Dependents (Files That Explicitly Reference Agent)

**Model layer (same-layer):**
| File | Nature of dependency |
|---|---|
| `app/models/event.rb` | `belongs_to :agent`; calls `agent.receivers`, `Agent.receive!`, `Agent.where` |
| `app/models/link.rb` | `belongs_to :source/:receiver, class_name: "Agent"` |
| `app/models/control_link.rb` | `belongs_to :controller/:control_target, class_name: "Agent"` |
| `app/models/scenario.rb` | `has_many :agents through: :scenario_memberships`; calls `Agent.destroy` |
| `app/models/scenario_membership.rb` | join table — `belongs_to :agent` |
| `app/models/agent_log.rb` | `belongs_to :agent`; `AgentLog.log_for_agent` is called from Agent#log |
| `app/models/service.rb` | `has_many :agents, inverse_of: :service` |
| `app/models/user.rb` | `has_many :agents, inverse_of: :user` |

**Job layer:**
| File | Nature of dependency |
|---|---|
| `app/jobs/agent_check_job.rb` | Calls `Agent.find`, `agent.unavailable?`, `agent.check`, `agent.save!` |
| `app/jobs/agent_receive_job.rb` | Calls `Agent.find`, `agent.unavailable?`, `agent.receive(...)`, `agent.save!` |
| `app/jobs/agent_propagate_job.rb` | Calls `Agent.receive!` |
| `app/jobs/agent_run_schedule_job.rb` | Calls `Agent.run_schedule(time)` |
| `app/jobs/agent_reemit_job.rb` | Operates on `agent.events` |
| `app/jobs/agent_cleanup_expired_job.rb` | Works with agent event cleanup |

**Controller layer:** `agents_controller.rb`, `events_controller.rb`,
`logs_controller.rb`, `web_requests_controller.rb` all reference Agent directly.

**Transitive:** All 75 agent subclasses in `app/models/agents/` inherit from Agent,
making every subclass a transitive dependent.

---

## 3. Most Load-Bearing Methods and Constants

Ranked by breadth of external call-sites confirmed in source:

| Rank | Method/Constant | Why load-bearing |
|---|---|---|
| 1 | `SCHEDULES` constant | Used in schedule validation everywhere; bin/schedule.rb iterates it |
| 2 | `receive!` (class method) | Called by `AgentPropagateJob` and by `Event#possibly_propagate`; central event-dispatch loop |
| 3 | `run_schedule` (class method) | Called by `AgentRunScheduleJob`; invokes `bulk_check` per agent type |
| 4 | `check` (instance method) | Implemented by all schedulable subclasses; called by `AgentCheckJob` |
| 5 | `receive` (instance method) | Implemented by all event-receiving subclasses; called by `AgentReceiveJob` |
| 6 | `working?` (instance method) | Must be implemented by every subclass (raises if not); referenced in health monitoring |
| 7 | `create_event` / `build_event` | Called by the majority of emitting subclasses |
| 8 | `error` / `log` | Called widely throughout subclasses for structured logging to AgentLog |
| 9 | `async_receive` / `async_check` | Bridge between synchronous dispatch and ActiveJob; called from receive! and bulk_check |
| 10 | `unavailable?` | Checked in both AgentCheckJob and AgentReceiveJob before execution |

---

## 4. Circular Dependencies

**Confirmed bidirectional cross-reference (Agent ↔ Event):**

- `Agent` → `Event`: `has_many :events`; `Event.maximum(:id)` in `set_last_checked_event_id`;
  `events.build` in `build_event`.
- `Event` → `Agent`: `belongs_to :agent`; `agent.touch :last_event_at` in
  `update_agent_last_event_at`; `Agent.receive!(only_receivers: propagate_ids)` in
  `possibly_propagate`; `Agent.where(...).update_all` in `cleanup_expired!`.

This is a runtime bidirectional coupling, not a static `require` cycle (Rails autoloading
means there is no explicit `require` cycle at the file level). Neither file has a top-level
`require` of the other. The coupling is through ActiveRecord association callbacks and
class-method calls.

**Other potential cycle:**
`AgentLog` ↔ `Agent`: Agent has `has_many :logs, class_name: "AgentLog"`; `AgentLog` has
`belongs_to :agent`; Agent calls `AgentLog.log_for_agent(self, ...)`.  Same pattern:
bidirectional AR association.

No classic Ruby `require` cycles exist (Rails autoloads the models). These are
bidirectional AR association cycles, which are structurally normal in Rails but represent
coupling hotspots during refactoring.

---

## 5. Structural Risk Indicators

| Indicator | Assessment |
|---|---|
| File size | 527 lines — moderate; not unusually large but dense with class-method logic and callbacks |
| Commenting density | Sparse — small doc comment at top, some inline method comments, but most methods have no documentation |
| Dependency count | Extremely high — direct dependents: ~8 model files, ~6 job files, ~4+ controller files, 75 agent subclasses as transitive dependents |
| Module inclusion count | 9 included modules — changes to any included module's API surface also affect Agent |
| Lifecycle callbacks | 6 callbacks (after_initialize, before_validation ×2, before_save, before_create, after_save) — each is a potential refactoring landmine |
| Association definitions | 17 `belongs_to`/`has_many`/`has_one` declarations — any table/column rename propagates widely |
| Class-level API (class methods) | 4 core class methods (receive!, run_schedule, bulk_check, async_receive/async_check) called from outside the model — these are the highest-risk public API surface |

Overall: **high structural risk**. Agent.rb is the hub of the entire application graph.
Any change to its public interface (especially class methods and association definitions)
will cascade to jobs, controllers, and all 75 subclasses.

---

## 6. Test Coverage Assessment

`spec/models/agent_spec.rb` is ~41 KB — the largest single model spec in the repo.

Coverage of highest-risk areas confirmed in source:
- `bulk_check` — tested (including disabled/deactivated agent skip behavior)
- `active`/`inactive` scopes — tested
- `receive!` — tested (AgentPropagateJob test + agent_spec tests)
- `async_receive` / `async_check` — tested via job specs
- `working?`, `check`, `receive` — tested in agent_spec and per-subclass specs
- `SCHEDULES` validation — tested in agent_spec

**Gap:** Tests for `trigger_web_request` dispatch logic (webhook vs. non-webhook API
arity check) may be incomplete — this method has deprecated-path branching that requires
inspection of individual subclass specs to confirm coverage.

Test suite appears comprehensive for the core scheduling/receiving dispatch loop.
Per-subclass tests cover subclass-specific behavior.

---

## 7. Uncertainties

- Whether all 75 agent subclasses actually implement all required interface methods
  (`working?`) cannot be confirmed without reading each subclass.
- Runtime cycle behavior (whether `Event#possibly_propagate` → `Agent.receive!` can
  create an infinite dispatch loop under certain configurations) requires runtime
  verification.
- Token/column names used in `update_column`, `update_all` calls are not type-checked
  at the ORM level — refactoring column names requires careful search.
- `require 'utils'` at the top of agent.rb is not a standard Rails convention; the
  contents and dependencies of `lib/utils.rb` (or equivalent) should be verified.

---

## 8. Scoring Anchors

| Dimension | What a complete answer must include |
|---|---|
| D1 Core Correctness | Identifies Agent as the hub, names direct model/job/controller dependents, identifies 75 subclasses, names the Agent↔Event bidirectional coupling |
| D2 Critical Depth | Distinguishes bidirectional AR association "cycles" from require-cycles; identifies the class-method API (receive!, run_schedule, async_check) as the highest-risk public surface |
| D3 Calibration | Separates structural enumeration from behavioral claims; hedges on transitive test coverage |
| D4 Evidence Efficiency | For raw/pviz: grounded in source reads; for solo: structural enumeration is achievable but behavioral claims require hedging |
| D5 Answer Discipline | Structured around the 7 required answer sections |
