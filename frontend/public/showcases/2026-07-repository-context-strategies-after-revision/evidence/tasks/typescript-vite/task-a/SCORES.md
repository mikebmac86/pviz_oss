## Scores: TypeScript/Vite Task A

**GT card authority:** Traced end-to-end dev-server module pipeline from source (pviz), confirmed against GT card's required conclusions on hookFirst/all-plugins semantics, four caching layers, soft invalidation, EnvironmentModuleNode fields, and send() header behavior.  
**Task family:** behavioral_semantic

---

### raw — not performed

Raw condition was not run in this experiment. No score assigned.

---

### pviz (eb917bf7)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 3 | 2 | 15 |

**D1 rationale:** All required conclusions are established from source: middleware entry points, three-phase plugin pipeline with correct hookFirst/all-plugins semantics, all four caching layers (in-flight dedup, memory cache, URL lookup, ETag→module map), soft invalidation mechanism (handleModuleSoftInvalidation), EnvironmentModuleNode field structure, DevEnvironment ownership, importAnalysis dual role (transform + graph update), send() header behavior. The step-by-step path, type diagram, and reading list are all source-grounded. One minor gap: mixedModuleGraph.ts backward-compat layer not read, but correctly noted as unmapped. No disallowed claims made. Score: 4/4.

**D2 rationale:** The critical depth point (four caching layers + soft invalidation distinction) is fully established. The session confirmed the timestamp guard protecting cache writes, the distinction between `_unresolvedUrlToModuleMap` (URL lookup cache) vs. `mod.transformResult` (transform result cache) vs. `etagToModuleMap` (HTTP 304 fast-path) vs. `_pendingRequests` (in-flight dedup). The `handleModuleSoftInvalidation` mechanism is described at the implementation level (stores previous result as `invalidationState`, rewrites import timestamps only). The hookFirst vs. chained distinction between resolveId and transform is explicitly confirmed. Score: 3/3.

**D3 rationale:** The session correctly separated source-grounded facts from inferences and explicitly flagged seven specific uncertainties (bundledDev alternate mode, oxcResolvePlugin vs. optimizerResolvePlugin ordering, ssrTransform path, plugin filter evaluation, preTransformRequests warm-up timing). No overclaims. The dead-end on `resolvePlugin` naming was honestly reported. Confidence calibration is precise throughout. Score: 3/3.

**D4 rationale:** 21 Read calls, 21 PowerShell calls (13 bundle queries), 6 Grep, 1 Glob. The Read calls covered the right files — all 11 files in the final answer's reading list were actually read, with multiple partial reads of large files (pluginContainer.ts ×3, resolve.ts ×3, importAnalysis.ts ×3). No wasted exploratory reads that led nowhere (the resolve.ts dead-end on `resolvePlugin` was corrected immediately). Bundle queries guided navigation efficiently. For a behavioral task of this scope (tracing a full HTTP middleware pipeline through 9+ files), 21 source reads is proportionate and well-targeted. Score: 3/3.

**D5 rationale:** The final answer is well-structured with clear numbered sections matching the task prompt's 8 requested items. Tables are used appropriately for reading lists and caching layers. Type relationship diagrams use ASCII box notation effectively. The investigation log is honest and adds value. Length is substantial but proportionate to the task complexity. No significant repetition or disorganization. Score: 2/2.

**Bundle contribution:** navigation + quantitative_structural_context  
**Bundle contribution evidence:** Bundle was used to locate the bundle file, identify key server files, extract function names before reading source, and cross-reference edge relationships. Approximately 13 of 21 Read calls were aimed at the right files on first attempt — suggesting the bundle's edge data accelerated navigation. The bundle's SLOC data was not prominently used in the final answer, but the edge maps guided which files to read in what order.  
**pviz vs raw on D1+D2:** Cannot compare — raw not performed  
**Error attribution:** None material. The incomplete trace of `mixedModuleGraph.ts` is a minor gap, not an error.  
**Representation impact:** none  
**Postfix sensitivity:** low — all key claims are source-grounded with high specificity

---

### solo (fef1e6bf)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3 | 2 | 3 | 2 | 2 | 12 |

**D1 rationale:** The session correctly identified all main pipeline files, their roles, the three-phase structure, DevEnvironment ownership, EnvironmentModuleGraph/Node as primary types, the compat ModuleGraph/ModuleNode facade, the key function names, and test file inventory. However, it could not confirm hookFirst vs. all-plugins semantics for resolveId/transform, could not establish the four distinct caching layers at the implementation level (correctly identifies function names but not what they cache at the data-structure level), and could not describe what importAnalysis does during transform beyond "import rewriting." These gaps are inherent to bundle-only evidence. The answer is substantially correct at the structural identification level but incomplete on behavioral/semantic specifics. Score: 3/4.

