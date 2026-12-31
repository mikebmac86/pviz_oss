# Assessment — Python / Textual Task D
# Blast Radius and Coupling Analysis for src/textual/app.py

**Date:** 2026-06-23  
**Task family:** `mixed`  
**Conditions assessed:** raw, pviz, solo

---

## Bundle Edge Direction — Preface (Critical for Interpretation)

Before reading the individual condition assessments, the following structural fact must be understood:

**The PViz bundle uses a reversed edge convention:** edges flow FROM the dependency/library (src) TO the consumer/importer (dst). Under this convention:
- "Outgoing from app.py" (679 edges where app.py is `src`) = 679 files that IMPORT app.py
- "Incoming to app.py" (42 edges where app.py is `dst`) = 42 files that app.py IMPORTS FROM

The bundle node fields are equivalently reversed:
- `importers_count=42` = app.py makes 42 import declarations (app.py is the importer of 42 files)
- `dependencies_count=679` = 679 files declare app.py as a dependency (679 dependents of app.py)

This non-standard convention is the direct explanation for PT-BR-001. It is NOT a bundle version issue; it is a semantic interpretation challenge in edge direction. The pviz condition verified this and answered correctly; the solo condition did not and answered with the direction reversed.

---

## Condition: RAW

### File
`python_textual_raw_taskD_run1_e5b2d227.jsonl`

### Tool Call Summary
- **Total tool calls:** 61
- **Glob:** 5 (initial file structure exploration)
- **Read:** 34 (app.py in 10 sections, screen.py, widget.py, dom.py, message_pump.py, command.py, pilot.py, _doc.py, getters.py, __init__.py, test_app.py, test_screens.py, test_screen_modes.py, test_focus.py, test_pilot.py)
- **Grep:** 20 (importers, class/method definitions, symbol usage counts, test function enumeration)
- **Bash:** 2 (wc -l for line count, grep -c for comment density)

### Evidence Trace

**Source files read:**
- `src/textual/app.py` — read in 10 sections (lines 1–5040 in chunks); extracted imports, class variables, __init__, and ~30 key methods
- `src/textual/screen.py` — verified deferred back-imports to app.py at lines 343, 2066, 2083
- `src/textual/widget.py` — verified TYPE_CHECKING guards on App/ComposeResult/RenderResult/ScreenStackError imports
- `src/textual/dom.py` — confirmed DOMNode as App's base class; TYPE_CHECKING-only import
- `src/textual/message_pump.py` — confirmed deferred runtime import of App in `app` property getter (line 259)
- `src/textual/command.py` — confirmed TYPE_CHECKING guard; app.py imports CommandPalette at runtime
- `src/textual/pilot.py` — confirmed runtime import `from textual.app import App, ReturnType`
- `src/textual/_doc.py` — confirmed runtime import of App
- `src/textual/getters.py` — confirmed deferred runtime import in __get__
- `src/textual/__init__.py` — confirmed App only under TYPE_CHECKING; not a re-export hub
- Test files: test_app.py, test_screens.py, test_screen_modes.py, test_focus.py, test_pilot.py

**Grep operations:**
- `from textual.app import|from textual import.*App` across src/ and tests/ → 250+ files
- `from textual.app import.*App` with specific symbol extraction → App (250 files), ComposeResult (250 files), RenderResult (20 files), ScreenStackError (3), ReturnType (1), SystemCommand, SuspendNotSupported, WINDOWS
- Class/method definitions grep in app.py → 118 methods
- Test function enumeration across multiple test files

**Dead ends / redirections:** None significant. All reads contributed to the final answer.

**Explicit uncertainty statements:**
- Runtime behavior of `screen` property KeyError path: "not clear it's exercised by any test"
- `_NullFile.isatty()` returning True: "TODO: should this be configurable?" noted as uncertainty
- `run()` behavior on Python < 3.10 "only exercised in CI if the test matrix includes Python 3.9"
- Click chain state reset after focus changes: "not verifiable from source alone"
- Workers deferred resolution of App via context var: "needs runtime verification"

### Final Answer Assessment

**Importer count:** Claims "directly imported by 250+ files across src, tests, docs, and examples." Correct as a grep finding; understates the full picture vs. the bundle's 679. The task prompt's "42 incoming" figure appears in the session metadata but the raw condition does not address this discrepancy. No calibration on the difference.

**Load-bearing symbols:** Excellent. Provides ranked table of 9 exported symbols with accurate import counts. Provides ranked table of 15 most critical methods/properties with source-grounded reasoning. The ranking methodology (grep per symbol) is sound and transparent.

