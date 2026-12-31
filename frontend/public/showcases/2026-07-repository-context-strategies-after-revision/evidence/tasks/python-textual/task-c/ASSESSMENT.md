# Assessment: Python / Textual Task C

**Task:** Trace timer-based scheduled callbacks — `set_interval`/`set_timer` registration, scheduling mechanism, callback invocation, cancellation, exception handling, and tests.

**Conditions assessed:** pviz (909e947d), solo (715c9dd0). Raw was not performed for this experiment.

---

### pviz (909e947d)

**Approach:** Bundle-first, then targeted source reads. Session wrote 6 Python query scripts to interrogate `textual_bundle_standard.json`, extracted import edges and asyncio dependencies, then read 10 source files to confirm structural detail.

**Tool counts:** Read=13, Grep=9, Glob=4, Bash=9, Write=9  
**Source files read:**
- `src/textual/timer.py`
- `src/textual/_callback.py`
- `src/textual/_time.py`
- `src/textual/_win_sleep.py`
- `src/textual/message_pump.py` (read 4 times at different offsets)
- `src/textual/app.py`
- `src/textual/events.py`
- `src/textual/_context.py` (via Grep)
- `tests/test_call_x_schedulers.py`
- `tests/test_win_sleep.py`

**Bundle queries:** 9 Bash runs executing Python scripts against bundle (top-level keys, timer file search, Timer class globals, import edges, file-level importer counts, globals for message_pump/app/_callback/_time, discovery manifest)  
**Evidence mode:** source_plus_bundle

