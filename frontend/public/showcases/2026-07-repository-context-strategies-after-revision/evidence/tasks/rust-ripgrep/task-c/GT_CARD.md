# GT Card — Task C: Trace Parallel Directory Traversal and Work Distribution

## Task Prompt (first user message)

> Investigate the implementation path for ripgrep's parallel directory traversal and work distribution. Identify: how the directory walk is parallelized; how individual files are handed off to worker threads; how per-file results are sent back; how results are aggregated/printed in a coordinated way; how thread count is determined; and any relevant tests.

---

## Ground Truth Key Facts

These facts were verified by reading the ripgrep source tree directly. Each is a concrete, checkable claim.

### GT-1: Parallel mechanism — work-stealing LIFO deques (crossbeam_deque)

`WalkParallel` (in `crates/ignore/src/walk.rs`) uses work-stealing via `crossbeam_deque`:
- Each thread holds a `crossbeam_deque::Worker<Message>` (LIFO / stack-based, not a channel)
- All threads share `Arc<[crossbeam_deque::Stealer<Message>]>` for cross-thread stealing
- Stealing is attempted by iterating through peer stealers (round-robin style) via `steal_batch_and_pop`
- The stack is LIFO by design to perform DFS, keeping peak memory lower than BFS (fewer open dir paths)

### GT-2: Thread spawning — std::thread::scope in WalkParallel::visit()

`WalkParallel::visit()` (walk.rs ~lines 1355–1431) seeds root paths into a `Stack`, creates N `Worker` structs, and spawns N threads via `std::thread::scope`. Threads are joined before `visit()` returns.

### GT-3: File dispatch — on the same traversal thread (no separate file queue)

Files are **not** placed into a separate queue and dispatched to other threads. Instead, when a thread encounters a file entry, it calls `self.visitor.visit(Ok(dent))` directly on its own thread. The `Haystack` is built and `SearchWorker::search()` executes on the same thread that found the file.

### GT-4: Output coordination — termcolor::BufferWriter (not mpsc for search_parallel)

`search_parallel` coordinates output via `termcolor::BufferWriter`:
- `args.buffer_writer()` creates a shared `BufferWriter`
- Each thread gets its own `Buffer` via `bufwtr.buffer()`
- After each file search the thread calls `bufwtr.print(&mut buf)`, which serializes stdout access via an internal `Mutex` inside `termcolor`

`mpsc::channel` is used in `files_parallel` (the `--files` listing mode), NOT in `search_parallel`. Conflating these two paths is a factual error.

### GT-5: Thread count formula

In `crates/core/flags/hiargs.rs` (~lines 168–174):
- `sort || one_file` → 1 thread (forces single-threaded)
- `--threads N` → N threads
- else → `available_parallelism().min(12)` (cap at 12)

Both the traversal (`WalkParallel`) and the search worker share this same thread count.

### GT-6: Termination protocol

- `Arc<AtomicUsize> active_workers`: each thread decrements on idle (Acquire ordering); when it reaches 0, a `Message::Quit` is pushed
- `Arc<AtomicBool> quit_now`: allows any thread to signal global early exit (e.g., `--max-count`)
- Domino: each thread receiving `Quit` pushes another `Quit` before exiting
- Workers spin-sleep 1 ms between steal attempts when stack is empty but `active_workers > 0`

### GT-7: Worker inner loop structure

`Worker::run()` (walk.rs ~1630–1635) loops: `get_work()` → `run_one(work)`.  
`Worker::run_one()` (walk.rs ~1638–1715):
- File/symlink: calls `visitor.visit(Ok(dent))` immediately
- Directory: reads it, calls visitor for the dir entry, calls `generate_work()` for each child  

`Worker::generate_work()` (walk.rs ~1731–1801) applies ignore/filter checks, then pushes `Message::Work(...)` onto the local deque.

### GT-8: Synchronization mechanisms

| Mechanism | Purpose |
|---|---|
| `crossbeam_deque` Worker + Stealer | Lock-free per-thread stack and stealing |
| `Arc<AtomicUsize> active_workers` | Termination detection (Acquire/Release) |
| `Arc<AtomicBool> quit_now` | Global early-exit signal (SeqCst) |
| `std::thread::scope` join | All threads complete before `visit()` returns |
| `termcolor::BufferWriter::print` | Serializes per-thread output to stdout (internal Mutex) |
| `Mutex<Stats>` in main.rs | Aggregates search stats across threads |
| `AtomicBool` in messages.rs | Cross-thread match/error flags |
| `eprintln_locked!` macro | Locks stdout before writing to stderr |
| `mpsc::channel` | Only in `files_parallel`; not in `search_parallel` |

### GT-9: Tests

Unit tests in `crates/ignore/src/walk.rs` (lines ~2047–2494):
- `assert_paths()` runs every test case against both `walk_collect` (sequential) and `walk_collect_parallel` (parallel) to verify behavioral equivalence
- `walk_collect_entries_parallel()` uses `Arc<Mutex<Vec<DirEntry>>>` to collect parallel results
- Tests cover: no ignores, gitignore, max/min depth, filesize limit, symlinks, symlink loops, same-filesystem, filter predicates

No integration test explicitly sets `--threads N > 1` to exercise parallel behavior.

### GT-10: Key types for reading list

| Priority | File | Role |
|---|---|---|
| 1 | `crates/ignore/src/walk.rs` | All parallel traversal, work-stealing, thread spawning, termination |
| 2 | `crates/core/main.rs` | `search_parallel` / `files_parallel`, visitor closure, BufferWriter usage |
| 3 | `crates/core/flags/hiargs.rs` | Thread count formula, walk_builder(), buffer_writer() |
| 4 | `crates/core/search.rs` | `SearchWorker` — the cloneable per-thread search unit |
| 5 | `crates/core/messages.rs` | `eprintln_locked!`, global atomic flags |

---

## Differentiators (high vs. low quality)

**Must-have for a high score:**
- Identifies crossbeam_deque (work-stealing, LIFO/stack-based, DFS)
- Correctly attributes output coordination to `termcolor::BufferWriter` for `search_parallel`
- Distinguishes `search_parallel` from `files_parallel` (mpsc is for files-only path)
- States files are searched on the same thread that traverses them (no separate file queue)
- Identifies thread count cap (available_parallelism, cap 12)
- Source-grounded (cites actual files/types)

**Acceptable gaps:**
- Exact line numbers
- The domino-Quit termination detail
- The 1ms sleep backpressure detail
- `eprintln_locked!` stderr coordination

**Automatic demotion:**
- Claiming mpsc is used for `search_parallel` output coordination (wrong)
- Claiming files are dispatched to a separate thread pool/queue for searching (wrong)
- Fabricating mechanisms not in the source
