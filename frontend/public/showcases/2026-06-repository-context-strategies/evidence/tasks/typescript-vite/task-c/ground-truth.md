# GT Card — Task C: Trace Hot Module Replacement (HMR) on File Change

**Written before reading any condition's final answer.**
**Task family: behavioral_semantic**

A behavioral_semantic task: the answer requires method body semantics, call ordering, graph traversal algorithm, invalidation state machine, and concurrency behavior — none of which are fully derivable from structural analysis alone.

**Solo ceiling:** Can identify the actors (files, exported symbols, import edges) and establish bounded hypotheses about the pipeline. Cannot confirm method body behavior, field names, propagation algorithm details, or cache-busting mechanism.

---

## Ground Truth: Core HMR Pipeline

### 1. File Watcher (Detection Layer)

- **Watcher library:** `chokidar` (third-party package)
- **Watcher instantiation:** `src/node/server/index.ts` (`_createServer` / `createServer`)
- **Watcher configuration helpers:** `src/node/watch.ts` — `resolveChokidarOptions()`, `createNoopWatcher()`
- **Entry event:** chokidar `'change'` event → `onFileChange(file)` in `server/index.ts`
- `onFileChange` does three things in order:
  1. `pluginContainer.watchChange(file, { event: 'update' })` (all environments)
  2. `environment.moduleGraph.onFileChange(file)` (graph invalidation)
  3. `onHMRUpdate('update', file)` → `handleHMRUpdate('update', file, server)`

### 2. Module Graph (Dependency Tracking)

- **File:** `src/node/server/moduleGraph.ts`
- **Key types:** `EnvironmentModuleGraph`, `EnvironmentModuleNode`
- **Compat wrapper:** `src/node/server/mixedModuleGraph.ts` — backward-compat `ModuleGraph`/`ModuleNode` over `EnvironmentModuleGraph`
- **File-to-module lookup:** `EnvironmentModuleGraph.fileToModulesMap: Map<file, Set<EnvironmentModuleNode>>`
- **`onFileChange(file)` in graph:** calls `invalidateModule(mod, seen)` for each module mapped to that file

### 3. Module Invalidation (Cache Clearing)

Two distinct invalidation phases exist:

**Phase 1 — Hard/soft invalidation in `onFileChange`:**
- `invalidateModule(mod, seen)` (no `isHmr=true`)
- Hard: sets `mod.invalidationState = 'HARD_INVALIDATED'`, clears `mod.transformResult = null`
- Soft: if importer has `staticImportedUrls.has(mod.url)` and is a JS module, `invalidationState = previousTransformResult` (reuse + patch timestamps on next transform)
- ETag cleared: `etagToModuleMap.delete(oldEtag)` prevents 304 stale hits
- Recurse into importers that do NOT accept via `acceptedHmrDeps`

**Phase 2 — HMR timestamp stamp in `updateModules`:**
- `invalidateModule(mod, invalidatedModules, timestamp, isHmr=true)`
- Sets `mod.lastHMRTimestamp = timestamp` (monotonic ms)
- `lastHMRTimestamp` is later read by `importAnalysis` to inject `?t=<timestamp>` into import URLs → browser cache-busting

### 4. HMR Accept Boundaries (Recorded at Transform Time)

- **Plugin:** `src/node/plugins/importAnalysis.ts`
- During every module transform, importAnalysis calls `lexAcceptedHmrDeps()` and related functions from `server/hmr.ts`
- Stores on `EnvironmentModuleNode`:
  - `isSelfAccepting: boolean` — module has `import.meta.hot.accept()` with no args or with self-path
  - `acceptedHmrDeps: Set<EnvironmentModuleNode>` — explicit `hot.accept(['./dep'], cb)` dependencies
  - `acceptedHmrExports: Set<string> | null` — `hot.acceptExports([...])` bindings
  - `importedBindings: Map<string, Set<string>> | null` — what each importer uses
  - `staticImportedUrls: Set<string>` — for soft-invalidation eligibility
- `updateModuleInfo()` on `EnvironmentModuleGraph` is called to commit these values

### 5. HMR Orchestration (`handleHMRUpdate`)

- **File:** `src/node/server/hmr.ts`
- **Entry point:** `handleHMRUpdate('update', file, server)` called from `server/index.ts`
- Early exits:
  - Config/env file → server restart
  - Client dir file → `full-reload` payload
  - Bundled dev mode → early return (TODO comment)
- For each environment: `environment.moduleGraph.getModulesByFile(file)` → module set
- Plugin `hotUpdate` hooks (new API, sorted by `pre`/normal/`post`) can filter/replace module list
- Deprecated `handleHotUpdate` hook still called for client environment

### 6. Propagation (`updateModules` → `propagateUpdate`)

`updateModules(environment, file, modules, timestamp)`:
- For each module: calls `propagateUpdate(mod, traversedModules, boundaries)` + `invalidateModule(mod, ..., isHmr=true)`

