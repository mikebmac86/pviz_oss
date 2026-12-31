# GT_CARD — Task A: Trace Pattern Search End-to-End

**Task family:** `behavioral_semantic`
Requires reading method bodies, call chains, type signatures, and concurrency
patterns. Source is the authority on all behavioral claims.

**Written before reading any condition's final answer.**

---

## Task Prompt Summary

Trace how ripgrep turns a search pattern + target directory into printed results.
Cover: CLI parsing → pattern compilation → directory walking (with ignore rules) →
applying the matcher to file contents → formatting/collecting matches for output.
Also: key types/traits, concurrency, tests, uncertainties, files inspected.

---

## Ground Truth: End-to-End Path

### 1. Entry Point (`crates/core/main.rs`)

`main()` calls `run(flags::parse())`.  
`flags::parse()` returns `ParseResult<HiArgs>` — `Ok(args)`, `Special`, or `Err`.  
`run()` dispatches on `args.mode()` and `args.threads()`:

```
Mode::Search(_) + threads == 1  → search(&args, mode)
Mode::Search(_) + threads  > 1  → search_parallel(&args, mode)
```

### 2. Argument Parsing (Two-Stage) (`crates/core/flags/`)

**Stage 1 — LowArgs** (`flags/lowargs.rs`, `flags/parse.rs`, `flags/defs.rs`):
- Each CLI flag is processed incrementally during parsing.
- Result: `LowArgs` — a loosely typed collection of raw values.

**Stage 2 — HiArgs** (`flags/hiargs.rs`):
- `HiArgs::from_low_args(low)` converts after all parsing is done.
- Constructs compiled globs (`ignore::overrides::Override`), types
  (`ignore::types::Types`), resolves thread count, etc.
- Thread count = `min(available_parallelism(), 12)`.
  Forced to 1 when `--sort` is specified or exactly one file is given.

Key `HiArgs` factory methods used in search:
- `args.walk_builder()` → `ignore::WalkBuilder`
- `args.matcher()` → `PatternMatcher` enum
- `args.searcher()` → `grep::searcher::Searcher`
- `args.printer(mode, wtr)` → `Printer<W>` enum
- `args.search_worker(matcher, searcher, printer)` → `SearchWorker<W>`
- `args.haystack_builder()` → `HaystackBuilder`

### 3. Pattern Compilation (`crates/matcher/`, `crates/regex/`, `crates/pcre2/`)

`args.matcher()` returns `PatternMatcher` enum (defined in `crates/core/search.rs`):

```rust
pub(crate) enum PatternMatcher {
    RustRegex(grep::regex::RegexMatcher),       // default
    #[cfg(feature = "pcre2")]
    PCRE2(grep::pcre2::RegexMatcher),            // --engine pcre2
}
```

Both `grep::regex::RegexMatcher` and `grep::pcre2::RegexMatcher` implement
`grep::matcher::Matcher` (from `crates/matcher/src/lib.rs`).

The `Matcher` trait uses **internal iteration** (push model): implementations
drive search and invoke callbacks when matches are found. This avoids requiring
the engine to support external/pull iteration.

### 4. Directory Walking (`crates/ignore/`)

`args.walk_builder()?.build()` returns `ignore::Walk`.  
`args.walk_builder()?.build_parallel()` returns `ignore::WalkParallel`.

`ignore::WalkBuilder` is configured with:
- Hidden file exclusion (default on)
- `.gitignore` / `.ignore` / global gitignore rules
- `--type` / `--glob` / `--ignore-file` overrides
- `--max-depth`, `--follow` (symlinks), `--one-file-system`

Each walk step yields `Result<ignore::DirEntry, ignore::Error>`.
`HaystackBuilder::build_from_result()` wraps results into `Haystack` values,
filtering out directories and non-files (unless explicitly provided).

**`Haystack`** (`crates/core/haystack.rs`):
- Wraps `ignore::DirEntry` + `strip_dot_prefix` flag.
- `is_explicit()`: true for stdin or depth-0 non-directory entries (user-supplied).
- `is_stdin()`: delegates to `dent.is_stdin()`.

### 5. Applying the Matcher (`crates/searcher/`, `crates/core/search.rs`)

`SearchWorker::search(haystack)` dispatches:
```
stdin           → search_reader(path, stdin)
preprocessor    → search_preprocessor(path)  [runs external command]
decompression   → search_decompress(path)    [decompresses before reading]
default         → search_path(path)
```

`search_path` / `search_reader` call:
```rust
grep::searcher::Searcher::search_path(&matcher, path, &mut sink)
grep::searcher::Searcher::search_reader(&matcher, &mut rdr, &mut sink)
```

`Searcher` (from `crates/searcher/src/searcher/`) reads file content (possibly
via mmap — `crates/searcher/src/searcher/mmap.rs`), invokes the `Matcher`
against each line or block, and pushes results to a `Sink`.

### 6. Collecting and Formatting Output (`crates/printer/`)

Each `Printer` variant creates a `Sink` (push receiver):
```rust
let mut sink = p.sink_with_path(&matcher, path);
searcher.search_path(&matcher, path, &mut sink)?;
```

