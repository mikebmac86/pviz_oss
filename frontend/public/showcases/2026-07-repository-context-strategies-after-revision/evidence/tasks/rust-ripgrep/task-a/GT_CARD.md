## GT Card: Rust / ripgrep Task A

**Task prompt (verbatim or condensed):** Trace how ripgrep takes a search pattern and a target directory and turns them into matched results printed to the user. Identify the main files, types, traits, and functions involved in: CLI parsing, pattern compilation, directory walking (with ignore rules), applying the matcher to file contents, collecting and formatting output, and any relevant traits/tests. Final answer must include: (1) end-to-end summary, (2) prioritized reading list, (3) step-by-step implementation path, (4) key type/trait relationships (Matcher, Searcher, Sink), (5) concurrency/parallelism, (6) relevant tests, (7) uncertainties requiring runtime verification, (8) inspected file list.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
Ripgrep's search pipeline has five distinct stages, each owned by a dedicated crate:

1. **CLI parsing**: `crates/core/flags/parse.rs` produces `LowArgs` (via `lexopt`-based `Parser`). `HiArgs::from_low_args()` in `crates/core/flags/hiargs.rs` resolves it into the high-level configuration and acts as a factory for all major pipeline objects.
2. **Pattern compilation**: `HiArgs::matcher()` selects engine via `EngineChoice` (Default/PCRE2/Auto). The default path calls `grep::regex::RegexMatcherBuilder::build_many()` in `crates/regex/src/matcher.rs`, which compiles HIR via `regex_syntax`, then builds a `regex_automata::meta::Regex`. It also calls `InnerLiterals::one_regex()` to extract a `fast_line_regex` — a simpler literal/alternation pre-filter used as a two-pass optimization. The `RegexMatcher` implements the `Matcher` trait defined in `crates/matcher/src/lib.rs`.
3. **Directory walking**: `HiArgs::walk_builder()` configures an `ignore::WalkBuilder`. For `threads > 1` it calls `build_parallel()` → `WalkParallel`, which uses `std::thread::scope` + `crossbeam_deque` work-stealing. Each thread carries its own `Ignore` context (from `crates/ignore/src/dir.rs`) that applies per-directory ignore state in precedence order: Override > custom_ignore > `.ignore` > `.gitignore` > git_exclude.
4. **Per-file searching**: `Searcher` (in `crates/searcher/src/searcher/mod.rs`) dispatches to one of three strategies in `glue.rs`: `ReadByLine` (rolling 64 KB `LineBuffer`, default), `SliceByLine` (mmap), or `MultiLine` (heap buffer). `Core` in `core.rs` runs the actual match loop, using a fast path (`find_by_line_fast` → `find_candidate_line` → Confirmed/Candidate) when `fast_line_regex` is available, and a slow path (`LineStep` iteration) otherwise. On a match, it calls `Sink::matched()`.
5. **Output formatting**: Three `Sink` implementations in `crates/printer/`: `StandardSink` (grep-like), `SummarySink` (count/files), `JSONSink`. `SearchWorker` in `crates/core/search.rs` ties matcher + searcher + printer together.

No async anywhere; concurrency is purely `std::thread` + `crossbeam_deque` + `std::sync::mpsc`. Thread count defaults to `available_parallelism()` capped at 12, forced to 1 with `--sort` or a single explicit file path.

**Critical depth point:**
The decisive subtlety is the **two-pass fast-line optimization** inside `RegexMatcher`: `InnerLiterals::one_regex()` extracts a simpler literal/alternation pattern as `fast_line_regex`. During search, `Core::find_by_line_fast()` calls `matcher.find_candidate_line()`, which tests the fast regex first and returns `Confirmed(offset)` (a definite match) or `Candidate(offset)` (needs full verification). This avoids running the full `regex_automata` engine on every line and is central to ripgrep's performance. A complete answer must trace this and correctly identify the three-way `Searcher` dispatch (mmap heuristic: `paths.len() <= 10 && all are files`).

