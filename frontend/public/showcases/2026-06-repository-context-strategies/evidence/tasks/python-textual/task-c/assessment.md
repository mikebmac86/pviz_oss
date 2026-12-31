# Assessment — Python / Textual — Task C
# Trace Timer-Based Scheduled Callbacks

**Conditions assessed:** raw, pviz, solo  
**Task family:** behavioral_semantic  
**Assessment date:** 2026-06-23

---

## RAW Condition

**JSONL:** `python_textual_raw_taskC_run1_5462c616.jsonl`  
**Lines:** 100  
**Working directory:** `C:\Users\user\Desktop\4th_showcase\Python\textual-raw-agent`

### Tool call sequence

| Turn (line) | Tool | Target / Input |
|---|---|---|
| 10 | Bash | `ls source/` — directory listing |
| 12 | PowerShell | `Get-ChildItem source/` — fallback listing |
| 14 | PowerShell | `Get-ChildItem source/src/` |
| 16 | PowerShell | `Get-ChildItem source/src/textual/` — spotted `timer.py` |
| 24 | Read | `source/src/textual/timer.py` |
| 26 | Read | `source/src/textual/_sleep.py` — found to be diagnostics, not production |
| 30 | Read | `source/src/textual/_time.py` |
| 32 | Read | `source/src/textual/message_pump.py` (first pass) |
| 41 | Read | `source/src/textual/_callback.py` |
| 43 | Read | `source/src/textual/_win_sleep.py` |
| 46 | Grep | `class Timer` |
| 47 | Glob | `**/*timer*` |
| 50 | Read | `source/src/textual/events.py` (partial) |
| 52 | Glob | `**/*timer*` (repeat) |
| 58 | Glob | `**/*interval*` |
| 60 | PowerShell | test files for timer/interval |
| 63 | Grep | `set_interval\|set_timer\|Timer` across tests |
| 65 | Read | `tests/test_call_x_schedulers.py` |
| 67 | Read | `tests/test_win_sleep.py` |
| 69 | Grep | `set_interval\|set_timer` across source |
| 72 | Grep | `_handle_exception` |
| 78 | Read | `source/src/textual/app.py` (partial, lines around `_handle_exception`) |
| 82 | Grep | `_close_messages\|_stop_all\|_timers` |
| 84 | Grep | `Prune\|_close_messages` |
| 87 | Grep | `class Prune` |
| 89 | Read | `tests/test_await_remove.py` |
| 92 | Read | `source/src/textual/message_pump.py` (second pass — `call_next` / `set_timer`) |

**Searches:** ~12 distinct search operations  
**Files read:** 11 files opened  
**Files relied on in answer:** 8  
**Dead ends noted:** `_sleep.py` identified as a diagnostics/profiling script, not production sleep; `widget.py` and `messages.py` accessed via grep only

### Source files read

- `timer.py` ✓  
- `_sleep.py` (dead end — profiling script)  
- `_time.py` ✓  
- `message_pump.py` (two reads) ✓  
- `_callback.py` ✓  
- `_win_sleep.py` ✓  
- `events.py` (partial) ✓  
- `app.py` (partial) ✓  
- `tests/test_call_x_schedulers.py` ✓  
- `tests/test_win_sleep.py` ✓  
- `tests/test_await_remove.py` ✓

### Final answer quality

**Correctness:** All key claims are source-verified correct:
- `asyncio.create_task(_run_timer())` confirmed
- `set_timer` wraps via `partial(self.call_next, callback)` confirmed
- `set_interval` passes callback directly, `repeat=repeat or None` confirmed
- `_timers: WeakSet[Timer]` confirmed
- `on_prune → _close_messages → Timer._stop_all` confirmed
- Exception path → `app._handle_exception()` (fatal) confirmed
- Platform-specific sleep (Windows vs POSIX) confirmed

**Critical depth:** Captures both key subtleties:
1. `set_interval` runs callback in timer's asyncio Task; `set_timer` defers to message pump via `call_next` — this is the decisive behavioral distinction
2. `repeat=0` in `set_interval` → `repeat or None` → infinite, non-obvious from the API

**Exception handling nuance:** Correctly distinguishes callback path (`_tick` → `_handle_exception`) from `on_timer` path (raises `CallbackError`). Notes the difference as a runtime question — which is appropriately calibrated (CallbackError also results in fatal behavior, but through a different exception type).

