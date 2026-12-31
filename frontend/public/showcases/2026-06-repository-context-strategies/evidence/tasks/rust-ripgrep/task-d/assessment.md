# Assessment — Task D
## `crates/ignore/src/lib.rs` — Blast Radius and Coupling Analysis

**Conditions assessed:** raw, pviz, solo
**Task family:** mixed
**Known anomaly:** RR-BR-001 — bundle omits inter-crate edges from hiargs.rs, haystack.rs,
search.rs; bundle reports 7 importers, source-verified count ≥ 10.

---

## Condition: RAW

### Evidence Trace

**Tool call count:** ~52 tool invocations (18 searches, 17 files read, plus Cargo.toml reads)
**Has subagents:** false
**Duration:** 4m 13s API / 4m 57s wall

**Source files read:**
| File | Purpose |
|---|---|
| `crates/ignore/src/lib.rs` | Full read — catalogued Error, Match<T>, PartialErrorBuilder, 7 re-exports |
| `crates/ignore/Cargo.toml` | External dependency check |
| `Cargo.toml` (root) | Confirmed ripgrep depends on ignore; workspace membership |
| `crates/grep/Cargo.toml`, `crates/printer/Cargo.toml`, `crates/searcher/Cargo.toml`, `crates/cli/Cargo.toml` | Dependency verification — confirmed none depend on ignore |
| `crates/core/main.rs` | Found `ignore::WalkState` at 8 sites |
| `crates/core/haystack.rs` | Found `ignore::DirEntry` (stored field), `ignore::Error` |
| `crates/core/search.rs` | Found `ignore::overrides::Override` in Config |
| `crates/core/flags/hiargs.rs` | Full read — found 12+ use sites for WalkBuilder, TypesBuilder, OverrideBuilder |
| `crates/ignore/src/walk.rs` | Multiple partial reads (imports, public types, test section at line 2047) |
| `crates/ignore/src/dir.rs` | Imports section + test section; confirmed cycle with walk.rs |
| `crates/ignore/src/gitignore.rs` | Imports section; confirmed Error, Match, PartialErrorBuilder usage |
| `crates/ignore/src/overrides.rs` | Imports section + end of file |
| `crates/ignore/src/types.rs` | Imports section |
| `crates/ignore/src/pathutil.rs` | Full read; confirmed use of walk::DirEntry |
| `crates/ignore/tests/gitignore_matched_path_or_any_parents_tests.rs` | External test scope |

**Searches / Greps:**
- `use ignore::` / `ignore::` across all .rs — initially returned zero results (dead end); recognized that usage is via `use ignore::Type` (unqualified) not `ignore::type_path`
- Recovered with `use ignore` pattern — found all external consumers
- `crate::` within ignore/src — mapped intra-crate import graph
- `#[cfg(test)]` and `#[test]` counts per file — established test counts
- `pub (struct|enum|trait|fn|type)` in walk.rs — catalogued public surface
- Line count greps for walk.rs (2,494 lines), dir.rs (1,377 lines), gitignore.rs, lib.rs (544 lines)
- `WalkBuilder|WalkState|DirEntry|ignore::Error` in tests/ directory

**Dead ends:**
1. First grep `ignore::` returned no results — recognized and recovered by switching to `use ignore`.
2. Glob for `source/tests/**/*.rs` — explored integration tests, determined relevance limited.

**Evidence citations in final answer:** All cited files were read. No citation of files not inspected.

**Explicit uncertainty statements:**
- `Error::from_walkdir` path not directly tested
- Parallel walk under adversarial timing not testable statically
- Windows `is_hidden` path (winapi_util) not verifiable on non-Windows
- `OnceLock` for global gitignore fallback not tested

### Final Answer Quality

**External blast radius:** Correctly identified all 4 crates/core files:
- `hiargs.rs` (most intense: WalkBuilder, TypesBuilder, OverrideBuilder)
- `main.rs` (WalkState at 8 sites)
- `haystack.rs` (DirEntry + Error)
- `search.rs` (Override in Config)

**Type ranking:** Correct and source-grounded — Error (5 modules + external) > Match (4 modules) >
PartialErrorBuilder (3 modules) > WalkBuilder/WalkState/DirEntry (re-exports).

