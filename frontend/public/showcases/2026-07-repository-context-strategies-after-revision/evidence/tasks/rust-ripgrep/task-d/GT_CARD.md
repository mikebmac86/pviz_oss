## GT Card: Rust Task D

**Task prompt (condensed):** Blast radius and coupling analysis for `crates/ignore/src/lib.rs`. Report dependents, most-used types/traits/functions, cycles, structural risk indicators, and test coverage. Source-grounded.

**Task family:** mixed

**Core mechanism / structural conclusion:**
`crates/ignore/src/lib.rs` is a facade and error-hub file for the `ignore` crate. It serves two roles: (1) declares all sibling modules via `mod` declarations, and (2) is the sole home of crate-wide cross-cutting types `Error`, `Match<T>`, and `PartialErrorBuilder`. Every sibling module imports these types back via `crate::` paths, creating a 7-node SCC spanning all of `crates/ignore/src/`. Externally, the file has 7 bundle-detected importers, but source inspection reveals at least 3 additional `crates/core` files (hiargs.rs, haystack.rs, search.rs) depend on types exposed through lib.rs that the bundle misses.

**Critical depth point:**
The bundle's importer count (7) is an undercount. Source-level grep reveals `crates/core/hiargs.rs`, `crates/core/haystack.rs`, and `crates/core/search.rs` consume `ignore::WalkBuilder`, `ignore::DirEntry`, `ignore::overrides::Override`, and `ignore::types::Types` — all exposed through lib.rs's public namespace. True blast radius is 10+ files across 2 crates. Additionally, `Error` is the single most load-bearing item: its 8-variant enum (Partial, WithLineNumber, WithPath, WithDepth, Loop, Io, Glob, UnrecognizedFileType, InvalidDefinition) is used in all 5 sibling modules that return errors; renaming any variant requires exhaustive match updates across all of them.

**Required conclusions:**
- 7-node SCC includes: lib.rs, dir.rs, gitignore.rs, overrides.rs, pathutil.rs, types.rs, walk.rs
- Cycle mechanism: lib.rs `mod` declares siblings (outgoing), siblings use `crate::Error/Match/PartialErrorBuilder` (incoming)
- `Error` enum is most load-bearing type (used by all 5 error-returning modules)
- `Match<T>` is second most load-bearing (used by dir.rs, gitignore.rs, overrides.rs, types.rs)
- `PartialErrorBuilder` third (used by walk.rs, dir.rs, gitignore.rs)
- Re-exported walk types (WalkBuilder, WalkState, DirEntry, etc.) are the primary cross-crate API surface
- Test coverage is thin: only 2 external test files exist and both target gitignore.rs, not lib.rs's declared types
- `#[deny(missing_docs)]` is enforced crate-wide from lib.rs
- Risk score 47.1, blast radius 7 per bundle; true blast radius higher per source

**Disallowed claims:**
- That the SCC is a design anti-pattern (it is a normal Rust module ownership structure)
- That there are no tests at all (inline `#[cfg(test)] mod tests` exists in lib.rs with TempDir helper; walk.rs and dir.rs have extensive inline tests; some integration tests exercise the crate indirectly)
- That all 7 bundle-detected importers are external (5 are internal SCC members)
- That the cycle causes runtime performance problems (it does not)

**Acceptable evidence by condition:**
- raw: N/A (not run)
- pviz: Bundle queries to establish structure + source reads to verify and find bundle gaps
- solo: Bundle queries only; must establish SCC membership, type ranking from declared_types and use_statements, explicitly flag uncertainties

**Known representation limits:**
Bundle uses heuristic confidence (0.7–0.8) for Rust edges. The bundle misses 3 crates/core importer files. `language_facts.rust.use_statements` doesn't provide call counts. The `summary.cycles.cycle_detail` field is empty (no pre-serialized trace). No call-frequency index available for Rust.

**Expected solo ceiling:**
From bundle alone, solo can establish: 7-importer count, all 7 SCC members by name, declared types (Error, Match, PartialErrorBuilder, TempDir), re-exported walk types, risk score and metrics, test file count and their targets, comment density and SLOC. Solo cannot: find the 3 additional crates/core importers, verify Error variant count, establish call-site details for Match combinators.

**Source authority:**
- `crates/ignore/src/lib.rs` — primary; defines Error (8 variants), Match<T>, PartialErrorBuilder; declares 7 mods; re-exports 7 walk types
- `crates/ignore/src/walk.rs` — defines DirEntry, WalkBuilder, WalkState, etc.; imports crate::Error and PartialErrorBuilder
- `crates/ignore/src/dir.rs` — imports crate::{Error, Match, PartialErrorBuilder}; largest file in SCC
- `crates/core/hiargs.rs`, `crates/core/haystack.rs`, `crates/core/search.rs` — cross-crate consumers missed by bundle
- `crates/ignore/tests/gitignore_matched_path_or_any_parents_tests.rs` — only substantial external test file
