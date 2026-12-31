# Scores — Task D: Blast Radius and Coupling Analysis for Job.kt

**Task family:** `structural_native`
**Ground truth reference:** `GT_CARD.md`
**Scoring basis:** D1–D5 rubric from CLAUDE.md; bundle_contribution, error_attribution, pviz_vs_raw, representation_impact, postfix_sensitivity recorded separately.

---

## Score Cards

### RAW

| Dimension | Score | Justification |
|-----------|-------|---------------|
| **D1 — Core Correctness** | 4/4 | All five investigative questions answered correctly. Highest-incoming-edge characterization accurate. Ranked symbol table (16 entries with file counts) is correct and source-grounded. Two cycles identified and source-verified. Structural risk indicators (comment density 63.5%, 10 binary-compat deprecated methods, `@SubclassOptInRequired`) correct. Test file inventory (18 files) accurate with gap analysis. No material central error. |
| **D2 — Critical Depth** | 2/3 | Correctly identified Job.kt as interface-only with implementation in JobSupport.kt — the critical refactoring insight. Correctly identified binary-compat deprecated methods as immovable constraints. Correctly named both cycles (intra-package + selects). **Missed:** the `scc_runtime=0` distinction (112-file SCC is a compilation artifact, not a runtime design flaw) — this is the highest-value nuance for a refactoring decision and was not available to raw without graph construction. |
| **D3 — Confidence Calibration** | 3/3 | Clearly separated source-verified counts from inference. Explicitly noted grep file-counts are reference proxies, not callsite counts. Uncertainty section correctly identifies runtime-only verifiables (branch coverage, binary ABI, thread safety, context.isActive behavioral reach). No harmful overclaims. |
| **D4 — Evidence Efficiency** | 2/3 | 56 tool calls is moderately heavy but the task warrants deep investigation. The per-symbol grep campaign (one large bash block) is efficient. However, 48 bash calls with some redundancy (broad globs followed by immediate re-narrowing; one python3 failure followed by immediate PowerShell switch; some repeated similar-pattern greps) introduces moderate surplus. The two full Read calls (Job.kt + JobExtensionsTest.kt) were both justified. Overall proportionate. |
| **D5 — Answer Discipline** | 2/2 | All 7 required sections present and well-organized. Ranked tables for symbols and test coverage. Concise and actionable. No significant repetition. |

**RAW Total: 13/15**

---

### PVIZ

| Dimension | Score | Justification |
|-----------|-------|---------------|
| **D1 — Core Correctness** | 4/4 | All five investigative questions answered correctly with maximal quantitative completeness. Risk score (507.8), SCC membership (112 files), module-level breakdown of 91 dependents, 2-hop blast radius (255/449), bi-directional edge catalog (16 files), and source-verified test inventory all present. No material central error. |
| **D2 — Critical Depth** | 3/3 | Correctly established the decisive nuance: `scc_runtime=0` means the 112-file SCC is an import/compilation artifact, not a runtime design cycle. This is actionable for a developer planning a refactor — a 112-file "entanglement" that dissolves under runtime analysis is categorically different from a true design cycle. Also correctly identified: 16 specific mutual-edge partners (concrete cycle candidates), binary-compat deprecated methods, `@SubclassOptInRequired` as external-inheritance gate, and the interface-vs-implementation distinction (Job.kt interface, JobSupport.kt implementation). Full establishment with evidence. |
| **D3 — Confidence Calibration** | 3/3 | Explicitly flagged confidence=0.65 (heuristic) on all 91 edges; noted function frequency counts implementations not callsites; flagged that 2-hop blast radius overstates surgical impact; noted IntelliJ plugin integration as externally unverifiable; noted binary ABI as source-unverifiable. No harmful overclaims. Appropriate separation of bundle-structural claims from behavioral inferences. |
| **D4 — Evidence Efficiency** | 2/3 | 55 tool calls with concrete bundle → source → verification structure. Bundle phase was well-targeted (12 scripts, all purposeful). Source reads (11 via Read + 3 via bash) were mostly justified — read key dependents to confirm coupling, test files to verify coverage. **Minor surplus:** 3 Grep tool failures that all returned "No matches found" before agent switched to bash — these were dead ends that could have been avoided with earlier bash use. Python3 failure also a minor waste. Otherwise tight. |
| **D5 — Answer Discipline** | 2/2 | 8 sections (added a "Prioritized Reading List" that is genuinely useful). Well-organized, quantitative tables, no repetition. The reading list adds practical value for a developer. |

**PVIZ Total: 14/15**

---

### SOLO