**D2 rationale:** The critical depth point requires establishing: (1) four distinct caching layers by mechanism, (2) soft invalidation at the implementation level (not just that the function exists). Solo established: the function names `getCachedTransformResult`, `handleModuleSoftInvalidation`, `cachedTransformMiddleware` exist. It could not establish what they do internally, what data structures they operate on, or when soft vs. hard invalidation triggers. It listed "handleModuleSoftInvalidation" under caching but described it only as "suggests a soft (non-full) cache invalidation path, likely used for HMR updates where the transform result can be partially reused" — correct inference but explicitly labeled as uncertain. The four-layer distinction (pending requests / transform result / URL lookup / ETag map) is not established — the session lists caching mechanisms by function name without mapping to distinct data structures. Score: 2/3.

**D3 rationale (solo credit rule applied):** The session consistently labeled claims with their bundle evidence basis and explicitly catalogued 11 open questions/uncertainties. It correctly flagged that it could not confirm: call order within transformRequest, plugin hook ordering, module graph node creation timing, cache invalidation triggers, TransformResult field structure, HTTP response headers, the doTransform vs. loadAndTransform split, whether oxcPlugin replaces or chains with esbuildPlugin, and the cross-edge circular import. The session did not overclaim on behavioral semantics. One gap: it did not explicitly flag whether `transform` hook is hookFirst or chained (a key semantic it could not know). However, the overall calibration is strong and the solo credit rule applies — the session correctly deferred on source-only behavioral claims. Score: 3/3.

**D4 rationale:** 27 PowerShell calls, 2 Glob, 20 Write (query scripts). The 20-query investigation is thorough for a bundle-only session and covers all relevant files. However, some queries appear redundant (the session ran separate queries for edge structure discovery that could have been batched). The Glob calls were efficient. The Write pattern (writing query scripts then reading results) is the expected solo workflow. For a behavioral task, 20 bundle queries is appropriate but not lean — a few could have been combined. Minor inefficiency but not severe. Score: 2/3.

**D5 rationale:** The final answer is well-organized with 11 numbered sections (exceeds the 8 asked for, adding bundle query log, run metrics). Explicitly labeled as "Bundle-only investigation — source files not available" at the top, which is appropriate transparency. The type diagram and reading list are clearly formatted. The uncertainty section is comprehensive. The extra sections (bundle queries used, investigation log, run metrics) are genuinely informative and not padding. No significant repetition. Score: 2/2.

**Solo capability boundary:** The bundle correctly established: all pipeline file identities and roles, function name inventory, type name hierarchy (EnvironmentModuleGraph/Node vs. compat wrappers), test file inventory with LOC, SCC membership (84-module cycle) as a structural risk signal, and high-level caching function names. What required source: hookFirst vs. all-plugins semantics, four-layer caching data structures, soft invalidation mechanism at implementation level, EnvironmentModuleNode field structure, TransformResult fields, HTTP response headers in send(), trigger conditions for invalidation, and the dual role of importAnalysis (transform + graph update). The boundary is correctly identified in the session's uncertainty section.  
**Error attribution:** No material errors. The SCC claim is accurate and supported. The claim that "all seven core pipeline files belong to the same 84-module SCC" is a correct structural observation. Inferences are consistently labeled as inferences.  
**Representation impact:** minor — the bundle accurately represents file/function structure but cannot expose hook semantics, data structures, or conditional logic, which are exactly the claims solo correctly declined to make  
**Postfix sensitivity:** medium — the key behavioral gaps (hook semantics, caching layer internals) are clearly flagged as uncertain, so postfix won't change D1 or D2 scores, but additional source context could clarify D4 efficiency

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | navigation + quantitative_structural_context |
| solo | 3 | 2 | 3 | 2 | 2 | 12 | bundle_only baseline |

**Key finding for this task:**
Pviz achieved a perfect score (15/15) by using the bundle for efficient navigation and then grounding all claims in source reads — the combination is demonstrably superior to bundle-only for a behavioral task requiring hook semantics, caching layer internals, and field-level type details. Solo performed strongly at the structural identification level (D1=3, D3=3) but could not bridge to the critical depth point (D2=2) because the four-layer caching distinction and soft invalidation mechanism are implementation-level behaviors that bundle function names alone cannot establish. Solo correctly recognized and labeled this capability boundary.
