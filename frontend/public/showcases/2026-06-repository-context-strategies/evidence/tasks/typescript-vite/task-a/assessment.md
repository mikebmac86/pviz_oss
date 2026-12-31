# Assessment — TypeScript / Vite — Task A
## Trace Module Resolution and Transform in the Dev Server

**Task family:** `behavioral_semantic`
**Conditions assessed:** raw, pviz, solo
**GT card written:** yes (before reading condition answers)

---

## Meta Summary

| Condition | Cost | API Duration | Tool Calls | has_subagents |
|---|---|---|---|---|
| raw | $1.04 | 3m 57s | 27 | false |
| pviz | $0.90 | 3m 54s | 30 | false |
| solo | $1.09 | 5m 15s | 46 | false |

---

## Condition: RAW

### Evidence Footprint

**Tool calls: 27 (4 Glob + 22 Read + 1 Grep)**

Exploration phase (4 Globs):
1. `source/**/*` — top-level structure discovery
2. `source/packages/**` — package layout
3. `source/packages/vite/src/**/*.ts` — all TS files
4. `source/packages/vite/src/node/server/**/*.ts` — server directory
5. `source/packages/vite/src/node/plugins/*.ts` — plugins directory (later)

Source files read (in order):
1. `server/index.ts` — server creation, middleware registration
2. `server/middlewares/transform.ts` — HTTP entry point
3. `server/transformRequest.ts` — core pipeline orchestrator
4. `server/moduleGraph.ts` — module graph and caching
5. `server/environment.ts` — DevEnvironment class
6. `server/pluginContainer.ts` (offset 0–200) — plugin hook runner
7. `server/send.ts` — HTTP response
8. `server/pluginContainer.ts` (offset 200–400) — continued
9. `server/__tests__/transformRequest.spec.ts` — tests
10. `server/__tests__/moduleGraph.spec.ts` — tests
11. `server/mixedModuleGraph.ts` (first 100 lines) — backward-compat
12. `server/idResolver.ts` — resolver wrapper
13. `plugins/importAnalysis.ts` (offset 0–150) — import rewriting
14. `plugins/index.ts` — plugin pipeline assembly
15. `plugins/importAnalysis.ts` (offset 150–500) — continued
16. `server/pluginContainer.ts` (offset 600–100) — additional section
17. `server/__tests__/pluginContainer.spec.ts` (first 80 lines) — tests
18. `plugins/oxc.ts` (first 80 lines) — OXC compiler plugin
19. `plugins/resolve.ts` (first 80 lines) — resolve plugin
20. Grep: `export function oxcResolvePlugin` in resolve.ts
21. `plugins/resolve.ts` (offset 223–100) — resolve plugin continued

No failed reads; no dead ends. All reads directly on-path.

### Final Answer Assessment

The raw session produced the most technically detailed final answer of the three conditions.

**What it got right:**
- Correct HTTP entry point: `cachedTransformMiddleware` (304 ETag fast path) → `transformMiddleware` → `environment.transformRequest(url)` → `transformRequest()` → `doTransform()` → `loadAndTransform()`
- Correct concurrent deduplication: `_pendingRequests` map on `DevEnvironment` — an in-flight request is stored as a `{request, timestamp, abort}` object; a second request for the same URL reuses the same promise
- Correct soft vs. hard invalidation: `handleModuleSoftInvalidation()` rewrites `?t=` timestamps without re-running plugins when only HMR timestamps changed; `'HARD_INVALIDATED'` forces full pipeline re-run
- Correct ETag mechanism: `etagToModuleMap` in `EnvironmentModuleGraph` enables `cachedTransformMiddleware` to return 304 before any plugin work
- Correct `importAnalysis` role: runs last in plugin chain; rewrites all import specifiers using `es-module-lexer`, calls `pluginContainer.resolveId()` per import, calls `moduleGraph.updateModuleInfo()` to populate `importedModules`/`importers`
- Correct OXC: identifies that current Vite uses OXC (`oxcResolvePlugin`, `rolldown/experimental`) not traditional esbuild for resolution
- Correct `loadAndTransform()`: stale-write guard (`timestamp > mod.lastInvalidationTimestamp`), sourcemap chaining via `sourcemapChain`
- Correctly flagged bundledDev as untraced experimental path
- Named six caching layers with keys and eviction triggers

**Gaps:**
- Did not read `plugins/resolve.ts` in depth (only first 80 lines + one grep); the OXC resolver internals were only partially traced
- Did not note `_unresolvedUrlToModuleMap` dedup in `moduleGraph.ensureEntryFromUrl()` (a second concurrent dedup layer)

