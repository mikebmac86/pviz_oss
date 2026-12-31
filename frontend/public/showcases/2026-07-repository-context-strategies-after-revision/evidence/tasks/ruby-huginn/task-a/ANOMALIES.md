## Anomalies: Ruby / Huginn Task A

### RH-TI-001 — Missing raw condition

**Category:** baseline_reuse  
**Runs affected:** raw (all)  
**Description:** No raw condition JSONL file is present in the task_A directory. The task CLAUDE.md lists a raw file path as "TBD", and the directory contains only `ruby_huginn_pviz_taskA_run1_98627d7b.jsonl` and `ruby_huginn_solo_taskA_run1_069f5ba5.jsonl`. This is not a missing file: raw was intentionally not re-run this showcase cycle, since raw investigates the same repository the 4th showcase already covered and a re-run would only replicate that prior result. The 4th showcase's raw session for this task is reused as the baseline instead. See SHOWCASE_COMPARISON_4th_vs_5th.md §0/§10 for the full methodology note.  
**Impact:** No new raw session exists for this task in the 5th showcase. Cross-condition comparisons against raw use the reused 4th-showcase raw score as the baseline rather than a same-cycle session; see the comparison memo for the caveats that follow from that (task-prompt identity across cycles is not independently confirmed).  
**Attribution:** Deliberate baseline-reuse design decision, not a harness or collection failure. Raw was not re-run for this repository this cycle by design.  
**Scoring implications:** Raw row in this task's SCORES.md is left blank (no new session was scored this cycle). Overall task summary reflects only pviz and solo for this task; the reused baseline is tracked at the cross-language level.
