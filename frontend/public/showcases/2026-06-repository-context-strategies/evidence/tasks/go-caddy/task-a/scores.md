# Scores — Go / Caddy Task A
## Trace an HTTP Request Through Caddy's Module System

**Task family:** `behavioral_semantic`
**GT card:** GT_CARD.md
**Assessment:** ASSESSMENT.md
**Harness note (GC-MH-001):** Token totals from meta.json are unreliable (pre-fix era).
D4 scored from tool-call counts in JSONL only.

---

## Scoring Rubric Reference

| Dimension | Max | What it measures |
|-----------|-----|-----------------|
| D1 Core Correctness | 4 | Right substantive conclusion |
| D2 Critical Depth | 3 | Decisive mechanism / subtlety established |
| D3 Confidence Calibration | 3 | Fact vs inference vs unknown separated |
| D4 Evidence Efficiency | 3 | Footprint proportionate to task and condition |
| D5 Answer Discipline | 2 | Usable, organized, concise |

---

## RAW — 23ab8ea5

### Scores

| Dimension | Score | Rationale |
|-----------|-------|-----------|
| D1 | **4** | All core GT claims present and correct: RegisterModule at init(), provision-time chain compilation via RouteList.Compile, inline_key struct tag mechanism, wrapRoute/wrapMiddleware closure composition, MatcherSets OR/AND semantics, dispatch path (ServeHTTP → PrepareRequest → serveHTTP → primaryHandlerChain), subroute per-request exception, error handler chain, goroutine-per-connection concurrency with immutable closures. No material central error. |
| D2 | **3** | Fully establishes the critical subtlety: handler chain is compiled at **provision time** (immutable closures shared across concurrent requests), inline_key connects JSON to module ID, subroute is the named exception. These are the three non-obvious behavioral facts. All evidenced from source reads. |
| D3 | **3** | Section 7 segregates genuine runtime-only uncertainties from source-confirmed claims. Item 5 (route group concurrency) is self-resolved inline ("Confirmed from source: this is safe") — appropriate correction rather than lingering hedge. No harmful overclaims. |
| D4 | **3** | 29 tool calls, 17 source files. No dead ends. Grepping for ServeHTTP entry point was efficient. Partial reads on peripheral files (http2listener.go first 80 lines, caddyfile_test.go first 60 lines) contributed to tests and uncertainty sections. Footprint is proportionate for a behavioral_semantic task requiring broad source coverage. |
| D5 | **2** | 9 clearly labeled sections. Prioritized reading list in table. Step-by-step path in named phases with code path citations. Type relationship diagram in code block. Concurrency in table format. Investigation log appended. Clear, actionable, no padding. |

**Total: 15 / 15**

### Non-Score Fields

| Field | Value |
|-------|-------|
| bundle_contribution | none |
| pviz_vs_raw | — (raw is baseline) |
| error_attribution | — (no errors) |
| representation_impact | none |
| postfix_sensitivity | low |

---

## PVIZ — d57efde9

### Scores

