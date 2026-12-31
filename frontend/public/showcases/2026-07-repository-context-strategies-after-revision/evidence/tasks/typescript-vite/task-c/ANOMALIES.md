# Anomalies — TypeScript/Vite Task C

## TS-MH-001: GT Card Used Superseded API Names

**Category:** metadata_harness  
**Runs affected:** GT card only (both pviz and solo sessions unaffected)  
**Description:** GT_CARD.md was initially drafted using `ModuleNode` and `ModuleGraph` as the primary type names. The current Vite codebase uses `EnvironmentModuleNode` and `EnvironmentModuleGraph` as the per-environment types; `ModuleNode`/`ModuleGraph` are backward-compat shims in `packages/vite/src/node/server/mixedModuleGraph.ts`. The pviz session correctly identified the current API.  
**Impact:** No scoring distortion. The GT card's required conclusions described the correct concepts (boundary detection fields, traversal, invalidation) — the type naming did not affect what was scored. pviz's use of current names was treated as more accurate than the GT card, not as an error.  
**Attribution:** GT card drafted from prior knowledge without source verification of the current API layer.  
**Scoring implications:** None. Noted for calibration consistency across tasks.

---

## TS-MH-002: Raw Condition Not Performed

**Category:** metadata_harness  
**Runs affected:** Task C (no raw JSONL)  
**Description:** The raw condition was not run for this experiment. Only pviz and solo sessions exist.  
**Impact:** Cannot compute pviz vs. raw delta on D1+D2 or D4 efficiency comparison.  
**Attribution:** Experiment design decision.  
**Scoring implications:** None — raw slot marked "not performed" in SCORES.md. pviz vs. raw comparison field left as "Cannot compare — raw not performed."
