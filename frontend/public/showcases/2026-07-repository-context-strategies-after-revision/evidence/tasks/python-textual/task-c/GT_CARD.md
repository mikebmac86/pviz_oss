## GT Card: Python / Textual Task C

**Task prompt (condensed):** Trace the implementation path for `set_interval`/`set_timer`-style timer callbacks in Textual: how they register, what asyncio mechanism schedules them, how the callback fires, how cancellation works (especially on widget unmount), how exceptions are handled, and which tests cover this behavior.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
`set_interval` and `set_timer` are methods on `MessagePump` (the common base class for `App`, `Screen`, and `Widget`). They create `Timer` objects (from `src/textual/timer.py`) and start them as asyncio Tasks that loop on `asyncio.sleep(interval)`. When the sleep completes, the Timer invokes the callback — either synchronously or with `await` — through the message pump's `_invoke` machinery. Each `MessagePump` tracks its own timers; on shutdown/unmount, all timers are cancelled.

**Critical depth point:**
The Timer does NOT post a `Timer` message into the message queue for dispatch — the callback is invoked directly from within the Timer's asyncio Task using the owning message pump's `_invoke` (or equivalent) method. This means callback execution happens in the asyncio Task's coroutine context, not via the normal message-dispatch path. The distinction matters for understanding ordering, cancellation, and exception propagation. Exception handling is not delegated to the standard `on_error` path automatically; the Timer's run loop catches `CancelledError` (for graceful stop) and routes other exceptions to the app's error handler.

**Required conclusions:**
- `set_interval` and `set_timer` live on `MessagePump` and return a `Timer` object
- `Timer` runs as an asyncio Task (created via `asyncio.create_task` or the event loop)
- Scheduling uses `asyncio.sleep(interval)` in a loop (not `loop.call_later` or similar)
- The callback is invoked via the message pump's `_invoke` method (handles both sync and async callables)
- `Timer.stop()` cancels the asyncio Task; `asyncio.CancelledError` is caught and swallowed for graceful teardown
- When a widget is unmounted, `MessagePump._stop_timers()` is called (or equivalent), which calls `stop()` on all timers
- The `_timers` collection in `MessagePump` tracks active timers
- Exception handling in the callback is caught within the Timer task and forwarded to the app's `_handle_exception`
- Tests exist in `tests/test_timer.py` (or similar) that cover firing, cancellation, and scheduling

**Disallowed claims:**
- That timers use `loop.call_later` or `loop.call_at` (they use asyncio.sleep)
- That timer callbacks are dispatched as Textual `Message` objects through the normal event queue
- That exception handling in timer callbacks uses the standard `on_error` widget handler
- That `set_timer` and `set_interval` are on `App` directly (they are on `MessagePump`)

**Acceptable evidence by condition:**
- raw: Direct source reads of `timer.py`, `_message_pump.py`, relevant test files
- pviz: Bundle queries locating `Timer`, `set_interval`, `set_timer`, `_stop_timers` nodes/edges, then source reads to confirm
- solo: Bundle queries only; may correctly identify file locations and method names but cannot confirm callback invocation path without reading source

**Known representation limits:**
The pviz bundle can represent class/function membership and call relationships but may not fully capture the asyncio task lifecycle (create_task → CancelledError handling) or the exact exception forwarding path without source reads.

**Expected solo ceiling:**
Solo can identify `Timer` class, `set_interval`/`set_timer` on `MessagePump`, the use of `asyncio.sleep`, and file locations. It may struggle to confirm the exact `_invoke` pattern, exception handling chain, and widget lifecycle integration without reading actual source code.

**Source authority:**
- `src/textual/timer.py` — Timer class, `_run` coroutine, `stop`, `pause`, `resume`
- `src/textual/_message_pump.py` — `set_interval`, `set_timer`, `_timers`, `_stop_timers`, `_invoke`
- `tests/test_timer.py` (or `tests/css/test_timer.py`) — behavioral tests
