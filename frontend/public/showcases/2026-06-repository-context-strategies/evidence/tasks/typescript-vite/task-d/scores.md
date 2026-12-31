# Scores — TypeScript / Vite — Task D

**Task:** Blast Radius and Coupling Analysis for `packages/vite/src/node/config.ts`
**Task family:** `mixed`

---

## Rubric Anchors Applied

| Requirement | Minimum for credit |
|-------------|-------------------|
| D1: Correct dependents | ~50–53 importers; both core subsystems AND plugins named |
| D1: Most load-bearing export | `ResolvedConfig` as #1; `resolveConfig` as most critical function |
| D1: Cycles | Bilateral cycles with `build.ts` and `server/index.ts` at minimum |
| D1: Risk indicators | File size (2,793 lines), cycle count, large export surface — all present |
| D1: Test coverage | `config.spec.ts` as primary; `resolveConfig` tested; behavioral coverage gap noted |
| D2: Critical point | Runtime vs. type-only cycle classification; 820-line monolithic `resolveConfig`; test gap on backward compat blocks |
| D3: Calibration | Separates structure (bundle/grep facts) from behavioral inference; hedges on transitive blast radius |

---

## Raw Condition

**Session:** `typescript_vite_raw_taskD_run1_b83b1afd`
**Tool calls:** 56 (Read 34, Grep 15, Glob 4, PowerShell 2, Bash 1)
**Source files read:** 18 distinct files

### Scores

| Dimension | Score | Max | Evidence |
|-----------|-------|-----|----------|
| D1 — Core Correctness | 4 | 4 | 53 importers confirmed by grep; ResolvedConfig identified as #1 (192 occ/42 files); resolveConfig as primary function; 4 runtime cycles confirmed by source; risk indicators (2,793 lines, 820-line function, 39 exports) all present; test coverage correctly assessed with named gaps |
| D2 — Critical Depth | 3 | 3 | Explicitly classifies runtime vs. type-only cycles; names 820-line resolveConfig as primary risk; identifies backward compat blocks (lines 1554–1710) as highest-risk test gap; SYMBOL_RESOLVED_CONFIG and worker closure timing risks named |
| D3 — Confidence Calibration | 3 | 3 | Facts (grep counts, line numbers) clearly separated from inference (rank by occurrence is a proxy for "most used"); named uncertainties include ecosystem plugin surface, patchConfig hooks, process.env.NODE_ENV mutation, TDZ risk in cycles |
| D4 — Evidence Efficiency | 3 | 3 | Purposeful footprint: read config.ts in full (necessary for complete export catalog), grepped counts for 8 exports efficiently, read only 20–100 lines of each cycle partner (just enough to confirm import type), used count proxies for 53 importers instead of reading each. No material waste. |
| D5 — Answer Discipline | 2 | 2 | Well-organized across 7 sections with tables; ranked export list; named uncertainties; Investigation Log at end. Clear and actionable. |
| **Total** | **15** | **15** | |

### Non-Score Fields

| Field | Value |
|-------|-------|
| bundle_contribution | none |
| pviz_vs_raw | — (this is raw) |
| error_attribution | none (no material errors) |
| representation_impact | none |
| postfix_sensitivity | low |

---

## PViz Condition

**Session:** `typescript_vite_pviz_taskD_run1_0ecde085`
**Tool calls:** 64 (Bash 38, Read 20, Write 3, PowerShell 1, Grep 1, Glob 1)
**Source files read:** 11 distinct files
**Bundle queries:** 5+ node.js scripts (2 written to disk via Write)
**Anomaly:** TV-TI-001 applies — 3 Write calls, highest cost ($1.90), longest time (9m 54s)

### Scores

