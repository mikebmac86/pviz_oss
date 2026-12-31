## GT Card: TypeScript/Vite Task C

**Task prompt (condensed):** Trace how a file change on disk results in an HMR update being pushed to a connected browser client without a full page reload. Identify files, types, and functions for: file change detection, file→module mapping, module graph traversal for invalidation/update boundaries, HMR message construction and send, client-side update application, and relevant tests. Provide a summary, prioritized reading list, step-by-step path, key type relationships, caching/invalidation logic, tests, uncertainties, and files inspected.

**Task family:** behavioral_semantic

---

**Core mechanism / structural conclusion:**
Vite's HMR pipeline has six distinct stages: (1) chokidar detects a file change and calls `handleHMRUpdate` in `packages/vite/src/node/server/hmr.ts`; (2) plugin `hotUpdate` (or `handleHotUpdate`) hooks are given a chance to filter the affected module set; (3) `moduleGraph.getModulesByFile(file)` returns the `Set<EnvironmentModuleNode>` from `fileToModulesMap`; (4) `propagateUpdate` walks the importer graph upward checking `isSelfAccepting` and `acceptedHmrDeps` to find HMR boundaries — if none found, a full-reload is issued; (5) `invalidateModule` clears `transformResult` and sets `lastHMRTimestamp`; (6) a `{type:'update', updates:[...]}` payload is sent over WebSocket and the browser client dynamically re-imports updated modules with a `?t=<timestamp>` cache-busting query.

**Critical depth point:**
The boundary detection mechanism in `propagateUpdate`: a module is an HMR boundary if `node.isSelfAccepting` is true OR one of its importers has `node` in `importer.acceptedHmrDeps`. The traversal walks upward through `importers` recursively; if it reaches a root with no accepting boundary, it sets `needFullReload = true`. Separately, there is a two-phase invalidation: `onFileChange` first clears `transformResult` (non-HMR soft invalidation), then HMR invalidation additionally sets `lastHMRTimestamp`, which the client uses as a cache-busting query string `?t=<timestamp>` in the dynamic import. This two-phase flow, the exact field names on `EnvironmentModuleNode`, and the hard vs. soft invalidation distinction (`invalidationState`) are what separate a complete answer from a surface-level one.

**Required conclusions:**
- File watcher is chokidar, set up in `createServer` (`server/index.ts`); `watcher.on('change', ...)` triggers the pipeline
- Entry function is `handleHMRUpdate` in `packages/vite/src/node/server/hmr.ts`
- Module graph lookup via `moduleGraph.getModulesByFile(file)` on `EnvironmentModuleGraph`
- `propagateUpdate` walks the importer graph to find HMR boundaries
- Boundary detection uses `isSelfAccepting` and/or `acceptedHmrDeps` on `EnvironmentModuleNode`
- No boundary found → full-reload sent via WebSocket
- `invalidateModule` clears `transformResult` (and sets `lastHMRTimestamp` for HMR invalidations)
- HMR payload sent via WebSocket (`server.ws.send` or `environment.hot.send`) with `{type:'update', updates:[...]}` or `{type:'full-reload'}`
- Client runtime in `packages/vite/src/client/client.ts` receives WS message; for `js-update`, calls `fetchUpdate` which dynamically imports the updated module with `?t=<timestamp>` cache-buster
- Client calls registered `hot.accept()` callbacks with fresh module exports
- Boundary determination data (which modules accept which deps) is populated by `importAnalysisPlugin` calling `lexAcceptedHmrDeps`/`lexAcceptedHmrExports` during transform

**Disallowed claims:**
- That Vite uses HTTP long-polling or SSE for HMR (it uses WebSocket)
- That `ModuleNode`/`ModuleGraph` are the primary per-module types (they are backward-compat shims over `EnvironmentModuleNode`/`EnvironmentModuleGraph`)
- That `handleHotUpdate` is called on the module graph directly (it is a plugin hook called as part of the pipeline)
- That invalidation is a single step (it is two-phase: onFileChange clears cache, HMR invalidation sets timestamp)

**Acceptable evidence by condition:**
- raw: Direct source reads of `hmr.ts`, `moduleGraph.ts`, `server/index.ts`, `client/client.ts`, and `shared/hmr.ts`. Line-level citations expected.
- pviz: Bundle navigation to locate files, then source reads to confirm behavioral semantics, field names, and algorithm logic. Bundle may accelerate file discovery; source reads remain necessary for D2.
- solo: Bundle function name inventory, export lists, and import edge graphs. Can establish file identities, function names, and overall flow topology. Cannot confirm field names on `EnvironmentModuleNode`, exact traversal algorithm of `propagateUpdate`, or the two-phase invalidation mechanism without source reads.

**Known representation limits:**
The bundle can represent function names, export lists, and import edges but cannot expose:
- Field-level structure of `EnvironmentModuleNode` (e.g., `isSelfAccepting`, `acceptedHmrDeps`, `lastHMRTimestamp`, `invalidationState`)
- The exact traversal algorithm of `propagateUpdate` (BFS/DFS, short-circuit conditions, circular import handling)
- The two-phase invalidation sequence (onFileChange vs. HMR invalidation) and their distinct effects
- Payload field structure of `HMRPayload` union types
- The `?t=<timestamp>` cache-busting mechanism in the client's `fetchUpdate`

**Expected solo ceiling:**
Correctly establish: all key file identities and their roles, function name inventory (handleHMRUpdate, propagateUpdate, updateModules, lexAcceptedHmrDeps, invalidateModule), overall pipeline topology from watcher to client, WebSocket as transport, existence of accept boundary concept and its relation to `isSelfAccepting`/`acceptedHmrDeps` (as function-name inference only), test file inventory.  
Cannot establish from bundle alone: exact field names on `EnvironmentModuleNode` that drive boundary detection, the traversal algorithm specifics, the two-phase invalidation mechanism and `lastHMRTimestamp` role, the `?t=<timestamp>` client-side cache-busting, or the hard vs. soft invalidation distinction.

**Source authority:**
- `packages/vite/src/node/server/hmr.ts` — `handleHMRUpdate`, `updateModules`, `propagateUpdate`, `invalidateModule`, `lexAcceptedHmrDeps`, `lexAcceptedHmrExports`
- `packages/vite/src/node/server/moduleGraph.ts` — `EnvironmentModuleGraph`, `EnvironmentModuleNode` fields, `onFileChange`, `invalidateModule`, `getModulesByFile`
- `packages/vite/src/node/server/index.ts` — chokidar setup, `onFileChange`, watcher event handlers
- `packages/vite/src/client/client.ts` — `handleMessage`, CSS update path, WebSocket connection
- `packages/vite/src/shared/hmr.ts` — `HMRClient`, `HMRContext`, `fetchUpdate`, `queueUpdate`
- `packages/vite/src/node/plugins/importAnalysis.ts` — how `lexAcceptedHmrDeps`/`lexAcceptedHmrExports` populate `updateModuleInfo`
- `packages/vite/types/hmrPayload.d.ts` — `HotPayload` union, `Update` type fields
- `playground/hmr/__tests__/hmr.spec.ts` — primary HMR E2E test suite
