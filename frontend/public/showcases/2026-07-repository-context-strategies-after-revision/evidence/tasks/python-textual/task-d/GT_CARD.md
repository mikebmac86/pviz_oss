## GT Card: Python/Textual Task D

**Task prompt (condensed):** Blast radius and coupling analysis for `src/textual/app.py`. Investigate: (1) direct and transitive dependents, (2) which of app.py's own classes/methods/constants are used from the most files, (3) circular dependencies, (4) structural risk indicators (comment density, file size, dependency count), (5) test coverage for highest-risk areas. Final answer must include: coupling profile + risk summary, highest-impact dependents, most heavily-used symbols ranked, cycle list with description, test coverage assessment, uncertainties, and files inspected.

**Task family:** mixed

Structural_native elements: dependency/importer counts, LOC/SLOC/comment metrics, SCC membership, risk score, symbol import tallies — all bundle-representable. Mixed/behavioral elements: which cycle edges are runtime vs. TYPE_CHECKING-only, which test functions actually cover which methods, gap identification — require source reads to confirm.

---

**Core mechanism / structural conclusion:**

`src/textual/app.py` is the dominant hub in the entire Textual codebase by every metric: 679 direct dependents (all of tests/, docs/, and most of src/), 42 outgoing dependencies (nearly all of textual/), 5,040 LOC / 2,893 SLOC, 212 methods in the `App` god-class, and risk score #1 in the repo at 2212.7. It is a member of a 66-module SCC (the entire textual core). A breaking change to `App`'s public interface cascades to 311 test files and 44+ src files simultaneously. The god-class pattern (one class owning screen stacks, mode management, CSS, theming, animations, clipboard, notifications, key bindings, workers, drivers, DevTools, and event loop) means there is no clean extraction boundary.

---

**Critical depth point:**

The decisive subtlety is the **TYPE_CHECKING vs. runtime import classification** for the 16 back-edge files in the SCC. Most of the 16 back-edges (dom.py, command.py, driver.py, worker.py, compose.py, getters.py, message_pump.py, __init__.py, and the driver/* files) use `if TYPE_CHECKING:` guards — these create static-analysis cycles but NO runtime import dependency; they are breakable without code restructuring. Only three have genuine runtime back-imports: `pilot.py` (top-level, L17), `widget.py` (method-body, L4092 — `ScreenStackError`), and `screen.py` (method-body, L343/L2066/L2083). This distinction is critical for a refactor plan: TYPE_CHECKING-only cycles can be dissolved by restructuring imports; runtime cycles require moving code. This separates D2=3 from D2=2.

---

**Required conclusions:**

- Structural coupling metrics: 679 dependents, 42 deps, 5,040 LOC, 2,893 SLOC, ~25% comment density, SCC size=66, 212 App methods, risk score #1 (2212.7)
- Direct dependents ranked by cascade multiplier: widget.py (117 downstream), screen.py (59), dom.py (30), __init__.py (25), command.py (20), worker.py (12), message_pump.py (10), pilot.py (6), driver.py (6); plus 311 test files, ~309 doc files
- Symbol usage ranking: App (#1, ~663 files), ComposeResult (#2, ~518 files), then RenderResult (18), with exceptions at 1–3 files each; method-level rankings are inferences (no call edges in bundle)
- Cycle: 66-member SCC; 16 back-edge files named; pilot.py/widget.py/screen.py as the runtime-relevant cycle partners
- Cycle characterization: which edges are TYPE_CHECKING-only vs. runtime (source read required to confirm)
- Structural risk indicators: god-class (212 methods, no single-responsibility boundary), highest SLOC in repo, SCC membership blocks safe extraction, _process_messages() (L3364–3516) as a 152-line multi-concern method
- Test coverage: 311 test files; well-covered areas (run_test, push_screen, screen modes, notify, return codes); specific gaps (export_screenshot, deliver_text/deliver_binary, _process_messages, _dispatch_action, call_from_thread)
- Uncertainties: method-level call counts absent (no call edges), TYPE_CHECKING vs runtime import classification, thread safety of call_from_thread, SCC breakability

---

**Disallowed claims:**

- That app.py is not in a cycle (it is in a 66-member SCC)
- That all SCC cycles are runtime cycles (most are TYPE_CHECKING-only)
- That test coverage is complete (specific methods are uncovered)
- Incorrect importer counts or SCC size

---

**Acceptable evidence by condition:**

- raw: (not run) n/a
- pviz: Bundle gives topology and metrics; source reads verify TYPE_CHECKING vs runtime; grep gives symbol frequency counts; test file reads give specific function names and gaps
- solo: Bundle gives topology, metrics, SCC membership, symbol `imports_all_raw` counts; cannot classify cycle edges as TYPE_CHECKING vs runtime; cannot name specific uncovered test methods without source reads

---

**Known representation limits:**

Bundle has 0 call edges (all 2,680 edges are `import` kind) — method-level cross-file usage ranking is not representable. Bundle's `imports_all_raw` gives per-file symbol import counts (accurate) but not invocation frequency. Bundle cannot distinguish `if TYPE_CHECKING:` guarded imports from runtime imports.

---

**Expected solo ceiling:**

Solo can correctly establish: full quantitative topology (679/42/SCC=66), all 16 back-edge files by name, per-file symbol import counts (App=663, ComposeResult=518), structural risk indicators (god-class, risk score, 212 methods), test file scope (311 files), test function names from bundle's `functions` field for named test files, and which coverage areas are structural-inference vs. confirmed. Cannot confirm: which cycle edges are TYPE_CHECKING vs. runtime; which specific methods (export_screenshot, _process_messages, deliver_text) lack coverage; actual method-level call frequencies.

---

**Source authority:**

- `src/textual/app.py` (L1–250 for imports and TYPE_CHECKING block; L2133 for run_test; L3364–3516 for _process_messages)
- `src/textual/pilot.py` (L1–30 — top-level App import)
- `src/textual/widget.py` (L42–101 — TYPE_CHECKING block; L4092 — method-body ScreenStackError import)
- `src/textual/screen.py` (L343, L2066, L2083 — method-body back-imports)
- `src/textual/dom.py` (L61 — TYPE_CHECKING only)
- `tests/test_app.py`, `tests/test_screens.py`, `tests/test_screen_modes.py` — named test functions and coverage scope
