# Kotlin / kotlinx.coroutines — Language Assessment Context

**Language:** Kotlin
**Repository:** kotlinx.coroutines
**Source JSONL directory:** `C:\Users\user\Desktop\4th_showcase\results\kotlin_kotlinx\`

This CLAUDE.md is loaded for all task assessments within this language directory.
Task-specific JSONL file paths are in each task's CLAUDE.md.

---

## Known Language-Level Anomalies

### KK-BR-002 — Missing test nodes in bundle (Task B solo)
Test file nodes for the Flow API are not fully indexed in the bundle, making it
impossible for solo to fully answer test-coverage questions from bundle alone.
Solo should be credited for flagging this limitation, not penalized.
**Attribution:** bundle_representation.

### KK-BR-001 — parse_status:warn for Timeout.kt (Task C pviz)
The pviz session reported a parse warning for Timeout.kt. Minor — Timeout.kt is
not the primary analysis target for Task C. Note in Task C anomalies if relevant.
**Attribution:** bundle_representation (parser warning).

---

## Bundle Notes

Bundle was accessible in all pviz sessions.

---

## Scope Constraint

Assessments for this language are split across four task directories (task_A through task_D).
Each task directory is an independent assessment unit. Do not write cross-task outputs
to this language directory — synthesize only after all four tasks are complete.
