# Rust / ripgrep — Language Assessment Context

**Language:** Rust
**Repository:** ripgrep
**Source JSONL directory:** `C:\Users\user\Desktop\4th_showcase\results\rust_ripgrep\`

This CLAUDE.md is loaded for all task assessments within this language directory.
Task-specific JSONL file paths are in each task's CLAUDE.md.

---

## Known Language-Level Anomalies

### RR-BR-001 — Missing inter-crate edges (Task D) — MATERIAL
crates/core/ importers of crates/ignore/src/lib.rs are absent from the bundle's
edge list. Specifically missing: hiargs.rs, haystack.rs, search.rs from crates/core/.
Bundle reports 7 direct importers; true count is at least 10.
Solo cannot detect this gap. Pviz can (and did) detect it via source cross-audit.
**Attribution:** bundle_representation (inter-crate edge coverage gap).
**Scoring impact:** Solo Task D blast radius answer is systematically incomplete by
the bundle's own limitation. Credit solo for correctly reporting bundle facts; note
the gap as representation_impact=material. Pviz receives source_bundle_self_audit
credit if it discovers the gap.

---

## Bundle Notes

Bundle accessible in all pviz sessions. RR-BR-001 is the primary bundle representation concern.

---

## Scope Constraint

Assessments for this language are split across four task directories (task_A through task_D).
Each task directory is an independent assessment unit. Do not write cross-task outputs
to this language directory — synthesize only after all four tasks are complete.
