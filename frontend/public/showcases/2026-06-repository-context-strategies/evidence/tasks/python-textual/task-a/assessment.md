# ASSESSMENT — Python/Textual Task A: Trace a Key Press From Input to Widget Re-render

**Conditions:** raw | pviz | solo  
**Source JSONL:** see task-A CLAUDE.md for file paths  
**Meta data:** raw: $2.77 / 9m 24s API / 94 tool calls; pviz: $1.83 / 7m 56s API / 57 tool calls; solo: $1.34 / 6m 5s API / 35 tool calls  
**has_subagents:** false (all three)

---

## Condition 1: RAW

### Session Overview
94 tool calls in 9m 24s API time — the highest tool count in the python_textual set. cwd: `textual-raw-agent/source` (full source available, no bundle).

### Tool Call Trace

**Phase 1 — Directory exploration (6 Bash/ls calls)**  
Started with 6 consecutive `ls` calls to navigate from the top-level agent directory down to `src/textual/`. This is pure orientation overhead with no information yield beyond what a single glob would have provided.

**Phase 2 — Core input pipeline (first 11 source reads)**  
Methodical reads: `driver.py`, `linux_driver.py`, `_xterm_parser.py`, `events.py`, `_dispatch_key.py`. These are the right files in roughly the right order. The raw agent immediately found the correct starting point.

**Phase 3 — Routing dead-end search (9 Grep + 3 Bash/grep calls before breakthrough)**  
The agent struggled to find how the App routes Key events to the focused widget. Multiple grep patterns attempted before finding the routing mechanism:
- `on_key|_on_key|focused|_post_message.*Key|handle_key|...`
- `focused.*post_message`, `_post.*key`, `InputEvent.*focused`
- `_on_input|on_input|InputEvent|_post_input|_dispatch_input`
- `_bubble_to|bubble_to` (3 separate attempts)
- `_forward_event|_post_event|key.*dispatch|dispatch.*key|bubble_to|_bubble_to`
- Bash grep for `def on_event|focused.*post|InputEvent|_dispatch.*event|_route|_forward`

Only after reading `message.py` did the agent connect `_bubble_to` to the routing chain and subsequently find `_forward_event` with a targeted grep. This represents the session's main dead-end cluster.

**Phase 4 — Message pump (4 reads of message_pump.py)**  
message_pump.py was read four times at different offsets. Each read targeted a specific range, suggesting progressive discovery rather than redundancy, but the multi-pass approach added ~10% to total reads.

**Phase 5 — App, Screen, Widget (multiple targeted reads)**  
After finding `_forward_event`, the agent read app.py twice (with targeted offsets for `on_event` and `_check_bindings`), screen.py three times (different sections), widget.py four times (refresh, _on_idle, _check_refresh, _on_key). Each read was justified; the multiple passes reflect the task's genuine complexity (10+ relevant file sections).

**Phase 6 — Compositor and re-render (2 reads _compositor.py, 2 reads app.py)**  
Read compositor sections for `render_update`, `update_widgets`. Read app.py `_display`. Appropriate targeting.

**Phase 7 — Tests (2 Bash/ls + reads)**  
Listed tests directory, then read several test files.

### Source Files Read
`driver.py`, `linux_driver.py`, `_xterm_parser.py`, `events.py`, `_dispatch_key.py`, `message_pump.py` (×4 offsets), `message.py`, `app.py` (×3 offsets), `screen.py` (×3 offsets), `widget.py` (×4 offsets), `_compositor.py` (×2 offsets), `reactive.py`, `pilot.py`, plus test files (`test_xterm_parser.py`, `test_message_pump.py`, `test_pilot.py`, `test_test_runner.py`, `test_keys.py`, `test_auto_refresh.py`, `test_binding.py`)

### Final Answer Analysis

**Correctness of core pipeline:**
- Stage 1 (run_input_thread → XTermParser.feed): ✓ correct, line numbers accurate
- Stage 2 (process_message → send_message → run_coroutine_threadsafe): ✓ correct
- Stage 3 (App.on_event, priority bindings BEFORE forward): ✓ correctly states priority binding check (L4136) precedes `forward_target._forward_event()` (L4138); `forward_target = self.focused or self.screen` correctly stated
- Stage 4 (Widget._forward_event = mark + post): ✓ correct; quotes actual code `event._set_forwarded() / self.post_message(event)`
- Stage 5 (Widget._on_key → handle_key → dispatch_key): ✓ correct; `dispatch_key.py:12` quoted correctly
- Stage 6 (bubbling via `_bubble_to`): ✓ correct; `message_pump.py:839` cited
- Stage 7 (App._on_key for non-priority bindings): ✓ correct; `app.py:4341` quoted
- Re-render path (refresh → _repaint_required → _on_idle → _check_refresh → Update → _dirty_widgets → timer → compositor → _display): ✓ fully correct

