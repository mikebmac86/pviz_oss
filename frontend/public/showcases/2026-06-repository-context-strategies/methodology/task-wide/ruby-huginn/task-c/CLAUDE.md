# ruby / huginn — TASK C Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_raw_taskC_run1_36425461.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_pviz_taskC_run1_e02947b8.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\ruby_huginn_solo_taskC_run1_94984449.jsonl` |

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

### RH-MH-001 applies to pviz (bundle tool failure)
pviz_taskC had the most successful bundle access via targeted node.js queries,
but still had limited bundle data relative to a full-function pviz session.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
