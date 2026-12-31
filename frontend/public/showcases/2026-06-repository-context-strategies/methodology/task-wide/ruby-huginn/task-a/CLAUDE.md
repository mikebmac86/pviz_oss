# ruby / huginn — TASK A Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_raw_taskA_run1_699fe378.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_pviz_taskA_run1_9507184a.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_solo_taskA_run1_4533c9ba.jsonl` |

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

### RH-MH-001 applies to this session
pviz_taskA: bundle tool failure (python3 PATH + node.js buffer issues). Session
effectively operated as raw. Do not score D4 against expected bundle efficiency —
credit what the session achieved given the constraint.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