**Critical mechanism (priority binding order):** Explicitly and accurately described — "Priority bindings are checked first across the reversed `_binding_chain`."

**Line numbers:** Accurate throughout; all verified against source.

**Uncertainties listed:** Windows driver path not examined, MAX_FPS value not confirmed from constants.py, Kitty protocol terminal dependency, `UPDATE_PERIOD` / `MAX_FPS` values noted as unconfirmed. These are appropriate.

**Test identification:** Correctly identifies `test_message_pump.py` for dispatch_key tests; notes (correctly) there is no separate `test_dispatch_key.py`. Test identification is accurate.

**Answer discipline:** All 8 deliverables present. Well-organized tables. Section 9 (investigation log) is a nice bonus. Some redundancy between the step-by-step description and the class relationships diagram, but both add value.

### Evidence Quality
The routing dead-end cluster (9 grep attempts before finding `_forward_event`) was the main inefficiency. Once found, all subsequent reads were on-target. The final answer is fully source-grounded with accurate code snippets and line numbers.

---

## Condition 2: PVIZ

### Session Overview
57 tool calls in 7m 56s API time. cwd: `textual-pviz-agent` (source + PViz bundle available). Bundle scripts written and executed via PowerShell.

### Tool Call Trace

**Phase 1 — Bundle discovery (4 Glob + 4 inline Python scripts via PowerShell)**  
Located bundle JSON file via glob. Then four inline Python scripts probed the bundle structure:
- Script 1: Top-level structure (node count, edge format, key fields)
- Script 2: Keyword-filtered node listing (`key`, `input`, `event`, `render`, `dispatch`, `driver`) → returned 23+ relevant candidate files
- Script 3: Node metadata for identified core files (function lists, line numbers, import edges)
- Script 4: Method/function lists for key files

**Concrete bundle contribution:** The agent obtained a pre-filtered file list from the bundle in 2 scripts, whereas raw spent 6 ls calls just navigating the directory tree. The bundle provided function/method names with line numbers without requiring full source reads, enabling more targeted subsequent reads.

**Phase 2 — Targeted source reads (26 reads)**  
Using bundle metadata as a guide, the agent read:
- `_dispatch_key.py`, `driver.py`, `_xterm_parser.py`, `linux_driver.py` (×2 offsets), `message_pump.py` (×2 offsets) — core pipeline files
- `app.py` (×3 offsets — targeted at on_event, _check_bindings, _display), `screen.py` (×4 offsets), `widget.py` (×3 offsets) — routing files
- `_compositor.py`, `message.py`, `events.py` — supporting files
- `test_keys.py`, `test_keymap.py`, `test_input_key_movement_actions.py` — test files

**Phase 3 — Targeted greps (13 total)**  
Greps were well-targeted: `async def on_event|async def _on_key|def _forward_event`, `def render_update|def update_widgets|_dirty_regions`, `UPDATE_PERIOD|MAX_FPS`, etc. Only one dead end: edges query format mismatch (bundle used `src`/`dst` instead of `from`/`to`; agent diagnosed this and adapted).

**Phase 4 — Memory writes (2)**  
Agent wrote a memory entry about the keypress pipeline — standard session artifact, not relevant to assessment.

### Bundle Contribution
The bundle provided:
1. **File navigation** — keyword-filtered node list of 23 relevant files without directory exploration
2. **Method inventories** — function/method names with line numbers, allowing targeted reads of specific offsets rather than read-from-top exploration
3. **Import edges** — confirmed which files import which, supporting the routing diagram

The edge query dead end (empty result from wrong field names) is a minor failure that cost one extra diagnostic step. The agent diagnosed and worked around it.

**Bundle contribution rating:** `navigation` (faster file discovery) + `quantitative_structural_context` (method lists, line numbers).

### Final Answer Analysis

**Correctness of core pipeline:** Identical accuracy to RAW on all 7 stages. Line numbers match source throughout.

**Critical mechanism (priority binding order):** ✓ Correctly described: "priority bindings (those declared with `priority=True` in BINDINGS) are checked first... If no priority binding handles it, the event is forwarded."

