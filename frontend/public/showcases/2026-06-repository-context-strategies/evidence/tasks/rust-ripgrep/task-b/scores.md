# Scores — rust/ripgrep Task B: Trace a CLI Flag Through to Search Behavior

**GT card authority:** GT_CARD.md — source-grounded five-stage pipeline, precedence ordering in dir.rs, file-name-only semantics in types.rs, LowArgs/HiArgs distinction, integration test references in tests/misc.rs. All five required conclusions must be present for D1=4.  
**Task family:** mixed

---

## raw (231c72a6)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3 | 3 | 3 | 3 | 2 | 14/15 |

**D1 rationale:** The pipeline is complete and source-confirmed across all behavioral stages. Precedence ordering (overrides > ignore files > types), file-name-only for `--type`, full-path for `--glob`, LowArgs/HiArgs distinction with field names and TypeChange variants — all four of the first GT card required conclusions are present. The only gap is integration test coverage: the session read unit tests in `defs.rs` and `types.rs` but never reached `tests/misc.rs`. The 12 integration tests (file_types, glob, glob_negate, etc.) are absent. This is a limited gap that does not undermine the pipeline narrative. D1=3.

**D2 rationale:** Both critical depth points are fully established from source: (1) the priority chain in `dir.rs` (overrides first, then gitignore rules, then type matcher last) was confirmed by reading `dir.rs` at offset 386; (2) file-name-only matching for `--type` vs. full-path matching for `--glob` was confirmed from reading `types.rs` and `overrides.rs`. These two facts are the decisive subtleties of the task — a surface-level answer would report only that these flags filter files, without explaining the relative precedence or the scope difference. Both are established with source evidence. D2=3.

**D3 rationale:** Section 7 of the final answer explicitly flags four uncertainties with appropriate specificity. Claims in sections 1–6 are tied to named source files and offset reads. The session made a deliberate stopping decision on `gitignore.rs` and documented it in the investigation log rather than flagging it as an unknown. No harmful overclaims identified. The minor failure to mention that integration tests were not read is a coverage gap (D1), not a calibration failure (D3). D3=3.

**D4 rationale:** 32 tool calls (21 reads, 9 greps, 2 globs) to read 11 files covering the full pipeline. For a behavioral mixed task requiring source investigation across two crates, this is a tight and purposeful footprint. The 9 Grep calls were used for target location (not redundant exploration) and every file read contributed to the answer. D4=3.

**D5 rationale:** Final answer includes eight structured sections: concise summary, reading list, 8-step implementation path, ASCII config-type diagram, flag interactions table, tests, uncertainties, and files inspected. Well-organized and non-repetitive. D5=2.

**Bundle contribution:** n/a (raw condition)  
**Error attribution:** source_evidence — session chose to search for tests in `types.rs` and `hiargs.rs` rather than reading the integration test file directly. No reasoning error; the test coverage gap reflects a search routing decision.  
**Representation impact:** none  
**Postfix sensitivity:** low

---

## pviz (f63095c8)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 3 | 2 | 15/15 |

**D1 rationale:** All five GT card required conclusions are present. Pipeline is complete with source line number references throughout. Precedence ordering confirmed at dir.rs:411. File-name-only confirmed at types.rs:261. LowArgs/HiArgs distinction with fn types() (hiargs.rs:1186) and fn globs() (hiargs.rs:1210). Integration tests: 12 tests identified from reading `tests/misc.rs` (file_types, file_types_all, file_types_negate, glob, glob_negate, glob_case_insensitive, etc.). Additional supplementary finding (explicit-path bypass via haystack.rs:131) strengthens the answer without introducing error. No material central error. D1=4.

**D2 rationale:** Both critical depth points established with source line numbers. Dir.rs:411 confirmed the overrides-first precedence; types.rs:261 confirmed filename-only matching. Same evidence quality as raw, with the additional precision of line number anchoring. D2=3.

**D3 rationale:** Section 7 flags four uncertainties with appropriate scope. Claims throughout are traceable to specific source reads. The `--type-add must precede --type` claim in flag interactions is approximately correct (TypeChange variant ordering matters during HiArgs conversion) and not a harmful overclaim — it would benefit from a minor hedge but is not factually wrong. No systematic calibration failure. D3=3.

**D4 rationale:** ~37 tool calls (19 reads, 5 greps, 2 globs, 11 PowerShell). The 11 bundle queries included one dead end (wrong edge field names corrected on second attempt). Source read count is slightly lower than raw (19 vs. 21) while covering more unique files (10 vs. 11, but including the consequential misc.rs and haystack.rs that raw missed). The bundle overhead (11 PowerShell calls) is proportionate to a pviz session — it guided file selection and yielded the haystack.rs discovery. D4=3.

**D5 rationale:** Comprehensive 12-section answer with line number references, 12 integration tests named, explicit uncertainties. Well-organized and actionable. D5=2.