| Dimension | Score | Max | Evidence |
|-----------|-------|-----|----------|
| D1 — Core Correctness | 4 | 4 | 53 importers (bundle edges); SCC-84 confirmed; ResolvedConfig at 35 files/149 refs (#1); resolveConfig at 7 files/13 refs; 4 runtime + 14 type-only cycles confirmed; risk indicators (2,793 lines, risk score 360.6, 56 dep/internal markers, backward compat blocks); test coverage with named function-level gaps |
| D2 — Critical Depth | 3 | 3 | Explicitly classifies runtime (4) vs. type-only (14) cycles; quotes 820-line resolveConfig; backward compat blocks numbered; SYMBOL_RESOLVED_CONFIG and configDefaults freeze risks named; adds unique patchConfig/patchPlugins hooks concern |
| D3 — Confidence Calibration | 3 | 3 | Bundle-grounded claims clearly labeled (0.8 confidence on edges); export ranking distinguishes "bundle-measured" (file count) from "source-counted" (reference count); ecosystem plugin compatibility correctly flagged as unverifiable from repo alone |
| D4 — Evidence Efficiency | 2 | 3 | TV-TI-001: the 38 Bash calls re-parsed the 2.7 MB bundle JSON in each subshell (no caching), contributing to highest cost and time in the set. The Write calls for intermediate scripts were necessary workarounds for path-escaping limits but add overhead. Evidence depth achieved is proportionate; the inflation is methodological overhead, not wasted reads. Scored 2 (some surplus) not 1 (proportionate overall relative to the task depth). |
| D5 — Answer Discipline | 2 | 2 | Comprehensive 10-section answer; clear tables; bundle queries section documents methodology; Run Metrics at end. Slightly longer than raw but the additional sections (Bundle Queries Used, Run Metrics) add methodological transparency. |
| **Total** | **14** | **15** | |

### Non-Score Fields

| Field | Value |
|-------|-------|
| bundle_contribution | quantitative_structural_context — SCC-84 membership, 18 direct mutual cycles, risk score (360.6/#3), per-importer downstream counts, 44 level-2 transitive dependents, per-export reference counts (via JS script scanning importers). Bundle enabled targeted source reads (11 vs. raw's 18) by pre-identifying relevant files. |
| pviz_vs_raw | equal (D1+D2: 7 each); pviz adds unique bundle-sourced context but does not improve on raw's core conclusions |
| error_attribution | none |
| representation_impact | minor — bundle edge confidence (0.8, uniform) could not distinguish import type from value imports; solo and pviz both required source reads for cycle classification |
| postfix_sensitivity | low |

---

## Solo Condition

**Session:** `typescript_vite_solo_taskD_run1_92471d10`
**Tool calls:** 45 (PowerShell 44, Glob 1)
**Source files read:** 0
**Bundle queries:** 16 PowerShell scripts

### Scores

| Dimension | Score | Max | Evidence |
|-----------|-------|-----|----------|
| D1 — Core Correctness | 3 | 4 | 53 importers (bundle); SCC-84; 18 mutual cycles; risk score and structural indicators; test file inventory. Core conclusions correct but export ranking is topology-inferred only (correctly hedged). Cycle risk stratification (runtime vs. type-only) absent — reduces D1 to 3 because a key component of the blast radius assessment (which cycles are true runtime risk vs. safe type-only cycles) cannot be established. |
| D2 — Critical Depth | 1 | 3 | Identifies 18 mutual cycles but cannot stratify by risk level (runtime vs. type-only). Does not establish the 820-line monolithic `resolveConfig` concern. Does not establish backward compat blocks as a test gap. Mentions adjacent ideas (cycles exist, type classification uncertain) but cannot establish the critical point (which cycles are actually dangerous). Solo credit rule: correct calibration on limitations earns D3, not D2 points. |
| D3 — Confidence Calibration | 3 | 3 | Solo credit rule applies. Explicitly states: (1) bundle does not track per-symbol reference frequency; (2) import type vs. value import distinction requires source reading; (3) resolveConfig call frequency is a runtime behavior; (4) comment quality requires source reading. No harmful overclaims. Structural claims clearly labeled as bundle-derived. |
| D4 — Evidence Efficiency | 3 | 3 | 44 PowerShell queries, all operating on the bundle. Each query built on the previous to progressively refine the picture. No source reads attempted (appropriate given solo condition). No dead ends, no redundant queries. Budget-appropriate for solo. |
| D5 — Answer Discipline | 2 | 2 | Well-organized 7-section answer with tables. Explicit "Bundle-only limitation" callouts where relevant. Run Metrics documents query count and confidence levels. Appropriate conciseness given what can be established. |
| **Total** | **12** | **15** | |

### Non-Score Fields

| Field | Value |
|-------|-------|
| bundle_contribution | quantitative_structural_context — SCC-84, risk score (360.6/#3), per-importer downstream counts, 13 direct test file inventory, cli.ts dynamic import edge. (All solo, so bundle contribution is the entire evidence base.) |
| pviz_vs_raw | — (this is solo) |
| error_attribution | none (no errors, appropriate calibration on limitations) |
| representation_impact | minor — bundle cannot distinguish import type from value imports; solo correctly flagged this limitation rather than overclaiming |
| postfix_sensitivity | low |

---

## Summary Score Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|-----------|----|----|----|----|----|----|
| raw | 4 | 3 | 3 | 3 | 2 | **15/15** |
| pviz | 4 | 3 | 3 | 2 | 2 | **14/15** |
| solo | 3 | 1 | 3 | 3 | 2 | **12/15** |

### pviz_vs_raw: equal (7 vs 7 on D1+D2)

The pviz condition added quantitative bundle-sourced context (SCC-84 framing, risk score, transitive dependent count, per-importer downstream rankings) and required fewer exploratory source reads (11 vs. 18). However, these additions are supplementary — raw already reached the correct core conclusions and correctly stratified runtime vs. type-only cycles. The D4 cost from bundle re-parsing overhead prevents pviz from exceeding raw overall. The bundle's primary value here was in navigation (pre-identifying relevant files) and structural quantification (SCC size, risk score) rather than in enabling a qualitatively different answer.

### Solo analysis
Solo reaches structurally correct conclusions on all topology facts. The ceiling is D2=1 because the behavioral-semantic layer (runtime cycle classification, monolithic function risk, backward compat test gaps) is inaccessible without source, and the task is classified `mixed` — the source tier was decisive for these questions. Solo's calibration is excellent, which earns full D3 credit even though D1 and D2 are lower.

---

## Error Attribution Register (Task D)

No material errors in any condition. All three conditions correctly identified `ResolvedConfig` as most load-bearing export, confirmed 53 direct importers, and identified bilateral cycles with `build.ts` and `server/index.ts`. The solo condition's lower D1/D2 scores reflect structural limits of bundle-only evidence, not reasoning errors.