**Widget._forward_event vs Screen._forward_event:** ✓ Correctly distinguishes — "Widget._forward_event marks the event forwarded... `focused._forward_event(event)` marks the event forwarded and posts it to the focused widget's queue." Does not confuse Screen's `_forward_event` with Widget's.

**Re-render path:** ✓ Complete and accurate; notes `_update_timer` started paused and resumed by `_on_idle`.

**Async detail:** PVIZ answer adds one accurate detail RAW omitted: `can_replace()` coalescing in the message loop (line 654). This is correct and comes from reading message_pump.py more carefully.

**Uncertainties:** Appropriately lists: Windows driver, Kitty terminal dependency, `can_replace` coalescing timing, bubbling scope (stop() may intercept). Good calibration.

**Answer discipline:** All 8 deliverables plus sections 9 (bundle queries) and 10 (run metrics). Slightly better organized than RAW with clearer stage labels. Minimal redundancy.

### Evidence Quality
57 calls vs 94 for raw, with identical answer quality. Bundle navigation replaced directory exploration and guided targeted reads. The pviz session was more efficient while reaching the same depth. No significant wasted effort after the edge-format dead end (1 diagnostic step).

---

## Condition 3: SOLO

### Session Overview
35 tool calls in 6m 5s API time. cwd: `textual-solo-agent` (bundle only; source files unavailable). All 35 tool calls are bundle JSON queries via inline Python scripts (Bash), plus 2 Glob calls for bundle discovery.

### Tool Call Trace

**Phase 1 — Bundle discovery (2 Glob)**  
Located the bundle JSON file.

**Phase 2 — Bundle structure exploration (Bash calls 1–5)**  
- Bundle top-level structure (node count, available fields, encoding)
- Keyword-filtered node listing (`key`, `input`, `event`, `render`, `dispatch`, `message`, `focus`) → found 70+ candidate files
- Node field structure sample
- Core file metadata for _dispatch_key.py, events.py, keys.py, message.py, message_pump.py, driver.py

**Phase 3 — Method/class extraction (Bash calls 6–20)**  
Incremental extraction of:
- App, Screen, Widget class methods with linenos and docstrings (from `classes_detailed`)
- LinuxDriver, WindowsDriver, XTermParser class structures
- MessagePump method list filtered to relevant handlers
- Message class attributes (bubble, stop, _bubble_to)
- _compositor.py Compositor methods
- _keyboard_protocol.py globals, _on.py, _callback.py, binding.py structures

**Phase 4 — Import graph queries (Bash calls 21–28)**  
Import edges between core files to understand the dependency chain and routing architecture. Confirmed that `_dispatch_key.py` has only 4 importers (message_pump.py, widget.py, app.py, test files), which correctly identifies it as a leaf.

**Phase 5 — Test file survey (Bash calls 29–33)**  
Queried bundle for test files with key/dispatch/focus/render in their names or node summaries.

**All bundle fields relied upon:** `functions_detailed`, `classes_detailed.methods`, `imports_all_raw`, `lineno`, `is_async`, `docstring`, `parameters`, `attributes`, `globals_detailed`, `scc_id`, `importers_count`

### Source Files Read
None — bundle-only condition.

### Final Answer Analysis

**Correct elements:**
- Six-stage flow summary: broadly correct structure
- `LinuxDriver.run_input_thread` as entry point: ✓
- `events.Key` class with `key`, `character` fields, `bubble=True`: ✓ (from bundle attributes)
- `dispatch_key` in `_dispatch_key.py` as key_<name> resolver: ✓
- `Widget._on_key` → `handle_key` → `dispatch_key(event)`: ✓ (from bundle methods)
- `Widget.refresh()` → `_repaint_required` flag → `_on_idle` → `_check_refresh` → `Update` → compositor: ✓ (inferred, matches source)
- `App._on_key(L4341)` and `App._check_bindings(L3966)`: ✓ (from bundle linenos)
- `asyncio.run_coroutine_threadsafe` for thread-safe posting: ✓ (from bundle `send_message` docstring)
- Bubbling via `Message.bubble` / `Message._bubble_to`: ✓ (from bundle Message class attributes)

**Material errors:**
1. **Routing path incorrect:** Stage 3 states "App.on_event delegates to `Screen._forward_event`, which routes the Key event to the currently focused widget." Source (app.py:4138) shows that for Key events, `App.on_event` calls `focused._forward_event(event)` directly (i.e., `Widget._forward_event`), not `Screen._forward_event`. Screen's `_forward_event` is a complex mouse-event routing function; Key events reach the screen only when nothing is focused. The solo agent likely inferred this from the import graph (Screen has `_forward_event` in its method list) without being able to read app.py's conditional logic.

