## Anomalies: Ruby/Huginn Task B

### RH-MH-001 — Raw condition absent

**Category:** baseline_reuse
**Runs affected:** raw (all)
**Description:** The task CLAUDE.md lists the raw JSONL file path as "TBD." No raw JSONL file is present in the task_B directory. This is not an unrun or lost session: raw was intentionally not re-run this showcase cycle, since raw investigates the same repository the 4th showcase already covered and a re-run would only replicate that prior result. The 4th showcase's raw session for this task is reused as the baseline instead. See SHOWCASE_COMPARISON_4th_vs_5th.md §0/§10 for the full methodology note.
**Impact:** No new raw session exists for this task in the 5th showcase. Cross-condition comparisons against raw use the reused 4th-showcase raw score as the baseline rather than a same-cycle session.
**Attribution:** Deliberate baseline-reuse design decision, not a harness or session-collection failure. Raw was not re-run for this repository this cycle by design.
**Scoring implications:** Raw is not scored in this task's SCORES.md. D4 comparison (pviz efficiency relative to raw) uses the reused 4th-showcase raw session rather than a same-cycle observation. The pviz vs. solo gap is unambiguous and unaffected.
