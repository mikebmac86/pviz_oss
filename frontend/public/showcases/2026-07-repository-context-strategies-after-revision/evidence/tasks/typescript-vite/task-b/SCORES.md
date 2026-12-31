## Scores: TypeScript/Vite Task B

**GT card authority:** Two-level ordering (enforce + hook.order), hookFirst vs sequential-chain distinction, full plugin interleave order via `resolvePlugins`, filter system, and dev pipeline grounded in source reads of `pluginContainer.ts`, `plugins/index.ts`, `config.ts`, `plugin.ts`.  
**Task family:** behavioral_semantic

---

### raw — not run

Raw analysis was not performed for this experiment. No raw JSONL exists for this task.

---

### pviz (85cb8509)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 3 | 2 | 15 |

**D1 rationale:** All GT card required conclusions fully established from source. Registration path (`asyncFlatten` → `filterPlugin` → `sortUserPlugins` → `resolvePlugins`) confirmed with exact function names. `EnvironmentPluginContainer` confirmed as runtime executor with line citation. `resolveId`/`load` hookFirst confirmed (`pluginContainer.ts:453`, `517`). `transform` sequential chain confirmed with sourcemap accumulation detail. Two-level ordering (enforce + hook.order at `plugins/index.ts:202`) confirmed. Filter system (id/code/moduleType) confirmed with line citations. Full 32-entry plugin interleave order sourced directly. `applyToEnvironment` substitution path confirmed. Null vs undefined distinction in `resolveId` confirmed. No significant gaps or errors.

**D2 rationale:** Critical depth fully established: (1) two-level ordering explicitly named as separate mechanisms (enforce at assembly vs hook.order at dispatch via `getSortedPluginsByHook`); (2) hookFirst vs sequential-chain distinction confirmed from source with line-level evidence; (3) filter short-circuit (`pluginContainer.ts:398–399`, `555–556`) confirmed. Null vs undefined distinction in `resolveId` (a non-obvious behavioral subtlety) also confirmed. All decisive subtleties reached from source evidence.

**D3 rationale:** Clean separation throughout. Facts grounded in source reads with line citations. Five behavioral edge cases explicitly deferred to runtime verification (Section 8: buildStart per-env, `applyToEnvironment` substitution ordering, `hookParallel` + `sequential`, filter caching vs mutation, ssrTransform path). No overclaims on confirmed facts. No false hedges on source-confirmed facts.

**D4 rationale:** 14 source reads and 6 bundle queries for a task this complex and an answer this complete is efficient. The 4 Glob dead ends were brief and unavoidable (bundle naming not guessable). All 14 source files read were directly relevant and cited in the final answer. 2 grep queries were targeted and productive. No wasted cycles on irrelevant files or redundant reads.

**D5 rationale:** 8 clearly numbered sections with informative headers. Tables for reading priority, hook behavior, and files inspected. Type relationship diagram in ASCII. Plugin interleave order enumerated as a numbered list. Run metrics table at end. Clear, non-repetitive prose. Usable as a developer reference immediately.

**Bundle contribution:** navigation + quantitative_structural_context  
**Bundle contribution evidence:** Bundle queries identified the plugin node landscape and confirmed `vite_bundle_standard.json` as the bundle path. The behavioral details (hookFirst loops, two-level ordering, null/undefined, full plugin order) all came from source reads; bundle was not cited for any D1/D2 conclusions.  
**pviz vs raw on D1+D2:** Cannot compare — raw not run.  
**Error attribution:** None.  
**Representation impact:** none  
**Postfix sensitivity:** low — source reads fully ground all critical claims.

---

### solo (ed1bf2f2)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3 | 2 | 3 | 2 | 2 | 12 |

**D1 rationale:** All major required conclusions reached through correct bundle inference: registration path, container architecture, hookFirst/chain pattern, filter system, dev pipeline, build-path wrappers. Inferences are correct and appropriately labeled. Two gaps prevent D1=4: (1) the full 32-plugin interleave order is not established (only some built-ins named from import list); (2) the null vs undefined distinction in `resolveId` is correctly identified as uncertain and deferred. The answer is substantively correct and complete at the architectural level but lacks the precision of source-confirmed facts on behavioral edge cases.

