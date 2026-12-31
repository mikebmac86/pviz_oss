# go / caddy — TASK D Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_raw_taskD_run1_3bb01b2f.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_pviz_taskD_run1_9b05fafe.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\go_caddy\go_caddy_solo_taskD_run1_2e47aba0.jsonl` |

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

### Reference structural_native task — post-fix era, clean data point
go_caddy Task D is post-fix era. Meta.json figures are reliable.
This is the clearest go_caddy data point: pviz reduced tool calls by ~30
while matching raw accuracy; both solo and pviz delivered risk=206.9, SCC=1.
Raw had the highest tool count (75 calls) for any go_caddy session.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
