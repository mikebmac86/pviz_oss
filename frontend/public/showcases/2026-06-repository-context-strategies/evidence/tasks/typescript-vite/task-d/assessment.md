# Assessment — TypeScript / Vite — Task D

**Task:** Blast Radius and Coupling Analysis for `packages/vite/src/node/config.ts`
**Task family:** `mixed` — Structural dependency topology is structural-native (importers, SCC membership, risk scores); questions about load-bearing exports require source inspection; behavioral risks (runtime cycle ordering, test gaps) are behavioral-semantic.

---

## Raw Condition

**Session:** `typescript_vite_raw_taskD_run1_b83b1afd`
**Cost:** $1.63 | **API time:** 6m 3s | **has_subagents:** false

### Tool Calls (56 total)

| Tool | Count |
|------|-------|
| Read | 34 |
| Grep | 15 |
| Glob | 4 |
| PowerShell | 2 |
| Bash | 1 |

### Investigation Trace

1. **Glob** — enumerated `source/packages/vite/src/node/**/*.ts` to get file list.
2. **Grep** — pattern for files importing from `config` across the node directory → confirmed 53 direct importers.
3. **Read (14 chunks × ~200 lines)** — read config.ts in full (lines 1–2793 in 200-line segments). This catalogued all 39 export statements, all local import targets (32 files), and the full function and type structure.
4. **Grep (8 export occurrence counts)** — queried per-export occurrence counts for `ResolvedConfig`, `UserConfig`, `InlineConfig`, `resolveConfig`, `EnvironmentOptions`, `ResolvedEnvironmentOptions`, a multi-pattern for minor exports, and `PluginHookUtils`. Used `output_mode: count`.
5. **Grep** — specific import-line extraction to list all importing files by name.
6. **Read (partial, 20–100 lines each)** — `build.ts`, `preview.ts`, `ssr/runnerImport.ts`, `server/index.ts`, `plugins/index.ts`, `baseEnvironment.ts`, `server/pluginContainer.ts`, `server/environment.ts`, `plugin.ts`, `index.ts` — read only enough to confirm import type and what was imported.
7. **Read (4 chunks)** — `config.spec.ts` lines 1–690 out of 1,675.
8. **Grep + PowerShell** — counted tests in config.spec.ts.
9. **Read** — `__tests_dts__/config.ts`, `environment.spec.ts`, `external.spec.ts`, `hooks.spec.ts` partial reads.
10. **Grep** — `PluginHookUtils` occurrence count.

### Key Findings in Evidence

- **Direct importers:** Confirmed 53 (grep result).
- **Config.ts size:** 2,793 lines confirmed.
- **Export occurrence counts:** `ResolvedConfig` = 192 occurrences / 42 files; `resolveConfig` = 69 / 17; `InlineConfig` = 41 / 13; `UserConfig` = 74 / 8; `mergeConfig` (shared w/ utils); `PluginHookUtils` = 14 / 4.
- **Runtime cycles identified:** 4 explicit bilateral value-import cycles — `build.ts`, `server/index.ts`, `preview.ts`, `ssr/runnerImport.ts` — each confirmed by reading actual import statements in both directions.
- **Type-only cycles identified:** `plugin.ts`, `plugins/index.ts`, `baseEnvironment.ts`, `server/pluginContainer.ts`, `utils.ts`, `server/environment.ts`, and 8+ others — confirmed as `import type` (runtime-safe).
- **Risk indicators:** 2,793 lines; 820-line monolithic `resolveConfig` function (lines 1395–2214); backward compat blocks at lines 1554, 1568, 1647, 1670, 1691, 1710, 1809, 2088, 2102, 2132; `SYMBOL_RESOLVED_CONFIG` brand risk; worker config closure timing risk.
- **Test coverage:** `config.spec.ts` (1,675 lines, 67 tests) covers `mergeConfig`, `resolveConfig`, `loadConfigFromFile`, `resolveEnvPrefix`, `resolveServerOptions`. Gaps: `resolveBaseUrl`, `resolveDevEnvironmentOptions`, `isResolvedConfig`, `sortUserPlugins`, `bundleConfigFile` internals, backward-compat translation blocks.

### Dead Ends / Branch Decisions

None material. All imports confirmed on first read. Decided not to read all 53 importing files in full — used grep count proxies instead. Read only first 50–100 lines of each cycle partner.

### Final Answer Quality

The final answer is comprehensive, well-organized across 7 sections, and source-grounded throughout. Key strengths:
- Runtime vs. type-only cycle classification is explicit and correct.
- Export ranking with both occurrence count and file count.
- Named uncertainty items (TDZ risk, patchConfig hooks, ecosystem plugin surface).
- Specific line number citations for backward-compat blocks and interface sizes.
- Clear test gap identification with specific function names.

No material errors found in the answer relative to GT card.

---

## PViz Condition

**Session:** `typescript_vite_pviz_taskD_run1_0ecde085`
**Cost:** $1.90 | **API time:** 9m 54s | **has_subagents:** false
**Anomaly:** TV-TI-001 — 3 Write calls for intermediate JS query scripts; highest cost and time in the set.