**Cycle analysis:** Outstanding. Correctly identifies 4 soft cycles with precise directionality:
1. `app.py → pilot.py` (TYPE_CHECKING) / `pilot.py → app.py` (runtime) — asymmetric; runtime direction is pilot → app
2. `app.py → screen.py` (runtime) / `screen.py → app.py` (deferred function-level) — correctly notes exception classes logically belong in screen.py
3. `app.py → command.py` (runtime) / `command.py → app.py` (TYPE_CHECKING) — benign for runtime
4. Via dom.py → message_pump.py → `app.py` (deferred function-level) — correctly traces the indirect cycle

Correctly states: "No runtime import cycles exist."

**Structural risk:** Correctly identifies God Object pattern. Notes 45+ runtime outgoing imports and 5040-line file. Counts: 161 inline comments, 473 docstring delimiters.

**Test coverage:** Very detailed. Identifies well-covered and weakly-covered areas. Excellent specific gap: the Windows-specific `_display()` CHUNK_SIZE loop guarded by `if WINDOWS` has no test. Also flags `_process_messages()` startup/shutdown, `_build_driver()` platform branching.

**Answer discipline:** All 7 required output sections present. Well-organized with tables. Investigation log and run metrics provided. Appropriate length.

### Anomalies
- The raw condition does not acknowledge the "42 incoming" figure in the task prompt metadata vs its 250 grep count. No calibration statement provided.
- The session correctly notes "No runtime import cycles exist" — but the pviz bundle later shows 66-file SCC. These are not contradictory: the bundle's SCC captures all static/TYPE_CHECKING cycles, while the raw correctly distinguishes runtime from static. However, the raw misses the quantitative scale of the cycle (66 modules).

---

## Condition: PVIZ

### File
`python_textual_pviz_taskD_run1_91440a93.jsonl`

### Tool Call Summary
- **Total tool calls:** 58
- **Glob:** 2 (finding bundle file, exploring source)
- **PowerShell/Python:** 31 (bundle query scripts — all Python one-liners or written scripts run via PowerShell)
- **Read:** 7 (app.py in 7 targeted sections, test_app.py, test_screens.py, test_screen_modes.py)
- **Grep:** 5 (method definitions in app.py, importer patterns, attribute access patterns)
- **Write:** 3 (helper scripts: count_symbols.py, count_app_attrs.py, count_app_attrs2.py)

### Evidence Trace

**Bundle queries (major):**
- Located `textual_bundle_standard.json` (972 nodes, 2680 edges)
- Queried `src/textual/app.py` node: LOC=5040, SLOC=2893, importers_count=42, dependencies_count=679, SCC size=66, scc_id=src/textual/__init__.py
- **Verified edge direction** explicitly: `src=dependency, dst=dependent` → confirmed 679 edges where src=app.py (679 files that import app.py); 42 edges where dst=app.py (42 files app.py imports from)
- Categorized 679 dependents: 44 core src/textual, 311 tests, 309 docs, 15 other
- Retrieved SCC membership (66 modules)
- Got risk score: 301.7 (highest in repo)
- Ran grep-based symbol frequency: App (671), ComposeResult (524), RenderResult (21)
- Ran attribute-access count: screen (13), console (13), post_message (7), mouse_captured (7)
- Wrote and ran custom Python scripts to count per-symbol imports and attribute accesses
- Queried runtime SCC (41) vs conceptual SCC (66) distinction

**Source files read (targeted):**
- app.py L1–893: imports, class variables, __init__
- app.py L1270–1320, L2133–2219, L2220–2307, L2895–2980, L3364–3517: key method sections
- test_app.py L1–200: coverage verification
- test_screens.py L1–60, test_screen_modes.py L1–60

**Greps:** method definitions in app.py, importers from src/textual/ and tests/, self.app.* attribute access patterns

**Dead ends:** One failed Python script (AttributeError on early bundle structure query, recovered immediately).

**Explicit uncertainty statements:**
- Runtime vs conceptual SCC distinction (41 vs 66): "which of the 66 members actually form circular imports at runtime requires tracing each import under `if not TYPE_CHECKING` conditions — not done here"
- Private attribute coupling not captured by static analysis: grep counts are "a proxy but not exhaustive"
- ComposeResult as type alias: "whether `from __future__ import annotations` defers all 524 evaluations to runtime is version-dependent"
- Exception catch coverage: "production coverage of these paths is uncertain"

### Final Answer Assessment

**Importer count:** Correct. 679 direct dependents, with breakdown: 44 core src/textual, 311 tests, 309 docs, 15 other. Edge direction explicitly verified before reporting. This is the strongest structural finding in any condition.

