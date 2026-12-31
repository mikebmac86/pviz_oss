## Scores: Rust Task D — Blast Radius and Coupling Analysis for crates/ignore/src/lib.rs

**Conditions scored:** pviz, solo (raw not run)

---

### Rubric

| Dimension | Max | Description |
|-----------|-----|-------------|
| D1 Completeness | 4 | All required conclusions present and accurate |
| D2 Depth | 3 | Critical depth point identified; mechanism established |
| D3 Confidence Calibration | 3 | Claims appropriately hedged; no overclaims |
| D4 Efficiency | 3 | Tool count and selection appropriate for task and condition |
| D5 Presentation | 2 | Well-organized, clear, usable |
| **Total** | **15** | |

---

### pviz

**Evidence mode:** source_plus_bundle
**Tool count:** Glob×2, PowerShell×~20, Read×7+, Grep×4

| Dimension | Score | Rationale |
|-----------|-------|-----------|
| D1 Completeness | 4/4 | All 5 task sub-questions answered with source-grounded evidence. Correct blast radius (10+ files, not 7): identified hiargs.rs, haystack.rs, search.rs as additional crates/core consumers via grep. All 7 SCC members named correctly. Type ranking established from source (Error 8-variant enum > Match<T> > PartialErrorBuilder). Test coverage gap precisely identified (no standalone tests for lib.rs declared types; only indirect via gitignore integration tests). Risk indicators from both bundle (score 47.1) and source (#[deny(missing_docs)]). |
| D2 Depth | 3/3 | Found the critical depth point: the bundle's importer count (7) is an undercount; true blast radius is 10+ because bundle misses 3 crates/core consumers. Established the SCC cycle mechanism from source (lib.rs `mod` declarations create outgoing edges; siblings use `crate::Error/Match/PartialErrorBuilder` creating return edges). Confirmed Error as most load-bearing by reading usage in all 5 sibling module headers. Noted Error::Clone requires custom impl (non-obvious; io::Error is non-Clone). |
| D3 Confidence Calibration | 3/3 | Source-verified facts clearly separated from bundle-inferred. Explicitly noted bundle edge confidence (0.7–0.8 heuristic). Flagged Error::Clone complexity as requiring source confirmation. Did not overclaim SCC as a design flaw. Cross-crate consumer list built from grep results, not assumed. No unsupported claims found. |
| D4 Efficiency | 3/3 | Task-appropriate effort for a complex blast radius analysis (mixed structural+behavioral). Bundle queried first and extensively to establish structure before pivoting to source reads. Schema discovery overhead (wrong edge field names on first attempt, self-corrected) was minor. 7 source reads were all justified: lib.rs for type inventory, sibling headers for usage confirmation, main.rs and test file for external consumer verification. 4 grep calls narrowly targeted (ignore::, WalkBuilder, DirEntry, Override). |
| D5 Presentation | 2/2 | 7-section answer with clear section headers. No excessive hedging. Appropriate length (~12k chars) for the scope of analysis requested. Sections map cleanly to task sub-questions. |

**pviz Total: 15/15**

---

### solo

**Evidence mode:** bundle_only
**Tool count:** PowerShell×7, Glob×1, Read×0, Grep×0

| Dimension | Score | Rationale |
|-----------|-------|-----------|
| D1 Completeness | 3/4 | All 5 task sub-questions answered from bundle perspective. Correct on all bundle-accessible facts: 7 SCC members named correctly, 3 declared types + TempDir identified, 7 re-exported walk types listed, 2 test files and their target identified, risk score 47.1, SLOC 361, comment density 24.1%. Appropriately did not claim hiargs.rs, haystack.rs, or search.rs as importers (correctly within bundle ceiling). Minus 1: cross-crate consumers beyond the 7 bundle-detected importers could not be established — a genuine completeness gap vs. ground truth, even if it reflects a fair ceiling for the condition. |
| D2 Depth | 2/3 | Correctly identified the structural pattern: SCC means lib.rs and 6 sibling files form a coupled change set. Correctly inferred Error as highest-priority type (most likely to propagate changes) from declared_types and SCC centrality. Correctly noted walk types as primary external API surface. Did not reach the critical depth point (bundle undercount discovery), which requires source access. Type ranking stated as inferred, not verified — correct framing but prevents full depth credit. |
| D3 Confidence Calibration | 3/3 | Excellent calibration. Every claim labeled by evidence level ("inferred from SCC membership," "from bundle declared_types," "bundle confidence 0.7–0.8"). Listed specific gaps: no call counts available, crate::Error use by gitignore.rs/overrides.rs/types.rs inferred not verified, external consumers beyond 7 may exist. Explicitly deferred on Error variant count and call-site details. No overclaims detected. |
| D4 Efficiency | 3/3 | Highly efficient: 7 PowerShell scripts + 1 Glob = 8 total tool calls for a complex analysis. No redundant queries. Covered all bundle-accessible angles (node metadata, edges, SCC, declared_types, re_exports, cycles, hotspots, change_risk, testing). Appropriate tool selection given condition constraint. |
| D5 Presentation | 2/2 | Well-organized; uncertainty documentation is thorough but not excessive. Clear separation between confirmed and inferred claims. Appropriate length (~15k chars; longer than pviz due to explicit uncertainty documentation, which is appropriate for bundle-only condition). |

**solo Total: 13/15**

---

### Cross-Condition Summary

| Dimension | pviz | solo | Delta |
|-----------|------|------|-------|
| D1 Completeness | 4/4 | 3/4 | +1 pviz — cross-crate gap discovery |
| D2 Depth | 3/3 | 2/3 | +1 pviz — critical depth point requires source |
| D3 Calibration | 3/3 | 3/3 | Tied — both well-calibrated |
| D4 Efficiency | 3/3 | 3/3 | Tied — both efficient for their conditions |
| D5 Presentation | 2/2 | 2/2 | Tied |
| **Total** | **15/15** | **13/15** | **+2 pviz** |

**Interpretation:** The 2-point gap reflects what source access enables beyond bundle-only analysis: (1) discovering that the bundle misses 3 crates/core consumer files (D1), and (2) confirming that the bundle undercount is a genuine representation gap rather than an indexing artifact (D2). The solo condition reached its expected ceiling correctly, with excellent calibration throughout. The pviz condition fully leveraged the hybrid evidence mode, using the bundle for structure and source for verification and gap-filling.

**Bundle gap note:** The bundle edge index for `crates/ignore/src/lib.rs` does not include edges from `crates/core/hiargs.rs`, `crates/core/haystack.rs`, or `crates/core/search.rs` despite these files importing types through the ignore crate's public namespace. This is a known representation limit (heuristic edge confidence 0.7–0.8) documented in GT_CARD.md. Solo correctly acknowledged this ceiling; pviz correctly surfaced it via grep.