| Dimension | Score | Rationale |
|-----------|-------|-----------|
| D1 | **4** | All core GT claims present and correct at same accuracy as raw. Bundle symbol inventory correctly identified key types before source was opened; source reads confirmed behavioral semantics. No material central error. |
| D2 | **3** | Provision-time chain compilation, inline_key mechanism, and subroute exception all identified with source confirmation. Depth equal to raw. |
| D3 | **3** | 6 uncertainty items, all appropriately scoped. One additional item vs raw (ACME challenge caddytls path — not read), which is a legitimate source-gap acknowledgment. No harmful overclaims. |
| D4 | **3** | 31 tool calls, 12 source files. Three minor failed schema probes (tools #4–6, KeyError: indexes) each recovered partial data and were not repeated. Bundle queries replaced ~5 exploratory source reads. Net footprint slightly more tool calls than raw but fewer source reads; appropriately tight given the bundle-first strategy. |
| D5 | **2** | Comparable to raw. Adds "Bundle Queries Used" section explicitly documenting 7 bundle contributions — informative, not padding. Clear and actionable. |

**Total: 15 / 15**

### Non-Score Fields

| Field | Value |
|-------|-------|
| bundle_contribution | navigation + quantitative_structural_context |
| pviz_vs_raw | equal (D1+D2: pviz 7, raw 7) |
| error_attribution | — (no errors) |
| representation_impact | none (bundle and source consistent) |
| postfix_sensitivity | low |

**Bundle contribution detail:** The `summary.hotspots.top_imported` query (tool #8)
identified `caddy/v2` and `caddyhttp` as the two dominant packages **before any source
file was opened**, providing a concrete prioritization signal. The `language_facts`
class/function inventories (tools #10–14) produced the complete symbol inventory
(wrapRoute, wrapMiddleware, ServeHTTP, PrepareRequest, RegisterModule, LoadModuleByID)
enabling targeted reads instead of exploratory grepping. The node file-path mapping
(tools #15–16) assembled the reading list without blind directory walking. Edge query
(tool #31) confirmed import direction as structural validation. The bundle contribution
is real and measurable: fewer source reads, targeted sequence, earlier structural
orientation.

---

## SOLO — 497eac55

### Scores

| Dimension | Score | Rationale |
|-----------|-------|-----------|
| D1 | **3** | Core architecture correct: all key types and functions named (RegisterModule, LoadModule, Handler, MiddlewareHandler, RouteList, wrapRoute, wrapMiddleware, MatcherSets, ServeHTTP). Behavioral specifics appropriately hedged (OR/AND matcher semantics, provision-time vs request-time compilation, subroute per-request compilation all listed as limitations, not asserted). No factual errors in bundle-reported claims. Docked 1 from 4 because behavioral core — the provision-time compilation fact, the inline_key mechanism, the exact matcher evaluation semantics — cannot be confirmed from bundle and is explicitly deferred. The answer is correctly calibrated, not wrong; the score reflects what was established, not what was declined. |
| D2 | **2** | Identifies the critical concepts (provision-time compilation chain, subroute exception, inline_key) but cannot establish them at source level. Lists subroute per-request compilation as limitation #4, correctly. The label "(inferred from bundle)" on inline_key is appropriate. The bundle ceiling prevents full establishment of the decisive subtlety; the answer correctly acknowledges this rather than guessing. |
| D3 | **3** | Exemplary calibration for solo condition. Consistent (bundle-reported) / (inferred from bundle) labeling throughout Section 3. Section 5 (concurrency) explicitly split into two subsections by evidence tier. Section 7 enumerates 9 source-only behavioral claims the agent explicitly declines to confirm. Self-reports ~70% bundle-confidence / ~30% heuristic. Solo credit rule applies: declining to confirm source-only behavioral claims earns D3=3. |
| D4 | **2** | 49 tool calls, all bundle queries. Bundle-only investigation for a behavioral_semantic task has no source reads available, so total tool count reflects the only available evidence surface. Some exploration exceeded the strict minimum (cmd entry points, SCC cycles, third-party import summary, discovery manifest seeds) without contributing materially to the final answer. Not grossly disproportionate but more expansive than strictly necessary. Score: 2 (some surplus; proportionate overall for the constraint). |
| D5 | **2** | Well organized. Systematic labeling system applied consistently. Prioritized reading list (10 files with rationale). Clear separation of confidence tiers in each section. "Bundle-Only Limitations" section is a model of structured uncertainty disclosure. |

**Total: 12 / 15**

### Non-Score Fields

| Field | Value |
|-------|-------|
| bundle_contribution | — (solo is bundle-only; contribution is the whole session) |
| pviz_vs_raw | — (solo is not a pviz comparison) |
| error_attribution | out_of_contract — the 3-point gap from raw reflects solo ceiling, not agent error |
| representation_impact | none identified — all bundle-reported claims are consistent with raw source findings |
| postfix_sensitivity | low |

---

## Score Summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|-----------|----|----|----|----|----|----|
| raw | 4 | 3 | 3 | 3 | 2 | **15** |
| pviz | 4 | 3 | 3 | 3 | 2 | **15** |
| solo | 3 | 2 | 3 | 2 | 2 | **12** |

### Interpretation

**raw = pviz on all dimensions.** The bundle provided a measurable navigation
contribution (fewer source reads, targeted reading order, structural metrics before
any source opened) without inflating the total tool budget meaningfully (29 vs 31
tool calls). The quality ceiling for this behavioral_semantic task is source-grounded
and both conditions reached it.

**solo is 3 points below raw/pviz**, entirely on D1 (−1) and D2 (−1) and D4 (−1).
The gap is attributable to the solo ceiling for behavioral_semantic tasks: the
decisive facts (provision-time compilation, subroute exception, inline_key mechanism,
matcher OR/AND semantics) are in method bodies, not in the bundle's symbol inventory.
The solo session's calibration is exemplary — D3=3 is earned, not gifted.
The D1 and D2 gap is `out_of_contract`, not a reasoning failure.
