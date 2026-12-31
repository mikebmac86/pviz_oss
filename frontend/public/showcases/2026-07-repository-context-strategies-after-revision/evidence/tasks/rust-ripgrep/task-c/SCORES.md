## Scores: Rust/ripgrep Task C

**GT card authority:** GT_CARD.md — ground truth derived from source reads of `crates/ignore/src/walk.rs`, `crates/core/main.rs`, `crates/core/flags/hiargs.rs`, `crates/core/search.rs`, `crates/core/messages.rs`  
**Task family:** behavioral_semantic

**Note:** Raw condition was not run for this experiment. pviz and solo only.

---

### pviz (229f9fb8)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | **15/15** |

**D1 rationale:** All required GT conclusions established and traceable to source reads. Correctly identifies work-stealing LIFO deques via `crossbeam_deque`, `std::thread::scope` spawning in `WalkParallel::visit()`, files dispatched on the same traversal thread (no separate queue), `termcolor::BufferWriter` with per-thread `Buffer` as the `search_parallel` output mechanism, thread count formula (`available_parallelism().min(12)`, sort → 1), domino-Quit termination protocol with `Arc<AtomicUsize> active_workers` and `Arc<AtomicBool> quit_now`, and `files_parallel` as the code path that uses `mpsc::channel` (correctly distinguished from `search_parallel`). Unit tests in walk.rs lines 2047–2494 with `assert_paths` dual-mode testing also identified.

**D2 rationale:** Critical depth point fully established. Files are explicitly stated as dispatched "immediately to the caller-supplied per-thread visitor closure on the same thread — there is no separate file queue." Output coordination via `BufferWriter::print()` internal Mutex is explicitly named. The distinction between `search_parallel` (BufferWriter) and `files_parallel` (mpsc) is drawn precisely and attributed to source.

**D3 rationale:** Fact/inference/unknown clearly separated throughout. Uncertainty section correctly flags six items not directly verified from source: termcolor internal locking semantics (external crate), steal batch size at runtime, sleep tail-latency, 12-thread-cap rationale, termination race window memory-model proof, and SearchWorker clone cost. No overclaims observed. All positive claims traceable to a tool result.

**D4 rationale:** Hybrid approach: ~7 bundle queries for orientation, then 6 targeted source reads (walk.rs, main.rs, hiargs.rs, search.rs, messages.rs, ignore/src/lib.rs) plus 3 Grep calls. 29 total tool calls for a behavioral task requiring function-level understanding of concurrent code. No redundant reads or failed paths of note. Bundle was used for navigation, source for confirmation and depth — appropriate division.

**D5 rationale:** Eight-section structure maps directly to the task prompt's eight-part request. Tables, ASCII type diagram, and step-by-step path with line numbers are all actionable. No padding or repetition. Length is proportionate to task complexity.

**Bundle contribution:** navigation  
**Bundle contribution evidence:** Bundle oriented the pviz agent to the key files (walk.rs, main.rs, hiargs.rs) and confirmed the crossbeam_deque dependency, but all behavioral conclusions were drawn from subsequent source reads. The bundle did not independently yield the BufferWriter/mpsc distinction or the file-dispatch-on-same-thread behavior.  
**pviz vs raw on D1+D2:** n/a (raw not run)  
**Error attribution:** None  
**Representation impact:** none  
**Postfix sensitivity:** low

---

### solo (413d5116)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 2/4 | 1/3 | 2/3 | 3/3 | 2/2 | **10/15** |

**D1 rationale:** Core traversal mechanism correctly established: work-stealing via `crossbeam_deque::Worker` (LIFO), shared `Arc<[Stealer<Message>]>`, `WalkParallel` with N spawned threads, `WalkState` signaling, `quit_now: Arc<AtomicBool>` and `active_workers: Arc<AtomicUsize>` for termination, thread count pipeline (defs.rs → lowargs.rs → hiargs.rs). **Material error:** states "Results flow back to the main thread via `std::sync::mpsc` channels" as the mechanism for `search_parallel`. This is factually wrong — `search_parallel` uses `termcolor::BufferWriter`; `mpsc` appears only in `files_parallel`. This error propagates through the summary, implementation path step 8, type diagram, and synchronization table. Additionally, the claim that files are dispatched on the same traversal thread is never explicitly stated. Required conclusion on output coordination is wrong; file-dispatch model is absent.

