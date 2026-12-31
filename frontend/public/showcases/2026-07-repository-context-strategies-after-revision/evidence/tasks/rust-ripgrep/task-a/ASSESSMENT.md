## Assessment: Rust / ripgrep Task A

**Task:** Trace pattern search end-to-end — CLI parsing → pattern compilation → directory walking → per-file searching → output formatting. Final answer must include 8 structured items.

---

### pviz (run1 / d08459a4)

**Approach:** Hybrid source + bundle. Opened the `ripgrep_bundle_standard.json` first, wrote 8 PowerShell scripts querying bundle nodes/edges/hotspots to build a dependency map, then used that map to navigate source files. Read 13 distinct source files (26 Read calls including re-reads of large files in sections).

**Tool counts:** Read=26, PowerShell=16, Grep=2  
**Source files read (distinct 13):**
- `crates/core/main.rs`
- `crates/core/flags/parse.rs`
- `crates/core/flags/hiargs.rs` (3 reads)
- `crates/core/search.rs`
- `crates/matcher/src/lib.rs` (3 reads)
- `crates/searcher/src/searcher/mod.rs` (3 reads)
- `crates/searcher/src/sink.rs`
- `crates/searcher/src/searcher/glue.rs`
- `crates/searcher/src/searcher/core.rs` (3 reads)
- `crates/regex/src/matcher.rs` (2 reads)
- `crates/ignore/src/walk.rs` (4 reads)
- `crates/ignore/src/dir.rs` (3 reads)

**Bundle queries:** 13 (out of 16 PowerShell calls referenced the bundle JSON)  
**Evidence mode:** source_plus_bundle

**What the session established:**
- Complete 5-stage pipeline with exact function/method names grounded in source: `HiArgs::matcher()` engine selection logic (Default → `matcher_rust()` → `RegexMatcherBuilder::build_many()`; PCRE2 path; Auto fallback)
- `InnerLiterals::one_regex()` extracts `fast_line_regex`; `Core::find_by_line_fast()` calls `matcher.find_candidate_line()` returning `Confirmed(offset)` / `Candidate(offset)` — the two-pass optimization fully traced
- Three-way `Searcher` dispatch in `glue.rs`: `ReadByLine` (rolling `LineBuffer`), `SliceByLine` (mmap), `MultiLine` (heap buffer); mmap heuristic correctly identified: `paths.len() <= 10 && all are files`
- Ignore precedence confirmed from `dir.rs` source: Override > custom_ignore > .ignore > .gitignore > git_exclude
- Thread count: `available_parallelism()` capped at 12; forced to 1 for `--sort` or single explicit file path; WalkParallel uses `std::thread::scope` + `crossbeam_deque` work-stealing
- `SearchWorker` in `search.rs` confirmed as the integrator holding `PatternMatcher` + `Searcher` + `Printer`
- Per-thread `termcolor::Buffer` for collision-free parallel output, flushed atomically via `BufferWriter`
- `StandardSink::matched()` output details: colors, hyperlinks, `--replace` substitution, `--stats`, `--only-matching`
- Detailed test inventory by file with scope
- Appropriate uncertainties: mmap performance vs rolling-buffer for binary detection, `InnerLiterals` exact activation conditions, encoding transcoding bypass in mmap mode, PCRE2 JIT on 32-bit, parallel output ordering

**What the session missed or could not establish:**
- `grep/src/lib.rs` re-export structure acknowledged as opaque (LOC=21, no bundle content); re-export structure of umbrella crate not confirmed in source — minor since both conditions acknowledge this
- Did not explicitly read `crates/regex/src/config.rs` or `crates/regex/src/literal.rs` (mentioned but relied on `matcher.rs` context); `InnerLiterals` behavior described structurally but not fully traced through `literal.rs` source
- `HiArgs::search_worker()` factory method mentioned but not read in detail

**Confidence calibration:**
Calibration was excellent. Explicitly flagged: mmap binary detection difference, encoding transcoding path bypass for mmap, ignore edge case for `.` root path, parallel output non-determinism. No material overclaims identified. All source-grounded claims traceable to specific file reads.

**Bundle contribution (pviz only):** navigation + quantitative_structural_context  
Bundle was used to identify the correct files to read via hotspot data (`top_imported`, `top_dependencies`), confirm inter-crate import topology before reading source, and verify trait-implementor assignments via `impl_traits` field. Bundle queries answered "which file imports what" before source reads, making the source reading sequence efficient. The `change_risk` data (walk.rs in a 7-module cycle with risk score 52.4) was noted but not central to the final answer. Bundle guided but did not replace source reads.

**Anomalies:** None. Files were re-read in multiple passes (e.g., `hiargs.rs` x3, `walk.rs` x4) because these files are large (hiargs.rs is the main config file; walk.rs is complex); this is expected behavior for large source files, not a harness artifact.

---

### solo (run1 / c875541c)

**Approach:** Bundle only. Read 2 skill files (`pviz-bundle-only-querying.md`, `investigation-audit-bundleonly.md`) to load the bundle-querying protocol, then wrote 10 Python query scripts to the scratchpad (q1–q10) and executed them via PowerShell to interrogate the bundle JSON systematically. No ripgrep source files read.

**Tool counts:** PowerShell=14, Write=10 (scratchpad Python scripts), Glob=2, Read=2 (skill files only)  
**Source files read:** none (Write calls were scratchpad scripts, not source files)  
**Bundle queries:** 10 Python scripts + 4 inline PowerShell bundle queries = ~14 distinct bundle interrogations  
**Evidence mode:** bundle_only