**Uncertainty handling:**
Explicitly listed 5 behavioral uncertainties: bundledDev path, SSR transform, OXC feature gate, dep optimizer race conditions, plugin filter optimization. All genuine unknowns.

**Answer discipline:**
Excellent: 7 numbered sections matching all required outputs, step-by-step path with file:line references, clean ASCII type diagram, caching table with 6 rows.

---

## Condition: PVIZ

### Evidence Footprint

**Tool calls: 30 (3 failed Glob + 2 shell discovery + 7 PowerShell bundle queries + 1 Grep + 8 Read + 3 test reads = 30 approx)**

Bundle discovery overhead:
- 3 Glob attempts failed (`.pviz*`, `*.json`, `*.pviz`) — could not find the bundle
- `ls` via Bash (failed), then PowerShell ls — found `vite_bundle_standard.json`
- Total overhead: 5 tool calls before productive work began

Bundle queries (7 PowerShell scripts):
1. Top-level key inspection of bundle schema
2. Node structure and field names
3. Key server nodes identification (transform, moduleGraph, pluginContainer)
4. Node details for 5 key files (function names, export names, import counts)
5. Edge listing for moduleGraph.ts
6. Edge structure inspection (src/dst format discovery)
7. Edge listing for importAnalysis.ts, resolve.ts, pluginContainer.spec.ts check

Source files read (8):
1. `server/middlewares/transform.ts`
2. `server/transformRequest.ts`
3. `server/moduleGraph.ts`
4. `server/environment.ts`
5. `server/pluginContainer.ts` (offset 0–200)
6. `server/send.ts`
7. `server/pluginContainer.ts` (offset 200–500)
8. `plugins/importAnalysis.ts` (offset 0–120 and 120–320)

Tests read (3):
- `server/__tests__/transformRequest.spec.ts`
- `server/__tests__/moduleGraph.spec.ts` (first 100 lines)
- `server/__tests__/pluginContainer.spec.ts` (first 80 lines)

Grep (1): middleware registration in `server/index.ts`

Notable omissions compared to raw: did not read `plugins/resolve.ts`, `plugins/oxc.ts`, `idResolver.ts`, `plugins/index.ts`, `mixedModuleGraph.ts`. The pviz session skipped 5 files that raw read.

### Bundle Contribution

**Classification: `navigation`**

