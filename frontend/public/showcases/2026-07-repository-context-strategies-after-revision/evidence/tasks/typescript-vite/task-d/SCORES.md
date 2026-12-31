## Scores: TypeScript/Vite Task D

**GT card authority:** Blast radius / coupling analysis for `packages/vite/src/node/config.ts`; scored against required conclusions (53 importers, 84-node SCC, 18 mutual edges, resolveConfig as load-bearing function, ResolvedConfig as most-used type, shallow resolveConfig unit coverage, structural risk indicators, cycle runtime-safety mechanism).  
**Task family:** structural_native

---

### raw — not performed

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| n/a | n/a | n/a | n/a | n/a | n/a |

Raw analysis was not run for this experiment.

---

### pviz (d825f7ed)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 3 | 2 | 15 |

**D1 rationale:** All eight required conclusions established with full specificity. Confirmed 53 importers, 84-SCC, 18 bidirectional edges (precisely listed), resolveConfig as ~820-line load-bearing function called by server/build/preview/CLI, ResolvedConfig as most-used type (~42 files, 192 mentions by grep), resolveConfig's shallow unit test coverage (4 direct tests, all build-mode), all structural risk indicators, and the cycle runtime-safety mechanism. Export ranking grounded in actual grep counts (ResolvedConfig=192, UserConfig=74, resolveConfig=69, defineConfig=43, InlineConfig=41). No required conclusion missing.

**D2 rationale:** Critical depth established on two fronts: (1) the `SYMBOL_RESOLVED_CONFIG` module-scope footgun — a unique-symbol brand that silently breaks `isResolvedConfig` across module copies, making file-split refactors non-obvious to fail — found by source read of the actual implementation; (2) the distinction between the cycle being runtime-safe today (type-only/deferred patterns) vs. a refactoring risk that triggers TDZ errors on any module-scope value extraction. Also found worker plugin recursion as an untested path. These insights require source access and are the decisive depth additions over solo.

**D3 rationale:** Every quantitative claim tied to specific bundle query or source line number. All five "Uncertainties" correctly flagged as requiring runtime verification (TDZ from SCC, configResolved hook ordering, worker plugin recursion, `isResolvedConfig` cross-copy failure, backward-compat shim precedence). No overclaims. No excessive hedging. Exemplary calibration.

**D4 rationale:** 18 bundle queries retrieved the quantitative skeleton efficiently (node metadata, edges, SCC, hotspots, risk ranking in 9 targeted scripts). Grep=32 is high but justified: per-export usage counts across all source files for 10+ exports is the right tool choice and drives the export ranking table directly. Read=23 files is appropriate — config.ts itself required sectional reads (types, resolveConfig body, bottom half), and key dependents/tests were read selectively. Write=2 (Node.js extraction scripts) is normal for pviz bundle interaction. No visible waste; every tool call drove a final-answer claim.

**D5 rationale:** 10-section answer with clear tables, specific metrics, and calibrated uncertainty. The "Investigation Log" and "Run Metrics" sections are useful audit trail without bloating the substantive answer. No repetition between sections. Well-structured for a refactoring engineer to use directly.

**Bundle contribution:** source_bundle_self_audit  
**Bundle contribution evidence:** Bundle provided 53-importer list, 84-SCC membership, 18 mutual edge list, risk score 360.6, LOC/SLOC/comment_pct, export/function inventory, and top-hotspot rankings in ~9 targeted queries — this would have required 20+ greps from source alone. Bundle enabled the session to immediately prioritize which source files deserved reads (server/index.ts, build.ts, plugin.ts as top dependents) rather than discovering them through exploration.  
**pviz vs raw on D1+D2:** n/a (raw not performed)  
**Error attribution:** None  
**Representation impact:** none  
**Postfix sensitivity:** low

---

### solo (c6e2c88e)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3 | 2 | 3 | 3 | 2 | 13 |

**D1 rationale:** Six of eight required conclusions established correctly. Strong: 53 importers, 84-SCC, 18 mutual edges (full list), structural risk indicators, top-10 dependents ranked by downstream importer counts, export list (9 callable + 24 types), 14 test files identified. Partial: export usage ranking is architecturally inferred (High/Medium/Low confidence labels, no grep counts) — correct direction but unquantified. Missing: (a) the specific shallow nature of resolveConfig unit coverage (4 direct tests vs. large mergeConfig suite) — solo inferred config.spec.ts likely covers `resolveConfig` broadly, which is incomplete; (b) cycle mechanism (type-only vs. value) correctly flagged as unknown. These gaps are appropriate for bundle_only but remain gaps against the GT card.

