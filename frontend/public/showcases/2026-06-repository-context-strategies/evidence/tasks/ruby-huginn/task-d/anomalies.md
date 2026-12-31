# Anomalies — Task D: Blast Radius and Coupling Analysis for app/models/agent.rb

---

## RH-TD-001 — Bundle missing job-file caller edges (pviz, solo)

**Conditions affected:** pviz (4654f2b9), solo (36a498dc)

**Observation:** The PViz bundle did not include import/call edges from
`app/jobs/agent_check_job.rb` and `app/jobs/agent_receive_job.rb` to
`app/models/agent.rb`, despite both job files explicitly calling `Agent.find`,
`agent.check`/`agent.receive`, and `agent.unavailable?`.

- pviz bundle queries showed `importers_count=11` and `11 incoming edges` for agent.rb,
  but the job callers did not appear in those edges. The pviz session explicitly noted
  this: "Job files (AgentCheckJob, AgentReceiveJob) not in bundle edges as callers —
  caught by reading agent_check_job.rb and agent_receive_job.rb directly after bundle
  edges showed incomplete picture."
- solo session also noted edge confidence limitations for call edges (0.35–0.75) and
  flagged this in its uncertainty section.

**Attribution:** bundle_representation (edge coverage gap for job-layer callers).
Not attributed to agent reasoning — both pviz and solo recognized and compensated for
the gap.

**Impact:** minor. Both conditions identified the job files via other means (pviz via
direct source reads; solo via structural reasoning about what jobs must do). The
structural picture was completed despite the bundle gap.

---

## RH-MH-001 — pviz bundle tool environment (language-level anomaly, Task D)

**Condition affected:** pviz (4654f2b9)

**Status:** RH-MH-001 (python3 PATH failure, node.js buffer overflow for full bundle)
was the dominant constraint in Tasks A–C but did NOT materially affect Task D pviz.
The Task D pviz session used node.js with targeted queries (not full JSON.parse) and
all 8 bundle queries succeeded. This task represents the best bundle access of the four
pviz sessions for ruby/huginn.

**Attribution:** metadata_harness. No D4 penalty applied for Task D pviz.

---

## RH-TD-002 — Method ranking metric divergence (raw vs. pviz vs. solo)

**Conditions affected:** all three, comparison artifact

**Observation:** The three conditions ranked agent.rb's "most heavily-used methods"
differently because they used different metrics:

- **raw:** Grep occurrence counts — `create_event` ranked #1 with 167 occurrences in
  79 files; `working?` at 77+ files.
- **pviz/solo:** `callers_by_candidate` bundle index — `Agent.build_for_type` ranked
  highest at 4 unique external caller files; `Agent#receive!` at 3.

These are not contradictory findings; they measure different things:
- Grep counts include self-references within Agents::* subclasses (which inherit
  `create_event` from Agent), making `create_event` appear very widely used.
- `callers_by_candidate` counts external files making a call, which surfaces the
  class-level API (`build_for_type`, `receive!`) as most architecturally exposed.

Both perspectives are correct and complementary. This divergence does not affect D1/D2
scoring since both rankings identify legitimately load-bearing methods.

**Attribution:** Not an anomaly per se — methodological difference in evidence basis.
Noted here to prevent cross-condition comparison from treating the rankings as
contradictory.
