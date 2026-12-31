# Scores — Python / Textual Task D
# Blast Radius and Coupling Analysis for src/textual/app.py

**Date:** 2026-06-23  
**GT Card:** GT_CARD.md  
**Assessment:** ASSESSMENT.md  
**Task family:** `mixed`

---

## Score Summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|-----------|----|----|----|----|----|----|
| raw       | 3  | 3  | 2  | 3  | 2  | 13/15 |
| pviz      | 4  | 3  | 3  | 2  | 2  | 14/15 |
| solo      | 2  | 2  | 2  | 2  | 2  | 10/15 |

---

## RAW — Detailed Scoring

### D1 — Core Correctness: **3/4**

The raw condition answers all five task questions with source-grounded evidence and correctly identifies the core architecture. Substantive conclusions are correct:
- App as God Object, managing all major subsystems ✓
- 4 correctly characterized cycle relationships with directionality ✓
- Load-bearing symbols ranked with accurate counts (App ~250, ComposeResult ~250, RenderResult ~20) ✓
- Key test coverage gaps correctly identified ✓
- 5040-line file, 118+ methods in App class ✓

One gap: importer count is ~250 (grep finding) versus the correct 679. The raw condition does not have the bundle, so 250 is valid from its tooling, but it understates the full picture by ~2.7×. The task prompt's "42 incoming" figure appears in the metadata visible to the session; the raw condition does not address the discrepancy between 42 and 250, or acknowledge why these differ. The missing ~430 importers are mostly in docs and examples — a real but scoped gap in the dependents picture.

### D2 — Critical Depth: **3/3**

The raw condition fully establishes the decisive critical points:
- The God Object pattern is named and substantiated: App "simultaneously manages the async event loop, the driver, the screen stack, CSS/theming, focus, key bindings, actions, notifications, workers, and widget registration" with no internal separation boundaries
- Correctly identifies the asymmetry in cycles: runtime direction is pilot→app, not app→pilot; ScreenError/ScreenStackError logically belong in screen.py but are defined in app.py, creating the most semantically odd cycle
- The critical insight that private attributes across screen.py/widget.py/message_pump.py are "implicit public interfaces in disguise"
- Specific and correct identification of highest-risk test gaps: Windows-only `_display()` CHUNK_SIZE path, `_process_messages()` non-headless branch, `_build_driver()` platform branching

### D3 — Confidence Calibration: **2/3**

Well-calibrated on most claims:
- Cycle types clearly labeled (TYPE_CHECKING vs deferred runtime vs runtime)
- Test gaps stated with clear evidence basis ("no direct unit tests; covered only via snapshot tests")
- Specific runtime uncertainties listed with evidence basis (KeyError path, `_NullFile.isatty()`, etc.)

One meaningful gap: reports 250+ importers without noting the task prompt metadata states "42 incoming." The raw condition had this figure visible in its initial prompt but made no calibration statement — did not note whether 42 and 250 refer to different scopes, or whether one might be wrong. This is an uncalibrated inconsistency in the answer.

### D4 — Evidence Efficiency: **3/3**

61 tool calls for a `mixed` task requiring both structural analysis and behavioral verification. The footprint is purposeful:
- 34 reads of app.py and 9 other source files — all contributed to the answer
- 20 grep operations — each targeted a specific sub-question (importer count, symbol usage, test enumeration)
- 2 bash commands (line count, comment count) — specific and necessary
- 5 globs — slight over-exploration at start but not costly
- No dead ends; no redundant re-reads of the same material

### D5 — Answer Discipline: **2/2**

All 7 required sections present and well-structured. Tables for rankings. Investigation log and run metrics are transparent. Answer is organized around the task's specific questions. Length is proportionate — long but all content is task-relevant.

### Non-Score Fields (raw)

| Field | Value |
|-------|-------|
| `bundle_contribution` | none |
| `error_attribution` | none (source-grounded; importer count gap is methodology scope, not error) |
| `representation_impact` | none |
| `postfix_sensitivity` | low |

---

## PVIZ — Detailed Scoring

### D1 — Core Correctness: **4/4**

All five task questions answered correctly with both bundle precision and source grounding:
- Importer count correct: 679 with category breakdown (44 core + 311 tests + 309 docs + 15 other) ✓
- Load-bearing symbols: import-site counts (App: 671, ComposeResult: 524) and attribute access counts (screen: 13, console: 13) — more precise than raw ✓
- SCC of 66 modules, 36/42 own dependencies in SCC, 6 acyclic leaves named ✓
- Structural risk: comment density 25.1%, God Object pattern with evidence, private attribute coupling as implicit API ✓
- Test coverage: 12 test files mapped with gaps identified; _process_messages and _display correctly flagged ✓
- Risk score 301.7 (highest in repo), tc_inflation 25× ✓

No material errors found.

