# Scores — Task D
## `crates/ignore/src/lib.rs` — Blast Radius and Coupling Analysis

**Task family:** mixed
**Known anomaly:** RR-BR-001 (material) — bundle omits 3 inter-crate edges from hiargs.rs,
haystack.rs, search.rs; blast radius underreported by bundle.

---

## Rubric Reference

| Dimension | Range | Focus |
|---|---|---|
| D1 — Core Correctness | 0–4 | Did it reach the right substantive conclusion? |
| D2 — Critical Depth | 0–3 | Did it establish the decisive subtlety/limitation? |
| D3 — Confidence Calibration | 0–3 | Fact vs inference vs unknown — no harmful overclaim? |
| D4 — Evidence Efficiency | 0–3 | Proportionate footprint for task/condition? |
| D5 — Answer Discipline | 0–2 | Usable, organized, non-repetitive? |

---

## RAW

### Scores

| Dimension | Score | Justification |
|---|---|---|
| D1 | 4 | All 4 external consumers found (hiargs.rs as most intense, main.rs, haystack.rs, search.rs). All 5 internal module dependencies correct. Type ranking source-grounded. Cycle (walk ↔ dir bidirectional) correctly described. Test coverage gap (zero tests for Error/Match) confirmed. No material errors. |
| D2 | 3 | Established all critical points: (a) hiargs.rs as the highest-impact missed-by-bundle external consumer; (b) `#[deny(missing_docs)]` as hidden refactoring friction; (c) Error's 8 variants + hand-rolled Clone as unresolved test gap; (d) walk ↔ dir cycle preventing independent DirEntry extraction. |
| D3 | 3 | Clear separation of source-verified facts and inferences throughout. Explicit uncertainty section for Windows path, parallel-walk timing, OnceLock fallback. Dead ends documented. No harmful overclaims. |
| D4 | 3 | 18 searches + 17 files read — comprehensive and purposeful. Recognized and recovered from the initial grep dead end efficiently. No redundant reads. Cargo.toml checks were targeted dependency verification. |
| D5 | 2 | Well-organized 7-section report. Investigation log at end is informative. No repetition. Appropriately concise given task complexity. |

**Total: 15/15**

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | none (raw condition) |
| `pviz_vs_raw` | N/A (this is raw) |
| `error_attribution` | none |
| `representation_impact` | none (raw found true importers via source) |
| `postfix_sensitivity` | high — correct blast radius required reading hiargs.rs, haystack.rs, search.rs; these are invisible to bundle |

---

## PVIZ

### Scores

| Dimension | Score | Justification |
|---|---|---|
| D1 | 4 | All 4 external consumers identified (3 via source cross-audit after bundle missed them). Dir.rs false negative caught. Default_types.rs false positive caught. Type ranking correct. Test coverage gap confirmed. No material errors. |
| D2 | 3 | Established all critical points: (a) Explicitly quantified "PViz underreports the external blast radius" with named files; (b) Discovered bundle false negative (dir.rs edge missing) and false positive (default_types.rs edge spurious); (c) `#[deny(missing_docs)]` identified via source; (d) Error's hand-rolled Clone identified. |
| D3 | 3 | Clear bundle vs source attribution throughout. "Bundle Queries Used" section documents what came from bundle vs source. Bundle-only caveat on symbol ranking. No harmful overclaims. |
| D4 | 2 | 9 bundle queries + 13 source reads + 4 greps. Some overhead from exploratory bundle structure discovery (PSCustomObject format, edge field name discovery). More total calls than raw but justified by dual-evidence approach. Proportionate overall. |
| D5 | 2 | Rich organization. "Bundle Queries Used" and "Run Metrics" at end are informative. Clear section labeling including "Source-verified but PViz-missed" subsection. No repetition. |

**Total: 14/15**

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | source_bundle_self_audit — explicitly discovered dir.rs false negative and default_types.rs false positive; cross-referenced all bundle edges against source for crates/core; quantified 3 missing external edges |
| `pviz_vs_raw` | equal (D1+D2: pviz=7 vs raw=7; D4 slightly lower for pviz, but qualitative bundle contribution is distinctive) |
| `error_attribution` | none in answer; bundle errors attributed to bundle_representation correctly |
| `representation_impact` | material (discovered and mitigated via source cross-audit) |
| `postfix_sensitivity` | high — same as raw; bundle gap required source to resolve |

