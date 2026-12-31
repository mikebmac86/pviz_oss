# typescript / vite — TASK C Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\typescript_vite\typescript_vite_raw_taskC_run1_ff8241c2.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\typescript_vite\typescript_vite_pviz_taskC_run1_0e906c68.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\typescript_vite\typescript_vite_solo_taskC_run1_6c5803f4.jsonl` |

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

### TV-MH-001 — pviz_taskC meta.json records task=A (harness artifact)
The filename typescript_vite_pviz_taskC_run1_0e906c68.jsonl is canonical.
Verify that the session content is a Task C assessment (not Task A).
meta.json task field is wrong; filename and session content take precedence.
**Attribution:** metadata_harness.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
