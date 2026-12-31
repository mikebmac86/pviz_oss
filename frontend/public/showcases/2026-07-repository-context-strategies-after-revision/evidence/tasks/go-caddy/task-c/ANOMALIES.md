## Anomalies: Go/Caddy Task C

---

### GC-TI-001 — Raw condition JSONL absent

**Category:** `baseline_reuse`

**Runs affected:** raw (no run ID — file not present)

**Description:**
The task CLAUDE.md lists "raw | TBD" in the JSONL file path table. No raw JSONL file exists in this task directory. Only pviz (`go_caddy_pviz_taskC_run1_c0f2e464.jsonl`) and solo (`go_caddy_solo_taskC_run1_8d3fa5b0.jsonl`) are present. This is not a missing or lost file: raw was intentionally not re-run this showcase cycle, since raw investigates the same repository the 4th showcase already covered and a re-run would only replicate that prior result. The 4th showcase's raw session for this task is reused as the baseline instead. See SHOWCASE_COMPARISON_4th_vs_5th.md §0/§10 for the full methodology note.

**Impact:**
No new raw session exists for this task in the 5th showcase. Cross-condition comparisons against raw use the reused 4th-showcase raw score as the baseline rather than a same-cycle session; see the comparison memo for the caveats that follow from that (task-prompt identity across cycles is not independently confirmed).

**Attribution:**
Deliberate baseline-reuse design decision, not a harness or collection failure. Raw was not re-run for this repository this cycle by design.

**Scoring implications:**
Raw row in this task's SCORES.md is marked n/a (no new session was scored this cycle). pviz-vs-raw comparison for this task uses the reused 4th-showcase raw score, tracked at the cross-language level rather than in this task's own SCORES.md. Does not affect the validity of this task's pviz or solo scores.
