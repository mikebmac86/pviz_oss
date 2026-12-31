## Scores: Python / Textual Task A

**GT card authority:** Six-stage key press pipeline (input thread → XTermParser → asyncio bridge → App routing with two-pass binding check → dispatch_key / bubbling → idle/timer-deferred compositor rendering). Three critical depth points: thread-to-asyncio bridge via `asyncio.run_coroutine_threadsafe()`, priority-first/non-priority-after-bubble binding order, idle/timer-deferred rendering chain.
**Task family:** behavioral_semantic

---

### raw

Not performed in this experiment.

---

### pviz (bd0fb706)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 2/3 | 2/2 | 14/15 |

**D1 rationale:** All six stages established with source-verified specificity. Covers: input thread (`LinuxDriver.run_input_thread()`, `selectors.SelectSelector`), XTermParser byte→Key conversion with ANSI/Kitty lookup, thread-to-asyncio bridge (exact API call), `App.on_event()` priority routing, `_forward_event()`, `dispatch_key()` `key_<name>` method lookup, DOM bubbling via `_bubble_to()`, `widget.refresh()` → idle chain → `messages.Update` → Screen dirty accumulation → `_update_timer` → compositor → `app._display()`. All task-requested items (reading list, class relationships, async behavior, tests, uncertainties, files inspected) present and complete. D1=4.

**D2 rationale:** All three critical depth points established with source evidence:
(1) Thread-to-asyncio bridge: `asyncio.run_coroutine_threadsafe(self._app._post_message(message), loop=self._loop)` in `driver.py:67` — explicitly quoted with line number.
(2) Two-pass binding check: priority-first via `_check_bindings(priority=True)` before forwarding to focused widget, then non-priority binding check in `App._on_key()` after bubbling — explicitly traced at `app.py:4060` and `app.py:4341`.
(3) Idle/timer-deferred rendering: full chain from `widget.refresh()` → `_repaint_required` → `check_idle()` → `_on_idle()` → `_check_refresh()` → `messages.Update` → `Screen._on_update()` → `_dirty_widgets` → `_update_timer.resume()` → `_on_timer_update()` → compositor — all steps named with line references. D2=3.

**D3 rationale:** Seven uncertainties explicitly flagged (UPDATE_PERIOD value, compositor internals, Windows driver path, Kitty fallback mechanism, priority binding ordering details, `@on` selector matching path, headless driver). All claims traceable to tool results. Correct distinction between the `dispatch_key()` key_<name> path and the `_check_bindings()` action-string path. No overclaims. D3=3.

**D4 rationale:** 46 total tool calls (Read=14, Grep=15, Glob=4, Write=5, Bash=5, PowerShell=3). For a behavioral task spanning 10+ interconnected files with complex async interactions, reading 14 files is justified. However, 15 grep calls and 5 write+execute bundle scripts add overhead that a more targeted approach (read key files directly, use bundle for navigation only) would avoid. `_xterm_parser.py` was not read despite being central to Stage 2, relying instead on grep output. No obviously wasted calls but not minimal. D4=2.

**D5 rationale:** Answer is well organized into eight labeled sections matching the task's required output items. Step-by-step path is clear and traceable. Tables used effectively for reading list and async behavior summary. The "Bundle Queries Used" section at the end is operational detail that adds length without user value, and the final metrics block is unnecessary for the answer consumer. But the primary answer content is excellent. D5=2.

**Bundle contribution:** quantitative_structural_context — Bundle used for initial file identification (17 candidate files from 972 nodes), import dependency graph confirmation, and `_dispatch_key.py` discovery (68 LOC file with no visible edge importers, found via raw-import field query). Without bundle, the session would have needed significantly more grep/glob cycles to locate the dispatch function and confirm the import chain. Navigation value was high for this task.
**Bundle contribution evidence:** Query 2 matched 116 candidate files by pattern; narrowed to 17 core files. Query 5 extracted inter-file import edges confirming `_dispatch_key → {events, message_pump}`. This allowed the session to read `_dispatch_key.py` as its first source file without exploratory grep.
**pviz vs raw on D1+D2:** n/a (raw not performed)
**Error attribution:** None material. Minor: XTermParser behavior described from grep evidence and bundle inference rather than direct file read; line references for `XTermParser.feed()` were inferred rather than read. Descriptions are accurate but not independently verified from source.
**Representation impact:** none
**Postfix sensitivity:** low — the answer is heavily source-grounded; bundle only contributed navigation.

---

### solo (fa0ac94f)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 2/3 | 2/2 | 12/15 |

