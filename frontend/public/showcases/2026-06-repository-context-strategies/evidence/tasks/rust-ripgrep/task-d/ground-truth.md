# Ground Truth Card — Task D
## Blast Radius and Coupling Analysis for `crates/ignore/src/lib.rs`

**Written before reading any condition's final answer.**
**Task family:** mixed — structural evidence (importers, SCC, edges, risk scores) is directly useful;
source decides key conclusions about external blast radius, behavioral semantics, and test coverage depth.

---

## Task Prompt (verbatim summary)

The developer wants to understand the risk and reach of a refactor to
`crates/ignore/src/lib.rs`. Questions:

1. Which files/crates/modules depend on it (directly and transitively)?
2. Which of its types/traits/functions/constants are used from the most files (load-bearing)?
3. Is it involved in circular dependencies?
4. Structural risk indicators (comment density, file size, dependency count)?
5. Are there tests covering the highest-risk areas?

---

## GT Claim 1 — External Blast Radius

**Source-verified external dependents (inter-crate, in `crates/core/`):**

| File | Symbols imported |
|---|---|
| `crates/core/flags/hiargs.rs` | `ignore::WalkBuilder`, `ignore::types::Types`, `ignore::types::TypesBuilder`, `ignore::overrides::Override`, `ignore::overrides::OverrideBuilder` — most intense consumer (12+ use sites) |
| `crates/core/main.rs` | `ignore::WalkState` — used at 8 sites in parallel-walk callbacks |
| `crates/core/haystack.rs` | `ignore::DirEntry` (stored field), `ignore::Error` (pattern-matched) |
| `crates/core/search.rs` | `ignore::overrides::Override` (stored in `Config`) |

No other workspace crate (`grep`, `grep-searcher`, `grep-printer`, `grep-cli`, `grep-regex`,
`grep-matcher`, `globset`) has `ignore` in its `Cargo.toml` dependencies.

**Bundle anomaly (RR-BR-001):** The bundle reports only 7 direct importers and omits
`hiargs.rs`, `haystack.rs`, and `search.rs` from its edge list. True external count is at
least 4 inter-crate files, not 1.

---

## GT Claim 2 — Internal (Intra-Crate) Blast Radius

All five named submodules import from lib.rs via `use crate::`:

| Module | Imports |
|---|---|
| `walk.rs` | `Error`, `PartialErrorBuilder` |
| `dir.rs` | `Error`, `Match`, `PartialErrorBuilder` |
| `gitignore.rs` | `Error`, `Match`, `PartialErrorBuilder` |
| `overrides.rs` | `Error`, `Match` |
| `types.rs` | `Error`, `Match` |
| `pathutil.rs` | `walk::DirEntry` (re-exported through lib.rs) |

`default_types.rs` is in the bundle's SCC but source inspection finds no `use crate::` in it;
the bundle edge (`default_types.rs → lib.rs`) appears to be a false positive from test-code
`use super::` being misclassified.

---

## GT Claim 3 — Most Load-Bearing Types (Ranked)

**Own types defined in lib.rs:**

1. **`Error`** (8 variants including recursive `Box<Error>`) — consumed by all 5 other intra-crate
   modules plus external `haystack.rs`. Every public API returns `Result<_, Error>`. Adding or
   renaming a variant requires touching all 5 modules. Has a hand-rolled `Clone` impl that
   special-cases `io::Error` via `raw_os_error()`.

2. **`Match<T>`** — consumed by 4 intra-crate modules (`dir`, `gitignore`, `overrides`, `types`).
   Three variants (`None`, `Ignore`, `Whitelist`) appear in `match` arms across 4+ files. Methods
   (`is_none`, `is_ignore`, `is_whitelist`, `invert`, `map`, `or`) are called throughout.

3. **`PartialErrorBuilder`** — crate-internal, consumed by 3 modules (`walk`, `dir`, `gitignore`).
   Not public but essential to all error-accumulation paths.

**Re-exported types (from `walk.rs` via `pub use`):**