**What the session established:**
- `set_interval` (L418) and `set_timer` (L378) are on `MessagePump`, create `Timer` objects, add them to `self._timers` (a `WeakSet[Timer]`), and return the `Timer`.
- `Timer._start()` (L89) calls `asyncio.create_task(self._run_timer())`.
- `Timer._run()` (L150) loops using `asyncio.sleep()` via a platform-tuned `_time.sleep()` wrapper — not `loop.call_later`.
- `Timer._tick()` (L180) has two dispatch paths: Path A calls `await invoke(callback)` from `_callback.py` (handles both sync and async callables); Path B (no callback) posts `events.Timer` to the target widget's message queue.
- `asyncio.Event` (`_active`) implements pause/resume — `_run()` waits on it before and after sleep.
- Cancellation: `_close_messages()` (L528) and `_process_messages()` finally block (L576) both call `Timer._stop_all(self._timers)` which runs `asyncio.gather` over individual `stop_timer()` coroutines (cancel + await each task); `CancelledError` is caught and swallowed.
- Dead-target path: `Timer._tick()` catches `EventTargetGone` if the weakref target has been GC'd, and `_run()` breaks cleanly.
- Exception handling: non-cancellation exceptions in `_tick()` propagate to `app._handle_exception()`.
- `set_timer` specifically wraps the user callback as `partial(self.call_next, callback)` — so the original callback is queued via `call_next` rather than invoked directly in the timer task.
- Windows: `_time.sleep()` delegates to `_win_sleep.sleep()` using `kernel32.CreateWaitableTimerExW + WaitForMultipleObjects` with a cancel event — ensures timer tasks cancel immediately rather than blocking for the full interval.
- Active `app._exit` guard in `_tick()` prevents firing after shutdown.
- `active_app` context var used in `_tick()` to find the app, not the weakref target.
- Tests: `test_win_sleep.py` (timer cancellation regression, GH#2711), `test_call_x_schedulers.py` (adjacent: `call_later`/`call_after_refresh`). Session found no dedicated unit tests for `Timer._run()`, `_tick()`, pause/resume, or skip behavior.

**What the session missed or could not establish:**
- Nothing material. The answer covers every required conclusion from the GT card. The `set_timer` wrapping via `call_next` is a subtle implementation detail correctly identified. Tests section accurately notes the lack of dedicated timer unit tests.

**Confidence calibration:**
Excellent. Session appropriately flagged five uncertainties: WeakSet lifetime vs. GC (the asyncio Task holds a strong ref), `set_timer` ordering relative to other queued messages, exception path difference between callback vs. event-handler routes, `active_app.get()` failure case, and skip behavior under sustained load. No overclaims. All source-cited claims trace to visible file reads.

**Bundle contribution (pviz only):**
`navigation` + `quantitative_structural_context`. The bundle's import edges (timer.py → events.py, message_pump.py → timer.py, app.py → timer.py) directed the session to read files in logical priority order. The asyncio import enumeration from the bundle (create_task, Event, CancelledError, gather, Task) correctly scoped the asyncio mechanism before source was opened. Bundle identified `_callback.py` and `_time.py` as dependencies of `timer.py`, which guided reads that confirmed the `invoke()` and platform-sleep details. Without the bundle, the session would still have found these files but required more grep/glob iterations.

**Anomalies:**
None.

---

### solo (715c9dd0)

**Approach:** Pure bundle query loop. Session wrote 26 Python scripts querying the bundle, running them via PowerShell, with no source file reads.

**Tool counts:** Write=28, PowerShell=38, Glob=1, Bash=1  
**Source files read:** none  
**Bundle queries:** ~26 distinct query scripts + ~10 inline PowerShell python invocations = ~36 bundle query executions total  
**Evidence mode:** bundle_only

**What the session established:**
- `set_interval` (L418) and `set_timer` (L378) on `MessagePump` confirmed from bundle `classes_detailed`.
- `Timer.__init__` parameters including `TimerCallback` type alias (`Union[sync_callable, async_callable]`), `_active: asyncio.Event` (line 71, `cached_property`), `repeat`, `skip`, `pause`.
- `Timer._start` (L89), `_run_timer` (L143), `_run` (L150), `_tick` (L180) confirmed to exist.
- `_tick` docstring ("either call its callback, or sends an event to its target") correctly identifies the two-path dispatch.
- asyncio imports in `timer.py`: `create_task`, `Event`, `CancelledError`, `gather`, `Task` — all confirmed.
- `Timer.stop()` (L93), `Timer._stop_all()` (L103, async classmethod) confirmed.
- `events.Timer` class (events.py L723), inherits `Event`, stores `timer`, `time`, `count`, `callback` fields.
- `MessagePump.on_timer(event: events.Timer)` (L902) exists.
- Tests: `test_win_sleep.py` (cancellation regression GH#2711 with docstring), `test_call_x_schedulers.py`, `test_await_remove.py` (GH#2854, widget removal + timer).
- `screen.py` uses `set_interval` for update timer and tooltip timer.
- `Widget._message_loop_exit` (L4514) and `Widget._on_unmount` (L4849) as candidate teardown hooks.

**What the session missed or could not establish:**
- `asyncio.sleep` not in bundle's external imports for `timer.py` — session correctly flagged as unknown; the actual mechanism (whether `_time.sleep()` delegates to asyncio.sleep) required source verification.
- `_timers` attribute not found in any `classes_detailed.attributes` — session correctly flagged; it is actually a WeakSet on `MessagePump.__init__`.
- `_callback.py`'s `invoke()` function not identified as the mechanism by name — session knew a callback dispatch existed from `_tick` docstring but couldn't confirm implementation.
- Exact exception handling chain not confirmed — session correctly flagged this as heuristic.
- The `set_timer` wrapping as `partial(self.call_next, callback)` not identified — session only knew `set_timer` creates a one-shot timer.
- Windows sleep details not read (though `_win_sleep.py` correctly identified in the reading list).
- Session inferred `_close_messages` as a cancellation hook but could not confirm the exact two-cancellation-point pattern (`_close_messages` AND `_process_messages` finally block).

**Confidence calibration:**
Excellent. Solo consistently separated confirmed facts (bundle evidence) from inference (call-chain heuristics) and unknown (body-level behavior). Notably identified the absence of `asyncio.sleep` from external imports as meaningful and flagged it for verification. "Major branch decisions" section correctly acknowledges that all cross-method relationships are import-edge inferences, not confirmed call chains. No overclaims.

**Anomalies:**
Solo ran ~10 initial inline PowerShell python one-liners before switching to the Write+run script pattern, representing iteration overhead. Not anomalous, but contributes to the high tool-call count (68 total).

---

### Cross-condition comparison

**Convergence:** Both conditions converged on the same core architecture: `set_interval`/`set_timer` on `MessagePump` → `Timer` → asyncio Task → `_run()` loop → `_tick()` → two-path dispatch (direct callback or `events.Timer` post) → cancellation via `_stop_all`. Both correctly identified `test_win_sleep.py` and `test_call_x_schedulers.py` as relevant tests.

**Evidence that pviz found source raw missed (or vice versa):**
Raw was not performed. pviz uniquely confirmed via source reads:
1. `asyncio.sleep` IS the scheduling primitive (via `_time.sleep()` wrapper) — solo correctly flagged this as uncertain
2. The `invoke()` mechanism in `_callback.py` that handles both sync/async callables
3. `_timers` is specifically a `WeakSet[Timer]` on `MessagePump`
4. Cancellation occurs at TWO points: `_close_messages()` AND `_process_messages()` finally block
5. `set_timer` wraps user callback as `partial(self.call_next, callback)` — subtle behavioral difference
6. `active_app` ContextVar used in `_tick()` rather than the weakref target
7. Windows sleep implementation details (kernel32-based waitable timer)
8. Absence of dedicated timer unit tests (confirmed by source reads + test grep)

**Solo capability boundary for this task:**
Solo correctly established the structural skeleton: class names, method signatures, asyncio imports, event class fields, and test file identities with docstrings. It could not confirm body-level behavior (sleep mechanism, invoke path, exact exception chain, _timers attribute). Solo correctly bounded its uncertainty — no unsupported claims made. This is an exemplary solo run for a behavioral_semantic task.

**Condition ranking for this task:**
pviz > solo (no raw baseline). pviz produced a source-grounded, complete answer with every behavioral claim verified. Solo produced a structurally accurate skeleton with well-calibrated uncertainty. The gap is meaningful for D2 (pviz confirmed the asyncio.sleep path, invoke mechanism, and WeakSet) but solo's uncertainty calibration is as good as pviz's.
