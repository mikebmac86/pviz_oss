# Assessment — Task C: Parallel Directory Traversal and Work Distribution

## Conditions

| Condition | JSONL | Model | CWD |
|---|---|---|---|
| pviz | `rust_ripgrep_pviz_taskC_run1_229f9fb8.jsonl` | claude-sonnet-4-6 | `ripgrep-pviz-agent/Task-C` |
| solo | `rust_ripgrep_solo_taskC_run1_413d5116.jsonl` | claude-sonnet-4-6 | `ripgrep-solo-agent/Task-C` |

**Note:** Raw analysis was not performed for this experiment.

---

## Tool Usage Summary

### pviz condition

- Total tool calls: ~29
- Glob (2): discovered bundle JSON and directory structure
- PowerShell (17): bundle queries via native PS JSON parsing (not Python)
- Read (4): directly read `walk.rs`, `main.rs`, `hiargs.rs`, and one more source file
- Grep (3): searched for specific function/variable patterns in source
- Sources directly read: `walk.rs`, `main.rs`, `hiargs.rs`, `messages.rs` (confirmed via reported files), plus `ignore/src/lib.rs` and `search.rs`
- Bundle queries: ~7 (meta, node-level language_facts, edges, discovery)
- Strategy: hybrid — bundle queries first to orient, then direct source reads to confirm/extend

### solo condition

- Total tool calls: ~26
- Glob (2): discovered bundle and directory structure
- Skill (1): invoked `pviz-bundle-only-querying` (constraining itself to bundle-only investigation)
- Read (2): read bundle CLAUDE.md / skill guide (setup only, not source)
- PowerShell (21): all bundle queries via Python scripting
- Sources directly read: **none** — all knowledge from bundle
- Bundle queries: ~21 (many more, higher granularity via Python)
- Strategy: pure bundle-only; extensively queried `globals`, `declared_types`, `imports_external`, `use_statements`, `traits`, `impl_traits`, edges, doc comments

---

## Per-Section Assessment

### Section 1: Summary of parallel traversal mechanism

**pviz**: Accurate and grounded. Correctly identifies work-stealing thread pool in `walk.rs`, LIFO `crossbeam_deque::Worker` deque, shared `Stealer` array, `std::thread::scope` spawning, files dispatched immediately on the encountering thread, and `termcolor::BufferWriter` for output. All claims traceable to source. No errors.

**solo**: Mostly accurate. Correctly identifies work-stealing via `crossbeam_deque`, LIFO/DFS design, shared Stealer array, `ParallelVisitorBuilder`/`ParallelVisitor` dispatch. **Key error**: states "Results flow back to the main thread via `std::sync::mpsc` channels" for the main search path — this is incorrect. `mpsc` is used only in `files_parallel`; `search_parallel` uses `termcolor::BufferWriter`. The summary conflates two separate code paths.

---

### Section 2: Prioritized reading list

**pviz**: Correct 5-file list in correct priority order. `walk.rs` #1, `main.rs` #2, `hiargs.rs` #3, `search.rs` #4, `messages.rs` #5. Rationales accurate.

**solo**: Correct core files but bloated (9 entries vs. 5). Adds `defs.rs`, `lowargs.rs`, `haystack.rs`, `ignore/src/lib.rs` — these are less critical for concurrency modification. Core priorities are correct; the additions are defensible but low-value for the stated goal.

---

### Section 3: Implementation path (step by step)

**pviz**: Excellent. 11 steps with accurate line number references, accurate function names (`WalkParallel::visit`, `Worker::run`, `Worker::run_one`, `Worker::generate_work`, `Stack::new_for_each_thread`, `Stack::steal`), correct thread count formula from hiargs.rs:168–174. Correctly shows that search happens on the same thread in step 11. Source-grounded throughout.

**solo**: Bundle-derived. Correctly traces thread count resolution through defs.rs → lowargs.rs → hiargs.rs. Correctly describes WalkParallel::run(), DFS traversal, file handoff to visitor, SearchWorker per thread. **Error in Step 8**: "Results flow back to the main thread via `std::sync::mpsc` channels" — incorrect for `search_parallel`. Also notes correctly that it cannot determine the default thread count formula without source access. No line numbers (expected for bundle-only). 6 clean steps plus acknowledged limitations.

---

### Section 4: Relationships between key types

**pviz**: Accurate ASCII art diagram with correct type names, field names, method names, and ownership. Correctly shows `Buffer` vs `BufferWriter`, `SearchWorker.clone()` for per-closure copies, and `mpsc::channel` limited to `files_parallel` block. Diagram is grounded.

**solo**: ASCII art diagram with correct type graph topology but the `mpsc` path is drawn as the primary result-collection mechanism rather than the `BufferWriter`. This misrepresents the `search_parallel` output path. Type names and field names are accurate where determinable from bundle.

---

### Section 5: Synchronization and ordering

