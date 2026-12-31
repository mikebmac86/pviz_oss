# python / textual — TASK C Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_raw_taskC_run1_5462c616.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_pviz_taskC_run1_9151c515.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_solo_taskC_run1_329342e8.jsonl` |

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

### pviz Task C — API time vs wall time discrepancy
Wall time for pviz_taskC = 53m 18s; API time = 4m 0s.
The assessor stepped away during this session. Use API time (4m 0s) only.
Wall time is noise for this session and must not be used for D4 comparison.
**Attribution:** metadata_harness (user idle time, not session inefficiency).

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
