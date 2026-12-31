# java / micrometer — TASK B Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\java_micrometer\java_micrometer_raw_taskB_run1_068bbc6a.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\java_micrometer\java_micrometer_pviz_taskB_run1_8ee3a896.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\java_micrometer\java_micrometer_solo_taskB_run1_80fafa0d.jsonl` |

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

### Solo Task B — high tool count (75 calls, 7m 46s API time)
Highest solo API time in the java_micrometer set. Verify whether the volume of
exploration produced proportionate depth or reflected navigational difficulty.
Check for redundant searches in the tool call trace.
**Attribution:** scoring_followup (D4 assessment).

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
