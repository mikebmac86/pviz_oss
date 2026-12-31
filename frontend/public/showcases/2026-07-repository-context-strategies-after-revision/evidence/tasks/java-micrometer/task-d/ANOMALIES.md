## Anomalies: Java (Micrometer) Task D

---

### JM-D-001

**Category:** baseline_reuse

**ID:** JM-D-001

**Runs affected:** task_D (all)

**Description:** No raw condition JSONL is present in this task directory. The task's CLAUDE.md lists `raw | TBD` in the JSONL file paths table, and the PROMPT.md states "all three conditions (raw, pviz, solo)," but only two files exist: `java_micrometer_pviz_taskD_run1_e693e684.jsonl` and `java_micrometer_solo_taskD_run1_71f5c2d9.jsonl`. This is not a missing run: raw was intentionally not re-run this showcase cycle, since raw investigates the same repository the 4th showcase already covered and a re-run would only replicate that prior result. The 4th showcase's raw session for this task is reused as the baseline instead — see SHOWCASE_COMPARISON_4th_vs_5th.md §0/§10 for the full methodology note. Pattern is consistent with task_A and task_B (same deliberate reuse decision applies to both).

**Impact:** No new raw session exists for this task in the 5th showcase. Cross-condition comparisons against raw use the reused 4th-showcase raw score as the baseline rather than a same-cycle session; see the comparison memo for the caveats that follow from that (task-prompt identity across cycles is not independently confirmed).

**Attribution:** Deliberate baseline-reuse design decision, not a harness or collection failure. Raw was not re-run for this repository this cycle by design.

**Scoring implications:** Raw row left as n/a in this task's SCORES.md (no new session was scored this cycle). No score adjustment needed for pviz or solo — both were assessed independently against the GT card.
