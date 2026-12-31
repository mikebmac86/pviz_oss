# Assessment — rust/ripgrep Task C
# Trace Parallel Directory Traversal and Work Distribution

**Task family:** behavioral_semantic
**Sessions assessed:** raw, pviz, solo
**GT card written:** before reading any condition answer

---

## Condition: RAW

### Evidence Footprint

**Tool calls:** ~35 total
- 6 directory-listing commands (5x PowerShell `Get-ChildItem`, 1x Bash `ls`) as initial navigation
- 2 full file reads: `main.rs`, `search.rs`
- 6 targeted partial reads of `walk.rs` at specific offsets (1310, 1710, 1855, 600, 1225, and one broad read of the full file limited to 100 lines)
- 2 targeted partial reads of `hiargs.rs`
- 1 partial read of `feature.rs` (tests)
- ~10 grep commands (targeted: WalkParallel/build_parallel signature, threads configuration, crossbeam/termcolor dependencies, BufferWriter, printer methods)
- 1 grep of `misc.rs` for thread-related tests

**Source files read:**
- `crates/core/main.rs` — full read
- `crates/core/search.rs` — full read (limited to 200 lines) then more via grep
- `crates/ignore/src/walk.rs` — six targeted partial reads covering WalkParallel, Worker, Stack, work-stealing, get_work/termination
- `crates/core/flags/hiargs.rs` — greps + 3 targeted partial reads
- `tests/feature.rs` — partial read at f411_parallel_search_stats
- `Cargo.toml` — grepped for crossbeam-deque/termcolor

**Dead ends:** None. Navigation listings were the only overhead; every substantive read produced useful evidence.

### Final Answer Assessment

The raw answer is comprehensive and source-grounded throughout. Key findings:

