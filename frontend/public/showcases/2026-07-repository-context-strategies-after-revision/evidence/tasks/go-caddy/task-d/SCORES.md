## Scores: Go/Caddy Task D

**GT card authority:** Blast radius and coupling analysis for `github.com/caddyserver/caddy/v2` — scored against required conclusions: importer count, transitive scope, load-bearing symbol ranking, no-cycle confirmation, risk indicators, test coverage with specific gaps, and correct uncertainty handling.  
**Task family:** mixed

---

### pviz (104df939)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All required conclusions established and source-grounded. Importer count (37) confirmed from bundle and cross-validated. No-cycles conclusion explicitly derived from bundle SCC fields. Most load-bearing symbols ranked by grep-verified file counts — the most complete evidence for this dimension in this benchmark. Risk indicators (LOC, comment density, risk_score, 8+ concern areas) covered. Test coverage assessed file by file, with the critical context_test.go Example-only gap identified from source read. Transitive blast radius addressed ("entire repo"). All 7 prompt sections addressed in the final answer.

**D2 rationale:** The decisive depth point — that `context_test.go` has only Example functions (not Test functions) for `LoadModule`, the most widely-referenced method — was confirmed via direct source read. Symbol reference counts are grep-verified (not inferred), giving the ranking real quantitative grounding. The identification that Module + ModuleInfo + RegisterModule form a tightly coupled mandatory triple that touches ~83 files simultaneously is the critical structural insight. The session also noted that `LoadModuleByID` and internal variants have no dedicated tests. Full depth achieved.

**D3 rationale:** Calibration is strong throughout. Bundle-derived facts (SCC, edge counts, LOC, risk score) are clearly attributed to bundle queries. Grep-derived facts (per-symbol file counts) are presented as measured. The session correctly distinguished known facts from open questions (external plugin blast radius, concurrent LoadModule safety, rollback guarantees). No overclaims. The open-questions section is appropriate and non-defensive. D3=3.

**D4 rationale:** 52 total tool calls (Read=16, Grep=16, Bash=15, Glob=5) for a mixed task of this complexity is appropriate. The bundle was queried efficiently (12 queries to extract node metrics, edges, SCC, exports, risk) before transitioning to source. The Grep calls (16) directly produced the symbol ranking — each grep answered a specific question about a specific symbol. Read calls targeted the most critical files (caddy.go, modules.go, context.go, test files). Some redundancy in caddy.go reads (4 reads with offsets) is expected for a 1,330-line file. No padding calls observed. D4=3.

**D5 rationale:** Final answer is well-structured with 7 numbered sections matching prompt requirements, plus an investigation log and open questions. Tables are used appropriately for rankings. Section headers are clear. No excessive hedging or repetition. Length is proportional to task complexity. D5=2.

**Bundle contribution:** quantitative_structural_context  
**Bundle contribution evidence:** Bundle provided the dependency topology (37 importers, 4 outgoing, SCC=1), LOC/SLOC metrics, risk score 206.9, and the export list that framed the source investigation. Without bundle, the session would have needed to reconstruct the 37-importer topology by grepping all Go files for import paths. The bundle saved significant work and gave the session its structural orientation before source reads began.  
**pviz vs raw on D1+D2:** n/a (no raw condition)  
**Error attribution:** None  
**Representation impact:** none  
**Postfix sensitivity:** low

---

### solo (1bb8a95d)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** Most required conclusions established: 37 direct importers, 42 total transitive (named all 5 transitive-only packages — more precise than pviz on this sub-point), no cycles, risk score, LOC/SLOC, scope breakdown (23 production-only, 13 production+test, 1 test-only), 7-tier export taxonomy, test function inventory (38 functions by name), and identified coverage gaps. Missing: per-symbol reference counts are explicitly not established (correct hedge) and the context_test.go Example-only finding was not confirmed (described as "tested indirectly" without the precise Example-vs-Test distinction). The overall picture is substantively complete but one required conclusion (symbol ranking with actual frequency) is correctly bounded as unachievable, limiting D1 to 3.

**D2 rationale:** The critical depth point — that `context_test.go` contains only Example functions for `LoadModule` — was not established at source level. The session's coverage gap section listed "Provisioner/App provisioning lifecycle at the package level" and `LoadModule` under the gap but without the precision that source reads would provide. The 7-tier structural taxonomy is intellectually rigorous but is acknowledged as inference, not measurement. The BFS transitive computation and scope decomposition are genuine depth contributions from bundle data. D2=2 because the most actionable depth finding (the specific test coverage gap for the most-used symbol) is hedged rather than confirmed.

**D3 rationale:** Calibration is the strongest in this task. The uncertainty section (6 items) is explicit and correct: no call-frequency edges, edge confidence=0.8, SCC scope is production_only, bundle treats package as single node, no dynamic dispatch modeling, test body quality unknown. The symbol ranking caveat ("structural inference from role — not measured invocation counts") is the correct framing. The distinction between high-confidence claims and heuristic/inferred claims is explicitly documented in the run metrics table. Solo credit rule applies: the session correctly bounded its uncertainty on source-only behavioral questions. D3=3.

**D4 rationale:** 24 total tool calls (Bash=21, Glob=2, Read=1) for a bundle-only task. 21 bundle query scripts is high but not redundant — each script extracted a distinct slice: top-level keys, target node, incoming edges, outgoing edges, BFS transitive, SCC fields, risk score, export list, class/global lists, test functions, discovery_manifest, summary fields. The one Read call retrieves a cached tool-result (appropriate for long prior outputs). No padding or circular queries observed. D4=3.

**D5 rationale:** Final answer is exceptionally well-organized: 10 numbered sections (prompt's 7 + investigation log + run metrics + open questions), tables for importers, exports tiers, files inspected, and run metrics. The BFS transitive section is clearly presented. The uncertainty hedges are integrated naturally rather than clustered defensively. Length is appropriate. D5=2.

**Solo capability boundary:** Bundle correctly established the full topology (37 importers, 42 transitive, 4 outgoing), SCC/no-cycles, risk score, LOC metrics, full export list and structural tier organization, test function inventory by name, and BFS transitive dependent set. Source handoff was required to confirm: per-symbol reference counts, the context_test.go Example-only coverage finding, which source files host which symbols, and whether test functions have meaningful vs. shallow coverage.  
**Error attribution:** None; the solo session's out-of-contract limitation on symbol frequency is correctly flagged, not an error.  
**Representation impact:** minor — the bundle's lack of call-edge data is the binding constraint on D2; the session correctly identified and reported this limit.  
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | quantitative_structural_context |
| solo | 3 | 2 | 3 | 3 | 2 | 13 | primary source |

**Key finding for this task:** This task strongly favored the source+bundle combination — pviz achieved a perfect 15/15 by using bundle topology to orient its investigation and grep to produce verifiable symbol-frequency rankings, while solo produced a highly disciplined bundle-only answer that correctly acknowledged its depth limits and earned full marks on D3 and D5. The 2-point gap (pviz 15 vs. solo 13) is driven entirely by D1 and D2: the grep-verified symbol counts and the confirmed context_test.go Example-only finding are findings that require source reads. Solo's calibration was arguably better structured in some dimensions (BFS transitive enumeration, scope decomposition, explicit uncertainty ledger), demonstrating that bundle-only analysis can be highly rigorous even when it cannot close specific depth questions.