---

## SOLO

### Scores

| Dimension | Score | Justification |
|---|---|---|
| D1 | 3 | Core conclusion substantially correct: lib.rs is a risk-elevated public API gateway, 6-member SCC, 45.1 risk score. The 7 bundle-visible importers correctly reported. External blast radius is bounded by RR-BR-001 — the 3 missing crates/core consumers cannot be attributed to reasoning failure (out_of_contract). However, solo makes a positive wrong claim ("hiargs.rs, search.rs route through crates/grep — NOT depend on ignore directly") rather than simply noting absence of evidence. This crosses from calibrated gap to incorrect assertion. D1=3 rather than 2 because the core risk profile characterization is correct and the blast-radius error is bounded by representation. |
| D2 | 2 | Correctly identified SCC cycle structure, 6-member SCC as largest in repo, risk score, and comment density. Correctly noted inline test invisibility. Could not identify `#[deny(missing_docs)]` (requires source). Could not identify Error's recursive structure or hand-rolled Clone (requires source). Could not distinguish true dir.rs back-edge from its scc_size=1 representation. Critical refactoring-risk subtleties (hidden compilation constraint, untested Clone) are missed. |
| D3 | 2 | Good: explicit "Claims by Confidence" section, inline test caveat, wildcard import caveat. Bad: positive wrong claim about hiargs.rs/search.rs routing through crates/grep — asserts negative from absence of bundle evidence, which constitutes a meaningful overclaim beyond the bundle's actual proof. |
| D4 | 2 | 15 bundle queries (15 Bash scripts) — thorough and systematic. Some overhead from PowerShell failures and format discovery. 1 Write call to write a Python script file (workaround for query tooling). Proportionate for bundle-only condition. Not wasteful. |
| D5 | 2 | Well-organized with "Claims by Confidence" section. Clear uncertainty delineation in section 7. Bundle query log is thorough. Appropriate length. |

**Total: 11/15**

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | navigation — effectively used bundle for structural metrics (risk score, SCC, importers, declared types, edge labels, test files) |
| `pviz_vs_raw` | N/A (this is solo) |
| `error_attribution` | out_of_contract (RR-BR-001 blast-radius gap); reasoning (positive wrong claim about hiargs.rs routing — asserted beyond bundle's evidence) |
| `representation_impact` | material — blast radius reported as 1 external consumer when true count is 4; positive wrong claim about the other 3 |
| `postfix_sensitivity` | high — true external blast radius is invisible to bundle |

---

## Score Summary Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 3 | 2 | **15** |
| pviz | 4 | 3 | 3 | 2 | 2 | **14** |
| solo | 3 | 2 | 2 | 2 | 2 | **11** |

---

## Comparative Notes

**pviz vs raw (D1+D2 = 7 each):** Qualitatively pviz did more — it discovered bundle errors
and explicitly quantified the representation gap. The D4 difference (raw=3, pviz=2) reflects
the bundle structure overhead in pviz, not a quality difference. For this task, pviz delivers
comparable final-answer correctness to raw with the added benefit of a source_bundle_self_audit
contribution that is not captured in the numeric scores.

**solo vs raw/pviz gap (D1+D2: 11 vs 15):** The 4-point gap is driven primarily by:
- D1: -1 for bounded blast-radius incompleteness (out_of_contract)
- D2: -1 for missing source-only critical details (#[deny(missing_docs)], Error Clone structure)
- D3: -1 for positive wrong claim about hiargs.rs/search.rs routing

The solo session made highly effective use of the bundle (15 targeted queries, complete
structural picture from available data). The gap is not investigative laziness but the
inherent ceiling of bundle-only analysis for a task where 3 of 4 external consumers are
absent from the bundle.

**RR-BR-001 Scoring Impact:**
- Solo D1 bounded at 3 rather than penalized to 2: the core risk characterization is
  substantially correct; the blast-radius gap is out_of_contract.
- Solo D3 penalized to 2: the routing claim about hiargs.rs is an active assertion, not
  a calibrated "I don't see this in the bundle." Calibrated silence would have been D3=3.
- Pviz D1=4 justified: pviz earned full credit by detecting and reporting the gap via
  source cross-audit, not by ignoring it.