**Tests:** Correctly identified `test_win_sleep.py`, `test_call_x_schedulers.py`, `test_await_remove.py`, and noted no dedicated `test_timer.py` exists.

**Minor weaknesses:**
- Two Glob `**/*timer*` calls with identical pattern — a small efficiency waste
- `_sleep.py` was read before checking whether it was production code

**Uncertainty statements:** Appropriately flagged 5 runtime uncertainties:
1. `set_interval` callback thread safety (runs in timer task)
2. `WeakSet` GC behavior for dropped Timer references
3. `EventTargetGone` cleanup behavior
4. Skip logic overshoot risk under high CPU
5. Exception handling difference between `on_timer` vs direct callback paths

**Confidence calibration:** Good. Labeled inferences vs source-confirmed facts. The one area where it slightly over-hedges is on the `on_timer` vs. `_tick` exception difference — both paths ultimately go to `_handle_exception` per source, so the difference is less significant than implied, but the hedge is not harmful.

**Answer structure:** Excellent. Covers all 8 required sections (summary, reading list, implementation path, relationships, async specifics, tests, uncertainties, files inspected). Well-organized with code blocks, tables, and ASCII relationship diagrams. No padding.

**Evidence footprint:** Proportionate for raw/behavioral_semantic. 12 searches and 11 files for a moderately deep async system is tight but not wasteful.

---

## PVIZ Condition

**JSONL:** `python_textual_pviz_taskC_run1_9151c515.jsonl`  
**Lines:** ~135+ (wall time 53m 18s; API time 4m 0s — assessor idle; use API time only)  
**Working directory:** `C:\Users\user\Desktop\4th_showcase\Python\textual-pviz-agent`

### Tool call sequence

**Phase 1 — Bundle queries** (7 Bash scripts against `textual_bundle_standard.json`):
1. Located bundle (Glob `**/*.json`)
2. Queried timer/scheduling related nodes → found `timer.py`, `message_pump.py`, `test_call_x_schedulers.py` etc.
3. Queried Timer class details (methods, imports_external, line numbers)
4. Queried MessagePump timer methods
5. Queried import edges (who imports timer.py)
6. Queried node globals for timer.py
7. Queried SCC membership and risk data

**Phase 2 — Source reads** (5+ grep passes + file reads):
| Tool | Target |
|---|---|
| Read | `source/src/textual/timer.py` |
| Read | `source/src/textual/_callback.py` |
| Bash grep | `set_interval\|set_timer\|Timer\|_timers\|_callbacks` in message_pump.py |
| Read (×5) | `source/src/textual/message_pump.py` (multiple sections) |
| Bash grep | `class Timer\|class Callback` in events.py |
| Read (×2) | `source/src/textual/events.py` (two passes) |
| Read | `source/src/textual/_time.py` |
| Read | `tests/test_call_x_schedulers.py` |
| Bash grep | `set_interval\|set_timer` in tests/ |
| Bash grep | timer-related test files |
| Read | `tests/test_win_sleep.py` |
| Read | `tests/test_await_remove.py` |
| Read (×2) | `source/src/textual/message_pump.py` (_process_messages_loop sections) |
| Bash grep | `_handle_exception` in app.py |
| Read | `source/src/textual/app.py` (partial) |
| Bash grep | `_close_messages/_timers/set_interval/unmount` in dom.py |
| Bash grep | `_close_messages/_timers` in app.py |
| Read (×2) | `source/src/textual/app.py` (additional sections) |
| Bash grep | `on_prune/_on_prune` in widget.py |
| Read | `source/src/textual/widget.py` (partial) |
| Read | `source/src/textual/message_pump.py` (set_timer confirmation pass) |

**Bundle queries used in answer:** 7  
**Source files read:** 9 files  
**Grep/search passes:** 5 Bash grep passes + source reads = ~15 total evidence operations

### Bundle contribution assessment

The bundle correctly identified `timer.py` as the primary target (via keyword search for timer/schedule-related nodes) and confirmed the import graph (who imports timer.py). However:

