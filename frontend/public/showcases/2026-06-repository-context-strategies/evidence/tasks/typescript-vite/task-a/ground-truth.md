# GT Card — TypeScript / Vite — Task A
## Trace Module Resolution and Transform in the Dev Server

**Task Family:** `behavioral_semantic`

**Rationale:** The task requires tracing call ordering across middleware, plugin hooks, and
caching logic — all of which live in method bodies. Structural edges alone cannot establish
the sequence of resolveId → load → transform, the exact caching strategy, or concurrency
handling. Source inspection is mandatory for a complete answer.

**Solo ceiling:** The bundle can orient a solo session toward the main actors (ModuleGraph,
PluginContainer, transformRequest) but cannot confirm call ordering within functions,
caching invalidation semantics, or test assertions.

---

## Correct Answer Summary

Vite's dev server processes a module request through a layered pipeline:

1. **Request reception** — The `transformMiddleware` (a Connect middleware function in
   `packages/vite/src/node/server/middlewares/transform.ts`) intercepts incoming HTTP GET
   requests for module URLs. It normalizes the URL (strips query params, decodes, etc.)
   and decides whether to handle the request.

2. **Module graph cache check** — `transformRequest(server, url, options)` in
   `packages/vite/src/node/server/transformRequest.ts` is the main entry point for
   resolution + transformation. It first checks `moduleGraph` for an already-resolved
   and cached `ModuleNode` with a valid `transformResult`. A cache hit returns early
   without re-running the plugin pipeline.

3. **Resolution** — `pluginContainer.resolveId(url, importer)` runs the Rollup
   `resolveId` hook chain through all registered plugins. The built-in resolve plugin
   (`packages/vite/src/node/plugins/resolve.ts`) handles most cases: bare specifiers →
   node_modules paths; relative/absolute paths → file system paths; with TS/JSX
   extensions tried in order. The result is a canonical file `id`.

4. **Load** — `pluginContainer.load(id)` runs the Rollup `load` hook chain. Most
   files fall through to the default file-system read. Some plugins (e.g., virtual
   modules) supply code directly from the `load` hook.

5. **Transform** — `pluginContainer.transform(code, id)` runs the Rollup `transform`
   hook chain sequentially through all plugins. Key transforms include: esbuild
   (TypeScript/JSX → JS), CSS processing, import rewriting (`vite:import-analysis`
   plugin), and any user-configured plugins. The `vite:import-analysis` transform
   is critical — it rewrites bare specifiers to pre-bundled paths and adds HMR
   boundary logic.

6. **ModuleGraph update** — During or after resolution, `moduleGraph.ensureEntryFromUrl()`
   or `moduleGraph.getModuleByUrl()` creates or retrieves a `ModuleNode`. After
   transformation, the `ModuleNode.transformResult` field is set to the transform
   output (code + sourcemap). Import edges (`importedModules`, `importers`) are
   updated by the import-analysis plugin.

7. **Response** — The middleware writes the transformed code as the HTTP response body
   with `Content-Type: application/javascript` (or appropriate type for CSS etc.)
   and `Cache-Control` headers. ETags or similar mechanisms may enable conditional GETs.

---

## Key Files (required in reading list)

| File | Role |
|---|---|
| `packages/vite/src/node/server/index.ts` | `createServer()`, `ViteDevServer` type, middleware stack assembly |
| `packages/vite/src/node/server/transformRequest.ts` | `transformRequest()` — main orchestration function |
| `packages/vite/src/node/server/middlewares/transform.ts` | `transformMiddleware` — HTTP entry point |
| `packages/vite/src/node/server/moduleGraph.ts` | `ModuleGraph`, `ModuleNode` — caching and graph |
| `packages/vite/src/node/pluginContainer.ts` | `PluginContainer`, `createPluginContainer()` — plugin hook runner |
| `packages/vite/src/node/plugins/resolve.ts` | Built-in resolve plugin |
| `packages/vite/src/node/plugins/importAnalysis.ts` | Import rewriting, HMR injection |
| `packages/vite/src/node/plugins/esbuild.ts` | TypeScript/JSX transform |

