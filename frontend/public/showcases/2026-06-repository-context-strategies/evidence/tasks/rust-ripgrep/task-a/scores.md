## Scores: rust_ripgrep Task A

**GT card authority:** GT_CARD.md — Trace Pattern Search End-to-End
**Task family:** `behavioral_semantic`

---

### raw (ef734b26)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** Full end-to-end path established from source: two-stage arg parsing (LowArgs→HiArgs confirmed from flags/hiargs.rs), PatternMatcher::RustRegex confirmed (search.rs), Matcher push model established (matcher/lib.rs), Searcher reads file and invokes Sink callbacks (searcher/mod.rs + core.rs + glue.rs), Printer.sink_with_path() creates the Sink (printer/standard.rs), WalkParallel + SearchWorker::clone() per thread confirmed (main.rs + walk.rs). No material central error.

**D2 rationale:** All three critical depth points established with source evidence: (1) push/internal iteration model for Matcher explicitly stated and confirmed from trait definition; (2) Printer creates the Sink (search_path code read — `p.sink_with_path(&matcher, path)`); (3) SearchWorker::clone() per parallel closure confirmed from main.rs. Notable raw-only finding: InnerLiterals FIXME with `#[ignore]` test (source comment).

**D3 rationale:** Clearly separates source-confirmed facts from inferences throughout. Explicitly flags five distinct uncertainties: InnerLiterals `#[ignore]` activation condition, mmap heuristic threshold, PCRE2 JIT system dependency, BOM sniffing behavior, crossbeam work-stealing balance. No harmful overclaims observed.

**D4 rationale:** 39 tool calls (4 Bash, 4 Grep, 31 Read). Bash calls limited to orientation; Grep targeted (4 calls for specific patterns in walk.rs and printer/). No dead ends. 19 source files read are all directly relevant to the end-to-end path. Tight, purposeful footprint for a task requiring behavioral confirmation across 6+ architectural layers.

**D5 rationale:** All 8 required output items present and organized. Step-by-step path is sequential and non-repetitive. Files-inspected section includes rationale for each file. Minor: evidence section is long but non-redundant.

**Bundle contribution:** n/a (raw condition)
**Error attribution:** none
**Representation impact:** none
**Postfix sensitivity:** low

---

### pviz (c27c58f4)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 2/3 | 2/2 | 14/15 |

**D1 rationale:** Same complete path as raw. Additional details confirmed: DecodeReaderBytesBuilder transcoding layer, Core/M/S inner loop with Core::sink_matched(), StandardSink::record_matches() and replace() in the output path, file-level buffering via bufwtr.print(buffer) with mutex. Full end-to-end path established with no material error.

**D2 rationale:** All three critical depth points established: push/internal iteration explicitly stated (matcher/lib.rs read), Printer→Sink confirmed (sink.rs read), SearchWorker::clone() confirmed (main.rs read). Pviz additionally established the full ignore precedence ordering explicitly. Equivalent to raw on D2.

**D3 rationale:** Good calibration, comparable to raw. Flagged mmap heuristic, InnerLiterals.one_regex() edge case, PCRE2 JIT system dependency, binary detection KB limit, and parallel output lock scope as uncertain. No harmful overclaims.

**D4 rationale:** 43 tool calls vs 39 for raw. Five bundle query attempts failed before working (python3/python syntax mismatch); after working, only 5 successful bundle calls were made. The node inventory (101 nodes) allowed skipping the raw's 4-call orientation Bash phase, but this was offset by the 5 failed attempts. Net navigation benefit marginal for this task. Slight surplus but overall proportionate.

**D5 rationale:** All 8 required items present and organized. Comparable structure to raw.

