# python / textual — TASK A Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_raw_taskA_run1_3d669da8.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_pviz_taskA_run1_6f307691.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_solo_taskA_run1_d212e396.jsonl` |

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

### Raw Task A — high tool count (94 calls, 9m 24s API time)
Highest tool count in python_textual. Verify whether exploration was targeted or
involved significant dead-end redundancy. D4 assessment is important here.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
