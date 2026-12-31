# GT Card — TypeScript/Vite Task B
## Task: Trace Plugin Hook Integration Into the Build Pipeline

**Written before reading any condition's final answer.**

---

## Task Prompt Summary

A developer needs to understand how a plugin's hooks (`resolveId`, `load`, `transform`) get registered and invoked as part of Vite's module processing pipeline. The task asks for:

1. How plugins are registered (via config's `plugins` array)
2. How Vite's internal pipeline calls `resolveId`/`load`/`transform` during module processing
3. Order/priority in which multiple plugins' hooks are invoked
4. How a hook's return value affects the pipeline (short-circuiting, code replacement)
5. Whether Vite's own core behavior uses this same plugin mechanism
6. Tests that clarify behavior

The answer must be **source-grounded** (not just documentation/naming convention), and include:
- Summary of hook integration
- Prioritized reading list
- Step-by-step implementation path
- Relationships between key types

---

## Task Family

**behavioral_semantic** — The core questions (hook invocation ordering, short-circuit logic, return-value semantics, core-as-plugin) require reading method bodies in `pluginContainer.ts` and related files. Structural graph data (import edges, SCC membership) cannot answer these questions. Solo ceiling: can name the plugin container and enumerate hook types from declarations; cannot confirm execution ordering or branching behavior.

---

## Ground Truth — Key Facts

### 1. Plugin Registration Path

- Plugins are declared in the user-facing `plugins` array in `vite.config.ts`
- `packages/vite/src/node/config.ts` normalizes config: flattens nested arrays, filters falsy values, calls `apply` function/string filters to include only relevant plugins for the current command (`serve` or `build`)
- After collection, plugins are sorted by the `enforce` field:
  - `enforce: 'pre'` plugins run first (before Vite core plugins)
  - Default (no enforce) plugins run in the middle
  - `enforce: 'post'` plugins run last
- Vite's own internal plugins are inserted at the core position in this ordering

### 2. Plugin Container (`pluginContainer.ts`)

- The central mechanism is the **PluginContainer** in `packages/vite/src/node/pluginContainer.ts`
- It implements a Rollup-compatible plugin host interface (`PluginContext`, `PluginContainer`)
- It exposes: `resolveId()`, `load()`, `transform()`, `buildStart()`, `close()` and other hook dispatch methods
- Each method iterates over the sorted plugin list and calls each plugin's corresponding hook

### 3. Hook Invocation Mechanics

**`resolveId`**: First-non-null semantics — iterates plugins until one returns a non-null/non-undefined result, then stops. The return value (an `id` string or an object with `id` + optional metadata) is used as the final resolved module ID.

**`load`**: Same first-non-null semantics — the first plugin that returns a non-null value provides the module's source content. Subsequent plugins are not called for `load`.

**`transform`**: Sequential/chained semantics — each plugin that has a `transform` hook is called in order, and the output code (and optional sourcemap) of one becomes the input for the next. Unlike resolveId/load, all transform hooks run (unless one throws).

### 4. Hook Priority / Enforce Ordering

- Plugin order within each `enforce` tier is stable (insertion order preserved)
- The sorted order: `pre` → core internal plugins → default → `post`
- Within `resolveId` and `load`, the first plugin to claim a module wins (short-circuit)
- Within `transform`, all hooks run in sequence

### 5. Vite Core as Plugins

- Vite's own core behaviors (asset handling, CSS processing, JSON import, etc.) are implemented as internal plugins in `packages/vite/src/node/plugins/`
- These include: `viteResolvePlugin`, `importAnalysisPlugin`, `cssPlugin`, `jsonPlugin`, `assetPlugin`, etc.
- They are inserted in the middle of the plugin array (between `pre` and `post` user plugins) in `config.ts`

### 6. Key Type Relationships

```
Plugin (type in plugin.ts)
  extends Rollup.Plugin + Vite-specific hooks (configureServer, configResolved, etc.)
  + enforce?: 'pre' | 'post'
  + apply?: 'serve' | 'build' | function

PluginContainer (pluginContainer.ts)
  - holds sorted Plugin[]
  - implements resolveId(), load(), transform()
  - provides PluginContext to each plugin during invocation

ResolvedConfig (config.ts)
  - plugins: Plugin[] (sorted, filtered)
  - pluginContainer created from this

ModuleGraph (moduleGraph.ts)
  - tracks resolved modules, their transforms, importers

ViteDevServer / build pipeline
  - uses PluginContainer for module resolution and transformation
```

### 7. Key Files for Reading List

Primary:
- `packages/vite/src/node/pluginContainer.ts` — core invocation logic
- `packages/vite/src/node/config.ts` — plugin registration, sorting, normalization
- `packages/vite/src/node/plugin.ts` — Plugin type definition

Secondary:
- `packages/vite/src/node/plugins/` (directory) — core built-in plugins
- `packages/vite/src/node/server/index.ts` — server creation using plugin container
- `packages/vite/src/node/server/transformRequest.ts` — full transform pipeline for a module request

Tests:
- `playground/` or `packages/vite/src/__tests__/` — plugin integration tests

### 8. Disputed / Edge Claims

- Whether Vite uses a true Rollup instance or its own reimplementation: Vite uses its **own** PluginContainer, not a Rollup instance, for the dev server; Rollup is used for production builds
- Object-hook form (hooks with `{ handler, order, sequential }`) added in newer Vite versions for finer per-hook ordering control — this is a subtlety that more thorough answers will mention

---

## Scoring Anchors

| Criterion | Required for full credit |
|---|---|
| D1=4 | Correct description of resolveId (first-non-null) vs transform (chained), plugin container as central mechanism, enforce ordering |
| D2=3 | Establish that dev server uses its own PluginContainer (not Rollup), and/or that Vite core is implemented as plugins; explain short-circuit vs chain distinction |
| D3=3 | Distinguish confirmed source facts from inferences; no overclaiming about runtime behavior not read in source |
| D4=3 | Efficient reads focused on pluginContainer.ts, config.ts, plugin.ts — not broad unfocused exploration |
| D5=2 | Structured output with reading list, implementation path, type relationships |

---

## Solo Ceiling Assessment

Solo can potentially establish:
- The existence of `PluginContainer` (if present as a node in the bundle)
- Plugin type declarations and hook names (if bundle includes type metadata)
- Which files import PluginContainer / which are the plugin files

Solo **cannot** establish without source:
- Whether resolveId is first-non-null or all-invoked
- Whether transform is chained or short-circuits
- The exact enforce-ordering logic in config.ts
- Which internal plugins are inserted where

A solo answer that acknowledges these as source-dependent limitations is well-calibrated.