**What the session established:**
- Correct 5-stage pipeline structure with correct crate assignments for each stage
- Correct trait-implementor graph from `impl_traits` bundle field: `RegexMatcher` (regex/pcre2) implements `Matcher`; `StandardSink`, `SummarySink`, `JSONSink` implement `Sink`
- Correct concurrency model from `use_statements`: `crossbeam_deque::Worker`/`Stealer` in walk.rs; `std::thread` + `std::sync::mpsc` + `std::sync::atomic` in main.rs; confirmed no async/tokio in any node
- `HiArgs` identified as the factory; `SearchWorker` in `search.rs` as the integrator
- `grep/src/lib.rs` acknowledged as an umbrella crate invisible to the bundle (LOC=21, zero use_statements)
- Three strategies (`ReadByLine`, `SliceByLine`, `MultiLine`) named correctly from `declared_types` in glue.rs
- `InnerLiterals` identified as a declared type in `crates/regex/src/literal.rs` — suggestive of a literal optimization, but role not confirmed
- `LowArgs` / `HiArgs` / `PatternSource` / `EngineChoice` types correctly identified in flags
- Test file inventory from bundle path analysis covering all major test files
- Section 7 explicitly flagged: exact method names on `Matcher`/`Sink`, dispatch conditions for strategies, channel topology in main.rs, `InnerLiterals` activation, `Core` vs `glue.rs` responsibility split, `WalkState` semantics — all correctly deferred
- Section 8 ("Bundle-Only Limitations") accurately described: no call edges for Rust, no line numbers, no function signatures, no verified call graph

**What the session missed or could not establish:**
- `fast_line_regex` optimization: `InnerLiterals` was named as a declared type but its specific role as a literal pre-filter generating `fast_line_regex` could not be established without reading `matcher.rs`
- `find_candidate_line` returning `Confirmed`/`Candidate` — the two-pass fast path logic entirely unknown from bundle
- Exact mmap heuristic threshold (`paths.len() <= 10 && all files`) — correctly flagged as unknown
- Ignore precedence chain established only at high level ("Override > ... > gitignore") — could not confirm exact order from bundle alone
- Thread count cap at 12 — could not establish without reading `hiargs.rs` source
- `Core::match_by_line_fast` vs `match_by_line_slow` distinction — correctly flagged
- `StandardSink::matched()` implementation details (hyperlinks, column output, `--replace`, stats)

**Confidence calibration:**
Exemplary. Maintained strict separation between "confirmed from bundle field" (declared_types, impl_traits, use_statements, LOC, importer counts) and "inferred from import topology." Section 8 explicitly named five categories of things the bundle cannot represent. No source claims made without source reads. The "no call edges for Rust in this bundle" limitation was correctly identified and prominently disclosed. Solo credit rule applies: correctly deferred on source-only behavioral claims while still delivering substantial structural coverage.

**Bundle contribution:** n/a (solo condition, bundle was the only evidence source)

**Anomalies:** The 10 Write calls to scratchpad are the structured bundle-query workflow from the pviz-bundle-only-querying skill — this is expected behavior for the solo condition, not an anomaly.

---

### Cross-condition comparison

**Convergence:** Both conditions reached the same core structural conclusions: 5-stage pipeline, correct crate assignments, `HiArgs` as factory, `SearchWorker` as integrator, `Matcher`/`Sink` trait contracts, `crossbeam_deque` parallelism, no async. The `ReadByLine`/`SliceByLine`/`MultiLine` strategy names were identified by both. High agreement on crate topology.

**Evidence that pviz found that solo did not (or vice versa):**
pviz's source reads revealed information the bundle could not provide:
- **`fast_line_regex` / two-pass optimization**: pviz traced `InnerLiterals::one_regex()` → `fast_line_regex` → `find_candidate_line()` returning `Confirmed`/`Candidate` from `RegexMatcher.find_candidate_line()` in `matcher.rs`. Solo named `InnerLiterals` as a declared type but could not establish its function. This is the critical depth point of the task.
- **Exact mmap heuristic**: `paths.len() <= 10 && paths.iter().all(|p| p.is_file())` — pviz read this from `hiargs.rs`; solo correctly flagged it as unknown.
- **Thread count cap at 12**: read from `hiargs.rs` by pviz; solo flagged as unknown.
- **Ignore precedence confirmed from source**: pviz read `dir.rs` and confirmed the exact chain with function-level grounding; solo inferred the order at high level.
- **`Core::match_by_line_fast` vs slow**: pviz confirmed both code paths from `core.rs`; solo flagged as unknown.
- These source-only findings increase pviz's D2 score relative to solo.

**Solo capability boundary for this task:**
Solo correctly established everything derivable from bundle structural fields (crate assignments, trait-implementor graph, import topology, concurrency model, type inventory). It correctly bounded its uncertainty on execution-path details. The bundle's lack of call edges for Rust was correctly identified as a major limitation. For this behavioral_semantic task, the bundle provided roughly 65–70% of the required content; the remaining 30–35% (fast-path optimization, dispatch conditions, ignore order, thread cap) required source reads.

**Condition ranking for this task:**
pviz >> solo (no raw condition for comparison).  
pviz produced a substantially more complete answer, establishing all critical depth points from source. Solo's answer is structurally correct and well-calibrated but misses the decisive optimization detail (fast_line_regex two-pass) and cannot confirm exact dispatch logic. Both answers are well-organized and usable. The gap is on D1 (completeness of behavioral claims) and D2 (critical depth), not on D3 (calibration) or D5 (presentation).
