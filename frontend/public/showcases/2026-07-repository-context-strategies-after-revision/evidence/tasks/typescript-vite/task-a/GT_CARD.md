## GT Card: TypeScript/Vite Task A

**Task prompt (verbatim or condensed):** Trace how, during development, a module request (e.g. a script from `index.html`) is received, resolved to a file, loaded, transformed, cached in the module graph, and served by Vite's dev server. Identify main files, types, and functions. Include end-to-end summary, prioritized reading list, step-by-step implementation path, key type relationships, caching behavior, relevant tests, uncertainties, and files inspected.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
Vite's dev server is a `connect` HTTP server. Module requests are intercepted by `transformMiddleware` (in `server/middlewares/transform.ts`), with `cachedTransformMiddleware` providing an ETag-based HTTP 304 fast-path. The middleware calls `environment.transformRequest(url)` → `doTransform` (in `server/transformRequest.ts`), which orchestrates a three-phase pipeline via the **plugin container** (`server/pluginContainer.ts`):
1. `pluginContainer.resolveId(url)` — hookFirst; returns absolute file path via `plugins/resolve.ts`
2. `pluginContainer.load(id)` — hookFirst; falls back to `fsp.readFile`
3. `pluginContainer.transform(code, id)` — runs all plugins in order; key plugins are `vite:esbuild` (TS/JSX → JS) and `vite:import-analysis` (import rewriting + module graph registration)

The `TransformResult` (code, map, etag) is stored on an `EnvironmentModuleNode` within `EnvironmentModuleGraph`. Response is sent via `send()` in `server/send.ts` with appropriate cache headers (ETags, `Cache-Control`).

**Critical depth point:**
The module graph maintains **multiple overlapping caches with distinct purposes**: (a) `_pendingRequests` for in-flight deduplication of concurrent requests for the same URL; (b) `mod.transformResult` for memory-layer transform cache; (c) `_unresolvedUrlToModuleMap` to skip re-calling `resolveId` for already-seen raw URLs; (d) `etagToModuleMap` to serve HTTP 304s at the middleware level. Additionally, **soft invalidation** (HMR path) stores the previous `transformResult` as `mod.invalidationState` and reuses it with only import timestamps rewritten, avoiding a full re-transform. This four-layer cache + soft-invalidation distinction is the core subtlety separating D2=3 from D2=2.

**Required conclusions:**
- `transformMiddleware` + `cachedTransformMiddleware` are the request entry points; the ETag fast-path operates at the middleware level before `transformRequest` is called
- The three-phase pipeline is resolveId → load → transform, each delegated to the plugin container
- `vite:esbuild` handles TS/JSX transpilation; `vite:import-analysis` rewrites imports AND registers dependency edges in the module graph (these happen as part of the same transform pass)
- `EnvironmentModuleGraph` (not the older backward-compat `ModuleGraph`) is the authoritative per-environment cache
- `DevEnvironment` owns `moduleGraph`, `pluginContainer`, and `_pendingRequests`; it is the architectural center
- Four caching layers exist: in-flight dedup, memory transform cache, URL lookup cache, ETag→module map
- Soft invalidation: HMR can invalidate a module without requiring full re-transform (only import timestamps are rewritten)
- Response is written by `send()` in `server/send.ts` with ETag header and optional sourcemap URL injection
- Key test files: `pluginContainer.spec.ts` (most substantial, 447 LOC), `moduleGraph.spec.ts`, `transformRequest.spec.ts`

**Disallowed claims:**
- That `resolveId` runs all plugins (it is hookFirst — stops at first non-null result)
- That `transform` is hookFirst (it runs ALL plugins in chain order)
- That `ModuleGraph` / `ModuleNode` (compat types) are the primary implementation (they wrap `EnvironmentModuleGraph` / `EnvironmentModuleNode`)
- That there is only one level of caching (there are at least four distinct layers)
- That `vite:import-analysis` only rewrites specifiers (it also updates module graph edges via `moduleGraph.updateModuleInfo`)
- Confidently claiming the exact internal branching of `doTransform` / `loadAndTransform` without source read

**Acceptable evidence by condition:**
- raw: N/A (not performed in this experiment)
- pviz: Direct source reads of the core files are expected and achievable; bundle can guide navigation. Full pipeline trace from source is possible.
- solo: Bundle-only. Should correctly identify the pipeline files, their roles, and the function names (e.g., `getCachedTransformResult`, `handleModuleSoftInvalidation`, `doTransform`). Cannot confirm internal call sequences, field-level type details, or hook dispatch semantics. Solo credit for explicitly labeling these limits.

**Known representation limits:**
The bundle can show function names, exports, import edges, and SLOC. It cannot expose: internal branching logic, the exact order plugins are registered in `resolvePlugins`, the fields of `TransformResult`, the precise trigger conditions for soft vs. hard invalidation, or HTTP response headers set by `send()`.

**Expected solo ceiling:**
Solo should correctly identify all key pipeline files, their roles, and the function names involved. It should identify the four-layer caching model at a structural level (function names + exports). It cannot confirm: (1) that `resolveId` is hookFirst vs. all-plugins; (2) that `transform` is all-plugins; (3) the soft invalidation mechanism's internal logic; (4) what fields `TransformResult` contains; (5) HTTP headers in `send()`. With explicit uncertainty labeling on these points, solo can reach D3=3.

**Source authority:**
- `packages/vite/src/node/server/middlewares/transform.ts` — request entry, ETag fast-path
- `packages/vite/src/node/server/transformRequest.ts` — pipeline orchestration, all cache logic
- `packages/vite/src/node/server/moduleGraph.ts` — EnvironmentModuleGraph/EnvironmentModuleNode
- `packages/vite/src/node/server/pluginContainer.ts` — resolveId/load/transform hook dispatch
- `packages/vite/src/node/server/environment.ts` — DevEnvironment class
- `packages/vite/src/node/plugins/importAnalysis.ts` — import rewriting + module graph update
- `packages/vite/src/node/plugins/resolve.ts` — specifier → file path resolution
- `packages/vite/src/node/plugins/esbuild.ts` — TS/JSX transpilation via esbuild
- `packages/vite/src/node/server/send.ts` — HTTP response construction
- `packages/vite/src/node/server/__tests__/pluginContainer.spec.ts` — most comprehensive unit test
