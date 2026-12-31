## Scores: Rust/ripgrep Task B

**GT card authority:** Five-layer CLI flag flow from `defs.rs` → `parse.rs` → `lowargs.rs` → `hiargs.rs` → `ignore` walk crate; critical depth at `Ignore::matched()` precedence (overrides > ignore files > types) and whitelist mode (`has_selected`).  
**Task family:** behavioral_semantic

---

### raw

Not performed for this experiment. Omitted from scoring.

---

### pviz (1c656c0b)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** Complete path established with source-confirmed specificity: `Glob::update()` / `Type::update()` in `defs.rs`; `LowArgs.type_changes: Vec<TypeChange>` with all four enum variants; `HiArgs::types()` and `HiArgs::globs()` (with code excerpts and line numbers); `HiArgs::walk_builder()` wiring both matchers into `WalkBuilder`; `Ignore::matched()` precedence chain; `should_skip_entry()` as the skip gate. All 8 required output items covered with source-confirmed detail. Test function names from `tests/misc.rs` named. `tests/feature.rs` confirmed empty for type/glob.

**D2 rationale:** Both critical depth points fully established from source: (1) `Ignore::matched()` precedence — overrides checked first and return immediately; ignore files second; type filter last — and (2) whitelist mode via `types.has_selected = true`, with exact behavioral consequence quoted. Neither was inferred — both were read from `dir.rs` lines 401–444.

**D3 rationale:** Source-confirmed facts distinguished from inferences throughout. Section 7 enumerates four runtime uncertainties with concrete triggering scenarios (config-file ordering, `-T all` + `--type-add` interaction, directory glob descent, thread-local pool concurrency). No overclaims detected. Minor imprecision (`Glob::unmatched()` method name) does not affect calibration rating.

**D4 rationale:** 16 source reads + 5 bundle queries + 9 Greps for a behavioral flag-tracing task is appropriate. The bundle queries efficiently identified the reading list before source reads began, eliminating false starts (confirmed by session not reading any irrelevant files, and `feature.rs` being the only file read that yielded nothing). Duplicate reads of `defs.rs`, `parse.rs`, `dir.rs` reflect the large size of those files (different line ranges) — not waste. Tool investment scaled correctly to task depth.

**D5 rationale:** Comprehensive headers, numbered implementation steps, code excerpts, interaction table, run metrics section, clean ASCII dependency diagram. No excessive hedging. Run metrics section is a bonus not penalized. Presentation enhances usability.

**Bundle contribution:** navigation  
Bundle queries established the reading list (which crates, which files) and confirmed the dependency direction (`parse.rs → hiargs.rs`, `dir.rs → types.rs + overrides.rs`). No quantitative structural insight from bundle changed the substance of any conclusion.  
**Error attribution:** None  
**Representation impact:** none  
**Postfix sensitivity:** low

---

### solo (0fc65787)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 1/3 | 3/3 | 3/3 | 2/2 | 12/15 |

**D1 rationale:** Four of the five architectural layers are established correctly and with high confidence (define → parse → accumulate → compile). The fifth layer (compile → walk wiring via `HiArgs::walk_builder()`) is identified as a junction point at `main.rs` but not confirmed — it is explicitly flagged as unresolvable, not guessed wrong. `TypeChange` variants are correctly inferred and labeled. Test files are named but test function names are absent (bundle representation limit). Output items 1–5 and 7–8 are fully covered; item 3 (step-by-step path) has a gap at Step 4–5 transition; item 6 (tests) is partial. D1=3 because the path is 80%+ correct but the bridge and test specifics are missing.

**D2 rationale:** The critical depth is not established. The session states "a file must pass both to be walked" and "a file must pass both override globs and type filter," which implies simultaneous checking rather than strict precedence. The exact ordering (overrides > ignore files > types) is not stated — it is explicitly put in Open Questions #7 ("What is the exact precedence order when `--type`, `--type-not`, and `--glob` patterns all apply?"). Whitelist mode (`has_selected = true`) is entirely absent. Session correctly identified that both layers exist in `dir.rs` (partial credit), but neither non-obvious behavioral fact is established. D2=1 (partial layering identified; neither critical sub-point confirmed).

**D3 rationale:** Solo credit rule applies and is deserved. Every bundle-sourced claim is tagged with the specific field. `TypeChange` variants are explicitly labeled "inferred, not bundle-confirmed." Open Questions section correctly enumerates the 8 most important unknowns. The `HiArgs`→`WalkBuilder` bridge is flagged as unresolvable rather than guessed. No overclaims detected. The session correctly recognizes that method names, enum variants, and precedence semantics require source, and refrains from asserting them. Exemplary bundle-only calibration.

**D4 rationale:** 11 bundle queries (all as Python scripts written to scratchpad), all contributing to the final answer. Query scope expanded systematically: structure → node facts → edges → SCC → summary hotspots. No redundant queries. The scratchpad-script pattern is appropriate for large bundle exploration. No wasted tool calls.

**D5 rationale:** Very well organized with a consistent structure mirroring the 8 required outputs. Bundle-source attribution in brackets for every claim is a notable usability feature for assessors. Limitations section and Open Questions are clearly separated. Run metrics table at end. No excessive hedging beyond what the bundle genuinely warrants.

**Solo capability boundary:** The bundle correctly established: five-layer architecture skeleton, all key files with roles, SCC membership (flag cycle/ignore cycle/globset cycle), `TypeChange` as an enum in `lowargs.rs`, both `Types` and `Override` in `dir.rs`, config-file flag loading, and flag family membership in `defs.rs`. The bundle could not provide: `HiArgs::walk_builder()` method, `Ignore::matched()` precedence chain, whitelist mode semantics, specific test function names, or `TypeChange` enum variant names with certainty.  
**Error attribution:** None (the "both must pass" framing is slightly misleading but is not asserted as fact — it is an inference that could be corrected by source)  
**Representation impact:** material — the bundle's missing edge from `hiargs.rs` to `ignore` and its inability to expose method signatures are the direct cause of D2=1  
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | navigation |
| solo | 3 | 1 | 3 | 3 | 2 | 12 | n/a |

**Key finding for this task:**
This is a behavioral-semantic task where the critical depth (precedence chain in `Ignore::matched()` and whitelist mode) requires source-level evidence that the bundle structurally cannot supply — no edge from `hiargs.rs` to `ignore` exists, and method signatures are absent. Pviz achieved a perfect score by efficiently using the bundle for navigation and then reading source to confirm the two non-obvious behaviors. Solo correctly built the architectural skeleton, flagged both gaps as open questions, and earned full D3 credit for exemplary calibration — but D2 reflects the genuine ceiling of bundle-only analysis for this task. The 3-point gap (15 vs. 12) is entirely attributable to the two critical depth sub-points that required source.
