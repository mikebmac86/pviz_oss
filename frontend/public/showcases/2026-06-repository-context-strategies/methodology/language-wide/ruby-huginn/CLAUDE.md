# Ruby / Huginn — Language Assessment Context

**Language:** Ruby
**Repository:** Huginn
**Source JSONL directory:** `C:\Users\user\Desktop\4th_showcase\results\ruby_huginn\`

This CLAUDE.md is loaded for all task assessments within this language directory.
Task-specific JSONL file paths are in each task's CLAUDE.md.

---

## Known Language-Level Anomalies

### RH-MH-001 — pviz bundle tool failure (all four pviz sessions)
In all four pviz sessions, python3 was not in the Bash PATH and 
ode.js hit a
buffer overflow reading the full bundle JSON. Sessions adapted with partial workarounds
(Ruby runtime, targeted node.js queries). Task A pviz effectively operated as raw.
**Attribution:** metadata_harness (tool environment, not bundle quality).
**D4 impact:** pviz sessions carry friction overhead not present in raw or solo.
Score D4 for pviz relative to what the session actually achieved given the constraint.

---

## Bundle Notes

Bundle access was unreliable across all pviz sessions due to RH-MH-001. Task D pviz had the most successful bundle access via targeted node.js queries.

---

## Scope Constraint

Assessments for this language are split across four task directories (task_A through task_D).
Each task directory is an independent assessment unit. Do not write cross-task outputs
to this language directory — synthesize only after all four tasks are complete.
