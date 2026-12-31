# ASSESSMENT — Python / Textual Task D

**Task:** Blast Radius and Coupling Analysis for `src/textual/app.py`  
**Conditions assessed:** pviz, solo (raw not run)  
**Assessment date:** 2026-07-24

---

### pviz (65ca47f8)

**Approach:** Used the pviz bundle to orient the investigation (metrics, SCC, edge topology, symbol usage) then transitioned to direct source file reads and grep searches to verify claim quality and fill bundle gaps — particularly cycle edge type (TYPE_CHECKING vs. runtime) and test function-level coverage.

**Tool counts:** Read=10, Grep=18, Glob=4, Bash=10, Write=9  
**Source files read:** `src/textual/widget.py`, `src/textual/screen.py`, `src/textual/dom.py`, `src/textual/pilot.py`, `src/textual/compose.py`, `src/textual/driver.py`, `src/textual/worker.py`, `src/textual/command.py`, `src/textual/__init__.py`, `src/textual/widgets/__init__.py`, `tests/test_app.py`, `tests/test_screens.py`, `tests/test_screen_modes.py`, `tests/test_pilot.py` (≈11–14 distinct source files)  
**Bundle queries:** 9 (via Bash scripts targeting node metadata, edges, SCC, importer ranking, App methods, cycle edges, SCC membership)  
**Evidence mode:** source_plus_bundle

**What the session established:**

