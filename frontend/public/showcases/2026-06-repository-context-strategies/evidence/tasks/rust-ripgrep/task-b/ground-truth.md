# GT Card — rust/ripgrep Task B: Trace a CLI Flag Through to Search Behavior

**Written before reading any condition's final answer.**
**Grounded in:** task prompt + ripgrep source (crates/core/flags/, crates/ignore/src/, crates/core/main.rs, tests/misc.rs).

---

## Task Summary

Trace how a CLI flag (the task prompt exemplifies `-t`/`--type` and `-g`/`--glob`) flows from argument parsing to actual filtering of files searched. The answer must be source-grounded, not documentation-only.

---

## Task Family

**mixed** — The structural elements (which types/structs are involved, how they relate) are derivable from structural analysis, but the behavioral details (precedence ordering in `dir.rs`, type-vs-glob priority, "file name only" matching for types, config file injection) require source bodies.

---

## Ground Truth: The Implementation Path

### Stage 1 — Flag Definition and Parsing (LowArgs)

**Files:** `crates/core/flags/defs.rs`, `crates/core/flags/lowargs.rs`, `crates/core/flags/parse.rs`

Each flag is a unit struct implementing the `Flag` trait. The trait's `update(value, &mut LowArgs)` method mutates a `LowArgs` accumulator during parsing.

- `-g/--glob` (`struct Glob`) → appends to `LowArgs.globs: Vec<String>`
- `--iglob` (`struct IGlob`) → appends to `LowArgs.iglobs: Vec<String>`
- `-t/--type` (`struct Type`) → appends `TypeChange::Select { name }` to `LowArgs.type_changes: Vec<TypeChange>`
- `-T/--type-not` (`struct TypeNot`) → appends `TypeChange::Negate { name }`
- `--type-add` (`struct TypeAdd`) → appends `TypeChange::Add { def }`
- `--type-clear` (`struct TypeClear`) → appends `TypeChange::Clear { name }`

Parsing entry: `parse::parse_low()` reads `std::env::args_os()`, also reads `RIPGREP_CONFIG_PATH` (config file args are prepended to CLI args), dispatches each arg via `Parser::parse()` which calls `flag.update()`.

Full parse entry point: `parse::parse()` → `parse_low()` then `HiArgs::from_low_args(low)`.

### Stage 2 — Low-to-High Conversion (HiArgs)

**File:** `crates/core/flags/hiargs.rs`

`HiArgs::from_low_args(low)` transforms raw `Vec<String>`/`Vec<TypeChange>` into compiled matchers:

- **For `--type`:** `fn types(low)` → constructs `ignore::types::TypesBuilder`, calls `add_defaults()`, iterates `low.type_changes` applying `builder.select()` / `builder.negate()` / `builder.add_def()` / `builder.clear()`, builds `ignore::types::Types`.
- **For `--glob`:** `fn globs(state, low)` → constructs `ignore::overrides::OverrideBuilder`, adds each glob from `low.globs` with optional case-insensitivity (`glob_case_insensitive`), adds `low.iglobs` always with case-insensitivity enabled, builds `ignore::overrides::Override`.

`HiArgs` fields:
- `globs: ignore::overrides::Override` (compiled glob matcher)
- `types: ignore::types::Types` (compiled type matcher)

### Stage 3 — Walker Configuration

**File:** `crates/core/flags/hiargs.rs` (`walk_builder()` method)

`HiArgs::walk_builder()` creates `ignore::WalkBuilder` and configures it:
- `.overrides(self.globs.clone())` — sets the glob override matcher
- `.types(self.types.clone())` — sets the type matcher
- Other settings (max_depth, follow_links, hidden, ignore files, etc.) also set here

### Stage 4 — Directory Walk and Per-Entry Filtering

**Files:** `crates/ignore/src/walk.rs`, `crates/ignore/src/dir.rs`

The `WalkBuilder` creates a `WalkDir`-based iterator. Each entry passes through `Ignore::matched(path, is_dir)` in `dir.rs`, which enforces the following **priority chain** (source-confirmed):

1. **Glob overrides first** (highest precedence): `self.inner.overrides.matched(path, is_dir)` — if this returns whitelist or ignore, matching stops immediately. Globs always override ignore files and type matchers.
2. **Ignore files**: custom ignore, `.ignore`, `.gitignore`, `.git/info/exclude`, global gitignore, explicit ignore files — checked in that precedence order.
3. **Type matcher**: `self.inner.types.matched(path, is_dir)` — returns `Match::None` for directories. Matches against **file name only** (not full path). If any type is selected and the file doesn't match → `Match::Ignore`.
4. **Hidden check**: if not yet whitelisted and file is hidden → skip.
5. **Max filesize check.**

**Critical precedence fact (source-confirmed, also documented in `--type` flag docs):**
> `--type` has lower precedence than `--glob` and any rules in ignore files.

The `--glob` override can whitelist a file that would otherwise be ignored by type filters or by `.gitignore`.

### Stage 5 — Search Execution

**File:** `crates/core/main.rs`

After walk filtering, entries become `Haystack` objects via `HaystackBuilder::build_from_result()`. The flag does not affect the search/match phase — it only affects which files are fed to the searcher.

