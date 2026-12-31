## Assessment: TypeScript/Vite Task D

**Task:** Blast Radius and Coupling Analysis for `packages/vite/src/node/config.ts`

---

### raw — not performed

Raw analysis was not run for this experiment. No raw condition data exists.

---

### pviz (d825f7ed)

**Approach:** Hybrid source-plus-bundle investigation. Began with bundle queries via Node.js scripts to extract quantitative skeleton (node metadata, edges, SCC, hotspot rankings, risk score, export list), then read source files directly to verify cycle mechanism, export usage, test coverage structure, and implementation details. Used Grep for per-export usage counts across source tree.

**Tool counts:** Read=23, Grep=32, Bash=34, PowerShell=3, Write=2, Glob=0  
**Source files read:** `config.ts` (full, in sections), `__tests__/config.spec.ts`, `build.ts`, `plugin.ts`, `__tests__/external.spec.ts`, `vitest.config.ts`, plus memory/MEMORY.md (non-task file, harness artifact)  
**Bundle queries:** 18 (via Bash/node scripts querying `vite_bundle_standard.json` for node metadata, exports, functions, SCC, edges in/out, mutual edges, hotspots, change_risk, cycles)  
**Evidence mode:** source_plus_bundle

**What the session established:**

All eight required conclusions, with high specificity:

1. **53 direct importers** confirmed from bundle; ranked top-10 dependents by downstream importer counts, with specific identification of what each uses from config.ts (server/index.ts→InlineConfig/ResolvedConfig/resolveConfig, build.ts→ResolvedConfig/resolveConfig, plugin.ts→ConfigEnv/EnvironmentOptions).

2. **84-node SCC** confirmed. Named anchor `baseEnvironment.ts`. Identified all 18 direct bidirectional edges precisely.

3. **resolveConfig** confirmed as ~820 lines (L1395–2215); called by server, build, preview, CLI; most tested function in config.spec.ts but only 4 direct unit tests all using `command: 'build'`.

4. **ResolvedConfig** confirmed as most-used type: ~42 files, 192 total mentions (grep count).

5. **Export ranking** by grep: ResolvedConfig (192 mentions, ~42 files) → UserConfig (74 mentions) → resolveConfig (69 mentions) → defineConfig (43 mentions) → InlineConfig (41 mentions). Well-grounded.

6. **Cycle mechanism** verified from source: cross-imports are type-only or deferred function calls — load-order-safe at runtime today. Key footgun: `SYMBOL_RESOLVED_CONFIG` defined at module scope, making module-split refactors silently break `isResolvedConfig` checks.

7. **Test coverage** assessed from source read: config.spec.ts (1,519 SLOC) is primarily `mergeConfig` tests (lines 19–891); only 4 direct resolveConfig tests (lines 984–1057), all build-mode; serve-mode paths not unit-tested. Worker plugin recursion not unit-tested.

8. **Structural risk indicators** all established: 2,793 LOC, backward-compat shims (ssr→environments.ssr, rollupOptions↔rolldownOptions), 19.5% comment density (mostly JSDoc, not inline logic), internal functions not safely extractable.

**What the session missed or could not establish:**
- Minor: Write=2 (Node.js script files written for bundle queries) is slightly unusual but not anomalous for pviz
- Vitest.config.ts was read (confirms `isolate: false`), which is relevant context but minor
- No gaps in required conclusions

**Confidence calibration:**
Excellent. Every quantitative claim tied to specific bundle query output or source line numbers. "Requires runtime verification" flags applied appropriately for TDZ risk, configResolved hook ordering, worker plugin recursion, and `ssr.*` merge precedence. No overclaims detected. Explicit uncertainty statements: 5 (items 1–5 of "Uncertainties" section).

**Bundle contribution (pviz):** source_bundle_self_audit  
The bundle provided the quantitative backbone (53 importers, 84-SCC, 18 bidirectional edges, risk score 360.6, LOC/SLOC/comment_pct, export/function counts) that would have required dozens of grep calls to assemble from source alone. Bundle queries retrieved risk ranking, SCC membership, and edge lists in 9 calls, directly enabling the session to prioritize which source files to read. This freed Grep budget for the high-value per-export usage counts. Clear navigation + quantitative_structural_context contribution.

**Anomalies:**
- `memory/MEMORY.md` read (harness artifact, non-task file): minor, no impact on answer
- Write=2: Node.js extraction scripts, not output documents — not anomalous for pviz bundle interaction

---

### solo (c6e2c88e)

**Approach:** Pure bundle-only investigation. Used 34 PowerShell scripts to query `vite_bundle_standard.json` for all quantitative facts: node metadata, import/export edges, SCC data, hotspot rankings, risk score, mutual-cycle identification, test file inventory. No source files read. Glob=2 (likely for bundle file location).

**Tool counts:** PowerShell=34, Glob=2  
**Source files read:** none  
**Bundle queries:** 34  
**Evidence mode:** bundle_only

**What the session established:**

1. **53 direct importers** confirmed. Top-10 dependents ranked by their own importer counts (utils.ts=77, plugin.ts=40, server/index.ts=29, build.ts=22, server/environment.ts=22, etc.). Rankings are accurate from bundle.