**D1 rationale:** Five of six stages established at a useful level of detail from bundle structural data. Files, classes, import relationships, handler invocation mechanism, re-render signals, and async architecture all correctly named. Gaps: Stage 4 misattributes initial routing to "Screen routes to focused widget" rather than `App.on_event()` — this is a material routing error (Screen handles the event only after bubbling, not as the primary router). The idle/timer rendering chain (Stage 6) is described only at the `UPDATE_PERIOD/Timer` level without the specific intermediate steps. These prevent D1=4 but the answer is substantially correct and useful. D1=3.

**D2 rationale:** One of three critical depth points established:
(1) Thread-to-asyncio bridge: inferred from `linux_driver.py` importing `threading.Thread` and `asyncio`-related symbols, with explicit hedge "exact method name not determinable without source." Not confirmed.
(2) Two-pass binding check: not established. Binding lookup described only generically via `BindingsMap`; the priority-first / non-priority-after-bubble ordering is not identified.
(3) Idle/timer-deferred rendering: `UPDATE_PERIOD` and `Timer` identified, but the specific chain (`check_idle()` → `_on_idle()` → `_check_refresh()` → `messages.Update` → `Screen._on_update()` → `_dirty_widgets` → `_update_timer` → `_on_timer_update()`) is not traceable from bundle imports alone and is not established. D2=2.

**D3 rationale:** Solo credit rule applies fully. The session maintained strict structural/heuristic confidence labeling throughout every claim. The 9-item "Bundle-Only Limitations" section names exactly the things the bundle cannot establish (function signatures, dispatch_key algorithm, focus tracking, render chain handler names, RenderCache invalidation, generator protocol, binding order, bubble-stop conditions, UPDATE_PERIOD value). The "Open Questions" section adds 9 more source-verification items. No overclaims. The session explicitly deferred on all behavioral sub-steps that require source reads. D3=3.

**D4 rationale:** 37 tool calls (Write=15, PowerShell=18, Glob=2, Read=2). Fifteen scripted bundle queries is high volume; however, each query addressed a distinct aspect (discovery → candidate files → class/global exports → import edges → driver details → parser/compositor → test inventory → messages/reactive → update/refresh → focus/timer → final checks), and the investigation log confirms each produced non-redundant output. Three additional inline queries before scripting. No wasted reads (skill files are appropriate for solo). For a bundle-only condition on a complex behavioral task, this volume is borderline but defensible. D4=2.

**D5 rationale:** Answer organized into 11 sections with clear headings. Confidence labeling (structural/heuristic) is applied consistently and makes the answer unusually auditable. Tables are effective. The investigation log and run metrics sections are unique among conditions and add genuine transparency. The answer is slightly verbose due to the 15-query inventory, but content density is high throughout. D5=2.

**Solo capability boundary:** Bundle correctly established: file map with LOC and importer counts; class names and inheritance hierarchy; import dependency graph; `_dispatch_key.py` as central dispatch imported by both `app.py` and `widget.py`; `_callback.invoke` as the handler invocation mechanism; `messages.Update/Layout` as re-render signals; `_compositor.py` as the compositing engine producing `Strip` output; async queue architecture; threading architecture; test inventory with LOC and import relationships; SCC membership of core modules. Bundle could not establish: exact function signatures, two-pass binding order, idle/timer rendering chain specifics, focus tracking data structure, render invalidation trigger, dispatch_key traversal algorithm, bubble-stop conditions.
**Error attribution:** Stage 4 routing attribution to "Screen" rather than "App" is a material inaccuracy in the answer, partially explained by the bundle not revealing which specific method of App initiates the forward. The session could not read `app.py`'s `on_event()` to verify. This is an out-of-contract limitation rather than a reasoning error; the session correctly flagged routing details as uncertain elsewhere.
**Representation impact:** minor — the routing attribution error is correctable from the bundle's evidence (App imports `dispatch_key`; Screen imports `walk_selectable_widgets`) if the session had pushed the inference further, but the bundle genuinely cannot confirm the `App.on_event()` routing mechanism.
**Postfix sensitivity:** medium — the routing attribution error (Screen vs. App as primary router) is a factual inaccuracy in the narrative that would remain regardless of bundle changes, as it requires reading `app.py`'s `on_event()` method.

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 2 | 2 | 14 | quantitative_structural_context |
| solo | 3 | 2 | 3 | 2 | 2 | 12 | — |

**Key finding for this task:** This behavioral_semantic task strongly favors source access — the three critical depth points (thread-asyncio bridge, two-pass binding order, idle/timer rendering chain) are all behavioral sub-steps invisible from import structure alone. Pviz achieved a near-perfect score (14/15) by reading 14 source files directly, using the bundle efficiently for navigation rather than content. Solo produced a high-quality structural map (12/15) with exemplary uncertainty calibration, correctly bounding what bundle data can and cannot establish, but could not close the D2 gap without source access. The 2-point gap (14 vs. 12) is entirely in D1 and D2, confirming that pviz's source reads drove the substantive completeness advantage on this task type.