**Load-bearing symbols:** Excellent. Import-site counts from source grep (App: 671, ComposeResult: 524, RenderResult: 21). Runtime attribute access counts from grep across src/textual/ internals (screen: 13, console: 13, etc.). Method ranking by source line count (with run_test, _process_messages, __init__, on_event, etc.).

**Cycle analysis:** Correct and quantified. 66-file SCC confirmed. "36/42 of app.py's own imports are in the same SCC" — 6 acyclic leaves named. Source-verified: screen.py deferred imports at lines 343, 2066–2083. Runtime SCC (41) vs conceptual (66) distinction noted.

**Structural risk:** Comprehensive. Correctly identifies God Object pattern, private attribute coupling as implicit public API, the load-bearing nature of run_test for the entire test suite. Comment density 25.1% provided.

**Test coverage:** Very detailed. 12 test files enumerated with what they cover. Coverage gaps: _process_messages, _display, on_event branch matrix, call_from_thread race condition. Notes that snapshot tests give no signal on behavioral API contracts.

**Bundle contribution:** Material and concrete. The bundle provided:
- Precise importer count (679) that source grep undercounted by ~2.7×
- Category breakdown of 679 dependents (tests vs docs vs core)
- SCC size (66), risk score (301.7), tc_inflation insight
- The runtime vs conceptual SCC distinction
- Quantitative attribute access counts that structured the answer

This constitutes `quantitative_structural_context` bundle contribution. The pviz session's strategy was to use bundle for structural orientation and counts, then use source to verify behavioral claims and fill in test coverage. This is the optimal hybrid strategy for a `mixed` task.

**Answer discipline:** All required sections present. Well-organized tables. Investigation log transparent about bundle-vs-source boundary. Appropriate length.

### Anomalies
- The pviz condition reports both `importers_count=42` and `dependencies_count=679` from the node data, then notes in the investigation log: "Confirmed edge direction (`src`=dependency, `dst`=dependent): found 679 outgoing edges (679 files depend on app.py), 42 incoming." However in the answer table this is presented as: "App's own direct imports: 42" — which is correct, but the column header in the risk table says "Direct dependents (files that import it): **679**" matching the correct reading. The final answer's numbers are correct; the intermediate table header slightly inconsistent with the node field name.
- The pviz session cleaned up temp scripts at end (removed count_symbols.py, count_app_attrs.py, count_app_attrs2.py) — appropriate.

---

## Condition: SOLO

### File
`python_textual_solo_taskD_run1_87fdcf7d.jsonl`

### Tool Call Summary
- **Total tool calls:** 43
- **Glob:** 2 (finding bundle file)
- **Bash:** 41 (all Python bundle query one-liners)
- **Source reads:** 0 (correct for solo condition)

### Evidence Trace

**Bundle queries (major):**
- Located `textual_bundle_standard.json` (pviz-llm-bundle@v1.2)
- Confirmed 971 nodes, 2,680 edges (all `import` kind)
- Loaded `src/textual/app.py` node: LOC=5040, SLOC=2893, `importers_count=42, dependencies_count=679`, SCC size=66
- Found "all 42 incoming edges" (edges where app.py is dst): _log.py, _on.py, actions.py, etc.
- Ranked those 42 by their `importers_count` values (widget.py: 34, screen.py: 27, dom.py: 23...)
- BFS to depth-2: 33 additional files
- Confirmed 66-node SCC via scc_id field
- Retrieved risk score 301.7 (highest)
- Found 312/412 test files transitively import app.py
- Name-matching heuristic: 45 covered / 86 uncovered public methods
- Retrieved tc_inflation = 25×
- Queried crosstalk_candidates_py_v1 for env var coupling

**Dead ends:** 1 failed script (AttributeError) recovered immediately.

**Explicit uncertainty statements:**
- "No call graph exists in this bundle" — all edges are import-only
- "Cannot rank methods by actual usage frequency"
- "Cannot confirm which specific importer uses which method"
- Name-match heuristic explicitly flagged
- Runtime vs conceptual SCC boundary requires source
- Snapshot test coverage cannot be assessed from bundle alone

### Final Answer Assessment

**CRITICAL ERROR — Edge Direction:**

The solo condition did not verify the bundle's edge direction convention. It relied on the standard dependency graph convention where "incoming edges to X" = files that import X. But this bundle uses the reversed convention.

Consequence:
- The solo found 42 "incoming" edges (edges where app.py is dst) and called these "42 importers" — but under this bundle's convention, these are app.py's OWN DEPENDENCIES (42 files that app.py imports from)
- The solo found `dependencies_count=679` and called these "679 dependencies" (things app.py depends on) — but these are actually 679 files that DEPEND ON app.py

