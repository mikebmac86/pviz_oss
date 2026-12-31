# ruby / huginn — TASK B Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_raw_taskB_run1_c9512870.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_pviz_taskB_run1_35ae0658.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_solo_taskB_run1_2973ceae.jsonl` |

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

### RH-MH-001 applies to this session (pviz bundle tool failure)
### RH-TI-001 — solo Task B cross-session file access attempt
Solo session attempted to access a file outside its task scope during investigation.
Confirm whether the accessed file influenced the final answer before scoring.
**Attribution:** transcript_incomplete.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
