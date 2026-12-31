# GT Card — Python / Textual Task D
# Blast Radius and Coupling Analysis for src/textual/app.py

**Written:** 2026-06-23  
**Revised:** 2026-06-23 (edge direction clarified after bundle verification)
**Task family:** `mixed`

---

## Task Summary

A developer plans to refactor `src/textual/app.py` and wants to understand the blast radius. The task asks for:
1. Direct and transitive dependents of `app.py`
2. Which classes/methods/constants in `app.py` are most "load-bearing"
3. Circular dependencies involving `app.py`
4. Structural risk indicators (comment density, file size, dependency count)
5. Test coverage for highest-risk areas

**Task prompt metadata:** "42 incoming, 679 outgoing, 721 total edges" — from hub_summary.

---

## Task Family Rationale

`mixed`: The task spans both structural and behavioral dimensions.

- **Structural questions** (dependents, cycles, edge counts, risk scores) are well-suited to the bundle and grep-based source analysis.
- **Behavioral/semantic questions** (which API members are most load-bearing, test coverage adequacy) require source reading.

**Solo ceiling:** Can correctly describe architecture, importer counts with methodology caveat, SCC membership, and risk scores. Cannot confirm which specific methods are most used, whether tests are adequate, or the full transitive blast radius.

---

## Ground Truth Components

### GT-1: App.py is the Dominant Hub

`src/textual/app.py` is the central file in Textual's architecture. It defines the `App` class, which is the base class every Textual application subclasses. Every widget, screen, and event traces through it.

### GT-2: Bundle Edge Direction — CRITICAL CLARIFICATION

**The PViz bundle uses a non-standard edge convention:**
- Edges flow FROM the **dependency/library** (src) TO the **consumer/importer** (dst)
- "Outgoing from node X" = edges where X is `src` = files that **import X** (X's consumers/dependents)
- "Incoming to node X" = edges where X is `dst` = files **X imports from** (X's own dependencies)

Under this convention, the task prompt's "42 incoming, 679 outgoing":
- **42 incoming** = 42 files that app.py imports FROM (app.py's own dependencies)
- **679 outgoing** = 679 files that import app.py (its dependents/consumers)

The bundle node field naming is also non-standard:
- `importers_count=42` → count of what **app.py imports** (app.py acts as an importer of 42 things)
- `dependencies_count=679` → count of things that **depend on** app.py (679 consumers of app.py)

**Correct importer count: 679 files depend on/import app.py.**

### GT-3: Breakdown of the 679 Importers

From pviz bundle verification:
- 44 core `src/textual/` files
- 311 test files
- 309 docs/example files  
- 15 other

The 42 that raw grep approximately counts as "~250" is a scope/methodology artifact — grep on `from textual.app import` patterns found ~250 but missed import forms in docs and examples.

### GT-4: App.py's Own Dependencies (42 Files)

app.py imports from 42 other modules within the textual package (its own dependencies). Key dependency files include: widget.py, screen.py, dom.py, events.py, pilot.py, command.py, reactive.py, etc.

Note: Many of these 42 dependencies **also** import app.py back (cycle), specifically 36 of 42 are in the same SCC.

### GT-5: SCC / Cycles

A single strongly connected component (SCC) of **66 modules** encompasses app.py and most of its immediate dependencies. 36 of app.py's 42 own dependencies are in the same SCC. Six are acyclic leaves: `_log.py`, `actions.py`, `errors.py`, `features.py`, `geometry.py`, `keys.py`.

The conceptual SCC and runtime SCC are the same size (66) per the bundle, though some imports may be `TYPE_CHECKING`-only.

### GT-6: Load-Bearing API Surface

**Most widely imported symbols from app.py:**
- `App` class — imported by virtually all 679 dependents
- `ComposeResult` type alias (`Iterable[Widget]`) — imported by all files with `compose()` implementations (~524 occurrences)
- `RenderResult` — ~21 files
- Exception classes: `ScreenStackError`, `ScreenError`

**Most critical methods** (source-grounded):
- `run()`, `run_async()`, `run_test()` — entry points
- `push_screen()`, `pop_screen()`, `switch_screen()` — screen navigation
- `mount()`, `mount_all()` — widget registration
- `compose()` — override point for every user app
- `_process_messages()` — the async event loop core
- `_display()` — rendering pipeline

### GT-7: Structural Risk Indicators

- 5040 LOC, 2893 SLOC — very large file
- 212+ methods in the `App` class alone
- God Object pattern: manages event loop, driver, screen stack, CSS, focus, bindings, actions, notifications, workers
- Many private attributes directly accessed by screen.py, widget.py, message_pump.py (implicit public interfaces)
- Comment density ~25% — above average, well-documented

### GT-8: Test Coverage

Strong coverage: run, push/pop_screen, screen modes, focus, mount, notify, bindings.  
Key gaps: `_process_messages()` and `_display()` have no direct unit tests (only implicit via run_test / snapshot tests). The Windows-specific CHUNK_SIZE path in `_display()` is not exercised in headless tests.

### GT-9: Risk Score

Bundle risk score: **301.7** — highest in the repository.

---

## Scoring Constraints from PT-BR-001

| Constraint | Basis |
|---|---|
| Any condition presenting 42 as "importer count" (files that import app.py) is wrong — 679 is correct | Edge direction analysis |
| The solo condition's error is a reasoning error on edge direction, NOT a bundle representation issue | See ANOMALIES.md |
| The raw condition's 250 count is a valid grep finding but understates the full picture (misses docs/examples with different import patterns) | Scope limitation |
| D3 credit: A solo answer that explicitly declines to confirm source-only behavioral claims may receive D3=3 even with lower D1/D2 | CLAUDE.md solo credit rule |

---

## What a Strong Answer Looks Like

**Raw (source only):**
- Greps for importers, finds ~250 (reasonable undercount without bundle)
- Identifies load-bearing symbols with grep-based evidence
- Correctly maps cycle structure (TYPE_CHECKING guards)
- Provides source-grounded test coverage assessment

**PViz (bundle + source):**
- Uses bundle to get precise 679 importer count with category breakdown
- Verifies edge direction before reporting
- Gets SCC size (66), risk score (301.7), tc_inflation from bundle
- Uses source for behavioral questions (specific methods, test coverage detail)

**Solo (bundle only):**
- Correctly reads edge direction to find 679 importers OR explicitly flags the ambiguity
- Reports structural metrics from bundle with source-citation format
- Explicitly declines behavioral claims
- High D3 through appropriate calibration

---

## Out-of-Scope Without Source
- Precise comment density (requires reading app.py)
- Which specific methods are called from the most files (requires symbol-level grep)
- Whether test coverage is adequate (requires reading test files)
- Full transitive blast radius
