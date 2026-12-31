# Python / Textual — Language Assessment Context

**Language:** Python
**Repository:** Textual
**Source JSONL directory:** `C:\Users\user\Desktop\4th_showcase\results\python_textual\`

This CLAUDE.md is loaded for all task assessments within this language directory.
Task-specific JSONL file paths are in each task's CLAUDE.md.

---

## Known Language-Level Anomalies

### PT-BR-001 — Importer count divergence for App.py (Task D) — UNRESOLVED
Raw grep ~250 file-level importers; pviz bundle 679; solo bundle 42.
The 42 vs 679 discrepancy between the two bundle-based conditions is unexplained
and may reflect different query methodologies, bundle versions, or scope (direct
vs transitive). This is the most significant unresolved measurement discrepancy
in the dataset.
**Attribution:** bundle_representation (query methodology or bundle version).
**D1/D3 impact for Task D:** No condition should claim a definitive importer count
without acknowledging the measurement methodology. D3 requires explicit acknowledgment
of the discrepancy; D1 cannot be 4 if the count is presented as authoritative.

---

## Bundle Notes

Note: python_textual_pviz_taskC wall time = 53m 18s vs API time = 4m 0s — assessor stepped away. API time is the correct duration metric.

---

## Scope Constraint

Assessments for this language are split across four task directories (task_A through task_D).
Each task directory is an independent assessment unit. Do not write cross-task outputs
to this language directory — synthesize only after all four tasks are complete.