- The raw condition also located `timer.py` quickly (within the first 4 tool calls) via a simple directory listing of `src/textual/`.
- Bundle navigation did not reduce the source read count — pviz read 9 files; raw read 11. The reduction is marginal.
- Bundle-identified structural metrics (SCC membership, importers count, risk scores) were not meaningfully cited in the final answer, which focused on behavioral source facts.
- No source/bundle discrepancy was discovered or exploited.

**Bundle contribution: navigation** — provided correct initial orientation to `timer.py` and confirmed import structure, but did not materially shorten the investigation. The pviz condition read essentially the same source files as raw.

### Final answer quality

The pviz final answer is substantively equivalent to the raw answer, with one notable addition:
- More detail on `_active` `cached_property` lazy instantiation quirk (the `self._active` force-init line in `_run()`)
- Slightly more explicit on `repeat=0` → `None` → infinite behavior
- More complete widget.py read (actually verified `on_prune` body rather than grep-only)

**Correctness:** All major claims correct and source-verified. Equivalent coverage to raw.

**Critical depth:** Both key subtleties (`set_timer` vs `set_interval` execution context; `repeat or None` semantics) correctly identified and source-confirmed.

**Exception handling:** Correctly identified that `_flush_next_callbacks` also goes to `app._handle_exception`, making both paths fatal. Slightly more complete than raw on this point.

**Uncertainty statements:** 5 runtime uncertainties listed, including the `_active` initialization window (not in raw) — a genuine subtlety.

**Evidence footprint:** More operations than raw (15+ vs 12) but partly due to multi-pass reads of message_pump.py (5 reads of the same file for different sections). Some redundancy, but not excessive given the complexity of the file.

**Answer structure:** Matches raw in completeness and organization. Adds slightly more explicit "run metrics" (bundle vs source split).

---

## SOLO Condition

**JSONL:** `python_textual_solo_taskC_run1_329342e8.jsonl`  
**Lines:** 165  
**Working directory:** `C:\Users\user\Desktop\4th_showcase\Python\textual-solo-agent`

**Note for this condition prefix:** The prompt was prepended with the standard harness NOTE FOR THIS CONDITION framing instructing the agent to use bundle-only mode. This is a known harness artifact (skill-vocabulary asymmetry), not evidence of bundle quality.

### Tool call sequence

All tool calls are Bash scripts querying `textual_bundle_standard.json`. No source files read.

~40 bundle query scripts executed across:
1. Bundle structure exploration (top-level keys, schema version, meta)
2. Timer/schedule node search → found `timer.py`, `message_pump.py`, clock files, test files
3. `timer.py` node details — LOC, classes, globals, imports_external, classes_detailed
4. `Timer` class methods (each method name, line number, decorators)
5. `message_pump.py` node — `set_timer`, `set_interval`, `call_later`, `on_timer` method listing
6. `events.py` — `events.Timer` and `events.Callback` class details
7. `messages.py` — `InvokeLater` message
8. `dom.py` — `DOMNode(MessagePump)` inheritance
9. `screen.py` — `_on_timer_update`, `_update_timer` (screen-level timer integration)
10. `app.py` — `_exception_event`, asyncio loop wiring
11. `clock.py` — ruled out as direct timer dependency (not in timer.py imports)
12. `_animator.py` — imports timer.py; different concern
13. Import edges (who imports timer.py)
14. SCC membership and size confirmation
15. Test node details — `test_call_x_schedulers.py`, `test_auto_refresh.py`

**Bundle queries written/used:** 22  
**Source files read:** 0  
**High-confidence claims:** 18 (method names, line numbers, import lists, class hierarchy)  
**Inference claims:** 9 (asyncio.create_task in _start, asyncio.Event = pause gate, asyncio.gather in _stop_all)

### Final answer quality

**What the bundle could and did establish:**
- `Timer` class exists in `timer.py` with `_start`, `_run`, `_run_timer`, `_tick`, `stop`, `_stop_all` methods ✓
- `TimerCallback` type alias at line 23 ✓
- `EventTargetGone(Exception)` class ✓
- `asyncio.create_task`, `asyncio.CancelledError`, `asyncio.Event`, `asyncio.gather`, `asyncio.Task` all imported by `timer.py` ✓
- `set_timer` (line 378) and `set_interval` (line 418) in `message_pump.py` ✓
- `on_timer` (line 902), `call_later` (line 490), `_flush_next_callbacks` (line 695) ✓
- `WeakSet` imported by `message_pump.py` ✓
- `events.Timer(Event)` class and `events.Callback(Event)` class ✓
- `messages.InvokeLater(Message)` ✓
- `screen.py` integrates `_update_timer` and `_on_timer_update` ✓
- `test_auto_refresh.py` identified (not cited in raw) — a valid additional test ✓