All required conclusions reached and source-grounded:
- Structural metrics confirmed (5,040 LOC, 2,893 SLOC, 25.1% comments, 679/42, SCC=66, 212 methods, risk #1 at 2212.7)
- Full dependents list (9 src/ files with correct importer counts; cascade logic articulated for widget.py as the critical path via its 117 downstream importers and its method-body import of ScreenStackError at L4092)
- Symbol usage ranking: App #1 / ComposeResult #2 confirmed; grep-derived counts (App≈387 unique src+test files, ComposeResult≈278) are underestimates relative to bundle's per-file import counts (663/518) but ranking order is correct; method-level ranking labeled as structural inference
- Cycle analysis: 66-member SCC; 16 back-edge files named; TYPE_CHECKING vs. runtime classification confirmed for each: pilot.py (L17, top-level runtime import), widget.py (L4092, method-body runtime), screen.py (L343/L2066/L2083, method-body deferred), all others (dom.py, command.py, driver.py, worker.py, compose.py, message_pump.py, __init__.py, drivers/*) confirmed TYPE_CHECKING-only
- Structural risk indicators: god-class pattern named with specific subsystems, _process_messages() identified as 152-line multi-responsibility method, no clean public/private boundary
- Test coverage: 311 test files; specific test function names in test_app.py, test_screens.py, test_screen_modes.py; specific coverage gaps named (export_screenshot/save_screenshot/deliver_screenshot at 0–2 test files; deliver_text/deliver_binary at 0 test files; _process_messages and _dispatch_action not tested in isolation; call_from_thread minimal)
- Uncertainties: 6 well-defined items (pilot.py import order risk under restructuring; widgets/__init__.py lazy-load deadlock; call_from_thread thread safety; CSS error recovery; AwaitMount from non-async context; SCC under partial refactor)

**What the session missed or could not establish:**

- Symbol usage counts from grep (App≈387, ComposeResult≈278) are lower than bundle's per-file import totals (663/518). The session did not reconcile this discrepancy or note it. This is a minor quantitative gap; the ranking and interpretation are correct.
- No explicit coverage of the `tc_inflation: 0` field (solo reported it; pviz did not), though this is a minor omission.

**Confidence calibration:**

Strong throughout. Bundle-derived facts labeled as bundle data. Grep-derived counts presented as measured. Method-level rankings explicitly flagged as "structural inferences." The TYPE_CHECKING classifications are labeled as source-verified (which they are — pviz read the files). Six explicit uncertainty statements in the final answer. No overclaims observed.

**Bundle contribution (pviz):** quantitative_structural_context  
Bundle provided: dependency topology (679 importers, 42 outgoing), LOC/SLOC metrics, SCC=66 with SCC membership list, risk score 2212.7 rank #1, 212-method class listing, and the 9-script query sequence that framed the investigation before source reads. Without bundle, reconstructing the 679-importer topology by grepping all Python files for `from textual.app import` would require significantly more tool calls. The bundle gave the session its structural orientation efficiently, then source reads provided the TYPE_CHECKING classification and test-function specificity.

**Anomalies:** None. The 10 Bash calls are legitimate bundle query executions; 9 Write calls are script files (expected for bundle queries in this harness).

---

### solo (c3149e9d)

**Approach:** Queried the bundle JSON exclusively via Python scripts (no source file reads). Nine scripts extracted: bundle structure, app.py node detail, all 2,680 edges, SCC/cycles/hotspots, test file scope, dedicated test functions, symbol import counts (imports_all_raw), transitive dependents, and intra-SCC cycle partners. All claims sourced from bundle fields.

**Tool counts:** PowerShell=21, Write=9, Read=3 (own temp output files only), Glob=1  
**Source files read:** none  
**Bundle queries:** 9  
**Evidence mode:** bundle_only

**What the session established:**

All structurally-representable conclusions reached correctly:
- Structural metrics confirmed from bundle (same values as pviz: 5,040 LOC, 2,893 SLOC, 25.1%, 679/42, SCC=66, 2,212.7 risk score, 212 methods; adds `tc_inflation: 0`)
- Dependents list: 9 src/ files with correct importer counts; cascade logic for widget.py articulated; additionally notes 30/14/311/309 category breakdown (core/widget/test/doc)
- Symbol usage ranking: more accurate than pviz on this dimension — bundle's `imports_all_raw` yields App=663, ComposeResult=518, RenderResult=18, exceptions=1–3; correctly labeled as per-file import counts. Method-level rankings explicitly labeled "structural inferences" (correct)
- Cycle identification: 66-member SCC; all 16 back-edge files correctly named with what they import
- Structural risk indicators: god-class, 212 methods, SCC membership, highest SLOC/deps in repo, risk score #1
- Test coverage scope: 311 test files; test:source ratio 0.354; names dedicated test files (test_app.py, test_screens.py, test_screen_modes.py, test_screen_modes.py); identifies structural coverage gaps (no dedicated lifecycle/compose test file; _process_messages and internal async orchestration not directly targeted)
- Uncertainties: 6 explicitly stated bundle limitations including TYPE_CHECKING classification gap (Section 7/open questions)

**What the session missed or could not establish:**

- **TYPE_CHECKING vs. runtime cycle classification**: Cannot confirm which of the 16 back-edge imports are guarded (runtime-safe to break) vs. top-level runtime (require code restructuring). Solo correctly acknowledges this as a limitation, but the finding itself is absent — this is the GT card's critical depth point.
- **Specific gap methods by name**: Coverage gap section is structurally correct ("no dedicated lifecycle/compose test") but does not name export_screenshot, deliver_text/deliver_binary, or call_from_thread specifically as uncovered methods. This is a consequence of not reading source files.
- **Specific test function names for coverage areas**: Solo names test files correctly but cannot enumerate test function names (e.g., `test_batch_update`, `test_return_code_*`) from bundle data without reading the files.

**Confidence calibration:**

Outstanding. The most disciplined calibration in this task. Every claim labeled: bundle-direct (field name cited), structural inference (explicitly flagged), or unknown (deferred). Section 7 (open questions / limitations) is comprehensive — 6 items including the TYPE_CHECKING gap, call-edge absence, thread safety, SCC breakability, test harness depth, and _process_messages coverage. The `tc_inflation: 0` citation (from summary field) shows thorough bundle field coverage. Solo credit rule applies: solo correctly bounded its uncertainty on source-only behavioral questions rather than speculating.

**Bundle contribution:** primary source (solo only uses bundle)

**Anomalies:** The 9 Write calls are script files written to temp directory (expected bundle-query overhead in this harness). The 3 Read calls access own cached tool outputs — appropriate for reading long prior outputs.

---

### Cross-condition comparison

**Convergence:** Both conditions reach the same structural core conclusion: app.py is the repo's dominant hub, belongs to a 66-member SCC, contains a 212-method god-class, and has risk score #1. Both correctly identify the 9 key src/ dependents with matching importer counts. Both identify 311 test files and name the same dedicated test suites.

**Evidence that pviz found that solo could not:**

pviz read `src/textual/pilot.py` (L1–30), `src/textual/widget.py` (L42–101, L4092), `src/textual/screen.py` (L343, L2066, L2083), and `src/textual/dom.py`, `command.py`, `driver.py`, `worker.py` (TYPE_CHECKING blocks). These reads yielded the TYPE_CHECKING vs. runtime import classification — the GT card's critical depth point. Solo listed the same 16 back-edge files from bundle data but could not classify them. This gap directly affects D2.

pviz also read `tests/test_app.py` specifically, enabling it to cite specific test function names and name export_screenshot/deliver_text/deliver_binary as uncovered methods by name. Solo's coverage gap section is structurally correct but less specific.

Quantitative precision reversal: Solo's symbol counts (App=663, ComposeResult=518 from `imports_all_raw`) are more accurate than pviz's grep-derived counts (App≈387, ComposeResult≈278). This is a case where bundle data is more comprehensive than manual grep across selected directories.

**Solo capability boundary for this task:**

Bundle correctly established: full topology (679/42/SCC=66), all 16 back-edge file identities and what they import, per-file symbol import counts (more accurate than grep), structural risk indicators, test file inventory, and structural coverage gap framing. Source handoff required for: TYPE_CHECKING vs. runtime import classification, specific uncovered test method names, confirmation that coverage gaps are real (not artifact of incomplete grep).

**Condition ranking for this task:**

pviz > solo on depth; solo ≥ pviz on symbol count precision. For actionability (a refactoring plan needs to know which cycles are safe to break), pviz's source-verified TYPE_CHECKING classification is the most consequential finding in the entire answer.
