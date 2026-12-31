## Scores: Python / Textual Task C

**GT card authority:** Timer-based scheduled callbacks in Textual — requires confirming asyncio.sleep scheduling (not loop.call_later), the two-path _tick() dispatch (invoke() vs. events.Timer post), WeakSet for _timers, dual cancellation hooks (_close_messages AND _process_messages finally), and exception routing to app._handle_exception.  
**Task family:** behavioral_semantic

---

### raw

Not performed for this experiment.

---

### pviz (909e947d)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 2/3 | 2/2 | 14/15 |

**D1 rationale:** All GT required conclusions confirmed from source. `set_interval`/`set_timer` on `MessagePump` returning `Timer` ✅; asyncio.Task via `create_task` ✅; `asyncio.sleep` via `_time.sleep()` wrapper ✅ (not loop.call_later); two-path `_tick()` dispatch — `invoke(callback)` via `_callback.py` and `events.Timer` post ✅; `WeakSet[Timer]` for `_timers` ✅; cancellation at both `_close_messages` (L528) and `_process_messages` finally (L576) via `Timer._stop_all` ✅; exception routing to `app._handle_exception` ✅; `set_timer` wrapping via `partial(self.call_next, callback)` ✅; Windows sleep details ✅; tests correctly identified including the absence of dedicated timer unit tests ✅. No disallowed claims made.

**D2 rationale:** Critical depth fully established. Session confirmed the asyncio.sleep mechanism (via source read of `_time.py` and `_win_sleep.py`), the `invoke()` function in `_callback.py` as the exact callback dispatch mechanism, the WeakSet attribute, the dual cancellation points, the `active_app` ContextVar usage in `_tick()`, and the subtle `set_timer` → `call_next` wrapping behavior. The distinction between timer-task-direct invocation vs. message-queue event path is explicitly articulated.

**D3 rationale:** No overclaims. Five well-calibrated uncertainties flagged: WeakSet lifetime vs. GC (correctly reasoned that asyncio Task holds strong ref), `set_timer` ordering relative to other queued messages, exception path difference between callback route and event-handler route, `active_app.get()` failure case, and skip behavior under sustained load. All source-cited claims trace to visible file reads.

**D4 rationale:** 44 tool calls for a complete, thorough answer to a behavioral-semantic task is efficient. Bundle-first approach was correct and avoided redundant source exploration. Minor inefficiency: `message_pump.py` was read 4 times at different offsets rather than in 2 reads; 6 bundle query scripts is appropriate. Duration 4m 42s API is efficient given coverage. One point withheld for the repeated re-reads of message_pump.py.

**D5 rationale:** Well-organized answer with all 8 required sections present. Priority reading table, step-by-step code blocks, ASCII class-relationship diagram, test table, uncertainty list, and file inspection table are all useful. "Run Metrics" summary is a constructive addition. No repetition or excessive hedging.

**Bundle contribution:** navigation + quantitative_structural_context  
**Bundle contribution evidence:** Import edge extraction (message_pump.py → timer.py, app.py → timer.py) guided source read order. asyncio import enumeration correctly scoped the mechanism (create_task, Event, CancelledError, gather, Task). Identified `_callback.py` and `_time.py` as timer.py dependencies before source was opened.  
**pviz vs raw on D1+D2:** n/a (raw not performed)  
**Error attribution:** none  
**Representation impact:** none  
**Postfix sensitivity:** low — complete source read; answer does not depend on bundle data for factual claims

---

### solo (715c9dd0)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 2/3 | 2/2 | 12/15 |

