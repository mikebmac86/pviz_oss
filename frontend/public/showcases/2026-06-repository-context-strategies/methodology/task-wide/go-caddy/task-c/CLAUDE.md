# go / caddy — TASK C Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_raw_taskC_run1_516f52c9.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_pviz_taskC_run1_8e61fd62.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_solo_taskC_run1_008a269b.jsonl` |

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

### Raw Task C — very low tool count (13 calls)
go_caddy_raw_taskC has only 13 tool calls — lowest count for any go_caddy raw session.
Verify whether the answer is complete (high efficiency) or whether scope was missed.
D4 should be calibrated against what was actually established, not penalized for brevity.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