The bundle queries (steps 3–5 above) identified the central server nodes and their importer/importee counts before any source was opened. This allowed the pviz session to read fewer files (8 vs raw's ~20) while still reaching equivalent behavioral coverage of the core path. Specifically:
- Bundle edge counts for `moduleGraph.ts` (high importer count) confirmed it as a central node
- Bundle edge counts for `pluginContainer.ts` (imports from transformRequest, environment, etc.) confirmed the connection
- Bundle function inventory for `importAnalysis.ts` confirmed `importAnalysisPlugin`, `normalizeResolvedIdToUrl` function names before reading

The bundle did not provide any information the session couldn't have gotten from `plugins/index.ts` directly, but it did reduce the number of exploratory reads. The bundle discovery overhead (5 failed tool calls) partially offsets this efficiency gain.

### Final Answer Assessment

The pviz final answer is substantially equivalent to raw in quality.

**What it got right:**
Same pipeline as raw: `cachedTransformMiddleware` → 304 fast path; `transformMiddleware` → dispatch; `transformRequest` → dedup via `_pendingRequests`; `doTransform` → cache check + soft invalidation; `loadAndTransform` → resolveId + load + transform; `importAnalysis` → import rewriting + graph update; `send` → response.

Additional detail over raw:
- Explicitly cited line numbers for `cachedTransformMiddleware` (line 76), `transformMiddleware` (line 112), etc.
- More explicit description of `_unresolvedUrlToModuleMap` in module graph for URL-dedup
- Slightly cleaner ASCII type diagram showing `_unresolvedUrlToModuleMap` as a dedup layer

**Gaps:**
- OXC resolver not specifically identified (says "vite:resolve plugin" generically)
- `plugins/resolve.ts` not read; `plugins/oxc.ts` not read — less detail on compiler path
- `bundledDev` path identified but not traced

**Uncertainty handling:**
Listed 5 uncertainties including plugin hook ordering, `moduleRunnerTransform` path, optimized deps interop, bundledDev, and concurrent invalidation race. Appropriate.

**Answer discipline:**
Excellent: 7 sections, step-by-step with line references, clean tables, ASCII diagram matches raw's quality.

---

## Condition: SOLO

### Evidence Footprint

**Tool calls: 46 (3 Glob + 1 PowerShell ls + 42 PowerShell bundle queries)**

No source files were read. All evidence came from the PViz bundle.

Bundle discovery:
- 3 failed Globs, then PowerShell `ls` — found `vite_bundle_standard.json`

Bundle queries (42 PowerShell scripts — a very high volume):
- Schema and structure inspection (keys, node fields, edge format): ~5 queries
- Per-node detail for 25+ files: function names, export names, import counts, globals, scc_id, scc_size
- Edge queries: src/dst filtering for 6 key nodes (in-edges, out-edges)
- SCC analysis: found 84-node strongly-connected component rooted at `baseEnvironment.ts`
- Test file discovery by regex
- Summary fields: hotspots, cycles, `change_risk`, `api_surface`, `import_summary`
- Third-party package summary
- Multiple optimizer / bundledDev / preAlias node probes

The 42 bundle queries reflect a genuinely thorough exploration, not mere repetition. The solo session was trying to compensate for lack of source access by extracting maximum structural information.

### Final Answer Assessment

The solo answer is accurate at the structural level and appropriately calibrated about its limitations.

**What it got right:**
- Correct identification of all key files and functions in the pipeline
- Correct structural relationships: `DevEnvironment` owns `EnvironmentModuleGraph` and `PluginContainer`
- Correctly identified `cachedTransformMiddleware`, `transformMiddleware`, `transformRequest`, `doTransform`, `loadAndTransform`, `getCachedTransformResult`, `handleModuleSoftInvalidation` (all from bundle function inventories)
- Correctly noted `_pendingRequests` in DevEnvironment for concurrent dedup
- Correctly noted `EnvironmentModuleNode.transformResult` as the cache location
- Correctly named ETag mechanism, soft invalidation, dep pre-bundling cache
- Correctly named OXC plugin (`oxcPlugin`) alongside esbuild, though unsure which is active
- Correctly noted 84-node SCC coupling (from bundle SCC analysis)
- Comprehensive test file listing with LOC counts (from bundle)

**What it cannot establish (correctly flagged):**
- Call ordering within `transformRequest.ts` / `loadAndTransform` — only inferred from naming
- Hook execution order (resolveId → load → transform pipeline order) — not encoded in bundle
- Conditions under which `handleModuleSoftInvalidation` vs full invalidation applies
- `oxc` vs `esbuild` selection logic
- Exact middleware registration order in `server/index.ts`
- `bundledDev` vs standard path distinction
- SSR vs browser path branching

**Uncertainty handling:**
Excellent. The session explicitly wrote a "Bundle-Only Limitations" section and noted that all structural edges have `confidence: 0.8`. The explicit distinction between "inferred from naming" and "confirmed from source" is the strongest calibration of any condition.

**Answer discipline:**
Excellent: 8 sections (one more than required), detailed table structure, clean type diagram, comprehensive "Bundle Queries Used" section. Slightly longer than raw due to depth of bundle exploration description.

**Notable solo-specific finding:** The SCC analysis (84-node strongly-connected component rooted at `baseEnvironment.ts`) is a purely structural observation that provides valid context for understanding coupling in the server layer. This is the one claim the solo session makes that the raw/pviz sessions don't, and it's factually supported by the bundle.

---

## Cross-Condition Comparison

### Convergence

All three conditions converge on:
- `transformMiddleware` → `transformRequest` → resolveId → load → transform pipeline
- `EnvironmentModuleGraph` / `EnvironmentModuleNode` as the caching layer
- `importAnalysis` plugin as the last transform step that rewrites imports and updates graph
- ETag 304 fast path via `cachedTransformMiddleware`
- Concurrent dedup via `_pendingRequests`
- Soft vs. hard invalidation distinction

### Divergence

1. **OXC identification:** Raw correctly identified `oxcResolvePlugin` as the built-in resolver (not generic "vite:resolve"). Pviz named it generically. Solo named both `oxcPlugin` and `esbuildPlugin` without confirming which is active.

2. **Evidence depth for resolvers:** Raw read `plugins/resolve.ts` and `plugins/oxc.ts`; pviz and solo did not (pviz didn't need to; solo couldn't).

3. **`_unresolvedUrlToModuleMap`:** Pviz explicitly named this URL dedup layer in the module graph; raw did not mention it by name; solo mentioned `_pendingRequests` but not this field.

4. **Source file count:** Raw: ~20 files; Pviz: ~11 files; Solo: 0 files.

5. **Tool call count:** Solo had 46 calls (mostly bundle queries) vs raw/pviz's 27–30. The solo session compensated for lack of source access with exhaustive bundle exploration.

### pviz_vs_raw

D1+D2: pviz = 7, raw = 7 → **equal**

The bundle provided navigation benefit (fewer reads needed) without adding new behavioral facts that raw lacked. Pviz answer is equivalent in quality to raw on the core path.