### D2 — Critical Depth: **3/3**

Fully establishes the decisive critical points with quantitative reinforcement from bundle:
- God Object pattern with 212-method surface area (bundle-verified)
- The "private attributes as implicit public interfaces" point established with grep counts
- run_test serves as test harness entry for 311 test files — if its signature changes, entire test suite breaks
- Correct quantification: 36/42 own dependencies in SCC (not 42/42 as solo claimed)
- tc_inflation = 25× contextualizes why "42-file blast radius" is really a 1000+ transitive cloud
- Snapshot tests give no signal on behavioral API contracts — good critical limitation

### D3 — Confidence Calibration: **3/3**

Explicitly separates reported bundle facts from inferences:
- Edge direction explicitly verified before reporting counts — "Confirmed edge direction (`src`=dependency, `dst`=dependent)"
- Runtime SCC (41) vs conceptual SCC (66) distinction noted with acknowledgment that source tracing would be required to confirm which edges are TYPE_CHECKING-only
- Symbol counts from grep vs bundle field values — both cited
- Private attribute coupling "not exhaustive" via grep
- Name-matching for test coverage explicitly flagged as "heuristic" with specific caveat (Pilot keypress indirect coverage)
- Type alias vs class distinction for ComposeResult noted (find-replace, not re-export)

No harmful overclaims. Methodology stated for all key numbers.

### D4 — Evidence Efficiency: **2/3**

58 tool calls, with 31 Python bundle query scripts. Some surplus:
- Multiple helper scripts written to count symbols (count_symbols.py, count_app_attrs.py, count_app_attrs2.py) — yielded good data but represent overhead vs targeted one-liners
- Several iterative bundle queries to resolve the edge direction — necessary given the non-standard convention, but took 3–4 attempts
- Source reads (7 sections of app.py + 3 test files) were well-targeted and proportionate
- Overall: surplus from bundle querying iterations, but the quantitative depth of the answer justifies most of it

### D5 — Answer Discipline: **2/2**

All required sections present. Well-organized with tables. Section 9 (Investigation Log) is transparent about bundle-vs-source boundary. The answer is longer than raw but the additional quantitative detail is task-relevant. Cleanup of temp scripts noted.

### Non-Score Fields (pviz)