---

## Key Types and Relationships

```
ViteDevServer
  ├── moduleGraph: ModuleGraph
  │     └── urlToModuleMap / idToModuleMap / fileToModulesMap
  │           └── ModuleNode { url, id, file, transformResult, importedModules, importers, ... }
  └── pluginContainer: PluginContainer
        └── resolveId() / load() / transform()  [runs registered plugin hooks]
```

- `ModuleGraph` is the in-memory cache of all loaded modules.
- `ModuleNode.transformResult` holds the final transformed code + sourcemap.
- `PluginContainer` wraps the Rollup plugin interface and runs hooks in registered order.
- `ViteDevServer.transformRequest()` is exposed on the server object (re-exported from
  transformRequest.ts) for external use by plugins and tests.

---

## Caching Behavior (critical facts)

- **Cache hit path:** If `moduleNode.transformResult` is set and the module is not
  invalidated, `transformRequest()` returns it without re-running the plugin pipeline.
- **Invalidation:** HMR events call `moduleGraph.invalidateModule(module)` which clears
  `transformResult`, forcing re-execution on the next request.
- **Concurrent request deduplication:** `transformRequest()` uses a `transforming` promise
  stored on the `ModuleNode` to prevent duplicate concurrent transforms of the same module.
  A second request for the same URL while a transform is in flight awaits the same promise.
- **Pre-bundling (Dep Optimization):** Bare specifiers for npm packages are not transformed
  on-the-fly — they were pre-bundled by esbuild at server start and served from
  `node_modules/.vite/deps/`. The resolve plugin redirects these requests to the pre-bundled
  output.

---

## Tests

- Unit tests in `packages/vite/src/__tests__/` (particularly `moduleGraph.spec.ts` if it
  exists, and `resolve.spec.ts`)
- Integration/playground tests in `playground/` (each subdirectory tests a feature;
  the transform pipeline is exercised across nearly all playgrounds)
- `packages/vite/src/__tests__/server.spec.ts` or similar for server-level behavior

---

## Behavioral Facts Requiring Source Verification

1. Exact signature of `transformRequest()` (parameters, return type including sourcemap
   handling)
2. Precise middleware ordering in the Connect stack (where `transformMiddleware` sits
   relative to static file serving, HTML serving, etc.)
3. Whether `load` hook is called before or after module graph entry creation
4. Exact mechanism for concurrent transform deduplication (promise stored on ModuleNode
   vs. separate map)
5. Whether ETags / conditional responses are implemented in the transform middleware
6. How the `importedModules` set is populated — whether by transformRequest or by a
   separate pass in the import-analysis plugin
7. Exact fields on `ModuleNode` (the interface may have changed across Vite versions)

---

## What a Correct Answer Must Include

A D4-eligible answer must have **read at minimum**:
- `transformRequest.ts` (the orchestration function — no substitute)
- `transform.ts` middleware (HTTP entry point)
- `moduleGraph.ts` (ModuleNode structure and caching)
- At least one of: `pluginContainer.ts`, `importAnalysis.ts`, or `resolve.ts`

An answer that names these files without reading their bodies cannot distinguish:
- cache-hit vs. cache-miss paths
- the role of `transforming` promise for concurrent deduplication
- what `transformResult` actually contains (code + map + etag?)
- how import edges are populated

**D1 = 4** requires: correct entry point (transformMiddleware → transformRequest), correct
plugin pipeline order (resolveId → load → transform), correct caching on ModuleNode, and
the import-analysis plugin's role in rewriting bare specifiers.

**D2 = 3** requires: the concurrent deduplication mechanism (the in-flight promise) and
the pre-bundling redirect for npm deps (dep optimization) — these are the decisive
subtleties that distinguish Vite's approach from a naive per-request transform.
