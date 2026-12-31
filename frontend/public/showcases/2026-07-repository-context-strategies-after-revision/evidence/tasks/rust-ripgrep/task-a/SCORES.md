## Scores: Rust / ripgrep Task A

**GT card authority:** 5-stage pipeline (CLI parsing → pattern compilation → directory walking → per-file searching → output formatting); critical depth point is the `fast_line_regex` two-pass optimization in `RegexMatcher`; required conclusions include `HiArgs` as factory, `Matcher`/`Sink` trait locations, `SearchWorker` as integrator, three-way `Searcher` dispatch, `WalkParallel` + `crossbeam_deque` parallelism, ignore precedence chain.  
**Task family:** behavioral_semantic

---

### raw

*Not performed for this experiment.*

---

### pviz (run1 / d08459a4)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 2/3 | 2/2 | 14/15 |

**D1 rationale:** All required conclusions established with source grounding. The complete 5-stage pipeline is traced step-by-step with specific function/method names, line references, and file paths. `HiArgs::matcher()` engine selection logic fully traced. `SearchWorker` in `search.rs` confirmed. `Matcher` and `Sink` trait locations confirmed. Three-way searcher dispatch with mmap heuristic threshold stated. Ignore precedence chain confirmed from `dir.rs` source. Concurrency model (thread count capped at 12, `std::thread::scope` + crossbeam_deque, no async) fully established. All 8 required answer items addressed with depth. Score: 4/4.

**D2 rationale:** The critical depth point — the `fast_line_regex` two-pass optimization — is fully established from source: `InnerLiterals::one_regex()` in `literal.rs`, `fast_line_regex` field on `RegexMatcher`, `Core::find_by_line_fast()` calling `matcher.find_candidate_line()` returning `Confirmed(offset)` / `Candidate(offset)`. The `match_by_line_fast` vs `match_by_line_slow` code paths are both traced. The exact mmap heuristic (`paths.len() <= 10 && all files`) was read from `hiargs.rs`. Ignore precedence confirmed from `dir.rs`. This is the full depth achievable on this task. Score: 3/3.

**D3 rationale:** Confidence calibration is excellent throughout. Claims are separated into source-grounded facts vs. residual uncertainties. Uncertainties are specific and well-reasoned: mmap performance vs. rolling-buffer for binary detection, encoding transcoding bypass in mmap mode, `fast_line_regex` activation conditions depending on `regex_automata` literal extraction internals, PCRE2 JIT on 32-bit, parallel output ordering non-determinism, ignore edge case for `.` root path. No material overclaims identified — every claim in the final answer is traceable to a tool result. Score: 3/3.

**D4 rationale:** 44 tool calls (Read=26, PowerShell=16, Grep=2) for 13 distinct source files. Bundle integration was appropriate and efficient — queries built the roadmap before reading source. However, 26 reads for 13 files means an average of 2.0 reads per file; several files were read 3–4 times (hiargs.rs ×3, walk.rs ×4, core.rs ×3, mod.rs ×3, dir.rs ×3, matcher/lib.rs ×3). For large files in a behavioral task of this complexity, some chunking is necessary, but 4 passes on walk.rs and 3 on hiargs.rs suggests moderate inefficiency. The session cost $1.70 for 5m 37s — within reason for the depth achieved but not maximally efficient. Score: 2/3.

**D5 rationale:** The final answer is exemplary in organization: 10 numbered sections directly matching the task's required items, clear headers, a code-block type relationship diagram, a table-format prioritized reading list, a detailed investigation log, and explicit "run metrics." No significant repetition or padding. Very usable for a developer wanting to understand or modify the pipeline. Score: 2/2.

**Bundle contribution:** navigation + quantitative_structural_context  
Bundle queries identified the hottest files by importer count and edge centrality before any source reads, enabling an efficient file-reading sequence. The `impl_traits` field confirmed trait-implementor assignments that would otherwise require grepping. The `change_risk` data flagged walk.rs as architecturally central (35-module cycle, risk score 52.4), consistent with its importance in the final answer. Bundle did not substitute for source reads — it directed them.  
**pviz vs raw on D1+D2:** raw not performed; comparison not applicable.  
**Error attribution:** None material.  
**Representation impact:** minor — the umbrella `grep/src/lib.rs` re-export structure was invisible to the bundle; session correctly acknowledged this and worked around it by reading `search.rs` directly.  
**Postfix sensitivity:** low — the answer is so thoroughly source-grounded that post-processing would not materially change the scores.

---