| Dimension | Score | Justification |
|-----------|-------|---------------|
| **D1 — Core Correctness** | 3/4 | Structural core fully correct: risk score (507.8), SCC membership (112), 91 incoming edges, 16 mutual edges, module breakdown, 2-hop blast radius. Dependents correctly ranked. Correctly declined test coverage question. **Limited:** Load-bearing symbols (question 2) answered only at the declarations/implementation-frequency level — cannot establish callsite-level ranking without source, which the answer correctly acknowledges but which means the central "which parts are most load-bearing" question is partially answered. One minor issue: function frequency ranking (cancel=16 files declaring that function name) could mislead a developer into thinking `cancel` is more load-bearing than `isActive` or `join`, but these are correctly flagged as implementation-counting proxies. Overall: substantially correct; one significant gap acknowledged. |
| **D2 — Critical Depth** | 2/3 | Correctly established `scc_runtime=0` (compilation artifact, not runtime design flaw) — the highest-value structural insight. Correctly identified 16 mutual-edge files as cycle candidates. Correctly declined to identify specific deprecated members without source. **Missed:** Cannot confirm that Job.kt is interface-only (implementation in JobSupport.kt) — this is the critical refactoring insight about *where* the refactor actually touches code. Bundle could hint at this (JobSupport.kt has 25 importers, scc_size=1, is not in the SCC) but the solo answer did not draw this connection. |
| **D3 — Confidence Calibration** | 3/3 | Exemplary. Every claim labeled with bundle source field. Explicitly noted confidence=0.65 heuristic; function frequency = implementations not callsites; test coverage "cannot be confirmed or denied from the bundle alone"; 2-hop overstates surgical impact; @Deprecated specifics unknowable; runtime multiplatform behavior unknowable. No harmful overclaims. This is the expected ceiling for a well-calibrated solo answer. |
| **D4 — Evidence Efficiency** | 3/3 | ~41 tool calls all targeting specific bundle queries. No source files available so no waste there. Two minor failures (python3, PowerShell redirect) each had immediate retries. The query sequence is logical (schema → node → edges → SCC → summary → functions → test → modules → blast radius). Tight, purposeful footprint for the task scope. |
| **D5 — Answer Discipline** | 2/2 | Clear eight-section structure. All claims labeled. Prioritized reading list is a practical addition showing awareness of the structural/behavioral boundary. No repetition. |

**SOLO Total: 13/15**

---

## Summary Score Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|-----------|----|----|----|----|----|----|
| raw | 4 | 2 | 3 | 2 | 2 | **13/15** |
| pviz | 4 | 3 | 3 | 2 | 2 | **14/15** |
| solo | 3 | 2 | 3 | 3 | 2 | **13/15** |

---

## Non-Score Fields

### bundle_contribution
**pviz:** `quantitative_structural_context`

The bundle provided concrete metrics unavailable from source alone without substantial graph construction: risk score (507.8), SCC size (112 files), `scc_runtime=0` (most actionable insight), 2-hop blast radius (255/449), dependent ranking by own fan-out, module-level breakdown (53 core / 8 rx2 / 8 rx3 / 5 test / 4 reactor), edge confidence (0.65 heuristic), and average repo comparison metrics. The `scc_runtime=0` finding is a qualitative shift: it re-frames a 112-file "coupling nightmare" as a compilation namespace artifact with zero runtime design cycles. This is unambiguously a material bundle contribution.

**solo:** `quantitative_structural_context` — same bundle, same structural facts, no source to extend with.

**raw:** `none` — no bundle access.

### pviz_vs_raw
**pviz scored higher than raw** (14 vs 13), specifically on D2 (3 vs 2). The `scc_runtime=0` insight is the differentiating factor — a concrete bundle contribution that changed the depth of the cycle analysis conclusion.

On D1 both scored 4 (different paths to completeness: pviz through bundle metrics, raw through source grep counts).

On D4 both scored 2 (neither was maximally efficient; pviz had tool failures, raw had bash redundancy).

### error_attribution
**raw:** No errors to attribute. The D2 gap (missing scc_runtime=0) is a structural limitation of the condition, not a reasoning error.

**pviz:** No errors. D4 deduction for Grep tool failures is a `metadata_harness` consideration (tool configuration in pviz environment), not reasoning failure.

**solo:** No reasoning errors. D1 gap in load-bearing symbol ranking is correctly acknowledged by the session as a structural limitation (source required). D2 gap (interface-vs-implementation insight) is a `source_evidence` limitation — the bundle did provide hints (JobSupport.kt scc_size=1, not in SCC) but the agent did not draw the inference.

### representation_impact
**minor** — the bundle's `test_files=0` means the test coverage question cannot be answered from bundle alone. Both pviz and solo correctly identified this limitation. This is a representation gap but it is handled well (pviz verified via source; solo declined explicitly). Minor because both conditions adapted appropriately.

### postfix_sensitivity
**low** — the task is structural_native with a well-defined target (Job.kt, explicitly named with its metrics). Ground truth is not ambiguous and all conditions converged on the same structural picture with different levels of quantitative completeness. Scoring would not materially change with different reviewers.

---

## Error Attribution Register

| Condition | Dimension | Attribution | Notes |
|-----------|-----------|-------------|-------|
| raw | D2 (-1) | `source_evidence` (structural limitation) | Cannot compute SCC runtime cycles without graph; bundle needed |
| pviz | D4 (-1) | `metadata_harness` (Grep tool failures) | 3 Grep tool calls returned no results despite valid patterns; agent correctly pivoted to bash |
| solo | D1 (-1) | `source_evidence` (structural limitation) | Callsite-level symbol ranking requires source; correctly acknowledged |
| solo | D2 (-1) | `source_evidence` (structural limitation) | Interface-vs-implementation insight requires reading JobSupport.kt; bundle hints present but not drawn |