4. **`WalkBuilder`** — primary user-facing walk constructor; used heavily in `hiargs.rs:874`.
5. **`WalkState`** — used at 8 call sites in `main.rs` parallel-walk callbacks.
6. **`DirEntry`** — stored as a field in `Haystack` struct; drives the main search pipeline.
7. **`Walk`, `WalkParallel`, `ParallelVisitor`, `ParallelVisitorBuilder`** — public API surface,
   less directly referenced but structurally integral.

---

## GT Claim 4 — Cycles

**Confirmed 6-member intra-crate SCC** (static and runtime SCC agree):
- `lib.rs`, `default_types.rs`, `gitignore.rs`, `overrides.rs`, `types.rs`, `walk.rs`
- Standard Rust crate-root-as-glue pattern; valid Rust but co-refactoring is required.

**Additional cycle missed by bundle:**
- `dir.rs` imports `use crate::{Error, Match, PartialErrorBuilder}` (dir.rs:31);
  lib.rs declares `mod dir;`. This is a genuine back-edge creating a cycle involving dir.rs.
  The bundle incorrectly reports `dir.rs` scc_size=1 (see RR-BR-001 / pviz false negative).

**walk ↔ dir bidirectional coupling:**
- `walk.rs:19` — `use crate::dir::{Ignore, IgnoreBuilder};`
- `dir.rs:30` — `use crate::walk::DirEntry;`
- `pathutil.rs:3` — `use crate::walk::DirEntry;`
- This means `DirEntry` cannot be extracted to a separate crate without simultaneously
  breaking `dir.rs`.

---

## GT Claim 5 — Structural Risk Indicators

- **`#[deny(missing_docs)]` at lib.rs:47**: Any newly added public item without a doc comment
  will fail compilation. Hidden friction during a refactor.
- **`Error` with 8 variants and `Box<Error>` recursion**: Recursive type with hand-rolled
  `Clone` that discards non-OS error context on clone.
- **Risk score 45.1** (4th highest in repo); blast radius 7 (tied highest with `globset/lib.rs`).
- **File size**: 544 LOC / 361 SLOC — moderate, but densely coupled to 5+ files.

---

## GT Claim 6 — Test Coverage

**Coverage per file (inline `#[test]` functions):**

| File | `#[test]` functions |
|---|---|
| `walk.rs` | 16 (exercise WalkBuilder API — best coverage of re-exported public API) |
| `dir.rs` | 22 (central ignore-rule evaluation logic) |
| `gitignore.rs` | 9 + external test files |
| `overrides.rs` | 9 |
| `types.rs` | 2 |
| `lib.rs` | **0** (mod tests contains only shared infrastructure: TempDir, err! macro) |

**Critical gap:** Neither `Error` nor `Match<T>` have direct unit tests. The hand-rolled
`Clone` impl for `Error`, `Error::Display`, `Error::from_walkdir()`, `Match::map()`,
`Match::or()` — all untested.

**External test files:** `crates/ignore/tests/gitignore_matched_path_or_any_parents_tests.rs`
and `crates/ignore/tests/gitignore_skip_bom.rs` cover `Gitignore` API, not the lib.rs types.

---

## GT Claim 7 — Known Bundle Representation Gap

**RR-BR-001 (MATERIAL for this task):** Bundle omits inter-crate edges from:
- `crates/core/flags/hiargs.rs` → ignore
- `crates/core/haystack.rs` → ignore
- `crates/core/search.rs` → ignore

Bundle reports 7 direct importers; source-verified count is at least 10.
Solo cannot detect this gap. Raw can find it via grep. Pviz can discover it via source
cross-audit.

**Additional bundle errors (pviz cross-audit category):**
- **False positive**: `default_types.rs → lib.rs` edge is likely misclassified (source
  shows no `use crate::` in default_types.rs; test uses `use super::DEFAULT_TYPES`).
- **False negative**: `dir.rs → lib.rs` edge is missing from the bundle (source confirms
  `use crate::{Error, Match, PartialErrorBuilder}` at dir.rs:31).