1. **WalkParallel mechanism**: Correctly identifies `WalkParallel` (not rayon, not a separate pool) from `crates/ignore/src/walk.rs`. Correctly notes it uses `std::thread::scope` to spawn N threads.
2. **Workers = searchers**: Explicitly states "traversal IS the dispatch" — walker threads call the search closure directly. Correctly quotes `run_one()` behavior for non-directories.
3. **Work-stealing stack**: Correctly identifies `crossbeam_deque::Worker<Message>` (LIFO), `Stealer`, and the `steal()` round-robin attempt. Correctly notes LIFO = depth-first and quotes the source rationale (crates.io-scale memory concern).
4. **Output coordination**: Correctly identifies `termcolor::BufferWriter::print()` as the serialization point. Correctly notes per-thread buffer is cleared before each file (`clear()`) and flushed atomically after.
5. **Thread count**: Correctly quotes the formula from `hiargs.rs:168–174`: sort→1, explicit `-j`→N, default→`min(available_parallelism, 12)`. Notes `WalkParallel::threads()` has same cap.
6. **Termination**: Correctly describes `active_workers: Arc<AtomicUsize>` + `quit_now: Arc<AtomicBool>` with domino quit propagation and 1ms sleep.
7. **files_parallel contrast**: Correctly notes `files_parallel` uses `mpsc::channel` + dedicated print thread (important contrast with search_parallel's BufferWriter approach).
8. **Tests**: Correctly identifies `f411_parallel_search_stats` (feature.rs:434), `f411_parallel_quiet_search_stats` (feature.rs:464), `walk_collect_entries_parallel` in walk.rs (via code read at offset 2100), and `test_threads` in defs.rs.
9. **Stats Mutex**: Correctly identifies `Mutex<Stats>` in `main.rs` for stats aggregation.

**Uncertainty handling**: Explicitly flags termcolor BufferWriter internals, crossbeam steal batch size, 1ms sleep latency, thread reuse, and SeqCst semantics as needing runtime/external verification. No harmful overclaims.

**Answer quality**: Structured around 8 requested components. Implementation path is step-by-step and accurate. Type relationship diagram is correct. Synchronization table is complete.

---

## Condition: PVIZ

### Evidence Footprint

**Tool calls:** ~40 total
- 4 directory listing commands (navigation)
- 10–11 bundle queries (PowerShell scripts querying `ripgrep_bundle_standard.json`):
  - Node list (all 101 paths) → file identification
  - Node detail for `search.rs`, `walk.rs`, `main.rs` (functions/types)
  - Node detail for `hiargs.rs`, `defs.rs` (threads-related functions)
  - Edge queries (walk.rs → search.rs, main.rs → WalkState)
  - Dependency scan (crossbeam version from ignore/Cargo.toml)
- Full reads: `main.rs`, `search.rs`
- Sequential walk.rs reads: lines 0–200, 200–600, 600–1000, 1000–1500, 1500–1900 (total ~1900 lines, sequential chunks)
- Multiple greps of `hiargs.rs`, `defs.rs`, `feature.rs`, tests dir

**Source files read:**
- `crates/core/main.rs` — full read
- `crates/core/search.rs` — full read
- `crates/ignore/src/walk.rs` — first ~1900 lines in sequential 200–500-line chunks (less targeted than raw)
- `crates/core/flags/hiargs.rs` — greps
- `crates/core/flags/defs.rs` — grep for threads
- `tests/feature.rs` — grep

**Bundle contribution:**
- **Navigation**: Node list (101 paths) gave an immediate inventory of key files. Pviz identified `walk.rs`, `search.rs`, `main.rs`, `hiargs.rs` as concurrency-relevant before any source read.
- **Structural facts**: Confirmed `WalkParallel`, `Worker`, `Work`, `Stack`, `Message`, `WalkState` as declared types in walk.rs (17 types total). Confirmed `SearchWorker` fields from node metadata. Confirmed `crossbeam-deque = "0.8.3"` from bundle-queried Cargo.toml.
- **Limitation**: Bundle navigation did not result in fewer source reads than raw — pviz read walk.rs sequentially (1900 lines in chunks) vs. raw's targeted offsets covering the same key sections. The bundle helped identify which file to read but not which sections.

### Final Answer Assessment

The pviz answer is nearly identical in content and accuracy to raw. Every key claim matches the GT:

1. WalkParallel not rayon — correct
2. Workers ARE searchers, same threads — correct
3. crossbeam_deque LIFO work-stealing — correct
4. BufferWriter::print() output serialization — correct
5. Thread count min(available_parallelism, 12) — correct, explicitly sourced from hiargs.rs
6. active_workers + quit_now termination — correct, with domino pattern noted
7. files_parallel mpsc contrast — correct
8. Tests (f411_parallel_search_stats, walk_collect_entries_parallel, test_threads) — correct

One minor additional detail: pviz confirmed `crossbeam-deque = "0.8.3"` version from bundle query, which raw did not surface.

**Uncertainty handling**: Same quality as raw — flags termcolor internals, steal batch size, BufferWriter Clone behavior as needing verification.

**Answer quality**: Structured, clear, accurate. The bundle query documentation at the end adds transparency but makes the answer slightly longer. No material content difference from raw.

---

## Condition: SOLO

### Evidence Footprint

**Tool calls:** ~35 total
- 1 Glob (find bundle JSON)
- 1 Bash ls
- 1 Read (`query1.py` — helper script)
- ~33 Bash Python one-liner commands querying the bundle

**No source file reads** — bundle-only by condition.

**Bundle query strategy:**
- Top-level bundle structure (keys, node count, edge count)
- All node paths → identified 101 files
- Node detail for walk.rs: `declared_types`, `globals`, `imports_external`
- Node detail for search.rs, main.rs, hiargs.rs, lowargs.rs, defs.rs, lib.rs, dir.rs, wtr.rs
- Edge queries: all edges from walk.rs, from main.rs, from search.rs
- Full import scan across all nodes for `Mutex`, `mpsc`, `crossbeam`, `Rayon`
- Bundle summary (`import_summary.top_third_party_packages`)
- `globals` with `doc` subfields to get docstrings

**Dead ends:** Some query redundancy (multiple node queries returning overlapping type information), but each query genuinely advanced understanding. No genuinely wasted queries.

### Final Answer Assessment

The solo answer is well-executed for its condition. Key findings:

**Correct claims:**
1. `WalkParallel` drives parallelism — correct (from bundle types)
2. crossbeam_deque work-stealing, no rayon, no mpsc — correct (confirmed by import scan)
3. Workers are both walkers and searchers ("inline" dispatch) — partially inferred from docstring evidence about `visitor.visit(Ok(work.dent))`
4. LIFO depth-first design rationale — correctly quoted from bundle docstring: "We use a stack instead of a channel because a stack lets us visit directories in depth first order."
5. `active_workers: Arc<AtomicUsize>` + `quit_now: Arc<AtomicBool>` termination — correctly identified from bundle globals
6. `SearchWorker` fields (matcher, searcher, printer, config) — correct
7. Tests: `walk_collect_parallel`, `walk_collect_entries_parallel`, `test_threads` — correct
8. Notes that integration test function names weren't captured by bundle (correct acknowledgment of bundle limitation)

**Gaps and errors:**
1. **Mutex claim**: "The only `Mutex` in the entire concurrency layer lives in `walk.rs`" — incorrect. `main.rs` uses `std::sync::Mutex::new` for stats aggregation, and `termcolor::BufferWriter` has an internal mutex. The import scan likely missed `main.rs`'s inline usage (`std::sync::Mutex::new` without a `use` declaration). Hedged with "purpose not fully visible without source, likely guards shared output stream or error list."
2. **Thread count**: Cannot confirm the default formula or the min-12 cap ("not available without source access"). This is correctly called out as an uncertainty.
3. **BufferWriter mechanism**: Solo infers per-thread writing and a Mutex in walk.rs for output coordination — actually incorrect. Output coordination is via `termcolor::BufferWriter::print()` in main.rs, not a Mutex in walk.rs. Solo hedges this but the inference is wrong about the location.
4. **Root path seeding**: "heuristic" claim that root paths seed thread 0 — actually they are distributed round-robin (source says: "distributed automatically to each stack in a round-robin fashion").

**Uncertainty handling**: Excellent. Solo explicitly lists 7 open questions requiring source verification, distinguishes bundle-confident claims from heuristics, includes a "Bundle-Only Limitations" table. The Mutex claim is hedged appropriately ("likely", "purpose not fully visible without source"). Solo credit rule applies — it explicitly declines to confirm the default thread count formula and output mechanism without source.

**Answer quality**: Well-organized, thorough, clearly separates what is bundle-confirmed from what is inferred. The "Run Metrics" and "Bundle Queries Used" sections add transparency. The 7-item "Open Questions" section shows good calibration.

---

## Cross-Condition Comparison

| Dimension | raw | pviz | solo |
|---|---|---|---|
| WalkParallel identified | Yes | Yes | Yes |
| workers=searchers (same threads) | Yes (explicit) | Yes (explicit) | Partial (inferred from docstring) |
| crossbeam_deque LIFO | Yes | Yes | Yes (from imports) |
| BufferWriter output coord | Yes (explicit) | Yes (explicit) | Wrong location (Mutex in walk.rs) |
| Thread count min-12 cap | Yes | Yes | No (unavailable in bundle) |
| Termination mechanism | Yes | Yes | Yes (from globals) |
| files_parallel mpsc contrast | Yes | Yes | Yes (no mpsc confirmed) |
| Tests (f411_* + walk tests) | Yes | Yes | Partial (walk tests yes; f411_* uncertain — integration test names not captured in bundle) |
| Stats Mutex location | Yes (main.rs) | Yes | Wrong (walk.rs) |

**pviz vs raw**: Equal accuracy. pviz bundle contribution was navigation-level only — it identified files before reading them but then read them sequentially rather than using bundle insight to target specific sections. No quality gain from bundle.

**solo vs raw**: Solo correctly established the architecture and the no-rayon/no-mpsc facts. Faltered on output coordination mechanism (Mutex location error) and thread count default (bundle cannot confirm). Calibration was excellent throughout.
