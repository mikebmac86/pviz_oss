# Assessment — Task C: Trace HMR on File Change

## Task Summary
Trace Vite's HMR pipeline from a file change on disk to a browser client applying the update without a full page reload. Required: summary, prioritized reading list, step-by-step path, key type relationships, caching/invalidation logic, tests, uncertainties, files inspected.

---

### pviz (7b96c51f)

**Approach:** Bundle-first navigation followed by deep source reads. Used 9 bundle query scripts to locate key files and verify function names, then read 14 source files directly with line-level verification of all major claims.

**Tool counts:** Read=24, Grep=5, Glob=4, Bash=13, PowerShell=4  
**Source files read:** `server/index.ts`, `server/hmr.ts`, `server/moduleGraph.ts`, `server/environment.ts`, `server/ws.ts`, `shared/hmr.ts`, `shared/hmrHandler.ts`, `client/client.ts`, `module-runner/hmrHandler.ts`, `node/watch.ts`, `node/plugins/importAnalysis.ts`, `types/hmrPayload.d.ts`, `server/__tests__/moduleGraph.spec.ts`, `ssr/runtime/__tests__/server-hmr.spec.ts` (14 files)  
**Bundle queries:** 9  
**Evidence mode:** source_plus_bundle

**What the session established:**
All GT card required conclusions confirmed from source with line-level citations. Correctly identified `EnvironmentModuleNode` (current API, not the compat `ModuleNode`) and enumerated its HMR-relevant fields: `isSelfAccepting`, `acceptedHmrDeps`, `acceptedHmrExports`, `importedBindings`, `lastHMRTimestamp`, `invalidationState`, `staticImportedUrls`. The two-phase invalidation flow is fully explained: `onFileChange` clears `transformResult` (non-HMR, no timestamp), then `handleHMRUpdate`'s `invalidateModule(mod, ..., isHmr=true)` additionally sets `lastHMRTimestamp`. The `?t=<timestamp>` cache-busting query in `fetchUpdate` is confirmed. `propagateUpdate` traversal described with `isSelfAccepting`, `acceptedHmrDeps`, `acceptedHmrExports`, `isNodeWithinCircularImports` helpers, and full-reload fallback. WebSocket broadcast via `ws.clients.forEach`. CSS update path (link tag clone + timestamp). Client-triggered invalidation via `vite:invalidate` event. SSR parallel path via `module-runner/hmrHandler.ts`. Session also discovered the `createHMRHandler` serialized queue that prevents concurrent HMR processing.

**What the session missed or could not establish:**
No significant gaps. Minor: `mixedModuleGraph.ts` backward-compat shim not deeply read, but correctly noted as not traced. The `bundledDev` experimental path is correctly flagged as not yet implemented for HMR and noted as a gap.

**Confidence calibration:**
7 explicit uncertainties flagged with rationale: `hotUpdateEnvironments` customization, plugin `hotUpdate` ordering, `bundledDev` mode, CSS `@import` cascade, WebSocket fallback, circular import runtime behavior, soft invalidation transform path. All seven are genuinely uncertain from static analysis. No overclaims on confirmed facts. Dead-ends (e.g., `resolvePlugin` naming issues) were noted and corrected.

**Bundle contribution:** navigation + quantitative_structural_context  
Bundle queries identified key file locations, confirmed function name inventory before reading source, and provided directed-edge data that guided which files to read in what order. The 14 targeted source reads (all of which appear in the final answer) suggest efficient navigation. Bundle did not contribute behavioral specifics — those came from source.

**Anomalies:**  
GT card used older `ModuleNode`/`ModuleGraph` names; session correctly identified current `EnvironmentModuleNode`/`EnvironmentModuleGraph` — no scoring impact, represents improved accuracy over the GT card's terminology.

---

### solo (eaf0da52)

**Approach:** Bundle-only investigation. No direct source file access. Ran 30 bundle query scripts against `vite_bundle_standard.json` (4.5 MB, schema pviz-llm-bundle@v1.3), querying function lists, export lists, import edges, SCC data, and testing summary. Identified that source was not available in the environment and explicitly scoped all claims to bundle evidence.

**Tool counts:** Bash=72, PowerShell=3  
**Source files read:** none  
**Bundle queries:** ~30 (72 Bash calls; session reports 30 scripts, consistent with ~2.4 calls/script for write+execute)  
**Evidence mode:** bundle_only