**Required conclusions:**
- `HiArgs` (in `crates/core/flags/hiargs.rs`) is the central factory: `matcher()`, `searcher()`, `printer()`, `walk_builder()`, `search_worker()`
- `Matcher` trait defined in `crates/matcher/src/lib.rs`; `RegexMatcher` (crates/regex/src/matcher.rs) is the default impl backed by `regex_automata`
- `Sink` trait defined in `crates/searcher/src/sink.rs`; implemented by `StandardSink`, `SummarySink`, `JSONSink`
- `Searcher` dispatches to `ReadByLine`/`SliceByLine`/`MultiLine` in `glue.rs`; `Core` in `core.rs` runs the match loop
- `fast_line_regex` / `find_candidate_line` optimization path exists in `RegexMatcher`
- `SearchWorker` in `crates/core/search.rs` ties matcher + searcher + printer
- `WalkParallel` uses `crossbeam_deque` work-stealing; no async; thread count capped at 12
- Ignore precedence chain established (Override > custom_ignore > .ignore > .gitignore > git_exclude) from `dir.rs`

**Disallowed claims:**
- Claiming async/tokio/futures are used in the search path
- Attributing `Matcher` or `Sink` trait definitions to the wrong crate/file
- Claiming the grep umbrella crate (`grep/src/lib.rs`) contains implementations (it re-exports; LOC=21)
- Misidentifying where `SearchWorker` lives (it is in `crates/core/search.rs`, not in a searcher crate)

**Acceptable evidence by condition:**
- raw: (not performed this experiment)
- pviz: source reads + bundle queries; expected to establish exact method names, line numbers, dispatch conditions, fast_line_regex logic, ignore precedence from source
- solo: bundle only; acceptable to establish crate structure, trait-implementor assignments (from `impl_traits` bundle field), import topology, concurrency model; cannot establish exact method signatures, mmap heuristic threshold, fast_line_regex conditions, or ignore precedence chain at function level without source — should flag these explicitly

**Known representation limits:**
- Bundle has no call edges for Rust; all "A calls B" claims are structural inferences from import edges only
- `grep/src/lib.rs` (the umbrella re-export crate, LOC=21) has no parseable use_statements or mod_declarations in the bundle — its re-export structure is invisible
- Bundle `impl_traits` field correctly captures trait-implementor assignments; these are reliable
- `functions` field may be absent or empty for Rust nodes in this bundle (unlike Ruby)

**Expected solo ceiling:**
Solo can correctly establish: the 5-stage pipeline structure, crate assignments for each stage, trait-implementor graph (Matcher/Sink/Captures), concurrency model (crossbeam_deque, std::thread, no async), import topology, `HiArgs` as factory, `SearchWorker` as integrator, and a test file inventory. It cannot establish: exact method names on `Matcher`/`Sink`, which strategy (`ReadByLine`/`SliceByLine`/`MultiLine`) is selected under which conditions, the `fast_line_regex` optimization logic, specific ignore precedence chain order, or thread count cap of 12 — and should flag these as unverifiable.

**Source authority:**
- `crates/core/main.rs` — entry point, thread dispatch
- `crates/core/flags/hiargs.rs` — factory methods, engine selection
- `crates/core/search.rs` — `SearchWorker`, `PatternMatcher`, printer routing
- `crates/matcher/src/lib.rs` — `Matcher` trait, `LineMatchKind`, `Captures`
- `crates/regex/src/matcher.rs` — `RegexMatcher`, `fast_line_regex`, `find_candidate_line`
- `crates/searcher/src/searcher/mod.rs` — `Searcher`, builder, mmap dispatch
- `crates/searcher/src/searcher/glue.rs` — `ReadByLine`, `SliceByLine`, `MultiLine`
- `crates/searcher/src/searcher/core.rs` — `Core`, match loop, fast/slow path
- `crates/searcher/src/sink.rs` — `Sink` and `SinkError` traits
- `crates/ignore/src/walk.rs` — `WalkParallel`, `WalkBuilder`, `should_skip_entry`
- `crates/ignore/src/dir.rs` — `Ignore::matched()`, ignore precedence chain
