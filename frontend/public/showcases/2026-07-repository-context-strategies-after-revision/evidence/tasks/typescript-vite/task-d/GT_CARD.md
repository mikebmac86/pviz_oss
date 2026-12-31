## GT Card: TypeScript/Vite Task D

**Task prompt (verbatim or condensed):** Blast Radius and Coupling Analysis for `packages/vite/src/node/config.ts`. Investigate: (1) direct and transitive dependents, (2) most load-bearing exports, (3) circular dependency involvement, (4) structural risk indicators (comment density, file size, dependency count), (5) test coverage for highest-risk areas. Deliver: coupling profile summary, highest-impact dependents, most-used exports ranked, cycles and what they consist of, test coverage assessment, uncertainties requiring runtime verification, and files inspected.

**Task family:** structural_native

**Core mechanism / structural conclusion:**
`config.ts` is the third-highest-risk file in the Vite repository (bundle risk score 360.6) and the highest-risk among core TypeScript files (excluding a test utility). It has 53 direct importers, belongs to an 84-node strongly connected component (the entire production runtime of `packages/vite/src/node`), is the second-largest file at 2,793 LOC / 2,043 SLOC, and exports 33 symbols (9 callable functions, 24 types). `resolveConfig` is the primary load-bearing callable (~820 lines, called by dev server, build, preview, and CLI entry points). `ResolvedConfig` is the most-used type export (~42 referencing files). Eighteen files are in direct bidirectional import relationships with `config.ts`, forming the immediate core of the cycle. The 84-node SCC is load-order-safe at runtime today (most cross-imports are type-only or deferred function calls) but becomes a refactoring footgun: extracting any type or symbol to a new module would require updating all 42 files that reference it and risks introducing module-scope initialization errors. A unique-symbol brand (`SYMBOL_RESOLVED_CONFIG`) is defined at module scope — copies from different module instances fail the `in` guard, an easily missed footgun when splitting the file. Test coverage for `config.ts` centers on `config.spec.ts` (1,519–1,675 SLOC) but is overwhelmingly focused on `mergeConfig`; `resolveConfig` itself has only ~4 direct unit tests, all using `command: 'build'`; serve-mode paths are not unit-tested.

**Critical depth point:**
The decisive subtlety is the combination of (a) the 84-node SCC being runtime-safe today via type-only/deferred patterns, but a refactoring footgun — any module split invalidates the assumption and risks TDZ errors or symbol-brand failures — and (b) the shallow unit coverage of `resolveConfig` itself despite `config.spec.ts` being large (most of it covers `mergeConfig`). A full answer must establish both the SCC safety mechanism and the test coverage gap specifically for `resolveConfig`, not just note that a large test file exists.

**Required conclusions:**
- config.ts has 53 direct importers — very high coupling breadth (3rd or 4th most-imported core TS file)
- It is a member of an 84-node SCC (the largest in the repo), making isolated modification structurally impossible
- 18 direct bidirectional edges exist (files config.ts imports that also import it)
- `resolveConfig` is the primary load-bearing callable (~820 lines; called by server, build, preview, CLI)
- `ResolvedConfig` is the most widely referenced type (~42 files)
- Test coverage is primarily via `config.spec.ts` but is heavily weighted toward `mergeConfig`, not `resolveConfig`
- Multiple structural risk indicators converge: size (2,793 LOC), monolithic `resolveConfig`, backward-compat shims, large SCC membership
- The 84-SCC is load-order-safe at runtime today (type-only/deferred patterns) but becomes a risk on refactoring

**Disallowed claims:**
- That the bundle can confirm which specific named exports each importer uses (it cannot; only file-level edges are recorded)
- That `config.spec.ts` fully covers `resolveConfig` without source verification
- That cycle edges are all type-only safe without reading source
- Specific line-number claims without source reads

**Acceptable evidence by condition:**
- raw: n/a (not performed)
- pviz: bundle for quantitative skeleton (53 importers, SCC size, risk score, export list, LOC); source reads for exact resolveConfig size, cycle mechanism (type-only vs value), test coverage structure, backward-compat shim details, SYMBOL_RESOLVED_CONFIG footgun; Grep for per-export usage counts
- solo: bundle for all quantitative facts; must explicitly flag named-export-level usage ranking and cycle mechanism as unverifiable from bundle alone

**Known representation limits:**
- Bundle records file-level edges only — cannot identify which named exports each importer destructures
- Bundle `functions` field empty for test files (Vitest describe/test blocks not parsed as functions), so test coverage depth is inferred from LOC only
- Bundle cannot distinguish type-only imports from value imports in cycle edges

**Expected solo ceiling:**
Solo can correctly establish: all quantitative metrics (53 importers, 84-SCC, 18 mutual edges, risk score, LOC, export/function counts), the highest-impact dependents ranked by their own importer counts, the export list (callable vs type), structural risk indicators, and the list of test files touching config.ts. Solo cannot establish: which named exports are most used (requires grep), whether cycle edges are type-only or value imports (requires source), the specific shallow coverage of resolveConfig vs mergeConfig in config.spec.ts (requires reading the file), or the SYMBOL_RESOLVED_CONFIG footgun.

**Source authority:**
- `packages/vite/src/node/config.ts` — primary target; resolveConfig lines ~1395–2215, types, exports
- `packages/vite/src/node/__tests__/config.spec.ts` — primary test file; coverage structure
- `packages/vite/src/node/__tests__/plugins/hooks.spec.ts` — resolveConfig integration tests
- Bundle `nodes["packages/vite/src/node/config.ts"]` + `edges` (53 in, 31 out) + `summary.change_risk` + `summary.cycles`
