# typescript / vite — TASK D Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\typescript_vite\typescript_vite_raw_taskD_run1_b83b1afd.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\typescript_vite\typescript_vite_pviz_taskD_run1_0ecde085.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\typescript_vite\typescript_vite_solo_taskD_run1_92471d10.jsonl` |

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

### TV-TI-001 — pviz_taskD Write=3 anomalous file writes
pviz Task D session made 3 Write calls during investigation. This session also has
the highest cost (\.90) and longest API time (9m 54s) of any typescript_vite session
despite only ~20 source reads. The Write calls likely created intermediate analysis files.
**Attribution:** transcript_incomplete.
**D4 scoring:** Score D4 against effective evidence depth achieved, not inflated
total cost or API time. If Write calls were intermediate scratch files, they should
not count as evidence reads. Verify in transcript what the Write calls contained.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