**Bundle contribution:** navigation  
**Bundle contribution evidence:**  
(1) Node list (101 nodes) provided complete file inventory before any source reads — the session identified `haystack.rs` as a pipeline-relevant node and subsequently read it, discovering the explicit-path bypass not found by raw.  
(2) Function inventories for 8 files confirmed `fn types()`, `fn globs()`, and `fn walk_builder()` in `hiargs.rs` before reading, enabling targeted offset reads.  
(3) Edge queries confirmed core→ignore crate structural relationships, supporting pipeline narrative and guiding read ordering.  
The bundle did not change the behavioral conclusions (those came from source reads identical to raw's) but materially extended the reading list to include `tests/misc.rs` and `haystack.rs`, closing raw's D1 gap.

**pviz vs raw on D1+D2:** higher (7 vs. 6) — difference is D1 (4 vs. 3). The pviz session read `tests/misc.rs` via bundle-guided navigation; raw's test search was confined to unit test files.  
**Error attribution:** none  
**Representation impact:** none  
**Postfix sensitivity:** low

---

## solo (95f43cea)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 2 | 1 | 3 | 2 | 2 | 10/15 |

**D1 rationale:** Three of five GT card required conclusions established from bundle: (1) end-to-end pipeline stages correctly identified (defs.rs → parse.rs → lowargs.rs → hiargs.rs → walk.rs/dir.rs); (2) LowArgs/HiArgs distinction with function names confirmed; (3) all major actor files located. Missing: (4) precedence ordering not confirmed (correctly deferred); (5) file-name-only semantics not confirmed; (6) integration test names invisible (bundle reports 0 functions for macro-based test files). The structural backbone is correct, but the behavioral tier — which constitutes the GT card's critical depth — is absent. For a mixed task, the structural contribution is substantial; the behavioral tier is where solo reaches its ceiling. D1=2.

**D2 rationale:** The session identified the critical question (it explicitly flagged "Override vs. Types precedence: cannot be confirmed without reading the Ignore::matched() implementation") and located the relevant function. It correctly names `Ignore::matched()` as the site of the precedence decision. However, it cannot establish the ordering, cannot confirm file-name-only behavior, and provides no source evidence for the behavioral critical depth. Identifies the adjacent idea (knows where the answer lives) without establishing the critical point. D2=1.

**D3 rationale:** Solo credit rule applied. The session uses `[inference]` and `[bundle-reported]` labels consistently throughout sections 1–5. A dedicated "Bundle-Only Limitations" section lists 5 structural constraints. Seven uncertainties explicitly enumerated. The session correctly declined to assert precedence ordering ("cannot be confirmed without reading") rather than guessing from function names. TypeChange variants and LowArgs field names are correctly labeled as inference. The test file limitation (0 functions visible for macro-based tests) is correctly identified. No systematic overclaiming. D3=3.

**D4 rationale:** 52 tool calls total (2 Glob, 1 Bash failed, 27 PowerShell, 22 Write). For a bundle-only session on a behavioral task, the 22-script iteration is comprehensive but includes notable overhead: 2 failed PowerShell heredoc attempts, 1 failed Bash call, and 1 failed script (`query10.py` fixed with `query10b.py`). The failed attempts add ~5 wasted calls. The scope of investigation (21 distinct queries covering all pipeline files, edges, test files, risk/hotspot summaries) is thorough given the task family and bundle-only constraint, but the overhead from failed execution attempts prevents D4=3. D4=2.

**D5 rationale:** Ten clearly labeled sections including an investigation log, explicit bundle-only limitations, and `[inference]` annotations throughout. Organized and transparent. The investigation log and limitations section add length but also add genuine value for a solo answer (they explain what the reader should treat as confirmed vs. inferred). D5=2.

**Solo capability boundary:** The bundle correctly established all pipeline stage actors, their file locations, function names at each stage, and inter-crate import edges. It could not establish method body semantics (precedence ordering, file-name-only vs. full-path), struct field names, enum variant names, integration test function names (macro-based tests invisible to static analysis), or config file injection behavior. The boundary was correctly identified and applied.

**Error attribution:** out_of_contract — the behavioral tier gaps (D1=2, D2=1) reflect the source-unavailable condition, not reasoning failures or bundle misrepresentation. Inference labels were used appropriately for items beyond bundle reach.  
**Representation impact:** minor — macro-based integration tests are invisible to static analysis in the bundle (0 functions reported for `tests/misc.rs`); this is expected behavior, not a bundle defect. Solo correctly detected and named this gap.  
**Postfix sensitivity:** low

---

## Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | 3 | 3 | 3 | 3 | 2 | 14/15 | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15/15 | navigation |
| solo | 2 | 1 | 3 | 2 | 2 | 10/15 | n/a |

**Key finding for this task:**  
Pviz achieved a measurable D1 advantage over raw by extending its reading list to include `tests/misc.rs` and `haystack.rs` — files the bundle node inventory surfaced before source reads began. This is a clean navigation contribution: the bundle helped pviz find what raw missed (integration tests) without changing the behavioral conclusions (which still required source in both conditions). Solo correctly bounded its uncertainty and delivered the structural tier accurately, demonstrating that the bundle is sufficient for architectural orientation on this task but inadequate for the behavioral facts that constitute the decisive depth.