**What the bundle could NOT confirm:**
- `set_timer` wraps via `partial(call_next, callback)` — inferred but not confirmed (bundle has no method bodies)
- `set_interval` passes callback directly vs. wrapping — not determinable
- `repeat=0` → `repeat or None` → infinite semantics — unknown
- The precise sleep mechanism (_win_sleep path vs asyncio.sleep) — clock.py correctly ruled out; but _time.py, _win_sleep.py not queried
- Exception routing difference between direct-callback path and on_timer path
- Exact structure of `_close_messages` → `_stop_all` chain

**Calibration quality:** Excellent. The answer clearly labels what is "bundle-confirmed" vs "inference." Uncertainty section lists 6 substantive open questions — all legitimate. The solo answer correctly says it cannot confirm `set_timer` vs `set_interval` behavioral distinction without source.

**Key solo-correct structural claims:**
- Identified the `on_prune` → `_close_messages` pathway exists (named in methods list)
- `Timer` uses weakref for target, `asyncio.gather` for bulk cancellation
- `EventTargetGone` exception for dead target
- `clock.py` correctly ruled out (not in timer.py imports)

**Key solo-wrong or unresolved claims:**
- Says "on_timer invokes the user-supplied callback" — suggests callback always invoked via on_timer, missing the direct-invoke path in `_tick`
- Cannot confirm `set_timer` is one-shot and `set_interval` repeats (listed as uncertainty #2)
- Misses `_time.py` / `_win_sleep.py` entirely (platform-specific sleep not in bundle navigation)
- Solo's Step 4 (`Timer._tick`) says "tick fires on each interval... posts an events.Timer event to the target" — this is only one of two paths; it presents the no-callback path as the primary path, which inverts the reality for most usages

**Evidence footprint:** 22 bundle queries for a behavioral_semantic task is proportionate for the solo condition. All queries were purposeful and the results were actually used in the final answer.

**Answer structure:** Excellent. 11 sections covering all required output items. Tables for reading list, tests, async behavior, and files inspected. Bundle-only limitations section (section 9) is appropriate and well-written.

---

## Cross-Condition Comparison

| Dimension | raw | pviz | solo |
|---|---|---|---|
| Found primary files (`timer.py`, `message_pump.py`) | Yes (turn 3, directory listing) | Yes (turn 2, bundle query) | Yes (bundle keyword search) |
| Confirmed `set_timer` wraps via `call_next` | Yes (source) | Yes (source) | No (inference only, listed as uncertainty) |
| Confirmed `repeat or None` infinite semantics | Yes (source) | Yes (source) | No (listed as uncertainty) |
| Platform-specific sleep | Yes (`_time.py` + `_win_sleep.py` read) | Yes (same) | No (not in bundle nav) |
| `on_prune → _close_messages` cancellation chain | Yes (grep + test) | Yes (widget.py read) | Inferred (method names in bundle) |
| Exception → `app._handle_exception` (fatal) | Yes (source) | Yes (source) | Partially (CallbackError known; _handle_exception inferred) |
| Identified no dedicated `test_timer.py` | Yes | Yes | Yes |
| `test_auto_refresh.py` cited | No | No | Yes (bundle finds this) |
| _active lazy-init subtlety | No | Yes (pviz adds this) | No |
| Evidence footprint | ~12 ops, 11 files | ~15 ops (bundle + source) | 22 bundle queries, 0 source |

**pviz vs raw:** pviz achieves equivalent correctness with marginally fewer source reads, using the bundle for initial orientation. The difference is small (bundle identified `timer.py` in query 2 vs. raw found it in turn 3-4 via directory listing). Bundle contribution is real but minimal — navigation only.

**solo vs raw/pviz:** Solo correctly identifies the actors and architecture but cannot confirm the behavioral divergence between `set_timer` and `set_interval` callback invocation paths — the task's critical subtlety. The summary in solo presents the no-callback `events.Timer` path as the primary execution path, which is inverted from how most real-world timer usage works. This is the key gap.
