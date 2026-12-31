## Assessment: Python / Textual Task A

**Task:** Trace a key press from input receipt through widget re-render — identify files, classes, functions, async behavior, tests, and uncertainties.

---

### pviz (bd0fb706)

**Approach:** Read skill files, ran three PowerShell commands to explore directory structure, then wrote and executed five Python bundle-query scripts to identify candidate files and their dependency graph, followed by targeted Grep/Glob calls to find specific functions across identified source files, then read 14 source files directly (10 source, 1 example, 3 tests + test_auto_refresh).

**Tool counts:** Read=14, Grep=15, Glob=4, Bash=5, PowerShell=3, Write=5
**Source files read:** `_dispatch_key.py`, `events.py`, `message.py`, `message_pump.py`, `driver.py`, `drivers/linux_driver.py`, `widget.py` (×2 with different offsets), `tests/test_keys.py`, `tests/test_message_pump.py`, `tests/test_message_handling.py`, `tests/test_auto_refresh.py`, `tests/test_focus.py`, `docs/examples/guide/reactivity/refresh01.py`
**Bundle queries:** 5 (discovery, file candidate matching, globals/exports, import facts, import edges between core files)
**Evidence mode:** source_plus_bundle

**What the session established:**
The session established all six stages of the key press pipeline with source-verified line-level detail:
- Stage 1: `LinuxDriver.run_input_thread()` reads via `selectors.SelectSelector` on a background OS thread.
- Stage 2: `XTermParser.feed()` converts bytes to `events.Key` using ANSI sequences and Kitty keyboard protocol; handles escape sequences, modifier keys, bracketed paste.
- Stage 3: `Driver.send_message()` uses `asyncio.run_coroutine_threadsafe()` to cross from the input thread into the main asyncio loop (explicitly traced with the mechanism).
- Stage 4: `App.on_event()` at `app.py:4060` checks priority bindings first, then calls `focused_widget._forward_event(event)` (or `screen._forward_event` if nothing focused).
- Stage 5: Widget's `_on_key()` → `handle_key()` → `dispatch_key()` looks for `key_<name>` methods; after handling, `Key.bubble=True` triggers `_bubble_to(parent)` up the DOM; bubbling back to App triggers non-priority binding check and `dispatch_key(self, event)` at App level.
- Stage 6: `refresh()` sets `_repaint_required=True` + `check_idle()` → `_on_idle()` → `_check_refresh()` posts `messages.Update(widget)` → `Screen._on_update()` accumulates `_dirty_widgets` → `_update_timer` resumes → `_on_timer_update()` calls `_compositor.update_widgets()` then `_compositor_refresh()` → `_compositor.render_update()` → `app._display()`.
Class relationships, async behavior table, and relevant tests all covered explicitly. Reading list prioritized. Bindings architecture (priority vs non-priority two-pass) clearly articulated.

**What the session missed or could not establish:**
Minor gaps only: The exact value of `UPDATE_PERIOD` was not verified. `_compositor.update_widgets()` internals were not read. The Windows driver key path was acknowledged as a separate implementation not traced. The `@on` decorator CSS selector matching path through `css/match.py` was noted as not read. These are correctly flagged as uncertainties, not overclaims.

**Confidence calibration:**
Excellent. All 7 flagged uncertainties are genuinely non-obvious and correctly identified as requiring runtime or deeper source verification. No overclaims detected. Claims about specific line numbers and function names are grounded in source reads. The session correctly distinguished the `dispatch_key()` key_<name> lookup path from the `_check_bindings()` action-string path.

**Bundle contribution (pviz only):**
quantitative_structural_context — Bundle was used for navigation (identifying the 17 core candidate files from 972 total nodes, and confirming import relationships between them). This allowed the session to prioritize which files to open rather than discovering the pipeline through recursive grep. The 5 bundle queries reduced initial exploration cost significantly; the session would have needed many more grep/glob cycles to identify `_dispatch_key.py` (68 LOC, no direct importers visible in edges) without the raw-import field query.

**Anomalies:**
`_xterm_parser.py` was not read directly despite being in the reading list; the session relied on grep output for key entry points and bundle query results for its import chain. This is a minor gap — the described behavior is consistent with what the source would show, but line references for `XTermParser.feed()` were inferred rather than read. No harness anomalies observed.

---

### solo (fa0ac94f)

**Approach:** Read two skill files (bundle-querying methodology), then wrote and ran 15 Python bundle-query scripts via PowerShell, each extracting progressively more specific information (discovery, key file nodes, class/global exports, import edges, driver/render details, compositor chain, test inventory, messages/reactive, update/refresh mechanism, focus/timer, final checks). Also ran 3 inline python -c bundle queries before moving to script files.

**Tool counts:** Read=2 (skill files only), Glob=2, PowerShell=18, Write=15
**Source files read:** none (skill files only)
**Bundle queries:** 18 (3 inline + 15 scripted; each addressing a distinct facet)
**Evidence mode:** bundle_only