2. **84-node SCC** confirmed. 18 direct mutual-import pairs identified and listed precisely (matching pviz's source-verified list).

3. **Callable function exports (9)** and type exports (24) listed. Used architectural inference + cross-field analysis (which exports appear in other nodes' function/export arrays) for usage ranking: resolveConfig=High, loadConfigFromFile=High, defineConfig=High, sortUserPlugins=Medium, resolveBaseUrl=Medium — appropriately confidence-labeled.

4. **Risk score 360.6** confirmed. Structural indicators from bundle: LOC=2793, SLOC=2043, comment_pct=19.5%, functions=28, importers=53, dependencies=31.

5. **Test coverage** assessed from bundle: 14 test files import config.ts; config.spec.ts (1,675 LOC) identified as primary; hooks.spec.ts (448 LOC) explicitly named as exercising resolveConfig via `resolveConfigWithPlugin`. Correctly flagged that bundle's empty `functions` array for test files makes coverage depth unverifiable.

6. **Explicit uncertainties** flagged correctly: (a) named-import granularity not available in bundle, (b) cycle edges may be type-only vs. value (cannot confirm from bundle), (c) config.spec.ts test depth unknown, (d) module initialization order within SCC, (e) internal globals `configDefaults`/`clientAlias` invisible to bundle.

**What the session missed or could not establish:**
- Per-export usage counts (requires grep): solo correctly identified this gap and labeled rankings as "Medium/High/Low confidence" inference
- Cycle mechanism (type-only vs. value imports): correctly flagged as unverifiable
- SYMBOL_RESOLVED_CONFIG footgun: not found — not visible from bundle
- Worker plugin recursion: not found — not in bundle metadata
- Specific shallow coverage of resolveConfig vs mergeConfig in config.spec.ts: correctly flagged as unverifiable (bundle's functions array is empty for test files); but the specific finding that config.spec.ts tests mergeConfig primarily (not resolveConfig) was not reached
- Backward-compat shim specifics: invisible from bundle

**Confidence calibration:**
Excellent, especially for a solo condition. Systematically separated direct-bundle-data claims (High confidence, ~20), heuristic/cross-field inference (Medium, ~8), and structural inference only (Low, ~4). The three-tier confidence labeling on export rankings is exemplary. The "Open Questions Requiring Source Verification" section and "Uncertainties" section are comprehensive and accurate. Solo credit rule applicable: explicitly deferred on all source-only behavioral claims. No overclaims.

**Bundle contribution (pviz):** n/a for solo section — this is the solo condition  
See cross-condition comparison below.

**Anomalies:**
None observed.

---

### Cross-condition comparison

**Convergence:**
Both pviz and solo reached the same core structural conclusion: config.ts is a maximally coupled file (53 importers, 84-SCC, 18 mutual edges, risk score 360.6, high LOC) that constitutes the highest-risk refactoring target in the codebase. Both identified the same 18 mutual-edge pairs. Both reached the same top-10 dependents (with minor ranking differences due to pviz using downstream "files affected" logic vs. solo using importer-count ranking). Both concluded test coverage is adequate in volume but depth is uncertain.

**Divergence:** pviz went further on three fronts:
1. **Cycle mechanism**: pviz confirmed from source that cycles are type-only/deferred (load-order-safe), and found the `SYMBOL_RESOLVED_CONFIG` module-scope footgun. Solo correctly flagged both as unknowns.
2. **Export usage ranking**: pviz did grep counts (e.g., ResolvedConfig=192 mentions across ~42 files); solo could only infer from architectural position.
3. **Test coverage depth**: pviz confirmed resolveConfig has only 4 direct unit tests (vs. mergeConfig's extensive suite); solo inferred coverage was likely good based on LOC but couldn't confirm.

**Evidence that pviz found source raw missed (or vice versa):**
Raw not performed. pviz vs. solo: pviz read source files that yielded three consequential findings not achievable from bundle:
- `SYMBOL_RESOLVED_CONFIG` at module scope (footgun for module-split refactors)
- Worker plugin recursion as an untested risk
- resolveConfig unit coverage is specifically shallow (4 tests, build-mode only), despite config.spec.ts size

These findings change D1 (completeness) and D2 (critical depth) between the conditions.

**Solo capability boundary for this task:**
Solo correctly established: all quantitative structural metrics, dependency graph topology (importers, SCC, mutual edges), export list, structural risk indicators, 14 test files identified with LOC, and a well-calibrated set of inferences about usage ranking. Solo correctly deferred on: per-export grep counts, cycle mechanism, internal implementation details (backward-compat shims, SYMBOL footgun, worker recursion), and resolveConfig test coverage depth. The bundle_only ceiling for this task is high — solo got roughly 75–80% of the answer — but the remaining 20–25% required source reads and were correctly identified as gaps.

**Condition ranking for this task:**
pviz > solo >> raw (not performed)

pviz produced a more complete and specifically grounded answer: the SYMBOL_RESOLVED_CONFIG footgun, cycle mechanism confirmation, and resolveConfig coverage gap (4 tests vs. large mergeConfig suite) are meaningful additions that a refactoring engineer needs. Solo was efficient and well-calibrated, making it the most cost-effective answer for a structural_native task where the bundle captures the majority of relevant data.
