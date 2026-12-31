## Scores: Python/Textual Task D

**GT card authority:** Blast radius and coupling analysis for `src/textual/app.py` — scored against required conclusions: structural metrics (679/42/SCC=66/212-methods/risk#1), dependents ranked by cascade multiplier, symbol usage ranking (App #1, ComposeResult #2), 66-member SCC with 16 back-edges named and cycle-edge type classified, structural risk indicators, test coverage scope and specific gaps (export_screenshot, _process_messages, deliver_text), and uncertainty handling.  
**Task family:** mixed

---

### pviz (65ca47f8)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All required conclusions established and source-grounded. Structural metrics correct (5,040 LOC, 2,893 SLOC, 25.1%, 679/42, SCC=66, 212 methods, risk #1 at 2212.7). Full dependents list with cascade multiplier logic. Symbol usage ranking established (order correct; absolute counts from grep are underestimates but ranking is sound; method-level inferences correctly labeled). 66-member SCC with all 16 back-edge files named. Structural risk indicators named (god-class, 212 methods, _process_messages, no clean boundary). Test coverage scope (311 files) plus specific coverage gaps by method name (export_screenshot, deliver_screenshot, deliver_text/deliver_binary, _process_messages, _dispatch_action, call_from_thread). Seven prompt sections addressed.

**D2 rationale:** The critical depth point — TYPE_CHECKING vs. runtime import classification for the 16 SCC back-edge files — was confirmed from direct source reads with specific line numbers. pilot.py (L17, top-level runtime import) is correctly distinguished from the TYPE_CHECKING-guarded majority (dom.py, command.py, driver.py, worker.py, compose.py, __init__.py, drivers/*). widget.py's method-body import at L4092 (ScreenStackError — runtime) and screen.py's method-body imports at L343/L2066/L2083 (deferred runtime) are correctly identified. This classification is the most actionable finding for a refactor plan: it tells a developer which cycle edges can be dissolved by import restructuring alone. Full depth achieved.

**D3 rationale:** Calibration is strong. Bundle-derived metrics presented as bundle data; grep-derived symbol counts presented as measured (with appropriate ranges); method-level rankings labeled as structural inferences. Uncertainty section lists 6 explicit items covering runtime risks (pilot.py import order, lazy-load deadlock, thread safety, CSS error recovery) not previously confirmable from bundle or static reads. No overclaims. The one gap — not reconciling the grep vs. bundle count discrepancy (App≈387 by grep vs 663 by bundle) — is a calibration omission but not an overclaim. D3=3.

**D4 rationale:** 51 total tool calls (Read=10, Grep=18, Bash=10, Write=9, Glob=4) for a mixed task of this complexity. Nine bundle queries (via Bash scripts) efficiently extracted: node metrics, edge topology, SCC analysis, symbol usage, App class methods, cycle partners — giving structural orientation before source reads began. Eighteen grep calls produced the symbol ranking and verified import patterns across codebase. Ten source file reads targeted the highest-value verification targets (cycle partners, test files). Write calls (9) are script files — expected overhead in this harness. No padding or circular queries observed. D4=3.

**D5 rationale:** Final answer has 8 numbered sections (7 matching prompt requirements + investigation log), uses tables for rankings and dependency lists, includes a methodology section (investigation log), and a clear summary table. Length is proportional to task complexity. No excessive hedging; uncertainty is confined to a dedicated section. D5=2.

**Bundle contribution:** quantitative_structural_context  
**Bundle contribution evidence:** Bundle provided: dependency topology (679/42), LOC/SLOC/comment metrics, SCC=66 with member list, risk score #1 (2212.7), App class 212-method listing, 9 bundle query scripts that framed the structural picture before source reads began. Without bundle, reconstructing the 679-importer graph by grepping all Python files would require 30–50 additional grep calls. The bundle oriented the investigation; source reads then classified the cycle edges and confirmed the test gaps.  
**pviz vs raw on D1+D2:** n/a (raw not run)  
**Error attribution:** None. Grep-based symbol counts (App≈387 vs. bundle's 663) are an undercounting artifact of directory scope, not a reasoning error — the ranking is correct.  
**Representation impact:** none  
**Postfix sensitivity:** low

---

### solo (c3149e9d)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** Most required conclusions established from bundle. Structural metrics correct and complete (adds `tc_inflation: 0` which pviz omitted). Dependents list correct with cascade logic. Symbol usage ranking is the most accurate in this task — bundle's `imports_all_raw` yields App=663, ComposeResult=518, correctly labeled as per-file import counts. All 16 back-edge files correctly named with what they import. Structural risk indicators complete. Test coverage scope (311 files, test:source ratio 0.354, named dedicated test files). Coverage gaps identified at structural level ("no dedicated lifecycle/compose test file", _process_messages not directly targeted). Missing: TYPE_CHECKING vs. runtime cycle classification (acknowledged as unresolvable without source reads); specific uncovered methods (export_screenshot, deliver_text, deliver_binary, call_from_thread) not named — coverage gap section is structurally correct but lacks method-level specificity. D1=3.

**D2 rationale:** The critical depth point — which cycle edges are TYPE_CHECKING-only (safe to break) vs. runtime (require code restructuring) — is explicitly flagged as an open question but not established. Solo correctly noted that "TYPE_CHECKING guard means some imports don't create runtime dependencies" and listed it as open question #3, but could not confirm which of the 16 back-edges fall into each category. The most actionable refactoring finding is therefore bounded rather than answered. The BFS-adjacency analysis and 16-file cycle enumeration represent genuine bundle-depth, and the `tc_inflation: 0` claim (from summary field) is a useful no-extra-cycle confirmation. D2=2.

**D3 rationale:** Outstanding calibration — the strongest in this task. Every claim explicitly labeled: bundle-direct (field cited), structural inference (labeled), or deferred (open questions section). The uncertainty section (Section 7 / open questions) is comprehensive with 6 correctly-identified limitations: TYPE_CHECKING import ambiguity, ComposeResult/RenderResult extractability, method-level call count absence, SCC breakability, test harness depth, and _process_messages coverage. Solo credit rule applied: solo correctly deferred on source-only behavioral questions (which cycles are runtime, which methods are uncovered) rather than speculating. D3=3.

**D4 rationale:** 34 total tool calls (PowerShell=21, Write=9, Read=3, Glob=1) for a bundle-only approach. Nine Python scripts covered distinct information categories: bundle structure, app.py node full detail, all edges (incoming + outgoing), SCC/cycles/hotspots/summary, test file categorization, dedicated test function names, symbol imports_all_raw, transitive dependents, and intra-SCC cycle analysis. Write calls are script files (expected overhead). The 3 Read calls retrieve prior cached outputs (appropriate). No redundant or circular queries. D4=3.

**D5 rationale:** Final answer has 11 sections (prompt's 7 + investigation log, run metrics, open questions, bundle limitations) with tables throughout (rankings, cycle partners, risk indicators, files inspected, run metrics). Clean section headers, confidence labels integrated naturally, uncertainty confined to Section 7. Run metrics table at the end (scripts written, bundle fields relied on, high-confidence vs. inference split) is a distinctive organizational addition. No excessive hedging; hedges are targeted and accurate. D5=2.

**Solo capability boundary:** Bundle correctly established: full topology (679/42/SCC=66), all 16 back-edge files with import details, per-file symbol import counts (more accurate than pviz's grep approach), structural risk indicators, test file inventory with function names, category-level test coverage framing, and `tc_inflation: 0`. Source handoff required for: TYPE_CHECKING vs. runtime classification of specific cycle edges; method-level coverage gap specificity (export_screenshot, deliver_text, _process_messages by name); confirmation of specific test function presence (test_batch_update, test_return_code_*, etc.).  
**Error attribution:** None. Out-of-contract limitation on cycle edge classification is correctly bounded, not an error.  
**Representation impact:** minor — bundle's absence of TYPE_CHECKING/runtime distinction is the binding constraint on D2; session correctly identified and reported this limit.  
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | quantitative_structural_context |
| solo | 3 | 2 | 3 | 3 | 2 | 13 | primary source |

**Key finding for this task:** This is a mixed task where the bundle provides accurate structural topology (pviz used it for orientation, solo used it as primary source), but the decisive depth finding — which of the 16 SCC back-edges are TYPE_CHECKING-only versus runtime imports — requires source reads. pviz achieved 15/15 by combining bundle topology with targeted source reads that classified every cycle edge by type and named specific uncovered test methods. Solo achieved 13/15 with a disciplined bundle-only answer that correctly bounded its uncertainty on both missing dimensions (D1=3 for absent method-level gap specificity; D2=2 for absent cycle-edge classification). The 2-point gap mirrors the Go/Caddy Task D result and confirms the pattern: for mixed tasks with cycle structure, the TYPE_CHECKING classification is the source-only finding that separates pviz from solo.