**What the session established:**
All major pipeline file identities correctly identified with roles: `hmr.ts`, `moduleGraph.ts`, `mixedModuleGraph.ts`, `watch.ts`, `server/index.ts`, `ws.ts`, `environment.ts`, `client/client.ts`, `shared/hmr.ts`, `shared/hmrHandler.ts`, `module-runner/hmrHandler.ts`, `importAnalysis.ts`, `transformRequest.ts`. Function name inventory from bundle: `handleHMRUpdate`, `updateModules`, `propagateUpdate`, `lexAcceptedHmrDeps`, `lexAcceptedHmrExports`, `handleModuleSoftInvalidation`, `getCachedTransformResult`, `readModifiedFile`, `getSortedPluginsByHotUpdateHook`, `createServerHotChannel`, `createHMRHandlerForRunner`. Overall pipeline topology correct: watcher → handleHMRUpdate → module graph lookup → propagateUpdate → updateModules → WebSocket send → client receive → accept callbacks. SSR parallel path via `module-runner/hmrHandler.ts` correctly identified. `BundledDev` / rolldown experimental path noted as separate branch. `mixedModuleGraph.ts` backward-compat shim correctly identified. 84-node SCC identified as structural coupling signal. 9 test files identified with LOC counts.

**What the session missed or could not establish:**
Could not confirm: exact field names on `EnvironmentModuleNode` that drive boundary detection (`isSelfAccepting`, `acceptedHmrDeps`) — these are in the explicit open questions list. Exact traversal algorithm of `propagateUpdate` (BFS/DFS, short-circuit conditions, circular import handling). The two-phase invalidation mechanism — `onFileChange` vs. HMR invalidation, and `lastHMRTimestamp` role specifically. The `?t=<timestamp>` cache-busting in `fetchUpdate`. Hard vs. soft invalidation distinction (`invalidationState` field). These are all correctly listed as open questions and not claimed.

**Confidence calibration:**
Exemplary for a bundle_only session. Systematic confidence labeling throughout. 8 explicit open questions correctly identifying field-level and behavioral gaps. No overclaims. Claims are labeled "bundle-confirmed" (from function/export lists) vs. inferred (from function names). The session correctly identified the boundary of what bundle data can establish and consistently deferred on source-only behavioral claims. Solo credit rule applies.

**Bundle contribution:** n/a (solo condition — bundle is the only evidence source)

**Anomalies:** None. The "Investigation Log" section substitutes for the formal "Files Inspected" element from the task prompt, which is an acceptable adaptation for bundle-only mode.

---

### raw — not performed

Raw condition was not run in this experiment.

---

### Cross-condition comparison

**Convergence:** Both conditions reached the same core conclusion: the complete HMR pipeline topology from chokidar to `accept()` callbacks, with WebSocket transport, `handleHMRUpdate` as entry point, `propagateUpdate` for boundary detection, and `client/client.ts` for the browser-side receiver. No divergence on the high-level flow.

**Evidence that pviz found that solo could not:**
pviz read `server/moduleGraph.ts` and confirmed the exact fields on `EnvironmentModuleNode` (`isSelfAccepting`, `acceptedHmrDeps`, `acceptedHmrExports`, `importedBindings`, `lastHMRTimestamp`, `invalidationState`) — these are the decisive fields for boundary detection and cache invalidation. pviz read `shared/hmr.ts` and confirmed the `?t=<timestamp>` cache-busting in `fetchUpdate`. pviz read `server/index.ts` with line citations and confirmed the two-phase invalidation sequence. None of these were available to solo, which correctly flagged them as open questions. These gaps directly affect D1 and D2.

**Solo capability boundary for this task:**
Bundle correctly established: all file identities and roles, complete function name inventory, overall pipeline topology, WebSocket transport, accept boundary concept existence, test file inventory with LOC. Required source handoff: field names on `EnvironmentModuleNode` driving boundary detection, traversal algorithm in `propagateUpdate`, two-phase invalidation sequence, `lastHMRTimestamp`/`?t=<timestamp>` cache-busting mechanism, hard vs. soft invalidation distinction. Solo correctly identified this boundary in its open questions section.

**Condition ranking for this task:**
pviz > solo (no raw). pviz achieved a complete, source-grounded answer across all required elements. Solo correctly established the architectural layer but could not reach the critical depth point (field-level boundary detection mechanism and two-phase invalidation). The delta is consistent with the pattern for behavioral_semantic tasks in this codebase.
