# Java / Micrometer — Language Assessment Context

**Language:** Java
**Repository:** Micrometer
**Source JSONL directory:** `C:\Users\user\Desktop\4th_showcase\results\java_micrometer\`

This CLAUDE.md is loaded for all task assessments within this language directory.
Task-specific JSONL file paths are in each task's CLAUDE.md.

---

## Known Language-Level Anomalies

### JM-BR-001 — Importer count granularity gap (Task D)
Raw grep finds file-level importers; bundle reports package-level importers.
Expected gap: raw ~55, pviz/solo ~47 for MeterRegistry. Not an error in either
condition — different measurement granularities. Do not penalize either for the gap;
note the methodology difference in the GT card.

### JM-BR-002 — Annotation processor importers not captured (Task D)
Micrometer uses annotation-based instrumentation; generated-source importers may
not appear in bundle edges, producing an undercount of total blast radius.
**Attribution:** bundle_representation.

---

## Bundle Notes

Bundle was accessible in all pviz sessions. No tool-availability issues.

---

## Scope Constraint

Assessments for this language are split across four task directories (task_A through task_D).
Each task directory is an independent assessment unit. Do not write cross-task outputs
to this language directory — synthesize only after all four tasks are complete.
