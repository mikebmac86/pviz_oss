# TypeScript / Vite — Language Assessment Context

**Language:** TypeScript
**Repository:** Vite
**Source JSONL directory:** `C:\Users\user\Desktop\4th_showcase\results\typescript_vite\`

This CLAUDE.md is loaded for all task assessments within this language directory.
Task-specific JSONL file paths are in each task's CLAUDE.md.

---

## Known Language-Level Anomalies

### TV-MH-001 — pviz_taskC meta.json records task=A (should be C)
Filename is canonical per CLAUDE.md. The session content confirms this is a Task C
assessment. Use the filename for task identification, not meta.json.
**Attribution:** metadata_harness.

### TV-TI-001 — pviz_taskD Write=3 anomalous file writes
The pviz Task D session made 3 Write calls during investigation. Likely intermediate
analysis files. The writes coincide with the highest cost (\.90) and longest API
time (9m 54s) in the set despite only ~20 source reads.
**Attribution:** transcript_incomplete.
**D4 impact:** Score D4 against effective evidence depth, not inflated total cost.

---

## Bundle Notes

Bundle accessible in all pviz sessions. TV-MH-001 affects task field in meta.json for Task C pviz only.

---

## Scope Constraint

Assessments for this language are split across four task directories (task_A through task_D).
Each task directory is an independent assessment unit. Do not write cross-task outputs
to this language directory — synthesize only after all four tasks are complete.
