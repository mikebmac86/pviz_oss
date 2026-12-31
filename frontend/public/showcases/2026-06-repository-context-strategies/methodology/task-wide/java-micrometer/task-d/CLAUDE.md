# java / micrometer — TASK D Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\java_micrometer\java_micrometer_raw_taskD_run1_cbbd1461.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\java_micrometer\java_micrometer_pviz_taskD_run1_ab01b6eb.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\java_micrometer\java_micrometer_solo_taskD_run1_277441a9.jsonl` |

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

### JM-BR-001 — Importer count granularity gap
Raw grep finds file-level importers; bundle reports package-level importers.
Expected gap: raw ~55, pviz/solo ~47 for MeterRegistry. Not an error — different
measurement granularities. Note in GT card; do not penalize either condition.
### JM-BR-002 — Annotation processor importers not captured
Generated-source importers may not appear in bundle edges (undercount of blast radius).
**Attribution:** bundle_representation.

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
