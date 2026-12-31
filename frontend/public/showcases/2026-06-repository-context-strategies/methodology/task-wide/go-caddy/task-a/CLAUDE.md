# go / caddy — TASK A Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_raw_taskA_run1_23ab8ea5.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_pviz_taskA_run1_d57efde9.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_solo_taskA_run1_497eac55.jsonl` |

## Assessment Procedure

Run /assess-task then /score-task from this directory.

**Step order (non-negotiable):**
1. Read the task prompt from the raw JSONL (first user message — type=="user")
2. Write GT_CARD.md before opening any condition's final answer
3. Assess each condition independently (tool calls, source reads, bundle queries, final answer)
4. Write ASSESSMENT.md
5. Score each condition against the GT card — write SCORES.md
6. Write ANOMALIES.md if task-level anomalies are found

## Task-Level Anomalies

### GC-MH-001 — Pre-fix harness era (cache-read token summing error likely applies)
go_caddy Task A is in the pre-fix era. Meta.json token totals and cost figures
may be distorted by the cache-read summing error.
**D4 scoring:** Use tool-call counts from JSONL transcript ONLY. Do not use
meta.json cost or token totals for any D4 comparisons for this task.
**Attribution:** metadata_harness (known harness bug).

### GC-MH-002 — pviz_taskA meta.json records task=1 (harness artifact)
Filename go_caddy_pviz_taskA_run1_d57efde9.jsonl is canonical.
Verify session content confirms Task A scope.
**Attribution:** metadata_harness.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