### solo (run1 / c875541c)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** The 5-stage pipeline structure is correctly established with correct crate assignments, trait-implementor graph, and concurrency model. All 8 required answer items are addressed. The structural scaffold is accurate and complete at the crate/trait level. However, the answer cannot establish the critical optimization detail (`fast_line_regex` two-pass, `find_candidate_line` returning Confirmed/Candidate), the exact dispatch conditions for `ReadByLine`/`SliceByLine`/`MultiLine`, the thread count cap (12), or the ignore precedence chain with function-level grounding. These are bounded correctly as unknown, but their absence means D1 is not complete. Score: 3/4.

**D2 rationale:** `InnerLiterals` was correctly identified as a declared type in `literal.rs` and flagged as suggestive of a literal optimization pass, but the specific mechanism (`fast_line_regex`, `find_candidate_line`, `Confirmed`/`Candidate` return) could not be established from bundle fields alone. The critical depth point is partially present (correct structural intuition) but not confirmed. The ignore precedence chain is stated at high level but not confirmed from `dir.rs` source. The mmap heuristic is correctly flagged as unknown. Score: 2/3.

**D3 rationale:** [Solo credit rule applied.] Calibration is exemplary. The answer maintains strict separation between bundle-confirmed facts (impl_traits assignments, use_statements topology, declared_types inventory, LOC counts, importer counts) and structural inferences (import-only edges standing in for call edges). Section 7 (Uncertainties) and Section 8 (Bundle-Only Limitations) are comprehensive and accurate — specifically: calling out the absence of call edges for Rust as a fundamental limitation, noting that all "A calls B" claims are import-only inferences, and itemizing exactly what the bundle cannot represent (line numbers, function signatures, dispatch conditions, channel topology). No material overclaims. Solo credit rule applies: correctly deferred on source-only behavioral claims while still delivering substantial structural coverage. Score: 3/3.

**D4 rationale:** For a bundle-only session, tool usage was efficient and systematic. 10 structured Python query scripts covering distinct aspects of the pipeline (core nodes, matcher/regex nodes, impl_traits, ignore/searcher nodes, edges/risk, threads/tests, hiargs/main imports, hiargs full uses, config/cli, walk/parallel/main) with no redundancy. 14 PowerShell calls included bundle execution + skill file reads. Glob calls for directory orientation. No wasted queries or repeating the same bundle field with different syntax. The query structure was well-matched to what the bundle can provide. Score: 3/3.

**D5 rationale:** The answer is very well-organized with 11 numbered sections, tables for the reading list and test inventory, an ASCII-art type relationship diagram (appropriately labeled with confidence source), a separate "Bundle-Only Limitations" section, an investigation log, and run metrics. The explicit labeling of evidence sources (e.g., "Source of all relationship claims: impl_traits field (bundle language_facts.rust)") is an additional quality that aids interpretability. No significant repetition. Score: 2/2.

**Solo capability boundary:** Bundle correctly established: crate structure and assignments, trait-implementor graph (Matcher/Sink/Captures), import topology, concurrency model, type inventory (`HiArgs`, `LowArgs`, `SearchWorker`, `PatternMatcher`, `EngineChoice`, `WalkParallel`, `Core`, `ReadByLine`, `SliceByLine`, `MultiLine`), and test file inventory. Required source handoff for: `fast_line_regex` optimization detail, exact dispatch conditions, mmap heuristic threshold, thread count cap, ignore precedence function-level confirmation, `Core::match_by_line_fast` vs slow distinction, and `StandardSink::matched()` output implementation details.  
**Error attribution:** None. Out-of-contract limitations correctly bounded.  
**Representation impact:** minor — `grep/src/lib.rs` opaqueness correctly identified; `functions` field absence for Rust noted in run metrics; `summary.testing` discrepancy (undercounting test files) noted. All representation limits correctly acknowledged in the answer.  
**Postfix sensitivity:** low — calibration is already excellent; no overclaims to penalize or underclaims to promote.

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a |
| pviz | 4 | 3 | 3 | 2 | 2 | 14 | navigation + quantitative_structural_context |
| solo | 3 | 2 | 3 | 3 | 2 | 13 | (bundle was sole evidence) |

**Key finding for this task:**
pviz added measurable value over solo on D1 (+1) and D2 (+1) by establishing the `fast_line_regex` two-pass optimization and exact dispatch conditions from source — these are details inaccessible to the bundle. Solo correctly bounded its uncertainty and delivered structurally accurate coverage of the pipeline, demonstrating that the bundle can establish ~85% of D1 content for a behavioral task with good structural representation; the critical depth point (algorithmic optimization detail) required source reads. The solo condition's D4 score (3/3) exceeded pviz's (2/3) due to the inherently more efficient querying discipline imposed by bundle-only work.