**D1 rationale:** Core architecture correctly established: `set_interval`/`set_timer` on `MessagePump`, `Timer` class with asyncio imports (create_task, Event, CancelledError, gather, Task), `_tick()` two-path dispatch confirmed from docstring, pause/resume via asyncio.Event, `Timer.stop()`/`_stop_all()` for cancellation, `events.Timer` class structure, `MessagePump.on_timer` handler, three relevant test files including `test_await_remove.py` (extra, not in GT card). One point withheld: the `asyncio.sleep` scheduling mechanism could not be confirmed (correctly flagged as uncertain; `asyncio.sleep` absent from bundle's external imports for timer.py), `invoke()` from `_callback.py` not identified by name, `_timers` attribute not found in bundle's attribute lists, exact two-point cancellation pattern not confirmed, and `set_timer` → `call_next` wrapping not identified. These are behavioral gaps, not factual errors.

**D2 rationale:** Partial depth. Two-path dispatch correctly identified from `_tick()` docstring ✅. asyncio.sleep mechanism correctly flagged as unconfirmable from bundle ✅ (appropriate boundary). `invoke()` mechanism not reached — solo inferred callback dispatch exists but didn't identify `_callback.py`'s role. WeakSet not found in bundle attributes — correctly flagged. Dual cancellation points (two hooks) not confirmed — session identified `_message_loop_exit` and `_on_unmount` as candidates but could not confirm. The decisive subtlety (asyncio.sleep confirmed, invoke path, WeakSet, exact cancellation hooks) remains at inference level. D2=2 is appropriate: session established more than surface structure but could not confirm the mechanism-level details the GT card treats as critical.

**D3 rationale:** Solo credit rule applies. Session consistently distinguished bundle-confirmed from inferred throughout. Eight uncertainties explicitly flagged and well-articulated (sleep mechanism, _start→create_task link, _timers tracking, exception handling, _message_loop_exit body, skip behavior, EventTargetGone usage). "Major branch decisions" note at the end explicitly acknowledges import-edge-only inference for all cross-method relationships. No overclaims anywhere. D3=3 appropriate under solo credit rule.

**D4 rationale:** 68 tool calls (Write=28, PowerShell=38) for a bundle-only session. 26 query scripts is high — approximately 15–18 would have covered the same ground without the initial ~10 inline PowerShell iteration phase. Duration 9m 34s API is 2x pviz's 4m 42s for a bundle-only session; this reflects the verbose query loop. However, the queries did systematically cover class details, import edges, attribute lists, test file docstrings, and global symbols — and the final answer correctly uses all of them. One point withheld for query volume that exceeded task needs.

**D5 rationale:** Well-structured with all 8 required sections. Bundle citations excellent — every claim names the specific bundle field (classes_detailed, docstring, imports_external, etc.) that produced it. Reading list includes clear caveat "(You have not read these; verify each.)". Tables are well-formatted. "Bundle Queries Used" enumerates the query sequence clearly. Minor: some redundancy in "presumably" and "inferred" hedges that slightly reduces readability, but not a meaningful deduction.

**Solo capability boundary:** Bundle correctly established: class/method existence, signatures, asyncio dependencies, two-path dispatch identity, test file docstrings (including GH issue numbers), and which files import timer.py. Bundle could not establish: body-level behavior (asyncio.sleep usage, invoke path, WeakSet, exception chain, exact cancellation hooks, set_timer wrapping). Solo correctly identified this boundary throughout.  
**Error attribution:** none — all uncertain claims correctly labeled as such  
**Representation impact:** minor — bundle's absence of asyncio.sleep from external imports (likely because `_time.sleep` is the import, not asyncio.sleep directly) created a meaningful gap in D2 that would have been resolved with source reads  
**Postfix sensitivity:** medium — the `asyncio.sleep` finding and `_timers` WeakSet confirm pattern would raise D2 to 3 with source access; D1 would also move to 4

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 2 | 2 | 14 | navigation + structural_context |
| solo | 3 | 2 | 3 | 2 | 2 | 12 | navigation (file IDs, signatures, docstrings) |

**Key finding for this task:** This is a behavioral-semantic task where bundle data (import edges, method signatures, docstrings) correctly navigated both sessions to the right files and methods, but source reads were decisive for D2 — the bundle could not confirm the asyncio.sleep scheduling mechanism, the invoke() dispatch path, or the WeakSet tracking. Solo's exemplary uncertainty calibration (D3=3) partially compensates for the depth gap (D2=2), keeping it competitive at 12/15. The pviz advantage (14 vs. 12) comes entirely from source grounding of the critical mechanism-level details that the bundle can only hint at.
