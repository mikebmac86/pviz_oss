# GT Card — TypeScript / Vite — Task D

**Task:** Blast Radius and Coupling Analysis for `packages/vite/src/node/config.ts`

**Task family:** `mixed` — Structural dependency counts and circular dependency topology are structural-native; questions about which exports are "most load-bearing" require source inspection; test coverage assessment requires reading test files; risk indicators require reading the file itself.

**Ground truth derived from:** source repository at `vite-raw-agent/source/`, task prompt metadata, direct file inspection.

---

## 1. Target File Characteristics

- **File:** `packages/vite/src/node/config.ts`
- **Size:** 2,793 lines
- **Comment lines (approx):** ~544 (~19% comment density — moderate to high)
- **Role:** Central config resolution file — resolves user config, merges environments, orchestrates plugin loading, emits `ResolvedConfig` consumed by dev server, build, HMR, SSR, optimizer, and all plugins.

## 2. Direct Dependents

The task metadata states **53 incoming edges**; source inspection confirms **52 direct importers** within `packages/vite/src/node/` alone (the difference is likely one external importer). Key high-impact direct dependents:

**Core subsystems (each is a major subsystem entry point):**
- `server/index.ts` — dev server
- `build.ts` — build pipeline
- `optimizer/index.ts` — dependency optimizer
- `plugins/index.ts` — plugin orchestration
- `server/environment.ts` — environment system
- `server/pluginContainer.ts` — plugin container
- `preview.ts` — preview server
- `index.ts` — public API barrel

**Plugins (all depend on `ResolvedConfig`):**
- `plugins/resolve.ts`, `plugins/css.ts`, `plugins/html.ts`, `plugins/importAnalysis.ts`, `plugins/importAnalysisBuild.ts`, `plugins/asset.ts`, `plugins/define.ts`, `plugins/esbuild.ts`, `plugins/worker.ts`, `plugins/clientInjections.ts`, `plugins/importMetaGlob.ts`, `plugins/dynamicImportVars.ts`, `plugins/oxc.ts`, `plugins/reporter.ts`, `plugins/workerImportMetaUrl.ts`, `plugins/assetImportMetaUrl.ts`, `plugins/esbuildBannerFooterCompatPlugin.ts`

**Test files directly importing config.ts:**
- `__tests__/config.spec.ts`
- `__tests__/environment.spec.ts`
- `__tests__/external.spec.ts`
- `__tests__/resolve.spec.ts`
- `__tests__/plugins/` (7 plugin test files)
- `server/__tests__/pluginContainer.spec.ts`

## 3. Most Load-Bearing Exports (ranked by usage breadth)

| Export | Files referencing it | Notes |
|--------|---------------------|-------|
| `ResolvedConfig` | ~43 files | The central resolved configuration type; essentially every consumer depends on this |
| `resolveConfig` | ~16 files | Main resolution function; called at startup |
| `InlineConfig` | ~13 files | Programmatic config entry type |
| `UserConfig` | ~6 files | User-facing config interface |
| `loadConfigFromFile` | ~3 files | File-based config loading |
| `PluginHookUtils` | ~3 files | Plugin hook utilities |
| `ConfigEnv` | ~2 files | Environment context for config functions |
| `defineConfig` | ~2 files | User helper (mostly in user-facing docs/examples) |

`ResolvedConfig` is the most load-bearing export by a wide margin. Breaking its shape would require changes in ~43 files. `resolveConfig` is the most load-bearing function.

## 4. Circular Dependencies

Config.ts is involved in **multiple bilateral cycles** — it imports from modules that also import from it:

| Cycle partner | Config imports from them | They import from config |
|--------------|------------------------|------------------------|
| `build.ts` | `resolveBuildEnvironmentOptions`, `builderOptionsDefaults`, type imports | `ResolvedConfig`, `InlineConfig`, `resolveConfig` |
| `server/index.ts` | `resolveServerOptions`, `serverConfigDefaults`, `ResolvedServerOptions` | `ResolvedConfig`, `resolveConfig`, `InlineConfig` |
| `env.ts` | (env utilities) | imports config types |
| `plugins/index.ts` | plugin resolution | config types |
| `optimizer/index.ts` | optimizer integration | config types |
| `baseEnvironment.ts` | environment base classes | config types |
| `idResolver.ts` | ID resolution | config types |
| `plugin.ts` | plugin interfaces | config types |
| `preview.ts` | preview server resolution | config types |
| `utils.ts` | utility functions | config types |

These cycles are architectural — Node.js/TypeScript handles them at runtime through module caching, but they mean that config.ts cannot be safely split or moved without breaking many import graphs. TypeScript `type`-only imports in cycles are benign at runtime but complicate tree-shaking and bundler analysis.

## 5. Structural Risk Indicators

- **File size:** 2,793 lines — very large; high cognitive overhead for modifications
- **Comment density:** ~19% — moderate documentation within the file
- **Dependency count:** 53 incoming edges (per task metadata), 32 local import targets in config.ts itself — bi-directional coupling across the entire node layer
- **Cycle count:** At least 10 confirmed bilateral cycles with peer files
- **Export surface:** 39 export statements covering types, interfaces, functions — large API surface
- **Centrality:** config.ts is an architectural hub; it sits at the intersection of all subsystems

These indicators collectively signal **high refactoring risk**: any signature change propagates to ~43 files minimum; cycles make incremental extraction difficult; test coverage must span the full subsystem surface.

## 6. Test Coverage Assessment

**Primary config test:** `__tests__/config.spec.ts` — 1,675 lines, ~67 test/describe blocks.
- Tests `mergeConfig`, `resolveConfig`, `loadConfigFromFile`, and config-specific behaviors (HMR/WS sync, rollup/rolldown options, environment merging).
- Covers `resolveConfig` directly (the most critical function).

**Secondary coverage via subsystem tests:**
- `__tests__/environment.spec.ts` — tests environment resolution
- `__tests__/resolve.spec.ts` — tests resolver behavior (uses `resolveConfig` indirectly)
- `__tests__/external.spec.ts` — tests external dependency handling
- 7 plugin spec files that import and use resolved config

**Gap:** `ResolvedConfig` as a type is used in 43 files but most are tested through integration/e2e tests (playground), not unit tests. Unit tests primarily cover config resolution functions and merge behavior, not the full behavioral surface of all consuming plugins.

## 7. Key Uncertainties

- Transitive blast radius (files importing from `build.ts`, `server/index.ts`, etc.) is very large and not fully enumerable without tracing the full DAG.
- Some apparent cycles may use type-only imports (`import type`), which are erased at compile time and not true runtime cycles — the distinction matters for runtime safety assessment.
- Test coverage adequacy is hard to assess without running the test suite and checking coverage percentages for specific code paths.

---

## Scoring Anchors

| Criterion | Minimum for credit |
|-----------|-------------------|
| Direct dependent count | ~50–53 files; both core subsystems and plugins must be named |
| Most load-bearing export | `ResolvedConfig` must be identified as #1; `resolveConfig` as most critical function |
| Cycles | Bilateral cycles with build.ts and server/index.ts at minimum |
| Risk indicators | File size (2,793 lines), cycle count, and large export surface must all appear |
| Test coverage | config.spec.ts primary; must note `resolveConfig` is tested; must note gap in behavioral coverage of consuming plugins |
| Calibration | Must note that transitive blast radius is large but not fully enumerable from source alone |
