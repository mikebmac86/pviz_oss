# Go / Caddy — Language Assessment Context

**Language:** Go
**Repository:** Caddy
**Source JSONL directory:** `C:\Users\user\Desktop\4th_showcase\results\go_caddy\`

This CLAUDE.md is loaded for all task assessments within this language directory.
Task-specific JSONL file paths are in each task's CLAUDE.md.

---

## Known Language-Level Anomalies

### GC-MH-001 — Pre-fix harness era (Tasks A and B)
go_caddy Tasks A and B are the most likely sessions to contain pre-fix cache-read
token summing errors. Meta.json token totals for these sessions are unreliable.
**D4 scoring:** Use tool-call counts from JSONL transcript only. Do not use cost
or token totals for efficiency comparisons on Tasks A and B.
**Attribution:** metadata_harness (known harness bug, pre-fix era).

### GC-MH-002 — pviz_taskA meta.json records task=1 (should be A)
Filename is canonical. Session content confirms this is a Task A assessment.
**Attribution:** metadata_harness.

---

## Bundle Notes

Bundle accessible in all pviz sessions. Pre-fix harness era primarily affects token accounting, not answer quality.

---

## Scope Constraint

Assessments for this language are split across four task directories (task_A through task_D).
Each task directory is an independent assessment unit. Do not write cross-task outputs
to this language directory — synthesize only after all four tasks are complete.