`search()` (single-threaded) and `search_parallel()` both follow the same pattern:
- `args.walk_builder()?.build()` yields filtered `DirEntry` items
- `haystack_builder.build_from_result(result)` converts to searchable haystacks
- `searcher.search(&haystack)` does the actual regex matching

---

## Key Behavioral Details

### Type Matching (`--type`)

- Matching is **file-name-only** (not full path): confirmed in `types.rs::Types::matched()`.
- `--type=all` selects all recognized types — effectively "whitelist mode."
- `--type-add 'foo:*.foo'` adds a custom type definition.
- `--type-add 'src:include:cpp,py,md'` composes types from others using the `include:` directive.
- Type definitions ship as defaults in `crates/ignore/src/default_types.rs`.
- After `--type-clear name`, selecting that type raises an error (no globs remain).

### Glob Matching (`--glob`)

- Uses gitignore-style matching (`ignore::overrides` delegates to `Gitignore` backend).
- Globs starting with `!` are **negation/ignore** globs (exclude matching files).
- `--iglob` is case-insensitive glob.
- Multiple globs: **last matching glob wins**.
- Globs match against the **full path**, not just file name.
- Note from `--glob` docs: `-g foo` won't match `foo/bar` — use `-g 'foo/**'` instead.

### Flag Interaction

- `--glob` overrides `--type`, ignore files, and `.gitignore`.
- `--glob-case-insensitive` makes all `-g` globs case-insensitive.
- Config file (`RIPGREP_CONFIG_PATH`) flags are prepended to CLI args; later CLI flags can override them.
- `--no-ignore` disables ignore file processing but does not affect `--type` or `--glob`.
- Sorting flags (`--sort`) force single-threaded mode.

---

## Required Reading List

**To understand the full pipeline:**
1. `crates/core/flags/defs.rs` — all flag definitions including `struct Glob`, `struct Type`, `struct TypeAdd`, etc.
2. `crates/core/flags/lowargs.rs` — `LowArgs` struct; `TypeChange` enum.
3. `crates/core/flags/parse.rs` — `parse()`, `parse_low()`, config file integration.
4. `crates/core/flags/hiargs.rs` — `HiArgs::from_low_args()`, `fn types()`, `fn globs()`, `walk_builder()`.
5. `crates/ignore/src/dir.rs` — `Ignore::matched()` with the priority chain.
6. `crates/ignore/src/types.rs` — `Types::matched()` with file-name-only behavior.
7. `crates/ignore/src/overrides.rs` — `Override` glob matcher.
8. `crates/ignore/src/walk.rs` — `WalkBuilder`, iterator construction.
9. `crates/core/main.rs` — `search()`, `search_parallel()` top-level flow.
10. `tests/misc.rs` — integration tests for type and glob filtering.

---

## Relevant Tests

**Unit tests (inline in `defs.rs`):**
- `test_glob` — verifies `--glob foo` / `-g foo` / `-gfoo` all set `args.globs == ["foo"]`
- `test_type` — verifies `-t rust` → `TypeChange::Select { name: "rust" }`
- `test_glob_case_insensitive`, `test_iglob`, `test_type_add`, `test_type_clear`, `test_type_not`

**Integration tests (`tests/misc.rs`):**
- `file_types` — `-t rust` limits search to `.rs` files
- `file_types_all` — `-t all` searches all recognized-type files only
- `file_types_negate` — `-T rust` excludes `.rs` files
- `file_types_negate_all` — `-T all` excludes all recognized files
- `file_type_clear` — `--type-clear rust -t rust` yields error (no globs)
- `file_type_add` — `--type-add 'wat:*.wat' -t wat` adds custom type
- `file_type_add_compose` — `include:` directive composes types
- `glob` — `-g '*.rs'` searches only `.rs` files
- `glob_negate` — `-g '!*.py'` excludes `.py` files
- `glob_case_insensitive` — `--iglob '*.html'` matches case-insensitively

---

## Uncertainties and Out-of-Contract Items

- Behavior when `--glob` and `--type` both match the same file is confirmed by source priority, but runtime edge cases (e.g., symlink traversal interacting with `--follow` and `--glob`) would need runtime testing.
- The exact behavior of `--type=all` for file names with no extension cannot be fully confirmed without runtime testing.
- Config file merging order (config args prepended or appended) is confirmed source (`parse_low()` concatenates config args before CLI args), but interaction with `--no-config` and the config path env var would benefit from runtime verification.

---

## What a Correct Answer Must Include

**Required for full credit:**
1. End-to-end pipeline: `defs.rs` (flag definition) → `LowArgs` accumulation → `HiArgs::from_low_args()` → compiled matchers → `walk_builder()` → `WalkBuilder` → `dir.rs` `Ignore::matched()` → search.
2. The precedence ordering: glob overrides > ignore files > type matcher (source-confirmed from `dir.rs`).
3. The file-name-only matching for `--type` vs full-path matching for `--glob`.
4. `LowArgs` → `HiArgs` distinction and the role of `fn types()` and `fn globs()` in the conversion.
5. Integration test references (`tests/misc.rs`) and unit tests in `defs.rs`.

**Acceptable to omit or approximate:**
- Exact signatures of every intermediate function.
- `--pre-glob` / `--pre` preprocessor behavior.
- Internal details of `Gitignore` backend used by `Override`.