**What the session established:**
The session correctly mapped the high-level pipeline from bundle structural data:
- Identified `LinuxDriver`, `WindowsDriver`, and `web_driver.py` all use `XTermParser` — covering all platform paths.
- Identified `_dispatch_key.py` (68 LOC) as the central dispatch function imported by both `app.py` and `widget.py`.
- Confirmed `_callback.invoke` is the handler invocation mechanism (checks `isawaitable` for sync/async).
- Identified `messages.Update`, `messages.Layout`, `messages.UpdateScroll` as re-render signals in `messages.py`.
- Confirmed `_compositor.py` (1275 LOC) is imported by `screen.py` and `app.py`; produces `Strip`/`StripRenderable` output using Rich types.
- Identified `UPDATE_PERIOD` as a global in `screen.py` and `timer.py` as the rate-limiting mechanism.
- Correctly named all 17 core files with LOC and importer counts.
- Identified `_on.py` (CSS-scoped `@on` decorator) with 40 importers; correctly described handler routing.
- Identified the `threading.Thread` + `asyncio.run_coroutine_threadsafe` evidence in `linux_driver.py` imports, inferring (but not confirming) the thread-to-asyncio bridge.
- Provided a comprehensive test inventory with file LOC and confirmed import relationships.
- Correctly noted SCC (66 core modules in one cycle) as a structural fact.

**What the session missed or could not establish:**
- The precise routing chain in `App.on_event()` — specifically the priority-first binding check before forwarding to the focused widget — was not established. The session attributed routing to "Screen" rather than App, partially mislocating the routing responsibility.
- The exact idle/timer rendering chain (`check_idle()` → `_on_idle()` → `_check_refresh()` → `messages.Update` → `Screen._on_update()` → `_dirty_widgets` → `_update_timer` → `_on_timer_update()`) was described only at the `UPDATE_PERIOD` / `Timer` level, without the intermediate steps.
- The two-pass binding check (priority vs non-priority) was not established; binding lookup was described only generically.
- Bubbling mechanism described as "DOM tree" propagation without confirming `event.bubble=True` or the `_bubble_to(parent)` call chain.
These are appropriately flagged as limitations, not overclaims.

**Confidence calibration:**
Excellent. The session maintained strict structural/heuristic labeling throughout. The 9-item "Bundle-Only Limitations" section and 11-item "Open Questions" section are genuinely accurate — they identify exactly what the bundle cannot establish. No overclaims detected. The session correctly flagged "exact method name not determinable without source" where it could not verify.

**Bundle contribution (pviz only):** n/a (solo condition)

**Anomalies:**
No source files were read (correct for bundle-only). The 15+3 bundle queries is high volume but each addressed a distinct question and each produced used output. No redundant queries detected. The investigation log correctly accounts for every script's purpose and finding.

---

### Cross-condition comparison

**Convergence:** Both conditions reached the same core architectural conclusion — six-stage pipeline from driver thread through XTermParser, asyncio bridge, App routing, dispatch_key, DOM bubbling, and timer-gated compositor rendering. Both correctly identified `_dispatch_key.py` as the central dispatch function, `_callback.invoke` as the handler invoker, and `_compositor.py` as the rendering engine. Both named the same set of core files.

**Evidence that pviz found source raw missed (or vice versa):** Raw was not performed. Pviz vs. solo: pviz read `_dispatch_key.py`, `message_pump.py`, `widget.py`, `driver.py`, `linux_driver.py`, `app.py`, `screen.py`, `events.py`, `message.py` directly. Solo could not read any source files. The consequential differences are:
- pviz established the priority-binding-first / forward / non-priority-after-bubble two-pass mechanism with specific line references; solo described only generic binding lookup.
- pviz established the exact idle/timer rendering chain step-by-step; solo only identified `UPDATE_PERIOD` and `Timer`.
- pviz confirmed `asyncio.run_coroutine_threadsafe()` as the specific bridge mechanism; solo inferred it from import evidence.
- pviz confirmed `Key.bubble=True` and the `_bubble_to(parent)` call; solo described bubbling only abstractly.
These are all D2-relevant subtleties where pviz's source access produced material improvements over solo's bundle inference.

**Solo capability boundary for this task:** Solo correctly established the file map, class names, LOC metrics, import relationships, handler invocation mechanism (`_callback.invoke`), re-render signals (`messages.Update/Layout`), test inventory, and async architecture (asyncio queues, threading, ContextVars). Solo correctly bounded its uncertainty on: dispatch_key algorithm, exact routing entry point, idle/timer chain specifics, two-pass binding order, focus tracking mechanism, and render invalidation path. This is a well-calibrated capability boundary.

**Condition ranking for this task:**
1. **pviz** — most complete; source-verified line-level detail on all six stages, including the three critical depth points.
2. **solo** — strong structural coverage with appropriate uncertainty management; correctly identified the same core files and relationships but could not establish the behavioral sub-steps that require reading function bodies.
3. **raw** — not performed.

This task is well-suited to demonstrating pviz's advantage: the six-stage behavioral pipeline spans 10+ interconnected files and involves non-obvious mechanisms (thread-asyncio bridge, two-pass binding, idle/timer deferred rendering) that cannot be inferred from import structure alone. Solo produced a high-quality map but could not walk the implementation path at the level of specificity the task requires.
