# Anomaly Register — TypeScript / Vite — Task D

---

## TV-TI-001 — PViz Task D: Anomalous Write Calls and Inflated Cost

**ID:** TV-TI-001
**Attribution:** transcript_incomplete
**Condition:** pviz
**Session:** `typescript_vite_pviz_taskD_run1_0ecde085`

### Description

The pviz Task D session made **3 Write tool calls** during investigation. The session also has the **highest cost ($1.90)** and **longest API time (9m 54s)** of any typescript_vite session.

Write calls:
1. `query_exports.js` — JavaScript script to count per-export reference frequency across all non-test importer source files, by regex-scanning each file for each export name.
2. `query_transitive.js` (first version) — JavaScript script for BFS traversal of reverse edges to find level-2 transitive dependents.
3. `query_transitive.js` (rewrite) — Rewritten to handle bundle JSON parsing via `JSON.parse(fs.readFileSync(...))` in ConvertFrom-Json-compatible format.

These were intermediate analysis tools written to the pviz agent working directory (`vite-pviz-agent/`), executed via Bash (`node query_exports.js`, `node query_transitive.js`), and deleted at session end (`del` + `PowerShell Remove-Item`).

The scripts did not produce output files — the results were printed to stdout and captured in tool results that informed the final answer. The files were cleaned up from the agent working directory before session completion.

### Root Cause

The 38 Bash calls that executed inline `node -e "..."` scripts encountered path-escaping issues with Windows backslash paths inside Node.js string literals. Writing scripts to disk bypassed the escaping problem. The inflated cost and time are largely attributable to the 2.7 MB bundle JSON being parsed inside each Bash subshell (no cross-call caching), repeated for 38 separate Bash calls.

### D4 Scoring Impact

Per task-level CLAUDE.md and assessment rubric:
- Write calls were intermediate scratch tools, not evidence reads or output files.
- The evidence depth achieved (SCC-84, 18 cycles, export counts, transitive BFS) is proportionate to the task.
- D4 scored 2 (not 1): some overhead but proportionate overall.
- Cost and API time not used as D4 proxies — effective evidence depth used instead.

### Does Not Affect

- D1, D2, D3, D5 scores — final answer correctness and quality are unaffected by the method of bundle querying.
- bundle_contribution assessment — the Write calls enabled genuine bundle-derived findings (export reference counts, transitive depth-2 count) that are properly credited.

---

## No Other Task-Level Anomalies

The raw and solo conditions showed no anomalies. TV-MH-001 (pviz task field in meta.json = "A" should be "C") affects Task C only, not Task D.
