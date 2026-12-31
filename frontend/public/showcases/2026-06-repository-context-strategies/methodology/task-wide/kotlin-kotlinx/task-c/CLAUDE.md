# kotlin / kotlinx — TASK C Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\kotlin_kotlinx\kotlin_kotlinx_raw_taskC_run1_f469b9fa.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\kotlin_kotlinx\kotlin_kotlinx_pviz_taskC_run1_16b37283.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\kotlin_kotlinx\kotlin_kotlinx_solo_taskC_run1_bcb0efb9.jsonl` |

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

### KK-BR-001 — parse_status:warn for Timeout.kt (pviz session)
pviz session reported a parse warning for Timeout.kt during bundle queries.
Minor — Timeout.kt is not the primary analysis target for Task C, which focuses
on delay/timeout scheduling via Delay.kt and DefaultExecutor.kt.
**Attribution:** bundle_representation (parser warning, minor).

### KEY SCORING FINDING (confirmed from direct JSONL inspection)
pviz found two files that raw did NOT read:
  1. selects/OnTimeout.kt — implements select { onTimeout { } } integration; raw missed entirely
  2. TestCoroutineScheduler.kt — virtual-time testing for delays; raw's test coverage answer incomplete
If those files contain information relevant to D1 or D2:
  → raw D2 should be LOWER than pviz D2 (cannot be equal)
  → Confirmed: raw D2 should be 2; pviz D2 stays 3
Do not score raw and pviz equal on D2 for this task.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