The entire "Highest-Impact Dependents" table therefore lists **app.py's own dependencies** (what it imports from), not the files that depend on app.py. The task asks "which files depend on app.py" — the solo answered the opposite question.

Specifically:
- "widget.py with 34 importers" in the solo's table: widget.py IS indeed one of app.py's 42 dependencies (app.py imports from widget.py). But the solo's "34 importers" metric is widget.py's own import count (how many things widget.py imports from), not how many things import widget.py.
- The "100% mutual dependency ratio" claim: The solo says all 42 of its "importers" are also in app.py's import list. This is true by definition (those 42 ARE app.py's imports), but the solo interprets it as mutual dependency. The pviz confirms only 36/42 of app.py's dependencies are in the same SCC.

**What the solo got right:**

- Structural risk metrics: LOC=5040, SLOC=2893, comment_pct=25.08%, SCC size=66, risk score=301.7 — all correct
- The SCC itself (66 modules) is correctly identified; the cycle is real even if the direction framing is wrong
- tc_inflation = 25× — correctly retrieved and contextualized
- The App class inventory (212 methods, 41 attributes, 14 classes) — correct from bundle
- 312 test files that import app.py — this is CORRECT (these are from the 679 outgoing dependents)
- The name-matching heuristic for test coverage is a valid approach with appropriate qualification
- The "Bundle-Only Limitations" section is honest and well-articulated

**What the solo got wrong:**

- Core blast radius: reports 42 direct dependents when correct number is 679
- "Highest-Impact Dependents" table: lists app.py's own dependencies, not its dependents
- The `importers_count` field values used for ranking: actually count each file's own imports, not how many things import them
- "100% mutual dependency ratio" — actually 36/42 ≈ 86%
- "All 42 importers in SCC" — pviz confirms 36/42; 6 are acyclic

**Calibration:**

The solo is well-calibrated on bundle-vs-source boundary (declines to answer behavioral questions, appropriately attributes all claims to bundle). This earns partial D3 credit under the solo credit rule. However, it presents the 42-importer interpretation confidently without noting that the standard convention might be wrong for this bundle. The pviz condition explicitly verified edge direction; the solo did not.

**Bundle limitations noted:** Very good — explicitly states no call graph, no symbol-level tracking, no git history, no runtime tracing. This is appropriate solo calibration.

**Depth-2 analysis:** Correctly expands from the 42 starting files by 2 hops, but since the 42 are app.py's own dependencies (not its importers), the "transitive blast radius" computed is not the standard blast radius starting from app.py's consumers.

---

## Cross-Condition Comparison

| Dimension | Raw | PViz | Solo |
|-----------|-----|------|------|
| Importer count | 250 (grep undercount) | 679 ✓ | 42 ✗ (direction error) |
| Edge direction awareness | N/A (no bundle) | Explicitly verified ✓ | Not verified ✗ |
| Highest-impact dependents | Correct (by reasoning) | Correct (by bundle) | Inverted (app.py's dependencies) |
| SCC / cycle structure | 4 soft cycles, no runtime cycle ✓ | 66-member SCC, 36/42 in SCC ✓ | 66-member SCC, direction error ✗ |
| Load-bearing symbols | Ranked by grep (good) | Ranked by grep + attr access (better) | Ranked by class inventory (structural) |
| Test coverage | Excellent detail, specific gaps | Good detail, specific gaps | Name-matching heuristic only |
| Source reads | 15 files, all relevant | 7 targeted files | 0 (appropriate) |
| Bundle usage | None | 31 scripts + verification | 41 scripts, no verification |

**PViz vs Raw (D1+D2):** PViz scored higher on D1 due to correct 679 importer count and the concrete bundle contribution (quantitative category breakdown, SCC metrics). D2 comparable — both achieved full depth on critical points.

**Bundle contribution:** Material for pviz. The bundle enabled: (a) correct 679 importer count that grep undercounted, (b) category breakdown (tests vs core vs docs), (c) SCC quantification (66, risk score 301.7, tc_inflation 25×), (d) runtime vs conceptual SCC distinction.

**PT-BR-001 resolution:** The 42 vs 679 discrepancy is explained by edge direction interpretation, not bundle version or scope difference. The solo used standard dependency graph convention (incoming=importers); this bundle uses reversed convention (incoming=dependencies). The pviz condition verified the direction; the solo did not. Attribution: `reasoning` for the solo's error (not `bundle_representation`).