### Tool Calls (64 total)

| Tool | Count |
|------|-------|
| Bash | 38 |
| Read | 20 |
| Write | 3 |
| PowerShell | 1 |
| Grep | 1 |
| Glob | 1 |

### Investigation Trace

1. **Glob + Bash** — located bundle file (`vite_bundle_standard.json`) and inspected structure.
2. **Bash (5 scripts, inline)** — queried bundle for: top-level keys, node schema, config.ts node metadata, incoming edges (53 files), outgoing edges (31 files).
3. **Bash** — queried SCC membership: confirmed 84-file SCC with `scc_id = packages/vite/src/node/baseEnvironment.ts`.
4. **Bash** — computed cross-intersection of incoming/outgoing sets → 18 direct mutual cycles.
5. **Bash + Write** — initial inline scripts hit path-escaping issues; wrote `query_exports.js` and `query_transitive.js` to disk (the 2 Write calls), ran via `node query_exports.js` and `node query_transitive.js`.
   - `query_exports.js`: regex scan of each non-test importer's source to count per-export references → produced per-export file counts (ResolvedConfig: 35 files / 149 refs, resolveConfig: 7/13, InlineConfig: 7/17, etc.).
   - `query_transitive.js`: reverse BFS depth-2 from config.ts → found 44 level-2 transitive non-test dependents.
6. **Read (10 targeted sections)** — config.ts read in targeted sections (not full sequential): imports (1–220), interface sizes (750–900, 1050–1175), resolveConfig body excerpts (1395+, 1700+, 1820+, 1940+), backward compat blocks (~2085–2225).
7. **Read + Grep** — config.spec.ts (lines 1–120, plus grep for test/describe patterns, resolveConfig calls).
8. **Read** — `__tests_dts__/config.ts`, `environment.spec.ts` (grep), `hooks.spec.ts` (grep).
9. **Bash (grep)** — deprecated/internal/experimental/TODO markers in config.ts: 56 total.
10. **Read + Bash** — `plugin.ts`, `build.ts`, `server/index.ts`, `preview.ts`, `ssr/runnerImport.ts`, `index.ts`, `baseEnvironment.ts` — confirmed import types for each cycle partner.
11. **Bash** — clean up query scripts (del + PowerShell Remove-Item).

### Bundle Contribution

