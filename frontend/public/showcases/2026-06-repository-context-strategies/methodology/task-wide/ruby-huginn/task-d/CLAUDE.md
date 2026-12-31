# ruby / huginn — TASK D Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_raw_taskD_run1_3ee70970.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_pviz_taskD_run1_4654f2b9.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_solo_taskD_run1_36a498dc.jsonl` |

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

### RH-MH-001 applies to pviz (bundle tool failure — partial mitigation)
Task D pviz had better bundle access than Tasks A–C for this language, but still
constrained. Score D4 relative to what was achievable.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
