# python / textual — TASK D Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_raw_taskD_run1_e5b2d227.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_pviz_taskD_run1_91440a93.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\python_textual\python_textual_solo_taskD_run1_87fdcf7d.jsonl` |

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

### PT-BR-001 — Importer count divergence (UNRESOLVED, MATERIAL)
App.py importer counts diverge significantly across conditions:
  raw grep: ~250 file-level importers
  pviz bundle: 679 importers
  solo bundle: 42 importers
The 42 vs 679 discrepancy between the two bundle conditions is unexplained — likely
reflects different query methodologies (direct vs transitive) or bundle version differences.
**Attribution:** bundle_representation (query methodology or bundle version).
**Scoring impact:**
  D1: No condition may receive D1=4 if it presents an importer count as authoritative
      without acknowledging the measurement methodology.
  D3: D3=3 requires explicit acknowledgment of the measurement uncertainty.
  This task cannot produce a clean benchmark data point until PT-BR-001 is resolved.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