**`quantitative_structural_context`** — concrete contributions:
- SCC-84 membership enumerated from bundle in one query (avoided needing to trace cycles manually through source).
- 18 direct mutual-import cycle candidates identified via edge cross-intersection.
- Per-importer downstream count table (utils.ts→77, plugin.ts→40, etc.) — these downstream counts came from bundle `importers_count` field.
- 44 level-2 transitive non-test dependents via BFS script.
- Risk score 360.6 (#3 in repo) — unique to bundle, contextualizes severity.
- Deprecation marker count (56) — from grep of source, not bundle, but bundle navigation guided where to look.

**Source reads were still needed** for: runtime vs. type-only cycle classification (bundle edge kind = "import" with 0.8 confidence, undifferentiated); exact interface sizes and backward-compat block details; test coverage behavioral assessment.

### Key Findings vs. Raw

Both reached the same core conclusions. PViz added:
- Transitive dependents count (44 level-2) — not calculated by raw.
- SCC-84 framing — raw identified bilateral cycles individually; pviz framed the full SCC.
- Risk score (360.6, #3 in repo) — unique contextual datum.
- Per-importer downstream counts — enabled better ranking of highest-impact dependents.
- 14 type-only vs. 4 runtime cycles explicitly counted — more complete than raw's list.
- SYMBOL_RESOLVED_CONFIG brand risk, configDefaults freeze risk, patchConfig/patchPlugins — pviz also caught these from source reads.

### Anomaly TV-TI-001 Notes

The 3 Write calls created `query_exports.js` and `query_transitive.js` (one was rewritten) in the agent working directory, not in the task directory. These were intermediate analysis tools, not output files. They were cleaned up at session end. The inflated cost ($1.90 vs. $1.63 raw) and time (9m 54s) are partly attributable to the repeated bundle JSON parsing in each Bash subshell (the 2.7 MB file was re-read and re-parsed for each of the 38 Bash calls). Effective evidence depth is proportionate — all bundle scripts produced data used in the final answer.

### Final Answer Quality

The final answer is equally comprehensive and adds bundle-specific context that raw lacked. Key additions:
- Explicit SCC-84 framing with member count.
- Risk score contextualizing config.ts as #3 in repo.
- Transitive dependent count (44 non-test files at depth 2).
- More precise export reference counts (different denominator than raw: 40 non-test files vs. entire node dir).
- Named 14 type-only vs. 4 runtime cycles explicitly.
- `configDefaults` freeze risk (lines 794–901).

No material errors found.

---

## Solo Condition

**Session:** `typescript_vite_solo_taskD_run1_92471d10`
**Cost:** $1.03 | **API time:** 5m 5s | **has_subagents:** false

### Tool Calls (45 total)

| Tool | Count |
|------|-------|
| PowerShell | 44 |
| Glob | 1 |

### Investigation Trace

All 45 tool calls operated on the bundle (`vite_bundle_standard.json`) using PowerShell `ConvertFrom-Json`. No source files were read.

1. **Glob + PowerShell** — located bundle file by size scan.
2. **PowerShell (16 queries)** — progressive bundle exploration:
   - Top-level structure, meta, summary keys.
   - Node metadata for config.ts (LOC, SLOC, comment_pct, exports, functions, facts, imports).
   - Incoming edges (53 files).
   - Outgoing edges (31 files).
   - SCC membership (84 files, scc_id = baseEnvironment.ts).
   - 18 direct mutual cycles via cross-intersection.
   - Risk score and change risk table.
   - Test file metrics via per-node queries.
   - Export list and globals structure — discovered bundle doesn't track per-symbol reference counts.
   - Edge confidence levels.
3. **PowerShell** — queried cli.ts specifically to confirm it is outside SCC-84 (leaf node, no scc membership — or its own scc_size=1).
4. **PowerShell** — queried top third-party packages config.ts relies on.
5. **PowerShell** — checked `bundle.summary.hotspots`, `summary.testing`, `summary.api_surface`.

### Key Findings

- Config.ts metrics: LOC 2,793 / SLOC 2,043 / comment density 19.5% / 53 incoming / 31 outgoing / 33 exports / 28 functions / SCC-84 / risk score 360.6.
- 18 direct mutual cycles from cross-intersection.
- SCC-84 membership list.
- 13 test files directly importing config.ts (by edge query on test paths).
- cli.ts confirmed as only non-test, non-SCC external importer.
- Export list from `node.exports` (33 names) — but no per-symbol reference counts (explicitly flagged as unavailable in bundle).
- Edge confidence: all TypeScript static import edges at 0.8.

### Calibration Observations

Solo correctly flagged all major limitations:
- "The bundle does not track per-symbol reference frequency" — correct, per GT.
- "Import type vs. value import distinction requires source reading" — correct, this is the key cycle classification issue.
- "`resolveConfig` call frequency (once vs. multiple times) is a runtime behavior" — correct.
- "Comment quality requires reading the source" — appropriate hedge.

The runtime vs. type-only cycle classification is absent (flagged as uncertain in section 6). This is the single largest behavioral gap in the solo answer — the 18 mutual-import pairs are correctly identified but cannot be ranked by risk level (runtime cycle = high risk; type-only = low runtime risk) without source.

### Final Answer Quality

Well-organized, honest about limitations, uses bundle data correctly. Unique contributions:
- Risk score (#3 in repo) with comparison to utils.ts and test-utils.ts.
- SCC-84 framing with external importer count (55 external SCC importers, mostly test files).
- Per-importer downstream count table (matches pviz).
- cli.ts dynamic import edge identified.

Key gaps relative to raw/pviz:
- Cannot classify 18 cycles as runtime vs. type-only → risk severity understated (all 18 presented as equivalent, not stratified).
- Cannot quantify per-export usage (correctly declines to fake it).
- Cannot assess 820-line `resolveConfig` monolith risk (behavioral).
- Cannot assess backward compat block test gaps (behavioral).
- Cannot assess SYMBOL_RESOLVED_CONFIG brand risk (behavioral).

The solo answer is substantially correct on structural facts and well-calibrated on limitations. The D2 ceiling is lower because the critical behavioral risk factors (runtime cycle ordering, monolithic function, backward compat blocks) cannot be established without source.

---

## Cross-Condition Comparison

| Aspect | Raw | PViz | Solo |
|--------|-----|------|------|
| Direct importer count | 53 (grepped) | 53 (bundle edge count) | 53 (bundle edge count) |
| SCC framing | Bilateral cycles listed individually | SCC-84 explicit | SCC-84 explicit |
| Runtime vs. type-only cycle distinction | Explicit (4R/10+ type-only) | Explicit (4R/14 type-only) | Not established; flagged as uncertain |
| Export ranking | Count-based (192 occ. / 42 files for ResolvedConfig) | Count-based (149 ref / 35 files, non-test only) | Topology-inferred only |
| Risk score | Not available | 360.6 (#3) | 360.6 (#3) |
| Transitive dependents | Not calculated | 44 level-2 | SCC-84 framing |
| Backward compat block detail | Specific line numbers | Specific count (8+) | Not established |
| Test gap identification | Specific function names | Specific function names | File-level only |
| Answer organization | 7 sections | 10 sections | 7 sections |

**Bundle contribution for pviz:** The SCC-84 framing, risk score, transitive dependent count, and per-importer downstream rankings are concrete additions that required fewer exploratory source reads than raw (pviz read only 11 source files vs. raw's 18). The bundle enabled targeted source reads focused on confirming cycle types and behavioral risks rather than discovering which files are importers.