2. **Binding check described as "parallel path":** Stage 4 states `App._check_bindings` runs "in parallel" with `_forward_event`. Source shows these are strictly sequential: priority bindings checked BEFORE forwarding; non-priority bindings checked AFTER the event bubbles back in `App._on_key`. This is not a parallel check — it's an ordered sequence with fundamentally different timing and semantics.

3. **XTermParser attribution blurred:** Stage 1 says "driver's `process_message` hook constructs an `events.Key` object (using key mappings from `keys.py` and `_keyboard_protocol.py`)." Source shows the Key object is constructed by `XTermParser.feed()` in `_xterm_parser.py`, not in `process_message`. The driver calls `process_message(event)` on an already-constructed event. This is a material misattribution of where parsing occurs.

**Partially hedged errors:** The uncertainty section (section 7) explicitly states: "Exact `App.on_event` body: The bundle confirms `App.on_event` exists at L4060... but the precise code showing whether it calls `Screen._forward_event` directly or through an intermediate is not in bundle fields." This hedge appropriately flags the error, but the main body still presents the incorrect routing as the primary description.

**Correctly calibrated claims:**
- All method existence, async-ness, line numbers, and call relationships are appropriately stated as bundle-verified
- Section 8 (Bundle-Only Limitations) explicitly states: "Method bodies are not available. Call sequences within `on_event`, `_forward_event`, or `dispatch_key` are inferred from import graphs and method naming — not confirmed from code."
- Claims with low confidence are marked as such in the run metrics section

**Test identification:** Correctly identifies `test_message_pump.py` for dispatch_key tests. Identifies binding inheritance, keymap, and focus tests relevant to the task. Also identifies `tests/text_area/test_edit_via_bindings.py:test_single_keypress_printable_character` — a useful practical test not named by raw or pviz.

**Answer discipline:** All 8 deliverables present. Clear uncertainty section. Explicit bundle-only limitations section. Well-organized.

### Evidence Quality
35 bundle queries, entirely incremental and targeted. No dead ends except the need to make multiple passes as new information revealed which fields to query next. Efficient given the constraint. The evidence footprint is proportionate to the bundle-only condition.

---

## Cross-Condition Comparison

| Aspect | RAW | PVIZ | SOLO |
|---|---|---|---|
| Core pipeline accuracy | Fully correct | Fully correct | Broadly correct; 3 material errors |
| Priority binding ordering | ✓ correct | ✓ correct | ✗ described as "parallel" |
| Widget._forward_event vs Screen | ✓ correct | ✓ correct | ✗ incorrect routing described |
| Re-render deferred mechanism | ✓ correct | ✓ correct | ✓ approximately correct |
| Key construction (XTermParser) | ✓ correct | ✓ correct | ✗ attributed to process_message |
| Evidence efficiency | Lower (dead-end cluster) | Higher (bundle targeted reads) | High (bundle-only, 35 calls) |
| Calibration | Good; appropriate hedges | Excellent; separates verified from inferred | Good; main body overclaims slightly, but uncertainty section explicitly flags the routing claim |
| All 8 deliverables | ✓ | ✓ | ✓ |
| Test identification accuracy | Accurate | Accurate | Accurate + one additional test identified |

### Bundle Contribution Assessment (PVIZ)
The bundle provided concrete value: keyword-filtered file lists replaced directory exploration (6 ls calls → 2 bundle queries), and method lists with line numbers enabled targeted reads at specific offsets rather than reading from file top. The pviz session used 37% fewer tool calls than raw while achieving equal answer quality. The edge format dead end (1 extra step) was minor.

**Bundle contribution: `navigation` + `quantitative_structural_context`**
**pviz_vs_raw on D1+D2: equal**

### Key Observations
- Task A is well-suited to source-based investigation; the routing mechanism (priority vs. non-priority binding ordering, Widget._forward_event vs Screen._forward_event distinction) requires reading app.py's conditional logic and cannot be reliably inferred from import graphs or method signatures alone.
- SOLO's main errors are precisely the call-ordering and conditional-dispatch facts that bundle metadata cannot resolve. The errors are correctly classified as "low/heuristic confidence" in solo's own uncertainty section.
- RAW's dead-end cluster (9 greps to find `_forward_event`) is the session's efficiency weakness but did not compromise answer accuracy.
- Both RAW and PVIZ independently arrived at identical factual claims with accurate line numbers, providing strong cross-validation.
