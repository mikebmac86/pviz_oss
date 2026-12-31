# Assessment — TypeScript/Vite Task B
## Task: Trace Plugin Hook Integration Into the Build Pipeline

**Task family:** behavioral_semantic
**Date assessed:** 2026-06-23

---

## Task Prompt (extracted from raw JSONL, first user message)

> **Task B — Trace Plugin Hook Integration Into the Build Pipeline**
>
> A developer needs to understand how a plugin's hooks (`resolveId`, `load`, `transform`) get registered and invoked as part of Vite's module processing pipeline.
>
> Investigate the implementation path for this workflow. Identify the main files, types, and functions involved in: how plugins are registered (via config's `plugins` array); how Vite's internal pipeline calls plugin hooks during module processing; the order/priority in which multiple plugins' hooks are invoked; how a plugin hook's return value affects the pipeline (short-circuiting resolution, replacing transformed code); how Vite's own core behavior relates to or is implemented via this same plugin mechanism; and any tests that clarify this behavior.
>
> The answer must be source-grounded. Required deliverables: (1) concise summary, (2) prioritized reading list, (3) step-by-step implementation path, (4) key type relationships.

---

## Condition: RAW

### Session Metrics
| Metric | Value |
|---|---|
| Total assistant turns | 42 |
| Total tool calls | 28 |
| Read calls (source files) | 15 (11 distinct files) |
| Grep calls | 4 |
| PowerShell dir listings | ~8 (navigation only) |
| Subagent delegation | None |

### Tool Call Trace

**Navigation phase** (turns 1–9): directory listings to orient — `source/`, `packages/`, `vite/src/`, `vite/src/node/`, `node/server/`, `node/plugins/`. Standard orientation before reading.

**Core reads** (turns 10–22):
- `node/plugin.ts` — full read; establishes Plugin type definition
- `node/server/pluginContainer.ts` — full read; core dispatch mechanism
- `node/plugins/index.ts` — full read; plugin assembly and registration order
- `node/config.ts` — 5 targeted reads (offset 0 limit 150; offset 1395; 2060; 2265; 2681) + 2 greps for `sortUserPlugins`, `asyncFlatten`, `runConfigHook`; reconstructed plugin normalization path
- `node/server/transformRequest.ts` — full read; per-module request pipeline

**Supplementary reads** (turns 27–41):
- `node/server/environment.ts` — partial read (limit 120) + grep for `createEnvironmentPluginContainer`
- `node/__tests__/plugins/hooks.spec.ts` — full read
- `node/__tests__/plugins/index.spec.ts` — full read
- `node/__tests__/plugins/pluginFilter.spec.ts` — full read
- `node/plugins/pluginFilter.ts` — partial read (limit 60)
- `node/server/index.ts` — partial read (limit 80) + grep for `configureServer`

No dead-end reads. All files read were relevant to the final answer.

### Source Files Read
1. `packages/vite/src/node/plugin.ts`
2. `packages/vite/src/node/server/pluginContainer.ts`
3. `packages/vite/src/node/plugins/index.ts`
4. `packages/vite/src/node/config.ts`
5. `packages/vite/src/node/server/transformRequest.ts`
6. `packages/vite/src/node/server/environment.ts`
7. `packages/vite/src/node/__tests__/plugins/hooks.spec.ts`
8. `packages/vite/src/node/__tests__/plugins/index.spec.ts`
9. `packages/vite/src/node/__tests__/plugins/pluginFilter.spec.ts`
10. `packages/vite/src/node/plugins/pluginFilter.ts`
11. `packages/vite/src/node/server/index.ts`

### Key Claims in Final Answer

- **Registration path**: `config.plugins` → `asyncFlatten` → filtered by `apply` (string/function) → `sortUserPlugins` splits into `[pre, normal, post]` → `resolvePlugins` interleaves with internal Vite plugins at fixed positions
- **Central mechanism**: `EnvironmentPluginContainer` in `pluginContainer.ts`; implements Rolldown-compatible `resolveId()`, `load()`, `transform()` with per-plugin context
- **resolveId / load semantics**: "hookFirst" — iterates plugins, stops at first non-null return; subsequent plugins not called
- **transform semantics**: "waterfall" — all plugins run serially; output of one becomes input for next
- **Per-hook ordering**: `getSortedPluginsByHook` applies a second tier via object hook `order: 'pre' | 'post'` within each enforce tier
- **Filter predicate**: `getCachedFilterForPlugin` gates hook calls per module using compiled filter (id, code, moduleType)
- **Core as plugins**: Vite's own behaviors (resolve, CSS, assets, importAnalysis) are ordinary `Plugin` objects inserted in fixed enforce slots by `resolvePlugins`
- **Context hierarchy**: `BasicMinimalPluginContext → MinimalPluginContext → PluginContext → ResolveIdContext / LoadPluginContext → TransformPluginContext`
- **Tests cited**: `hooks.spec.ts`, `index.spec.ts`, `pluginFilter.spec.ts`

### Uncertainty Statements

Section 7 of the final answer explicitly lists:
1. Build mode: Rolldown natively calls hooks in `vite build`; `EnvironmentPluginContainer` path not used — not fully traced
2. `sequential` flag: interaction when sequential/parallel hooks coexist requires runtime test
3. `applyToEnvironment` recursion: replacement plugins pushed in place but whether they recurse through the sort logic is unverified
4. SSR environment divergence: whether ssr/client diverge on hook ordering was not fully traced

Calibration is strong: uncertainties are named, segregated, and proportionate to what was and was not read.

### Assessment

**Final correctness**: All GT key facts confirmed from source: resolveId=hookFirst, transform=waterfall, EnvironmentPluginContainer, enforce ordering, asyncFlatten/sortUserPlugins in config.ts, core-as-plugins, per-hook object order. The final answer is source-grounded throughout with specific source evidence for each claim.

**Critical depth**: Establishes the hookFirst vs. waterfall distinction explicitly; identifies that EnvironmentPluginContainer (not Rolldown's own runner) handles dev mode; identifies per-hook `order` as second-tier within enforce; identifies pluginFilter as module-level gating; identifies core-as-plugins pattern.

**Evidence efficiency**: 28 tool calls for 11 files is proportionate for this complexity. The navigation overhead (8 directory listings) is modest. Targeted offset reads in config.ts avoided re-reading the whole file. No files read were irrelevant.

**Answer discipline**: 8 sections (summary, reading list, implementation path, type relationships, short-circuit behavior, tests, uncertainties, investigation log). Well-organized, appropriately detailed, non-repetitive.

---

## Condition: PVIZ

### Session Metrics
| Metric | Value |
|---|---|
| Total assistant turns | 54 |
| Total tool calls | 31 |
| Bundle queries (node.js scripts) | 5 (before any source read) |
| Read calls (source files) | 10 (distinct), multi-chunk reads |
| Grep/Bash search calls | 4 |
| Subagent delegation | None |

### Tool Call Trace

**Bundle query phase** (turns 1–9, 5 node.js scripts):
1. Bundle structure inspection: top-level keys, node count (1640), edge count (1916)
2. Plugin file search: filtered nodes for plugin-related files in packages/vite/src
3. Target file node details: retrieved `loc`, `sloc`, `fns`, `exports`, `functions` for 8 target files — used to select which files to read and understand exports before opening
4. Edge structure inspection: verified edge format
5. Import topology: edges INTO `plugin.ts`, `pluginContainer.ts`, `plugins/index.ts`, `config.ts`; edges FROM `pluginContainer.ts` — confirmed which files import from core plugin files

**Source read phase** (turns 10–31), following bundle-guided selection:
- `plugin.ts` — full
- `plugins/index.ts` — full
- `server/pluginContainer.ts` — full
- `config.ts` — 6 chunks (offsets 0/1395/1625/1850/1960/2271/2681) + bash grep for `sortUserPlugins` pattern
- `server/index.ts` — 3 chunks (offsets 0/580/940) + bash grep for `configureServer`
- `server/environment.ts` — partial (offset 195) + bash grep
- `server/transformRequest.ts` — partial (offset 150) + bash grep
- `server/__tests__/pluginContainer.spec.ts` — full
- `__tests__/plugins/hooks.spec.ts` — full
- `__tests__/plugins/index.spec.ts` — full

No dead-end reads. Investigation log states: "Bundle accurately predicted relevant files."

### Bundle Interaction Detail

The bundle was consulted before any source file was opened. The node-detail query (query 3) retrieved the function inventory for 8 target files, enabling the agent to:
- Know `pluginContainer.ts` exports `createEnvironmentPluginContainer` and `createPluginContainer` before opening it
- Know `config.ts` has `sortUserPlugins` as a function before reading it
- Use specific offsets for targeted reads rather than scanning from the beginning

The edge topology query (query 5) identified importers of the core plugin files, which led the agent directly to `server/__tests__/pluginContainer.spec.ts` as a relevant test file not obvious from directory listing alone. This test file (not read in the raw condition) was a concrete bundle contribution: it covers `PluginContext` behavior and hook dispatch mechanics.

### Key Claims in Final Answer

Same substantive claims as raw, with additions:
- 22-step implementation path with specific line-number citations (e.g., `pluginContainer.ts:454`, `config.ts:1395`)
- Explicitly reads `server/__tests__/pluginContainer.spec.ts` (discovered via bundle edges) which raw did not
- Hook semantics table covering 8 hook types with short-circuit column
- ASCII type relationship diagram

### Uncertainty Statements

Section 7 lists 5 open questions (similar to raw):
1. Build mode path (Rolldown native)
2. `perEnvironmentStartEndDuringDev`/`perEnvironmentWatchChangeDuringDev` runtime behavior
3. `sharedDuringBuild` flow through `build.ts` not fully traced
4. `configureServer` post-hook timing relative to middleware setup
5. `applyToEnvironment` returning `PluginOption` — sort order not verified in tests

### Bundle Contribution Assessment

**Type**: navigation + quantitative_structural_context

**Material contributions**:
1. Pre-selected 8 target files before reading any source (function/export inventory)
2. Edge topology query identified `pluginContainer.spec.ts` as a test file — not found in raw session
3. Enabled targeted offset reads (agent jumped to specific locations in config.ts immediately)
4. Zero dead-end reads (vs. raw's modest navigation overhead)
5. Agent explicitly cites bundle in final investigation log: "All 5 bundle queries used — identified target files and confirmed import topology before reading source"

This is a concrete, documented navigation and quantitative contribution.

### Assessment

**Final correctness**: Identical substantive coverage to raw. Source-grounded at same depth. Line-number citations add precision. Discovered an additional test file via bundle edges.

**Critical depth**: Same as raw — hookFirst vs. waterfall, EnvironmentPluginContainer, per-hook order, core-as-plugins, pluginFilter gating.

**Evidence efficiency**: 5 bundle queries + 31 source tool calls = 36 total. More tool calls than raw's 28, but bundle queries replaced exploratory navigation (no directory listings needed), and targeted reads replaced some sequential scanning. Approximately equivalent efficiency with better file selection.

**Answer discipline**: 8 sections with 22-step implementation path and line numbers. Better than raw for navigability.

---

## Condition: SOLO

### Session Metrics
| Metric | Value |
|---|---|
| Total assistant turns | 62 |
| Total tool calls | 47 (1 Glob + 46 PowerShell) |
| Read calls (source .ts files) | 0 |
| Bundle queries (PowerShell) | 46 |
| Distinct bundle nodes queried | ~20 |
| Subagent delegation | None |

### Task Framing

The first user message opens with the standard solo harness prefix:
> "NOTE FOR THIS CONDITION: Source files are NOT present — you have bundle access only. Follow CLAUDE.md and the bundle-only skill instructions instead: build your answer entirely from the mounted PViz bundle, and report bundle-only limitations explicitly rather than attempting to read or guess at source file contents."

This prefix is a known harness artifact (skill-vocabulary asymmetry). It does not reflect bundle quality.

### Tool Call Trace

**Bundle structure phase** (turns 1–5): Glob to locate bundle, dir listing, top-level key inspection, `.meta`/`.summary` fields.

**Node enumeration phase** (turns 6–36): Systematic querying of ~20 bundle nodes:
- `pluginContainer.ts` (functions, exports, classes, globals, imports_all_raw — queried 3×)
- `plugin.ts` (functions, exports, globals)
- `plugins/index.ts` (functions, exports)
- `config.ts` (functions, exports, globals, edges to/from)
- `server/index.ts`, `server/transformRequest.ts`, `server/environment.ts`, `baseEnvironment.ts`
- `build.ts` (functions, exports, all outgoing edges)
- `plugins/pluginFilter.ts`, `plugins/resolve.ts`, `plugins/importAnalysis.ts`
- `plugins/esbuild.ts`, `plugins/oxc.ts`
- `optimizer/pluginConverter.ts`, `optimizer/scan.ts`
- `server/middlewares/transform.ts`
- Test files: `hooks.spec.ts`, `pluginContainer.spec.ts`, `pluginFilter.spec.ts`, `index.spec.ts`

**Edge topology phase** (turns 12–25): Edges INTO and FROM `pluginContainer.ts`, `plugin.ts`, `plugins/index.ts`, `config.ts`, `build.ts`, `transformRequest.ts`.

**Summary fields** (turns 26–36): `summary.loc.top_files_by_loc`, `summary.hotspots`, `summary.api_surface`, `summary.testing`, `discovery`, `import_summary`.

Some redundancy: `pluginContainer.ts` was queried 3 separate times for different fields. This is the highest tool-call count in the set, partially reflecting the complexity of reconstructing behavioral semantics from structural data alone.

### Key Claims in Final Answer

The final answer has 9 sections with per-claim confidence labeling:
- **Architecture** (Bundle fact): `EnvironmentPluginContainer` in `pluginContainer.ts` is the central dispatch; `createEnvironmentPluginContainer` and `createPluginContainer` are its two exports
- **Plugin type** (Bundle fact): `plugin.ts` exports `Plugin` interface extending rolldown's Plugin; `ObjectHook`, `HookHandler`, `PluginHookUtils` present as exports
- **Plugin assembly** (Bundle fact): `plugins/index.ts` exports `resolvePlugins` (the assembly function); internal plugin list enumerated from bundle node exports
- **Config normalization** (Bundle fact): `config.ts` exports `sortUserPlugins` — enforce-based sorting function; `asyncFlatten` pattern present
- **Hook short-circuit table** (Reconstruction — inferred from Rolldown-compatible semantics): resolveId=first non-null wins, transform=chains; **explicitly labeled as inferred, not source-confirmed**
- **Core as plugins** (Bundle fact + inference): Internal plugin files (`esbuild.ts`, `resolve.ts`, `importAnalysis.ts`, etc.) exist as nodes; their insertion into the plugin array inferred from `resolvePlugins` export and edge topology
- **Build mode** (Bundle fact + inference): `build.ts` exports `injectEnvironmentToHooks`, `wrapEnvironmentHook`, `resolveBuildPlugins` — build-mode hook wrapping is structurally distinct

### Uncertainty Statements

Extensive and well-structured. Two-level system:
1. **Per-claim labels**: "Bundle fact," "Reconstruction," "Inferred from naming + Rolldown-compatible semantics"
2. **Section 7 — explicit list** of 7 behavioral unknowns:
   - Exact resolveId short-circuit condition (null vs. undefined vs. false)
   - transform chaining behavior when a hook returns null
   - Whether per-hook `order` can override global `enforce` ordering
   - Where `apply` property filtering is enforced
   - `perEnvironmentPlugin` and `resolveEnvironmentPlugins` semantics
   - Whether `injectEnvironmentToHooks` creates new or shared environment reference
   - `PluginContainerOptions` shape

3. **Section 9 — investigation log** separates "high bundle confidence" from "low/heuristic confidence" claims

**Solo credit rule applies**: The session explicitly declines to confirm source-only behavioral claims. Hook short-circuit semantics are presented as inferences, not facts.

### Assessment

**Final correctness**: The structural architecture is correctly described. The behavioral execution semantics (hookFirst, waterfall) are correctly reconstructed as inferences from the Rolldown/Rollup API compatibility contract and bundle function/type names. The core-as-plugins pattern is correctly identified from node structure. The answer reaches correct substantive conclusions but cannot confirm behavioral claims from source.

**Critical depth**: Identifies EnvironmentPluginContainer, resolveId/transform distinction, enforce ordering, core-as-plugins, per-hook object ordering (getSortedPluginsByHook exported). The critical distinction between hookFirst and waterfall semantics is present but labeled as inference.

**Evidence efficiency**: 47 tool calls (46 bundle queries) for a bundle-only session. Several nodes queried multiple times from different angles (pluginContainer.ts queried 3×). Some queries yielded limited additional information (discovery/import_summary fields were largely empty). Some surplus but the systematic coverage is appropriate for a complex behavioral task where every behavioral claim must be reconstructed from declarations.

**Answer discipline**: 9 sections with per-claim confidence labeling. Clear, organized, actionable. The confidence labeling system adds navigability without repetition.

---

## Cross-Condition Comparison

| Aspect | Raw | PViz | Solo |
|---|---|---|---|
| Source files read | 11 | 10 | 0 |
| Tool calls | 28 | 31 | 47 |
| resolveId semantics correct? | Yes (source-confirmed) | Yes (source-confirmed) | Yes (inferred) |
| transform semantics correct? | Yes (source-confirmed) | Yes (source-confirmed) | Yes (inferred) |
| Core-as-plugins established? | Yes | Yes | Yes (structural) |
| EnvironmentPluginContainer identified? | Yes | Yes | Yes (bundle node) |
| Per-hook object ordering? | Yes | Yes | Yes (export name) |
| pluginContainer.spec.ts read? | No | Yes (bundle edge) | No (queried) |
| Build mode uncertainty noted? | Yes | Yes | Yes |
| Calibration quality | Strong | Strong | Exemplary (per-claim labels) |

Raw and pviz reach equivalent substantive conclusions. PViz's bundle contribution is concrete (file pre-selection, discovery of `pluginContainer.spec.ts` via edge topology, zero dead-ends). Solo correctly reconstructs the architecture but cannot confirm behavioral semantics from source, and is appropriately calibrated about this limitation.