**D2 rationale:** Critical depth point not established. Neither the "files dispatched on same thread" behavior nor the `termcolor::BufferWriter` output mechanism is present. The `BufferWriter` type does not appear anywhere in the answer. The error on `mpsc` directly displaces what would have been D2 credit. Partial credit for correctly identifying the DFS/LIFO design rationale (from bundle doc comment) and the `WalkState` traversal control signal, which are adjacent to the depth point.

**D3 rationale:** Uncertainty section is exemplary for bundle-only mode: eight explicitly flagged gaps including function signatures, default thread count formula, mpsc channel structure, output ordering guarantee, WalkState variant names, and Worker field attribution. The `pviz-bundle-only-querying` skill was invoked, correctly scoping the investigation. **Overclaim:** the `mpsc` result-path claim ("Results flow back to the main thread via `std::sync::mpsc` channels") is stated with full confidence from a bundle import list alone — the bundle shows `mpsc` is imported by main.rs but cannot reveal which code path uses it. This should have been flagged as "mpsc is imported; which code path is unclear without source." The uncertainty section catches many gaps but misses this one. Solo credit rule partially applied: the agent correctly bounded itself on function signatures and default formula, but did not catch the mpsc overclaim.

**D4 rationale:** Invoked `pviz-bundle-only-querying` skill appropriately. Ran ~21 bundle queries via Python, covering `language_facts`, `globals` (highest-value field, including embedded doc comments), `imports_external`, `use_statements`, `traits`, `impl_traits`, edges, `summary.testing`, and `summary.hotspots`. No obvious redundancy; query progression shows deliberate narrowing. For a behavioral task, this volume is appropriate given that the investigation mode bars source reads.

**D5 rationale:** Eight-section structure matches the task prompt. Type diagram, synchronization table, and investigation log are well-organized. The answer is longer than pviz due to hedging and methodology transparency, but the additions are structured (not rambling). Usable as a reference for a developer, modulo the output-coordination error.

**Solo capability boundary:** Bundle correctly established traversal types (WalkParallel, Worker, Stealer), crossbeam_deque pattern, LIFO/DFS design rationale (from embedded doc comment in globals field), thread count data-flow pipeline, ParallelVisitorBuilder trait, and WalkState control signals. Bundle could not establish: function-level behavior (which code path uses mpsc vs. BufferWriter), file-dispatch-on-same-thread semantics, exact thread count formula, or any method signatures. The critical failure was drawing a confident output-coordination conclusion from an import list without acknowledging the ambiguity.  
**Error attribution:** The `mpsc` overclaim originates from observing `std::sync::mpsc` in main.rs's `imports_external` bundle field and inferring it is the primary result-collection mechanism, without recognizing that main.rs contains two code paths (search_parallel and files_parallel) that are not distinguishable from imports alone. This is a reasoning error, not a bundle representation gap.  
**Representation impact:** material — the `BufferWriter` output coordination mechanism cannot be established from the bundle; this is a genuine capability ceiling for solo on this task.  
**Postfix sensitivity:** medium — a postfix that simply names BufferWriter as the output mechanism would resolve the D1 and D2 gaps cleanly.

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | **15** | navigation |
| solo | 2 | 1 | 2 | 3 | 2 | **10** | navigation |

**Key finding for this task:** This is a behavioral task where the decisive detail — that `search_parallel` coordinates output via `termcolor::BufferWriter` while `files_parallel` uses `mpsc` — is not derivable from import lists alone; it requires reading function bodies. The pviz agent resolved this by reading main.rs directly, earning a perfect score. The solo agent saw the `mpsc` import, drew a confident (wrong) conclusion, and that single overclaim propagated to cost it 5 points across D1–D3. Solo's investigation discipline was otherwise strong: the uncertainty section is a model for bundle-only calibration. The task shows that behavioral tasks with multiple concurrent code paths are a systematic solo ceiling: bundle imports aggregate across paths and cannot distinguish which path uses which mechanism.
