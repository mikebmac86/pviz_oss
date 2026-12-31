## Assessment: Rust/ripgrep Task B

**Task:** Trace a CLI flag (`-t`/`--type` or `--glob`) from command-line parsing through to search behavior in ripgrep.

---

### raw

Not performed for this experiment.

---

### pviz (1c656c0b)

**Approach:** Started with a Bash directory listing to locate the bundle and source tree, then issued 5 bundle queries (via PowerShell + node.js) to identify key files. Pivoted quickly to direct source reads for all major files in the flag-to-walk pipeline.

**Tool counts:** Read=16, PowerShell=11, Grep=9, Bash=5  
**Source files read:** `flags/mod.rs`, `flags/defs.rs` (×2), `flags/lowargs.rs`, `flags/hiargs.rs`, `ignore/src/types.rs`, `ignore/src/walk.rs`, `ignore/src/dir.rs` (×3), `core/main.rs`, `flags/parse.rs` (×2), `tests/feature.rs`, `tests/misc.rs`, `ignore/src/default_types.rs`  
**Bundle queries:** 5 (top-level structure, meta/summary, node filter by flag/type/glob/walk, function lists from key files, edges for dependency chain)  
**Evidence mode:** source_plus_bundle

**What the session established:**
- Complete five-layer flag flow: `defs.rs` → `parse.rs` → `lowargs.rs` → `hiargs.rs` → `ignore` crate
- Exact `Glob::update()` (appends to `args.globs`) and `Type::update()` (pushes `TypeChange::Select`) from direct source reads with line numbers
- `LowArgs` fields `globs: Vec<String>` and `type_changes: Vec<TypeChange>`; all four `TypeChange` variants (`Select`, `Negate`, `Add`, `Clear`) confirmed by source read
- `hiargs.rs` functions `types()` (lines 1186–1206) and `globs()` (lines 1210–1231) with full code excerpts; both call `add_defaults()` and process `TypeChange` variants
- **Bridge confirmed**: `HiArgs::walk_builder()` (lines 874–918) calls `.overrides(self.globs.clone())` and `.types(self.types.clone())` on `WalkBuilder`
- **Precedence chain confirmed** from `dir.rs` lines 401–444: overrides (highest, returns immediately) → ignore-file rules → type filter (lowest)
- **Whitelist mode confirmed**: `types.has_selected = true` when any `-t` is active; files not matching any selected type return `Match::Ignore`
- Config-file handling in `parse.rs` (lines 95–112): `RIPGREP_CONFIG_PATH` args merged; double-parse if config present
- Specific test function names in `tests/misc.rs`: `file_types`, `file_types_all`, `file_types_negate`, `file_type_clear`, `file_type_add`, `file_type_add_compose`, `glob`, `glob_negate`, `glob_case_insensitive`, etc.
- `tests/feature.rs` confirmed to contain no type/glob-specific tests (via Grep)
- Interaction table covering 8 flag combinations including `-T`/`--type-not` win semantics and `--pre-glob` independence

**What the session missed or could not establish:**
- Minimal: no significant gaps relative to GT card. The session covered all 8 required outputs with source-confirmed specificity.
- The `overrides.rs` section was described from grep results rather than a full read, so the internal `Gitignore`-backed implementation of `Override` was noted but not fully detailed — a minor gap, not a required conclusion.

**Confidence calibration:**
The session correctly distinguished source-confirmed facts (named with line numbers) from inferences. Section 7 explicitly enumerates runtime uncertainties (config-file ordering, `-T all` + `--type-add` interaction, directory glob filtering, thread-safety of `Types::matched()`). No overclaims observed. One minor imprecision: "files not matching get `Match::Ignore(Glob::unmatched())`" is correct but `Glob::unmatched()` may not be the exact method name — the GT card accepts this.

**Bundle contribution (pviz):** navigation  
The bundle was used in the first 5 queries to identify which files to read and to confirm the dependency graph structure (edges showing `parse.rs → hiargs.rs → ignore`). Once the reading list was established, the session relied entirely on source reads. The bundle contributed navigation efficiency: the session went directly to the right files without false starts. It did not contribute quantitative structural context that changed the substance of the answer.

**Anomalies:**
- `defs.rs` was read twice (lines 2502–2600 and 6860–7030, split into two Read calls) — expected for a large file
- `dir.rs` was read three times (exploring different line ranges) — expected for a complex file
- `parse.rs` was read twice — expected
- Initial node.js-based bundle query failed (path escaping) and was retried via PowerShell — minor harness artifact, no impact on answer quality

---

### solo (0fc65787)

**Approach:** Read two skill files (`pviz-bundle-only-querying.md`, `investigation-audit-bundleonly.md`) to understand bundle-query protocol, then issued 11 Python-script-based bundle queries (written to scratchpad via Write, executed via PowerShell). No source files read for the task itself.

**Tool counts:** PowerShell=15, Write=11, Glob=2, Read=2  
**Source files read:** none (only skill files read)  
**Bundle queries:** 11 (initial structure, meta, key flag files via `language_facts`, ignore/walk/globset files, all 236 edges filtered, `hiargs`/`main`/`lowargs` facts, ignore lib re-exports, summary hotspots/risk, test file inventory, `flags/mod.rs`/config/parse details, discovery manifest/cycles, SCC membership)  
**Evidence mode:** bundle_only