**D2 rationale:** Did not reach either critical depth point. The `SYMBOL_RESOLVED_CONFIG` module-scope footgun is invisible from bundle metadata. The confirmation that cycles are runtime-safe via type-only/deferred patterns (and the specific conditions under which this breaks) requires source inspection — solo correctly flagged "cannot confirm" but could not establish it. The resolveConfig coverage gap (4 tests vs. the impression given by 1,675 LOC) was not identified; solo's inference that the large file implies broad coverage is the opposite of the critical depth finding. D2=2 reflects approach but not establishment.

**D3 rationale:** Solo credit rule applied. Explicit three-tier confidence labeling on all export ranking claims (High/Medium/Low). Six "Uncertainties Requiring Runtime or Source Verification" correctly enumerated. "Open Questions Requiring Source Verification" section explicit and accurate. No overclaims: every bundle-only conclusion correctly bounded. The one soft error — implying config.spec.ts likely covers resolveConfig broadly based on LOC — is minor and appropriately hedged. D3=3 for exemplary solo calibration.

**D4 rationale:** 34 PowerShell bundle queries for a structural_native task with a rich bundle is well-calibrated. Queries covered: node metadata, 53 incoming edges, 31 outgoing edges, SCC data, mutual-edge identification, risk rankings, hotspot context, test file inventory, all importer node details for ranking. No redundant queries visible. Glob=2 for bundle file location. Total cost $0.88 vs. pviz $3.00 reflects efficient pure-bundle approach.

**D5 rationale:** 8-section answer with consistent table formatting, explicit confidence tiers, comprehensive "Files Inspected" section documenting every bundle section queried and why. "Bundle Queries Summary" with confidence breakdown is a useful meta-section. No excessive hedging beyond what the evidence justifies. Well-organized for communicating what the bundle can and cannot establish.

**Solo capability boundary:** Bundle correctly established all quantitative structural metrics, dependency graph topology, export/type inventory, structural risk indicators, test file roster. Bundle could not establish: per-export grep usage counts, cycle mechanism (type-only vs. value), internal implementation details (SYMBOL footgun, worker recursion, backward-compat shim structure), resolveConfig vs. mergeConfig test coverage split. Solo's identification of its own gaps was accurate and complete — the "Open Questions" section is a reliable handoff document for a source-reading follow-up.  
**Error attribution:** Minor: inferring config.spec.ts likely gives broad resolveConfig coverage based on LOC, when the critical finding is the opposite (sparse direct coverage, heavy mergeConfig focus). Soft inference error, appropriately hedged, not an overclaim.  
**Representation impact:** minor — export usage ranking is inferential; cycle mechanism unknown; test coverage depth unknown. These gaps are correctly flagged but limit completeness.  
**Postfix sensitivity:** medium — the resolveConfig coverage gap finding (D2 critical depth) would significantly change D2 if the bundle captured test-function-level data; current score reflects bundle representation limits, not reasoning failure.

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | source_bundle_self_audit |
| solo | 3 | 2 | 3 | 3 | 2 | 13 | navigation + quantitative_structural_context |

**Key finding for this task:**
This structural_native task played directly to the bundle's strengths — quantitative graph metrics, SCC membership, risk scores, edge lists — and solo correctly extracted ~75–80% of the complete answer from bundle alone. The 2-point gap (D1: 4 vs. 3, D2: 3 vs. 2) reflects what bundle representation genuinely cannot provide: per-export grep counts for usage ranking, cycle edge type (type-only vs. value), and the critical test-coverage finding that resolveConfig has only 4 direct unit tests despite config.spec.ts being large (it primarily tests mergeConfig). The SYMBOL_RESOLVED_CONFIG footgun — the most actionable refactoring risk — is entirely invisible to the bundle. pviz's source reads were well-targeted and decisive; this task demonstrates that for structural_native tasks, solo gets you most of the way, but the highest-severity insights require source verification.
