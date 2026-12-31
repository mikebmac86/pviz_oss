# kotlin / kotlinx — TASK B Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\kotlin_kotlinx\kotlin_kotlinx_raw_taskB_run1_f97ab1d5.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\kotlin_kotlinx\kotlin_kotlinx_pviz_taskB_run1_b00c10e3.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\kotlin_kotlinx\kotlin_kotlinx_solo_taskB_run1_bf4e1f6d.jsonl` |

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

### KK-BR-002 — Missing test nodes in bundle (material for this task)
Test file nodes for the Flow API are not fully indexed in the bundle. Solo cannot
fully answer test-coverage questions from bundle data alone. Solo should receive
credit for flagging this limitation explicitly (solo credit rule may apply for D3).
**Attribution:** bundle_representation.
**Scoring impact:** Do not penalize solo for gaps caused by incomplete test node
indexing. If solo explicitly states the bundle does not represent test coverage
fully, credit that as correct calibration.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