**What the session established:**
- Correct five-layer architecture: `defs.rs` (define) → `parse.rs` (dispatch) → `lowargs.rs` (accumulate) → `hiargs.rs` (compile) → `ignore` walk layer
- All key files identified with correct roles; prioritized reading list of 11 files with bundle-sourced justifications
- `TypeChange` inferred (correctly) as an enum with `Select`, `Negate`, `Add`, `Clear` variants — labeled as inference, not bundle-confirmed
- `defs.rs` has 104 flag structs implementing `Flag` trait (from `impl_traits`, `declared_types`)
- `LowArgs` holds type-change enums and glob strings (from `use_statements` in `defs.rs`/`hiargs.rs`)
- Both `ignore::types::Types` and `ignore::overrides::Override` are wired into `dir.rs` — layering is correct
- `HiArgs`→`WalkBuilder` bridge explicitly identified as **unresolvable from bundle**: no edge from `hiargs.rs` to `ignore` exists; `main.rs` imports both `HiArgs` and `ignore::WalkState` → correctly flagged as the junction point
- SCC analysis: flags crate forms a 10-node cycle; ignore crate forms a 7-node cycle; globset is a 3-node cycle — correctly describes compilation structure
- `DEFAULT_TYPES` loaded by `types.rs` (importers=2 confirmed); ~250 built-in type definitions
- Config-file handling via `config.rs` uses `parse_reader` — correctly identified
- Interaction section identifies 5 flag interactions, all structurally correct (including `--no-ignore` not affecting type filter, config-file flag ordering sensitivity)
- 8 explicit open questions covering the most critical unknowns
- Test files by name and LOC but no test function names

**What the session missed or could not establish:**
- `HiArgs::walk_builder()` method — not confirmed (bridge flagged as unresolved, not even inferred)
- Exact precedence in `Ignore::matched()`: solo says "a file must pass both to be walked" which is slightly misleading (override globs can whitelist a file that type filter would reject); ordering not established
- **Whitelist mode**: not mentioned — the semantic that `has_selected = true` causes non-matching files to get `Match::Ignore` is absent
- Specific test function names (`file_types`, `file_types_negate`, etc.) — not available from bundle
- `tests/feature.rs` flag: session lists it as potentially relevant; pviz confirmed it has no type/glob tests

**Confidence calibration:**
Excellent. Every bundle-sourced claim is tagged with the specific field that supports it (`[Bundle: declared_types in lowargs.rs]`). `TypeChange` variants are explicitly labeled "inferred, not bundle-confirmed." The bridge gap is clearly stated. Open questions section enumerates exactly the things that require source. No overclaims observed. Applied solo credit rule correctly: deferred on method names, exact variant names, and precedence chain rather than guessing.

**Bundle contribution (pviz):** n/a (solo condition)

**Solo capability boundary:**
The bundle correctly established the five-layer architecture, all key files and their roles, SCC membership (showing which modules form tight cycles), the existence of both `Types` and `Override` in `dir.rs`, and structural interactions. It hit a hard ceiling at: method signatures, enum variant details, exact precedence chain in `Ignore::matched()`, and `HiArgs::walk_builder()`. The session correctly bounded each of these gaps and labeled them as open questions requiring source.

**Anomalies:**
- Write=11 includes 11 scratchpad Python scripts (expected for bundle-querying protocol) plus the final answer itself — all legitimate
- `Glob=2` appears to be directory/file discovery lookups (skill location); not anomalous

---

### Cross-condition comparison

**Convergence:** Both pviz and solo converged on the same five-layer architecture (`defs` → `parse` → `lowargs` → `hiargs` → `ignore`), the same key file list, the correct identification that both `Types` and `Override` live in `dir.rs`, and the config-file flag merging via `config.rs`. Core conclusion is the same.

**Evidence that pviz found source raw missed (or vice versa):**
Raw not performed. Pviz read source files that the bundle could not represent:
- `HiArgs::walk_builder()` method (lines 874–918) — **consequential**: confirms the bridge
- `Ignore::matched()` precedence chain (lines 401–444) — **consequential**: establishes critical depth point
- Whitelist mode (`has_selected = true`) — **consequential**: the non-obvious type-filter semantic
- Specific `tests/misc.rs` test function names — **consequential for D1 output item 6**
- `tests/feature.rs` confirmed empty for type/glob — solo listed this as potentially relevant

All four consequential discoveries required source access and are unavailable from the bundle. Pviz's D2 is higher than solo's as a direct result.

**Solo capability boundary for this task:**
Solo correctly established the structural skeleton of the implementation (files, roles, layers, type relationships). It hit the ceiling at: bridge confirmation, exact method-level behavior, precedence semantics, and whitelist mode. The session correctly labeled all four gaps as open questions — a near-ideal solo performance given the bundle's representation limits.

**Condition ranking for this task:**
pviz > solo > raw (N/A). Pviz produced a complete, source-grounded answer that established all required conclusions including the critical depth point. Solo produced a structurally correct answer with appropriate uncertainty bounds, missing only the method-level details that the bundle cannot represent. This task is moderately well-suited to bundle-only exploration for the skeleton (layers, files, types) but requires source to establish the two non-obvious behavioral facts (precedence and whitelist mode).