**Cycles:** Correctly described:
- walk ↔ dir bidirectional coupling (walk.rs:19 → dir; dir.rs:30 → walk)
- lib.rs implicitly part of cycle via module system
- Correctly noted this is valid Rust but means DirEntry cannot be extracted independently

**Structural risk:** Found `#[deny(missing_docs)]` at lib.rs:47 as hidden refactoring friction —
this is a genuinely non-obvious finding. Also identified Error's recursive Box<Error> and
hand-rolled Clone.

**Test coverage:** Correctly counted per-file test functions. Zero tests for Error and Match<T>
noted. External test files examined.

**Answer discipline:** Well-organized 7-section report. Investigation log at end documents
branch decisions. No repetition.

---

## Condition: PVIZ

### Evidence Trace

**Tool call count:** ~40 tool invocations (9 bundle PowerShell queries, 13 source reads, 4 greps)
**Has subagents:** false
**Duration:** 6m 46s API / 9m 17s wall

**Bundle queries (PowerShell scripts):**
1. Bundle structure inspection (top-level keys, node structure format)
2. Node properties for `crates/ignore/src/lib.rs` (LOC, SLOC, comment_pct, importers_count,
   dependencies_count, scc_id, scc_size, functions, facts.imports, facts.exports)
3. All edges where src=lib.rs or dst=lib.rs (incoming/outgoing with labels)
4. SCC members query (by scc_id)
5. Bundle summary (change_risk.top_risky_modules, hotspots, cycles)
6. All ignore-crate node metrics (LOC, SLOC, comment_pct, importers, deps, SCC)
7. Full edge list for all ignore-crate edges
8. All outgoing edges from crates/core/*
9. All edges from crates/core files to ignore

**Overhead:** Several queries were exploratory structure-discovery (PowerShell PSCustomObject vs
list format for nodes). Two failed attempts before finding correct edge field names (to/from →
src/dst). Routine bundle-query cost, not wasted.

**Source files read:**
| File | Purpose |
|---|---|
| `crates/ignore/src/lib.rs` | Full read — confirmed public API surface |
| `crates/ignore/src/default_types.rs` | Verified bundle's SCC membership — found NO `use crate::` (identified bundle false positive) |
| `crates/ignore/src/types.rs` | Confirmed `use crate::{Error, Match, default_types::DEFAULT_TYPES}` |
| `crates/ignore/src/overrides.rs` | Confirmed `use crate::{Error, Match}` |
| `crates/ignore/src/walk.rs` | Imports section — confirmed `use crate::{Error, PartialErrorBuilder}` |
| `crates/ignore/src/gitignore.rs` | Imports section — confirmed `use crate::{Error, Match, PartialErrorBuilder}` |
| `crates/ignore/src/dir.rs` | Discovered bundle FALSE NEGATIVE: `use crate::{Error, Match, PartialErrorBuilder}` at dir.rs:31 was missing from bundle edge list |
| `crates/ignore/src/pathutil.rs` | Confirmed `use crate::walk::DirEntry` only; no back-edge to lib.rs |
| `crates/core/main.rs` | Confirmed `ignore::WalkState` usage at 8 sites |
| `crates/ignore/tests/gitignore_matched_path_or_any_parents_tests.rs` | Test coverage scope |
| `crates/ignore/tests/gitignore_skip_bom.rs` | Test coverage scope |
| `crates/ignore/examples/walk.rs` | Bundle-visible external consumer; confirmed WalkBuilder, WalkState, DirEntry |
| `crates/ignore/src/dir.rs` (imports grep) | `^use crate::` — confirmed back-edge |

**Greps:**
- `ignore::WalkState|WalkState` in main.rs — confirmed 8 sites
- `^use crate::` in dir.rs — confirmed back-edge
- `#[cfg(test)]|#[test]` in ignore/src — test coverage counts
- `use ignore::|ignore::` in crates/core — external consumer verification

**Bundle contribution identification:**
1. **False negative discovered**: `dir.rs → lib.rs` edge missing from bundle. Source confirms
   `use crate::{Error, Match, PartialErrorBuilder}` at dir.rs:31.
2. **False positive discovered**: `default_types.rs → lib.rs` edge (label `ignore::DEFAULT_TYPES`)
   appears to be a misclassification. Source shows no `use crate::` in default_types.rs; the
   test uses `use super::DEFAULT_TYPES` which refers to its own module.
3. **Missing external edges**: Cross-checking bundle's "all crates/core edges" query revealed no
   edges from `hiargs.rs`, `haystack.rs`, or `search.rs` to ignore. Source grep confirmed these
   files DO use ignore types. Explicitly noted: "PViz underreports the external blast radius."
4. **Risk score (45.1) and SCC metrics** used effectively; bundle quantitative data was accurate.

### Final Answer Quality

**External blast radius:** Correct — identified hiargs.rs, haystack.rs, search.rs as
"source-verified but PViz-missed (critical omissions)" and explained WHY they were missed.
hiargs.rs correctly identified as most impactful missed dependent.

**Type ranking:** Correct and source-grounded. Error → Match<T> → PartialErrorBuilder (own)
→ WalkState → WalkBuilder → DirEntry (re-exports). Accurate coverage.

**Cycles:** Correctly described 6-member SCC. Also identified dir.rs cycle (bundle false
negative). Noted the standard Rust pattern and its co-refactoring implication.
Two bundle edge errors (one false positive, one false negative) explicitly called out.

**Structural risk:** Found `#[deny(missing_docs)]` via source. Bundle risk score used for
context. Error's recursive structure and hand-rolled Clone identified.

**Test coverage:** Counted per-file `#[test]` functions correctly. Zero direct tests for
Error and Match<T>. External test files examined.

**Bundle contribution:** This session demonstrates the gold-standard pviz contribution
scenario: source cross-audit that catches both a false negative AND a false positive in the
bundle, plus quantified missed external consumers. This is `source_bundle_self_audit`.

**Answer discipline:** Richly organized with clear bundle vs source attribution. "Bundle
Queries Used" and "Run Metrics" section at end are informative. No significant repetition.

---

## Condition: SOLO

### Evidence Trace

**Tool call count:** ~30 tool invocations (15 Bash bundle queries, 2 Glob calls, 1 PowerShell
attempt that failed, several PowerShell retries before switching to Bash)
**Has subagents:** false
**Duration:** 4m 34s API / 6m 55s wall

**Anomaly:** 1 Write tool call to
`C:\Users\user\Desktop\4th_showcase\Rust\ripgrep-solo-agent\query1.py` — wrote a Python
query script to the source agent directory as a workaround when PowerShell/python-c calls
were failing. Subsequent queries used Bash `cat > /tmp/query.py` approach. This is a
scripting workaround, not an output file creation. Does not affect correctness.

**No source files read.** All evidence from bundle.

**Bundle queries (15 Python scripts via Bash):**
1. Bundle top-level structure inspection (keys, meta, summary)
2. Node structure (nodes dict type vs list)
3. `crates/ignore/src/lib.rs` node — basic stats (LOC, SLOC, importers, scc_id)
4. lib.rs node — functions, declared_types, classes, globals
5. lib.rs node — imports, imports_all_raw, imports_external, language_facts, facts
6. Edges structure inspection
7. All incoming/outgoing edges for lib.rs
8. SCC membership + transitive importers (level-2)
9. Intra-SCC edges (cycle detection)
10. Summary sections: cycles, hotspots, change_risk, testing
11. Test file discovery (path filter 'test')
12. Test file outgoing edges
13. Per-importer node stats; walk.rs declared_types and functions
14. lib.rs public re-exports; indexes and call_index
15. Submodule importers; dir.rs stats; pathutil.rs stats; crates/core/main.rs full edges
(Additional queries 11–15 in subsequent bundle deep-dives)

**Effective use of bundle:**
- Obtained risk score (45.1, 4th in repo)
- SCC correctly identified (6 members, largest SCC in repo — 25 cycle nodes total across 8 SCCs)
- All 7 bundle-visible importers with edge labels and confidence scores
- Test file inventory (2 external test files in ignore/tests/)
- Declared types per SCC member; mod_declarations for lib.rs
- Static vs runtime SCC comparison (both agree: scc_size=6)

**Bundle gap encountered (RR-BR-001):**
- Query 14: checked crates/core/search.rs, hiargs.rs, flags/defs.rs for ignore imports
  — found no edges in bundle from these files to ignore
- Solo concluded (incorrectly): "The rest of crates/core (search.rs, flags/hiargs.rs,
  flags/defs.rs) routes through crates/grep/src/lib.rs — they do NOT depend on the ignore
  crate directly."
- This is a positive wrong claim derived from absence of bundle evidence. The bundle
  simply doesn't have these edges (RR-BR-001); solo treated absence as negative evidence.

**Calibration positives:**
- Section 7 explicitly noted: "Wildcard/glob imports: Any consumer using `use ignore::*`
  would not appear as a labeled edge — such consumers would be invisible to this analysis."
- Section 7: "The actual inline test coverage is unknown" (can't see #[cfg(test)] content)
- "Claims by Confidence" section distinguishes high-confidence from heuristic inferences
- Dir.rs explicitly noted as scc_size=1 with the caveat that its relationship to lib.rs
  "at runtime is unknown"

**Calibration failure:**
- Positive wrong claim about hiargs.rs/search.rs routing through crates/grep — overclaim
  beyond what the bundle actually proved.

### Final Answer Quality

**External blast radius:** Reports only `crates/core/main.rs` as external consumer. Misses
hiargs.rs, haystack.rs, search.rs due to RR-BR-001. Makes positive wrong claim that these
files "route through crates/grep." This is bounded by bundle representation.

**Type ranking:** Ranked by structural position (WalkState first as main.rs consumer, then
WalkBuilder, DirEntry). Reasonable inference from bundle; couldn't verify actual symbol usage
depth without source. Error and Match<T> correctly identified as crate-declared types.

**Cycles:** Correctly described 6-member SCC and its back-edge structure. Correctly noted
dir.rs and pathutil.rs are NOT in SCC (scc_size=1). Did not detect dir.rs false negative
(couldn't without source). Correctly stated this is a standard Rust pattern.

**Structural risk:** Obtained risk score 45.1 and importer count from bundle. Could not
identify `#[deny(missing_docs)]` (requires source). Could not identify Error's recursive
Box<Error> structure or hand-rolled Clone specifics.

**Test coverage:** Correctly identified only 2 external test files (all the bundle shows).
Could not count inline #[test] functions (not in bundle). Correctly noted inline tests
are invisible to bundle in section 7.

**Answer discipline:** Well-organized with "Claims by Confidence" section. Thorough bundle
query log. Clear uncertainty delineation. Appropriate for a bundle-only investigation.

---

## Cross-Condition Observations

1. **RR-BR-001 impact varies significantly by condition:**
   - Raw: Overcame the bundle gap entirely via grep — found all 4 external consumers
   - Pviz: Discovered the gap explicitly via source cross-audit and called it out
   - Solo: Cannot detect the gap; made a positive wrong claim about the missing consumers

2. **dir.rs false negative (bundle):** Only pviz discovered this during source cross-audit.
   Raw found the dir.rs cycle via source. Solo reported dir.rs as scc_size=1 and couldn't verify further.

3. **#[deny(missing_docs)] detection:** Found by both raw and pviz (via source read of lib.rs:47).
   Solo could not see this attribute.

4. **Test coverage depth:** Raw counted exact per-file test function counts.
   Pviz matched this via grep. Solo correctly identified 2 external test files and acknowledged
   inability to see inline tests.

5. **Bundle efficiency:** Solo made the most thorough use of the bundle (15 queries) and
   extracted quantitative data (risk score, SCC size, comment_pct, declared_types) that raw
   had to derive manually.

6. **pviz bundle contribution:** This session is a clear `source_bundle_self_audit` case —
   the agent explicitly compared bundle edge list against source for dir.rs and default_types.rs,
   discovered one false negative and one false positive, and quantified the missing external
   edges. This is the gold-standard pviz contribution scenario defined in the task-level CLAUDE.md.
