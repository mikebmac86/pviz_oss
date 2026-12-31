## GT Card: TypeScript/Vite Task B

**Task prompt (verbatim or condensed):** Trace Plugin Hook Integration Into the Build Pipeline. Understand how plugin hooks (`resolveId`, `load`, `transform`) get registered and invoked during Vite's module processing. Cover: registration path (config `plugins` array), how the internal pipeline calls each hook, invocation order/priority for multiple plugins, how return values affect the pipeline (short-circuiting), how Vite's own core behavior is implemented via the same plugin mechanism, and relevant tests.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
Vite's plugin system wraps Rolldown's plugin interface. User plugins flow through: `asyncFlatten` → `filterPlugin` → `sortUserPlugins` (partitions by `enforce: 'pre'|default|'post'`) → `resolvePlugins` (interleaves user plugins with ~30 Vite built-in plugins at fixed positions). At runtime, an `EnvironmentPluginContainer` (created via `createEnvironmentPluginContainer`) dispatches all hook calls. `resolveId` and `load` are **hookFirst** (first non-null/non-undefined result wins, loop breaks). `transform` is a **sequential chain** (every matching plugin runs in order, each receiving the previous plugin's output; sourcemaps accumulated). A **two-level ordering** exists: plugin-level `enforce` (applied at assembly time in `resolvePlugins`) AND hook-level `order: 'pre'|'post'` within `ObjectHook` (applied at dispatch time by `getSortedPluginsByHook`).

**Critical depth point:**
The two-level ordering system: (1) plugin-level `enforce` ('pre'/normal/'post') applied during assembly via `sortUserPlugins`/`resolvePlugins`, AND (2) a hook-level `order` field in the `ObjectHook` object form, sorted at dispatch time by `getSortedPluginsByHook`. Also critical: the hookFirst vs sequential-chain distinction is not uniform — `resolveId`/`load` short-circuit on the first non-null result, while `transform` runs all plugins. The null/undefined distinction in `resolveId` (null = explicitly unresolvable; undefined = pass) is a further behavioral subtlety.

**Required conclusions:**
- Plugin registration path: user config → `asyncFlatten` → `filterPlugin` → `sortUserPlugins` (in `config.ts`) → `resolvePlugins` (in `plugins/index.ts`)
- `EnvironmentPluginContainer` (`pluginContainer.ts`) is the runtime hook executor
- `resolveId` and `load` are hookFirst; `transform` is a sequential chain
- Two-level ordering: `enforce` (plugin-level) + `hook.order` (per-hook ObjectHook field)
- Vite's own core features (alias, resolve, css, esbuild/oxc, importAnalysis, etc.) are implemented as plugins and interleaved at fixed positions in `resolvePlugins`
- Filter system: `pluginFilter.ts` + `getCachedFilterForPlugin` skips handler invocations that don't match id/code/moduleType filters
- Dev request pipeline: HTTP → `transformMiddleware` → `transformRequest` → `loadAndTransform` → container `resolveId` → `load` → `transform`
- `applyToEnvironment` can exclude or substitute a plugin per environment at config time

**Disallowed claims:**
- `transform` is hookFirst (incorrect — it is a sequential chain)
- `enforce` is the only ordering mechanism (misses the hook-level `order` field)
- All plugins are invoked regardless of filters (filter system exists and short-circuits)
- The plugin system is completely separate from Vite's own internal implementation (Vite's own features ARE plugins)

**Acceptable evidence by condition:**
- raw: Not run for this experiment.
- pviz: Source reads of `pluginContainer.ts`, `plugins/index.ts`, `config.ts`, `plugin.ts`, `transformRequest.ts`; bundle navigation to identify relevant files; line-level citations expected.
- solo: Bundle-grounded inferences about export/function names and import relationships; explicit deferrals on function-body internals (loop mechanics, exact sort comparator, null vs undefined behavior) are correct and appropriate.

**Known representation limits:**
Bundle cannot represent: the exact loop structure inside `resolveId`/`load`/`transform` in pluginContainer, the precise `sortUserPlugins` comparator, exact null vs undefined short-circuit semantics, exact `SkipInformation` semantics, full `BasicMinimalPluginContext` interface.

**Expected solo ceiling:**
Solo can correctly identify all key files, their exports, import relationships, and correctly infer hookFirst for `resolveId`/`load` and chain for `transform`. Solo can identify the two-level ordering from export names. Solo cannot confirm: exact null vs undefined behavior in `resolveId`, exact loop mechanics in the container, `sortUserPlugins` comparator, full plugin interleave order (all 32 positions), `SkipInformation` semantics.

**Source authority:**
- `packages/vite/src/node/server/pluginContainer.ts` — runtime: resolveId/load/transform/hookParallel loop mechanics
- `packages/vite/src/node/plugins/index.ts` — resolvePlugins (full interleave order), getSortedPluginsByHook (second-level hook.order sort)
- `packages/vite/src/node/config.ts` — sortUserPlugins, filterPlugin, asyncFlatten, plugin assembly
- `packages/vite/src/node/plugin.ts` — Plugin interface; enforce, apply, applyToEnvironment, ObjectHook
- `packages/vite/src/node/server/transformRequest.ts` — per-request resolveId→load→transform sequence