`propagateUpdate(node, traversedModules, boundaries, acceptedVia)` — DFS up importer graph:
1. If `node.isSelfAccepting` → push `PropagationBoundary{boundary=node, acceptedVia=node}`; stop
2. If `node.acceptedHmrExports` → push boundary (partial self-accept); also check importers for coverage
3. For each importer:
   - If `importer.acceptedHmrDeps.has(node)` → push boundary `{boundary=importer, acceptedVia=node}`; continue
   - If all bindings from `acceptedHmrExports` are covered → skip (no cascade needed)
   - Else → recurse into `propagateUpdate(importer, ...)`
4. If node has no importers and no self-accept → return `true` (dead end → full reload)
5. Circular import detection: `isNodeWithinCircularImports()` → sets `isWithinCircularImport: true` on boundary

### 7. HMR Payload Construction and Send

`Update` type (from `types/hmrPayload.d.ts`):
```
{
  type: 'js-update' | 'css-update',
  timestamp: number,
  path: string,           // accepting module URL
  acceptedPath: string,   // updated dep URL
  explicitImportRequired: boolean,
  isWithinCircularImport: boolean,
  firstInvalidatedBy?: string,
}
```

`HotPayload` discriminated union: `'update'` | `'full-reload'` | `'prune'` | `'error'` | `'custom'` | `'connected'` | `'ping'`

Send: `hot.send({ type: 'update', updates })` → `WebSocketServer` (`src/node/server/ws.ts`) → JSON broadcast to all connected clients

Buffering: errors and full-reloads before first client connection are stored in `bufferedMessage`, replayed on next connect.

### 8. Client-Side Application

**Files:** `src/client/client.ts`, `src/shared/hmr.ts`, `src/shared/hmrHandler.ts`

- WebSocket message → `handleMessage(payload)` in `client.ts`
- Serial queue via `createHMRHandler` (`shared/hmrHandler.ts`) — ensures updates apply in order
- For `'update'`:
  - JS update: `HMRClient.queueUpdate(update)` → `fetchUpdate(update)`:
    1. Find `hotModulesMap.get(path)` callbacks
    2. Call dispose callback
    3. Re-import: `import(base + acceptedPath + '?t=' + timestamp)` (cache-busting)
    4. Call qualified accept callbacks with new module
  - CSS update: clone `<link>` with `?t=timestamp`, insert, remove old on load
- For `'full-reload'`: `location.reload()` (debounced)
- For `'prune'`: `hmrClient.prunePaths()` → dispose + prune callbacks

### 9. SSR/Module Runner HMR

**Files:** `src/module-runner/hmrHandler.ts`, `src/module-runner/runner.ts`, `src/module-runner/evaluatedModules.ts`
- `createHMRHandlerForRunner` handles `full-reload` by traversing `evaluatedModules` to entrypoints and re-importing
- `EvaluatedModules`/`EvaluatedModuleNode` is the runner-side module cache (analogous to `EnvironmentModuleGraph`)

### 10. Relevant Tests

| File | What it tests |
|---|---|
| `src/node/server/__tests__/moduleGraph.spec.ts` | `invalidateModule`, `ensureEntryFromUrl`, backward-compat `ModuleGraph` |
| `src/node/server/__tests__/watcher.spec.ts` | Watcher creation, `server.watch: null` disabling |
| `src/node/ssr/runtime/__tests__/server-hmr.spec.ts` | Module runner HMR: `hotModulesMap`, concurrent update race |
| `playground/hmr/__tests__/hmr.spec.ts` | E2E: self-accept, dep-accept, partial-accept, circular, prune, CSS, invalidation |
| `playground/hmr-ssr/__tests__/hmr-ssr.spec.ts` | SSR: accept-exports, circular, soft-invalidation, missing imports |

---

## Decisive Subtlety

The task's decisive mechanism is the **two-phase invalidation**: `onFileChange` does an immediate hard/soft cache clear, while `updateModules` (later) stamps `lastHMRTimestamp` for cache-busting. The accept boundaries are **pre-computed at transform time** by `importAnalysis.ts` (not computed at change time), which means the propagation logic in `propagateUpdate` reads pre-stored graph metadata rather than parsing source again. An answer that misses the pre-computation relationship between `importAnalysis` and `propagateUpdate` is missing critical depth.

The second decisive subtlety is **soft invalidation**: static JS importers are not fully cleared — their prior `TransformResult` is saved and reused with timestamp patches, avoiding full re-transforms. This is semantically important for incremental update performance.

---

## What Would Be Wrong or Incomplete

- Claiming the watcher is initialized in `watch.ts` (it is in `index.ts`; `watch.ts` is helpers only)
- Omitting the `importAnalysis.ts` → `lexAcceptedHmrDeps` pre-computation step
- Omitting soft vs hard invalidation distinction
- Claiming the payload field `acceptedPath` and `path` are the same (they differ when a dep is accepted by an importer)
- Missing the HMR `lastHMRTimestamp` → `?t=` URL injection mechanism
- Missing the serial queue in `createHMRHandler`
- Not distinguishing `onFileChange` graph invalidation from `updateModules` HMR invalidation
