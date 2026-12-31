# GT Card — rust/ripgrep Task C
# Trace Parallel Directory Traversal and Work Distribution

**Written before reading any condition answer.**
**Task family:** behavioral_semantic

---

## Task Prompt Summary

Trace how ripgrep distributes directory-search work across threads and collects results.
Answer must cover: directory walk parallelization, file handoff to workers, result
return from workers, output coordination (no interleaving), thread count determination,
and relevant tests.

---

## Ground Truth — Key Facts

All facts below are verified from source in the `ripgrep-raw-agent/source/` tree.

### 1. Entry-Point Dispatch (`crates/core/main.rs:87–93`)

```
Mode::Search(mode) if args.threads() == 1 => search(&args, mode)?
Mode::Search(mode)                         => search_parallel(&args, mode)?
Mode::Files if args.threads() == 1         => files(&args)?
Mode::Files                                => files_parallel(&args)?
```

Sorting always forces `threads = 1`. With `threads > 1`, ripgrep calls
`search_parallel()` (or `files_parallel()` for `--files` mode).

### 2. Parallelism Mechanism — WalkParallel (NOT rayon)

`search_parallel()` calls:
```rust
args.walk_builder()?.build_parallel().run(|| { /* per-thread closure */ })
```

`build_parallel()` returns a `WalkParallel` (from `crates/ignore/src/walk.rs`).
`WalkParallel::visit()` spawns N threads via `std::thread::scope`. There is no rayon
or external thread pool. Each spawned thread runs a `Worker::run()` loop.

Workers are **both** directory walkers AND file searchers — not separate pools.
When a `Worker::run_one()` encounters a non-directory entry, it calls
`self.visitor.visit(Ok(work.dent))` directly on that thread, which is the
per-thread search closure.

### 3. Work-Stealing Stack (`walk.rs:1516–1583`)

Custom implementation using `crossbeam_deque`:
- Each thread has a `Stack` wrapping a `crossbeam_deque::Worker<Message>` (LIFO deque).
- `Arc<[Stealer<Message>]>` shared across all threads for stealing.
- `Stack::pop()` tries local deque first; on miss, calls `steal()`.
- `steal()` tries neighbors in round-robin order via `steal_batch_and_pop()`.
- **LIFO / depth-first** (not breadth-first) — critical for memory efficiency with
  deep trees and many gitignore files (comment in source: "disastrous" for crates.io-
  scale breadth-first traversal).

Initial root paths are distributed round-robin across thread stacks in **reverse order**
to counteract LIFO reversal (`walk.rs:1553–1556`).

### 4. File Handoff — No Separate Handoff

Files are **not** handed off to a separate search pool. The walker thread itself
calls the search closure. The `search_parallel()` closure captures a `searcher.clone()`
per-invocation (each closure call creates a thread-local searcher). In
`Worker::run_one()` (`walk.rs:1646`):
```rust
if work.is_symlink() || !work.is_dir() {
    return self.visitor.visit(Ok(work.dent));
}
```
This is the search callback firing on the same thread that did the directory walk.

### 5. Output Coordination — BufferWriter

Each thread writes to a thread-local `termcolor::Buffer` (in-memory). After a file
search completes, the thread calls:
```rust
bufwtr.print(searcher.printer().get_mut())
```
`termcolor::BufferWriter::print()` serializes concurrent writes with an internal mutex,
ensuring no interleaving. The buffer is cleared (`printer.get_mut().clear()`) before
each file search (`main.rs:189`).

### 6. Thread Count Determination (`hiargs.rs:168–174`)

```rust
let threads = if low.sort.is_some() || paths.is_one_file {
    1
} else if let Some(threads) = low.threads {
    threads          // -j / --threads flag
} else {
    std::thread::available_parallelism().map_or(1, |n| n.get()).min(12)
};
```

Default cap: **min(available_parallelism, 12)**.
`WalkParallel::threads()` (`walk.rs:1433–1439`) has identical fallback logic for the
case where `self.threads == 0`.

### 7. Termination Protocol (`walk.rs:1807–1854`)

- `active_workers: Arc<AtomicUsize>` — tracks running workers.
- When a thread finds no local work and cannot steal, it calls `deactivate_worker()`.
  If the decrement reaches 0, **all** stacks are simultaneously empty → sends `Quit`.
- `quit_now: Arc<AtomicBool>` — set by any worker returning `WalkState::Quit`
  (e.g., from `--quiet` + match found). Forces remaining workers to drain.
- Quit messages propagate via domino: each quitting thread pushes another `Quit` to
  wake sleeping threads.
- Workers sleep 1 ms between steal attempts when idle to avoid busy-spinning.

### 8. Relevant Tests

| File | Test | What it checks |
|---|---|---|
| `tests/feature.rs:434` | `f411_parallel_search_stats` | `-j2` parallel search aggregates stats correctly across 2 files |
| `tests/feature.rs:464` | `f411_parallel_quiet_search_stats` | `-j2` + `--quiet` parallel stats |
| `crates/core/flags/defs.rs:6749` | `test_threads` | `-j` / `--threads` flag parsing, `0` maps to `None` |

No unit tests for `WalkParallel` internals (work-stealing, termination) found in the
source tree — those behaviors are covered only by integration tests.

### 9. Key Types and Relationships

```
HiArgs::threads()          → determines N (int)
HiArgs::walk_builder()     → WalkBuilder
WalkBuilder::build_parallel() → WalkParallel
  WalkParallel::visit()    → spawns N Worker threads via std::thread::scope
    Worker::run()          → while get_work() → run_one()
      Worker::run_one()    → for non-dirs: visitor.visit() [= search closure]
                           → for dirs: generate_work() → stack.push(Message::Work)
    Stack                  → crossbeam_deque::Worker<Message> + Arc<[Stealer]>

search_parallel() closure:
  SearchWorker::clone()    → per-thread searcher + printer (Buffer)
  searcher.search()        → SearchResult
  bufwtr.print()           → serialized stdout via BufferWriter (internal mutex)

Shared state:
  AtomicBool matched       → any match found
  AtomicBool searched      → any file searched
  Mutex<Stats>             → aggregate stats (only when --stats enabled)
  AtomicBool quit_now      → early exit signal
  AtomicUsize active_workers → termination sentinel
```

### 10. Critical Subtleties

- Walker threads and searcher threads are the **same threads** — no separate executor.
- Parallelism comes from the ignore crate, not from ripgrep's core code directly.
- LIFO depth-first traversal is intentional and documented (memory management reason).
- Stats aggregation requires a `Mutex<Stats>` because each thread independently
  accumulates stats; they are only merged at print time.
- Sorting (`--sort`) disables parallelism entirely by forcing `threads = 1`.
- `bufwtr.print()` (not a lock the user controls) is the sole output serialization
  mechanism. There is no channel-based result aggregation for the search case
  (contrast: `files_parallel()` uses an `mpsc::channel` + dedicated print thread).

---

## Scoring Anchors

| Claim | Required for full credit |
|---|---|
| WalkParallel drives parallelism (not rayon/separate pool) | D1=4 requires this |
| Workers are both walkers and searchers (same threads) | D2=3 requires this |
| crossbeam_deque LIFO work-stealing (not channel) | D2=3 requires this |
| BufferWriter serializes output (not a mutex the user sees) | D1=3+ requires this |
| Thread count cap at 12 (not just "number of CPUs") | D2=2+ partial |
| Sorting forces threads=1 | D2=2+ |
| active_workers + quit_now termination | D2=2+ |
| f411_parallel_search_stats test identified | D2=2+ |