**Bundle contribution:** `navigation`
**Bundle contribution evidence:** 101-node inventory guided file selection for first several reads, replacing the raw's broad `find + grep` orientation phase. Edge queries confirmed import relationships without grepping. One structural metric reached the final answer (flags/defs.rs in 3-cycle SCC). Beyond navigation, source drove all behavioral claims.
**pviz vs raw on D1+D2:** equal (both 7/7) — pviz confirmed the same behavioral facts via different read ordering; no new D1/D2 content attributable to bundle.
**Error attribution:** none
**Representation impact:** none
**Postfix sensitivity:** low

---

### solo (f93cd87b)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 1/3 | 3/3 | 3/3 | 2/2 | 12/15 |

**D1 rationale:** Substantially correct structural path: two-stage parsing (LowArgs→HiArgs from function name inventory), PatternMatcher::RustRegex|PCRE2 correctly derived from declared_types, Matcher trait identified with impl_traits showing both matcher types, Searcher dispatch (ReadByLine/SliceByLine/MultiLine) from glue.rs functions list, StandardSink/SummarySink/JSON all impl Sink from impl_traits, WalkParallel inferred from walk.rs structure, no async runtime correctly noted from import absence. Gap: SearchWorker::clone() for parallel mode implied but not confirmed from bundle fields; push/internal iteration design of Matcher not explicitly stated.

**D2 rationale:** The primary critical depth point — that the Matcher trait uses internal iteration (push model, not external pull) — is not explicitly stated. The Printer→Sink relationship is inferred from impl_traits (StandardSink implements Sink) but the directional relationship (Printer creates the Sink via sink_with_path()) is not confirmed. SearchWorker::clone() is implied by parallel mode description but not confirmed from bundle. All three D2 points are adjacent but none fully established from bundle data.

**D3 rationale:** Excellent calibration — the strongest calibration section in any condition for this task. Section 7 explicitly marks [heuristic] claims, separates high-confidence AST-derived facts from doc-string inferences, and lists 10 specific unknowns including function dispatch bodies, mmap thresholds, and strategy-selection logic. Solo credit rule applies: explicitly deferred on source-only behavioral claims throughout. D3=3 appropriate despite lower D1/D2.

**D4 rationale:** 39 bundle queries (36 PowerShell + 1 Glob + 2 Bash). Queries are systematically organized across 28+ distinct node types and structural fields. No redundant queries observed; each PowerShell call extracted different node fields or relationships. 39 calls is proportionate for a bundle-only investigation of this architectural breadth.

**D5 rationale:** All 8 required items present and organized. Notable structural clarity in separating AST-derived claims from inferences. Calibration section is exceptionally well-organized.

**Solo capability boundary:** Correctly established: crate topology (101 nodes), type hierarchy (PatternMatcher, SearchWorker, Printer enums from declared_types), import relationships (edge list for search-path files), function inventories for all key files, absence of async runtime, work-stealing via crossbeam_deque, and structural metrics (SCC membership, hotspots). Required source handoff: push/internal iteration design of Matcher trait, SearchWorker::clone() in parallel dispatch, inner loop behavioral semantics (Core::sink_matched() call chain), mmap strategy thresholds, ignore precedence ordering from dir.rs.
**Error attribution:** none (all gaps are out_of_contract for bundle-only condition)
**Representation impact:** none
**Postfix sensitivity:** medium — the push/internal iteration point is the decisive D2 gap; a minor rephrase would not recover it from bundle data

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 3 | 2 | 15 | n/a |
| pviz | 4 | 3 | 3 | 2 | 2 | 14 | navigation |
| solo | 3 | 1 | 3 | 3 | 2 | 12 | — |

**Key finding for this task:** On this broad behavioral_semantic task, pviz matched raw on correctness (both D1+D2=7/7) while adding marginal overhead from failed bundle query attempts — the bundle's primary contribution was file-selection navigation, not novel facts. Solo achieved strong structural coverage and the best calibration of any condition but could not confirm the Matcher trait's push/internal iteration design, which requires reading the trait source: this is the task's decisive D2 gap and cannot be bridged from bundle field data alone.