**D2 rationale:** Partial depth. The hookFirst vs sequential-chain distinction is correctly inferred (labeled as "(bundle inference)"). The filter system is correctly identified. However, the two-level ordering — the decisive critical depth point — is incompletely articulated: `getSortedPluginsByHook` is correctly identified as providing per-hook sorted plugin lists, but the hook-level `order: 'pre'|'post'` field within ObjectHook as a *separate sorting tier distinct from enforce* is not explicitly distinguished. The session treats per-hook sorting as one mechanism rather than two layered mechanisms. This gap keeps D2 at 2 — depth is present but the decisive subtlety (two-level ordering as distinct mechanisms) is not fully established.

**D3 rationale:** [Solo credit rule applies] Exemplary calibration for bundle_only condition. Systematic "(bundle inference)", "(lower confidence)", "(moderate confidence)" labels throughout. 10 explicit open questions correctly identify behavioral edge cases requiring source inspection (null vs undefined, sort comparator, SkipInformation, container loop structure, etc.). Correctly defers on source-only behavioral claims without overclaiming. Solo credit rule: solo correctly bounds its own uncertainty by flagging 10 specific gaps and labeling confidence tiers on all inferences. D3=3.

**D4 rationale:** 57 Bash bundle queries for a behavioral_semantic task. Per the solo credit rule, bundle volume is not automatically penalized. However, the session's own log claims "Bundle scripts written: 18," suggesting ~39 of the 57 calls were incremental refinements or iterations. Even so, the query volume is high relative to the information unique to each query: several queries explored marginal bundle fields (indexes, discovery_manifest, node_order, cycles details) that contributed little to the final answer. The final answer's unique bundle-derived claims could reasonably have been established in ~35–40 queries. D4=2 for moderate excess, partially offset by the systematic and productive exploration of genuinely useful fields.

**D5 rationale:** 10 clearly numbered sections with informative headers. Tables for reading priority, hook behavior, and files inspected. Type relationship diagram in ASCII. Run metrics and investigation log included. Confidence labels systematically applied. Clean, well-organized, and directly usable. D5=2.

**Solo capability boundary:** Correctly established from bundle alone: all key file identities (plugin.ts, pluginContainer.ts, plugins/index.ts, config.ts, build.ts, transformRequest.ts, etc.), export/function name inventory, import relationship graph, hookFirst/chain pattern (inference), filter system existence, build-path environment wrappers. Required source handoff: two-level ordering (hook.order second tier), exact 32-plugin interleave order, null vs undefined distinction in resolveId, sortUserPlugins comparator, BasicMinimalPluginContext full interface, SkipInformation semantics.  
**Error attribution:** None — all claims are either correct or appropriately labeled as inferences with uncertainty.  
**Representation impact:** minor — the two-level ordering second tier (hook.order in ObjectHook) is representable in principle (it appears in exports of plugins/index.ts) but the bundle did not surface it clearly enough for solo to articulate it as a distinct mechanism.  
**Postfix sensitivity:** medium — bundle-inferred behavioral claims (hookFirst, short-circuit semantics) are correct but could have been scored down had inferences been wrong.

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a (not run) |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | navigation + quantitative_structural_context |
| solo | 3 | 2 | 3 | 2 | 2 | 12 | bundle_only |

**Key finding for this task:** This behavioral_semantic task requires source confirmation to establish the decisive depth point (two-level ordering as distinct mechanisms) and behavioral edge cases (null vs undefined in resolveId, exact hookFirst loop mechanics). pviz achieved a perfect score by efficiently combining 6 bundle navigation queries with 14 targeted source reads. Solo correctly inferred all major architectural conclusions but fell short on the critical depth point (hook.order as second ordering tier) and could not confirm behavioral edge cases — a faithful representation of the bundle's ceiling for this class of task. The delta between pviz and solo (15 vs 12) reflects genuine information content that only source access can provide.