**pviz**: Complete and accurate table (9 mechanisms). Correctly notes that `mpsc` is `files_parallel`-only, that output is in completion order (not directory order), and that `--sort` disables parallelism. Accurate memory-ordering details (Acquire/Release for `active_workers`, SeqCst for `quit_now`). All sourced from direct reads.

**solo**: Reasonable table (7 mechanisms) with correct mechanisms but marks `mpsc` as the primary result-handoff channel (elevating its role incorrectly). Correctly notes non-deterministic output ordering and the `SortMode` path. Acknowledges `Mutex` is in `walk.rs` but unknown what it guards.

---

### Section 6: Relevant tests

**pviz**: Correct identification of unit tests in `walk.rs` lines 2047–2494. Correctly describes `assert_paths()` running sequential + parallel equivalence checks, `walk_collect_entries_parallel()` using `Arc<Mutex<...>>`, and test coverage topics. Correctly notes no integration test explicitly uses `--threads N > 1`.

**solo**: Reasonable but less specific. Correctly identifies `tests/misc.rs`, `tests/util.rs`, `tests/feature.rs`, `tests/regression.rs` as relevant test files. Notes `test_to_source_ratio: 0.01` from bundle metadata. Also correctly notes absence of explicit parallel walk unit test file (though this is incomplete — the unit tests ARE in walk.rs but the bundle may not have surfaced this). Missing the specific `assert_paths()` / `walk_collect_parallel` facts since it never read walk.rs source.

---

### Section 7: Uncertainties

**pviz**: 6 well-calibrated uncertainties. Each identifies a genuine gap (termcolor locking semantics, tail latency of sleep backpressure, batch steal size, 12-thread cap rationale, termination race window, SearchWorker clone cost). Appropriate epistemic humility for things not directly verified.

**solo**: 8 uncertainties, appropriately extensive given pure-bundle investigation. Correctly identifies function signatures, default thread count formula, mpsc channel structure, output ordering strategy, and WalkState variant names as unverifiable from bundle. Well-calibrated for the investigation mode.

---

### Section 8: Files inspected

**pviz**: Lists 6 files with specific reasons why each was relevant. Includes bundle queries used. Notes files considered but not opened. No dead-end waste.

**solo**: Lists 12 files queried (with bundle query method), with clear relevance rationales. Tracks bundle confidence levels (high/low). Notes dead ends (`import_summary.top_third_party_packages` yielding no useful data). Detailed methodological transparency.

---

## Accuracy Errors Inventory

| ID | Condition | Section | Error | Severity |
|---|---|---|---|---|
| E1 | solo | Summary (§1) | States `mpsc::channel` is how results flow back from workers in the main parallel search path. In reality this applies to `files_parallel` only; `search_parallel` uses `termcolor::BufferWriter`. | HIGH |
| E2 | solo | Impl path (§3, step 8) | "Results are sent from worker threads to the main thread via a channel" — repeats the mpsc conflation error | HIGH |
| E3 | solo | Type relationships (§4) | Diagram shows `std::sync::mpsc` as primary result path; `termcolor::BufferWriter` is absent from the diagram | HIGH |
| E4 | solo | Synchronization (§5) | Lists `mpsc` as `Result handoff from worker threads to main thread` without qualification (correct for `files_parallel`, not for `search_parallel`) | MEDIUM |
| E5 | solo | Tests (§6) | Missing the key parallel test facts (assert_paths, walk_collect_parallel in walk.rs). Notes "notable absence" of WalkParallel tests but this absence is overstated | LOW |

---

## Omissions Inventory

| ID | Condition | Omitted fact | Impact |
|---|---|---|---|
| O1 | solo | File dispatch is on the same thread (no separate file queue) — never stated clearly | MEDIUM |
| O2 | solo | `termcolor::BufferWriter` as output coordination mechanism | HIGH (directly caused by E1–E4) |
| O3 | solo | `eprintln_locked!` and stdout-lock pattern in messages.rs | LOW |
| O4 | solo | Thread count cap of 12 from hiargs.rs (acknowledged as unverifiable, but could be inferred from bundle) | LOW |
| O5 | pviz | (none significant) | — |

---

## Overall Assessment

**pviz**: Strong, source-grounded answer. All major GT facts confirmed. Line numbers correct. Output coordination mechanism (`termcolor::BufferWriter`) correctly identified and distinguished from the `files_parallel` mpsc path. Reading list, type diagram, synchronization table, tests section all accurate. Small uncertainties appropriately flagged (crossbeam batch steal size, termcolor mutex semantics). This answer is close to what a developer would produce after carefully reading the relevant source files.

**solo**: Structurally sound and correctly identifies the core parallel mechanism (crossbeam_deque work-stealing, WalkParallel, per-thread visitors). However, the persistent error of attributing `mpsc::channel` as the primary result-collection mechanism for `search_parallel` (rather than `termcolor::BufferWriter`) is a material factual error that propagates through summary, implementation path, type diagram, and synchronization table. This error would mislead a developer trying to understand or modify the output coordination behavior. The bundle-only investigation mode was correctly adhered to and the uncertainty section is well-calibrated, but the mpsc conflation represents a significant accuracy gap.