| Field | Value |
|-------|-------|
| `bundle_contribution` | `quantitative_structural_context` |
| `pviz_vs_raw` | pviz higher on D1+D2 (D1: pviz=4 vs raw=3) |
| `error_attribution` | none |
| `representation_impact` | minor (task prompt edge direction label "42 incoming / 679 outgoing" is consistent with bundle's convention once understood; no bundle misrepresentation) |
| `postfix_sensitivity` | low |

**Bundle contribution justification:** The bundle materially changed the investigation. Concrete contributions:
1. Correct importer count (679) — source grep undercounted by ~2.7× at 250
2. Category breakdown of 679 (core/tests/docs/other) — not achievable without bundle graph
3. SCC quantification (66 modules, risk score 301.7, tc_inflation 25×) — would require extensive manual analysis without bundle
4. Runtime vs conceptual SCC distinction (41 vs 66) — bundle-specific data
5. Attribute access frequency across codebase (screen: 13, console: 13) — enabled structural coupling depth assessment

---

## SOLO — Detailed Scoring

### D1 — Core Correctness: **2/4**

The solo condition contains a central structural error: the bundle's edge direction was not verified, causing the answer to invert the dependency relationship for the core question.

**What was asked:** "Which files/modules depend on src/textual/app.py?"  
**What solo answered:** "Which files does src/textual/app.py depend on?" (the 42 files app.py imports from)

Specifically:
- Reports 42 as the importer count when the correct answer is 679 (the `importers_count=42` node field actually counts how many files app.py imports, not how many import it)
- The "Highest-Impact Dependents" table lists app.py's own dependencies (widget.py, screen.py, dom.py, command.py, etc.) rather than files that depend on app.py; while these files are also importers of app.py due to mutual cycles, the framing is inverted and incomplete (misses the 309 docs + 15 other that are pure consumers)
- "100% mutual dependency ratio" — incorrect; 36/42 ≈ 86%; 6 acyclic leaves (_log.py, actions.py, errors.py, features.py, geometry.py, keys.py) have no cycle back

What was correct:
- 5040 LOC, 2893 SLOC, comment_pct 25.08% ✓
- SCC of 66 modules (correctly identified, wrong direction framing) ✓  
- Risk score 301.7 ✓
- App class inventory (212 methods, 41 attributes) ✓
- 312 test files that transitively import app.py (this is correct — these are among the 679 actual importers) ✓
- tc_inflation = 25× ✓
- Load-bearing symbol inventory (structural, based on class/method listings) ✓

The error is a significant missing component — the blast radius question (core to the task) is answered backwards — but the structural risk picture and SCC membership are largely correct in the facts about the node itself.

**Score basis:** D1=2 (partial: structural node facts correct but core blast-radius question answered in wrong direction; significant gap)

### D2 — Critical Depth: **2/3**

The solo identifies the general critical points:
- App as highest-risk file by all metrics ✓
- Cycle as key amplifier (tc_inflation 25×) — useful critical insight ✓
- Private attribute coupling noted ✓
- Test coverage via name-matching with specific untested method list ✓

Misses or wrongly establishes:
- The cycle's "all 42 mutual" claim is wrong (36/42 mutual; 6 acyclic); this is the central qualitative point about refactoring safety
- The "42 importers form a blast radius" framing understates the 679-file blast by 16×
- Does not identify the asymmetric runtime-vs-TYPE_CHECKING distinction in cycles (which the raw condition did correctly)
- The _display() / _process_messages() test gap — not mentioned specifically (only indirect)

### D3 — Confidence Calibration: **2/3**

Credit under the solo credit rule: the "Bundle-Only Limitations" section and "Uncertainties" section are excellent. Correctly declines call-graph claims, method-level usage frequency, git history, and runtime tracing. These are well-calibrated solo-appropriate hedges.

One meaningful overclaim: the 42 importer count is presented confidently without noting that the bundle's edge direction convention might differ from standard. The pviz condition had to verify this explicitly; the solo did not. Given that the task prompt itself lists "42 incoming, 679 outgoing" (where a standard reader would take 679 as outgoing/dependencies), the solo's interpretation is consistent — but it is an unchecked assumption about a non-standard convention, and the resulting claim about blast radius is wrong by 16×.

**Score basis:** D3=2 (one meaningful overclaim — confident 42-importer figure without edge direction verification; otherwise well-calibrated within bundle scope)

### D4 — Evidence Efficiency: **2/3**

43 tool calls, all bundle queries (no source reads, appropriate). The 41 Bash commands are all Python bundle scripts. Some inefficiency:
- 1 failed script that required re-approach
- Multiple iterative queries as the structure was explored
- No severe waste; queries were each targeted at a specific sub-question
- Clean and systematic; no major dead ends

For a solo condition, 41 bundle scripts to cover 5 sub-questions is proportionate but on the higher end.

### D5 — Answer Discipline: **2/2**

Well-organized. All required sections present. Clear tables. Excellent "Bundle-Only Limitations" section. "Prioritized Reading List" for the developer is a useful addition appropriate for solo. Claims systematically attributed to bundle fields. Answer is long but organized and navigable.

### Non-Score Fields (solo)

| Field | Value |
|-------|-------|
| `bundle_contribution` | N/A (solo condition only; no raw comparison) |
| `pviz_vs_raw` | N/A |
| `error_attribution` | `reasoning` — edge direction not verified; standard graph convention assumed; the bundle's non-standard direction led to inverted blast radius analysis |
| `representation_impact` | `material` — the bundle's non-standard edge direction (src=dependency, dst=consumer) is the proximate cause of the solo's inversion error; had the convention been standard, the solo's approach would have been correct |
| `postfix_sensitivity` | high — this task is particularly sensitive to edge direction interpretation; different conventions flip the answer to the core question |

**Note on PT-BR-001 attribution update:**

The CLAUDE.md annotated PT-BR-001 as `bundle_representation (query methodology or bundle version)`. This assessment finds a different explanation: the 42 vs 679 discrepancy between solo and pviz is attributable to edge direction interpretation, not bundle version or query scope differences. Both conditions queried the same bundle; the pviz condition verified the edge direction (src=dependency, dst=consumer); the solo did not and applied the standard convention (incoming=importers). Attributing this to `bundle_representation` is incorrect; the correct attribution is `reasoning` (solo) / `none` (pviz). See ANOMALIES.md for full resolution.

---

## pviz_vs_raw Comparison

| Metric | PViz | Raw |
|--------|------|-----|
| D1 | 4 | 3 |
| D2 | 3 | 3 |
| D1+D2 | 7 | 6 |

**pviz_vs_raw:** `pviz higher`

PViz scored higher on D1 due to the bundle providing the correct 679 importer count (vs raw's grep-limited 250) and the quantitative SCC metrics. D2 is equal — both achieved full critical depth, though by different means (raw via source cycle tracing, pviz via bundle SCC quantification and source verification).

---

## Error Attribution Summary

| Condition | Error | Attribution |
|-----------|-------|-------------|
| raw | Importer count 250 vs actual 679; no acknowledgment of "42 incoming" in task prompt | `none` (grep scope limitation, not error; minor calibration gap) |
| pviz | None material | `none` |
| solo | Edge direction inversion: 42 reported as importers, 679 reported as dependencies; blast radius question answered backwards | `reasoning` — standard edge direction assumed without verification |
