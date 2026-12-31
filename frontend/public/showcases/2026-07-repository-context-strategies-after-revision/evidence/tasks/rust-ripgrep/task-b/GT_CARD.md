## GT Card: Rust/ripgrep Task B

**Task prompt (verbatim or condensed):** Trace a CLI flag (e.g., `-t`/`--type` or `--glob`) from command-line parsing through to which files are searched. Provide: (1) a summary of the flag flow, (2) a prioritized reading list, (3) a step-by-step implementation path, (4) type/configuration relationships, (5) flag interactions, (6) relevant tests, (7) runtime uncertainties, (8) files inspected.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
CLI flags like `-t`/`--type` and `--glob` flow through a two-phase parsing pipeline into the `ignore` crate's walking infrastructure. Raw flag tokens are dispatched via the `Flag` trait to `LowArgs` (flat accumulator); then `HiArgs::from_low_args()` converts `LowArgs` into compiled matchers (`ignore::types::Types` for type filters; `ignore::overrides::Override` for glob filters). `HiArgs::walk_builder()` installs both matchers into `ignore::WalkBuilder`. During directory traversal, `Ignore::matched()` in `dir.rs` tests every `DirEntry` against matchers in strict precedence order: (1) override globs, (2) ignore-file rules, (3) type filter. Entries that match "ignore" are silently skipped before any file content is read.

**Critical depth point:**
Two non-obvious behaviors must be established for a complete answer:

1. **Precedence ordering in `Ignore::matched()` (`dir.rs`)**: Override globs take highest precedence and return immediately if matched; type filter is checked *last* (after ignore files). This means `--glob` can override `--type` decisions. A full answer must name this chain, not merely say "both layers exist."

2. **Whitelist mode**: When any `-t`/`--type` selection is active, `types.has_selected = true`. Any file that matches *no* selected type returns `Match::Ignore` — i.e., the type filter operates as a whitelist, not merely a blacklist. This is distinct from `--type-not` negation.

**Required conclusions:**
- The five-layer flag flow: `defs.rs` (define) → `parse.rs` (dispatch) → `lowargs.rs` (accumulate) → `hiargs.rs` (compile) → `ignore` crate (filter during walk)
- `LowArgs` holds `globs: Vec<String>` and `type_changes: Vec<TypeChange>`; `TypeChange` enum has `Select`, `Negate`, `Add`, `Clear` variants
- `HiArgs::from_low_args()` calls `types()` (builds `ignore::types::Types`) and `globs()` (builds `ignore::overrides::Override`); `types()` calls `builder.add_defaults()` to load ~250 built-in type definitions
- `HiArgs::walk_builder()` installs both compiled matchers into `WalkBuilder` via `.types()` and `.overrides()` — this is the bridge between the flag layer and the walk layer
- Precedence in `Ignore::matched()`: overrides > ignore files > type filter
- Whitelist mode: active when `has_selected = true` (any `-t` selection present)
- Key test functions in `tests/misc.rs`: `file_types`, `file_types_all`, `file_types_negate`, `file_type_add`, `file_type_clear`, `glob`, `glob_negate`, `glob_case_insensitive`
- `tests/feature.rs` contains no type/glob-specific tests

**Disallowed claims:**
- That `--type` and `--glob` are checked simultaneously with no ordering (they have strict precedence)
- That `HiArgs` directly calls ignore-crate matching (it compiles matchers; `main.rs` and `WalkBuilder` do the calling)
- That the type filter is applied *before* glob overrides
- That `ignore::types::Types` is part of `ignore`'s public re-export (it is not; only walk types are re-exported from `lib.rs`)

**Acceptable evidence by condition:**
- raw: N/A — not performed for this experiment
- pviz: Source reads of `defs.rs`, `lowargs.rs`, `hiargs.rs`, `parse.rs`, `types.rs`, `dir.rs`, `walk.rs`, `overrides.rs`, `main.rs`, `tests/misc.rs`; bundle navigation to find relevant files first
- solo: Bundle-sourced `declared_types`, `use_statements`, `impl_traits`, edge graph to establish architectural layers; explicit acknowledgment that `HiArgs`→`WalkBuilder` bridge and method-level details are unresolvable from bundle

**Known representation limits:**
The bundle does not expose: method/function signatures or names (only type names), enum variant names, `TypeChange` variants, the `HiArgs::walk_builder()` method, or the content of `tests/misc.rs` test functions. The `ignore` crate's `lib.rs` does not re-export `Types`/`TypesBuilder`, so no edge from `main.rs` to `ignore::types` appears in the bundle. This creates an unbridgeable gap between `hiargs.rs` and the walk layer for a solo/bundle-only session.

**Expected solo ceiling:**
Solo can establish: all key files and crate layers; the five-level architecture; `TypeChange` variants (by inference); the existence of both `Types` and `Override` in `dir.rs`; that `HiArgs` and `WalkBuilder` are both used in `main.rs`; config-file flag loading via `config.rs`; test files by name but not test function names. Solo cannot confirm: `HiArgs::walk_builder()` exists, exact precedence in `Ignore::matched()`, whitelist mode semantics, or specific `tests/misc.rs` test names.

**Source authority:**
- `crates/core/flags/defs.rs` — `Glob::update()` (line ~2504), `Type::update()` (line ~6862)
- `crates/core/flags/lowargs.rs` — `LowArgs` struct, `TypeChange` enum
- `crates/core/flags/hiargs.rs` — `types()` (~line 1186), `globs()` (~line 1210), `walk_builder()` (~line 874)
- `crates/core/flags/parse.rs` — `parse_low()`, config file handling (~lines 95–112), flag dispatch (~lines 285–287)
- `crates/ignore/src/dir.rs` — `Ignore::matched()` (~lines 401–444) — **primary authority for precedence**
- `crates/ignore/src/types.rs` — `TypesBuilder::build()`, `Types::matched()`
- `crates/ignore/src/overrides.rs` — `Override::matched()`
- `crates/ignore/src/walk.rs` — `should_skip_entry()` (~lines 1939–1950)
- `tests/misc.rs` — `file_types`, `file_types_negate`, `file_type_add`, `glob`, etc.