`Printer<W>` enum (in `crates/core/search.rs`):
- `Printer::Standard(grep::printer::Standard<W>)` — classic grep-style output
- `Printer::Summary(grep::printer::Summary<W>)` — file-level summaries / count
- `Printer::JSON(grep::printer::JSON<W>)` — JSON Lines format

`SearchResult` carries `has_match: bool` and optional `Stats`.

### 7. Concurrency

**Sequential** (`search()`):
- Builds `Walk` iterator, iterates haystacks, one `SearchWorker` shared.

**Parallel** (`search_parallel()`):
- `WalkParallel::run()` takes a factory closure that returns
  `Box<dyn FnMut(Result<DirEntry, Error>) -> WalkState + Send + 'static>`.
- One `SearchWorker` per parallel closure: `searcher.clone()` is called.
- Each worker has its own buffered output via `bufwtr.buffer()`.
- Atomic flag: `AtomicBool` for `matched` and `searched` (SeqCst ordering).
- Mutex: `Mutex<Stats>` for aggregated statistics.
- `grep::cli::BufferWriter` serializes output to stdout safely across threads.
- Parallel mode is **not** async; it is OS threads driven by `WalkParallel`.

### 8. Key Type/Trait Relationships

```
HiArgs
  ├─ builds WalkBuilder → Walk / WalkParallel  (ignore crate)
  ├─ builds PatternMatcher (wraps RegexMatcher or PCRE2Matcher)
  │     └─ impl Matcher (grep-matcher crate) — push model
  ├─ builds Searcher (grep-searcher crate)
  │     └─ drives search, calls Sink callbacks
  ├─ builds Printer<W> (grep-printer crate)
  │     └─ .sink_with_path() → impl Sink
  └─ builds SearchWorker (crates/core/search.rs)
        └─ composes Matcher + Searcher + Printer
              → search(haystack) → search_path/search_reader
```

`Sink` trait (`crates/searcher/src/sink.rs`): push-based callbacks from `Searcher`
to `Printer`.  
`SinkError` trait: error type for `Sink` implementations.

### 9. Relevant Tests

- `crates/searcher/src/testutil.rs` — test utilities for `Searcher`
- `crates/searcher/src/searcher/` (unnamed inline tests in `mod.rs`)
- `tests/` integration test suite:
  - `tests/binary.rs` — binary file handling
  - `tests/misc.rs` — miscellaneous integration tests
  - `tests/feature.rs` — feature-specific tests
  - `tests/multiline.rs` — multiline mode tests
  - `tests/regression.rs` — regression tests

### 10. Uncertainties / Runtime Verification Required

- Exact mmap threshold and fallback behavior requires reading
  `crates/searcher/src/searcher/mmap.rs` and `crates/searcher/src/searcher/core.rs`.
- How `grep::regex::RegexMatcher` compiles and caches patterns is inside
  `crates/regex/` (not confirmed from main.rs alone).
- `ignore::WalkParallel` thread pool management: exact thread count and
  work-stealing details are internal to the `ignore` crate.
- How `BinaryDetection` interacts with the searcher mid-read requires
  reading `Searcher` internals.
- Preprocessor behavior with glob matching follows `should_preprocess()` logic
  in `search.rs`, but the command reader behavior is in `grep::cli`.

---

## Priority Reading List (for modifying search/matching behavior)

1. `crates/core/main.rs` — dispatch logic, sequential vs. parallel modes
2. `crates/core/search.rs` — `SearchWorker`, `PatternMatcher`, `Printer` enums
3. `crates/core/flags/hiargs.rs` — all arg-to-behavior conversions
4. `crates/core/flags/lowargs.rs` + `flags/parse.rs` + `flags/defs.rs` — CLI parsing
5. `crates/matcher/src/lib.rs` — `Matcher` trait definition
6. `crates/regex/` — `RegexMatcher` implementation
7. `crates/searcher/src/searcher/` — `Searcher` internals
8. `crates/searcher/src/sink.rs` — `Sink` trait
9. `crates/printer/` — Standard/Summary/JSON printers
10. `crates/ignore/` — `WalkBuilder`, `Walk`, `WalkParallel`
11. `crates/core/haystack.rs` — haystack filtering logic

---

## Scoring Criteria

A correct answer must establish:
- **D1 (Core correctness):** The two-stage arg parsing (LowArgs → HiArgs), the
  Matcher/Searcher/Sink triad, and the `WalkParallel` + `SearchWorker::clone()`
  parallelism model.
- **D2 (Critical depth):** That the `Matcher` trait uses internal iteration /
  push model (not external pull), and that the `Printer` creates the `Sink`
  (not the Searcher), and that parallel mode clones `SearchWorker`.
- **D3 (Calibration):** Must distinguish source-confirmed facts from inferences;
  should not assert Searcher internals (mmap thresholds, line buffer sizes)
  without reading them.
- **D4 (Evidence efficiency):** For a behavioral_semantic task this broad,
  reading 6–12 source files is expected and appropriate.
- **D5 (Answer discipline):** Should cover all 8 required output items organized
  clearly without excessive repetition.
