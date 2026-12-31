# GT Card — Python / Textual — Task C
# Trace Timer-Based Scheduled Callbacks

**Written:** before reading any condition's final answer (ground truth sourced from task prompt + source verification)

---

## Task Prompt (extracted from raw JSONL, first user message)

> **Task C — Trace Timer-Based Scheduled Callbacks**
>
> A developer needs to understand how `set_interval` (or similar timer-based scheduling) registers a callback, how that callback is invoked on the configured schedule, and how it integrates with the app's event loop.
>
> Investigate the implementation path for this workflow. Identify the main files, classes, and functions involved in:
> - how `set_interval`/`set_timer`-style methods register a scheduled callback
> - what underlying mechanism (e.g. asyncio task, event loop primitive) performs the actual scheduling
> - how the callback is invoked when the timer fires
> - how a scheduled callback is cancelled (e.g. when a widget is removed/unmounted)
> - how exceptions raised in a scheduled callback are handled
> - and any tests that clarify this behavior

---

## Task Family

**behavioral_semantic** — requires reading method bodies, asyncio task creation, the sleep loop internals, the dual callback invocation paths, exception routing, and the widget removal/cancellation chain. Structural import data alone cannot confirm any of the behavioral sub-questions.

**Solo ceiling:** Architecture orientation plus candidate actors; cannot confirm behavioral details of the loop, exception routing, or the `set_timer` vs `set_interval` divergence.

---

## Ground Truth Facts (source-verified)

All claims verified against `source/src/textual/timer.py` and `source/src/textual/message_pump.py`.

### 1. Registration

`MessagePump.set_timer(delay, callback)` (line 378):
- Creates `Timer(self, delay, callback=partial(self.call_next, callback), repeat=0, ...)`
- Calls `timer._start()`, which calls `asyncio.create_task(self._run_timer(), name=self.name)`
- Adds `timer` to `self._timers` (declared as `WeakSet[Timer]` at message_pump.py:126)

`MessagePump.set_interval(interval, callback, repeat=0)` (line 418):
- Creates `Timer(self, interval, callback=callback, repeat=repeat or None, ...)`  
  Note: `repeat=0` from the caller is converted to `repeat=None` (infinite) via `repeat or None`
- Same `_start()` / `_timers.add()` sequence

**Critical distinction**: `set_timer` wraps the user callback as `partial(self.call_next, callback)`, so the user's callable runs via the message pump's `_next_callbacks` dequeue. `set_interval` passes the callback directly to the Timer.

### 2. Scheduling Mechanism

Each `Timer` object runs as its own `asyncio.Task` via `asyncio.create_task(_run_timer())`.

`Timer._run_timer()` (timer.py:143): wraps `_run()` and catches `CancelledError` silently.

`Timer._run()` (timer.py:150): the actual sleep loop:
```
await self._active.wait()           # blocks if paused (asyncio.Event)
start = _time.get_time()
while _repeat is None or count <= _repeat:
    next_timer = start + (count+1) * interval
    [skip fast-forward if behind]
    wait_time = max(0, next_timer - now)
    await sleep(wait_time)           # platform-specific
    count += 1
    await self._active.wait()
    if self._reset: …
    await self._tick(next_timer, count)
```

Platform-specific sleep (`_time.sleep`):
- **Windows**: `asyncio.create_task(win_sleep(secs))` — uses `WaitForMultipleObjects` with a high-resolution kernel timer
- **POSIX**: `await asyncio.sleep(secs - 0.0005)` — undershoots by 0.5ms to compensate for asyncio overhead

`_active` is a `cached_property` returning `asyncio.Event` (set unless `pause=True`).

### 3. Callback Invocation — Two Paths

`Timer._tick(next_timer, count)` (timer.py:180):

**Path A — callback set** (all `set_interval(callback=...)` and all `set_timer` calls):
```python
if self._callback is not None:
    await invoke(self._callback)
    # CancelledError re-raised; other exceptions → app._handle_exception(error)
```
For `set_interval`: callback is the user function; it runs **inside the timer's asyncio Task**.  
For `set_timer`: callback is `partial(call_next, user_fn)`, so `invoke()` calls `call_next(user_fn)`, which appends an `events.Callback` to `self._next_callbacks`. The actual user function runs later in `_flush_next_callbacks()` on the **message pump's asyncio Task**.

**Path B — no callback** (bare `set_interval(interval)` without callback):
```python
else:
    event = events.Timer(timer=self, time=next_timer, count=count, callback=None)
    self.target.post_message(event)
```
The widget/app's `on_timer` handler receives the event. At `MessagePump.on_timer()` (line 902), `event.callback is None` so nothing further is invoked — the user is expected to override `on_timer` in their subclass.

### 4. Cancellation

`Timer.stop()` (timer.py:93): sets `_active`, cancels `_task`, sets `_task = None`.

`Timer._stop_all(timers)` (timer.py:102): classmethod, cancels and awaits each timer concurrently via `asyncio.gather`.

**Widget removal path** (source-verified):
```
app._prune(widget) → widget.post_message(Prune())
Widget.on_prune(event)  [widget.py:4510]
  → await self._close_messages(wait=False)  [message_pump.py:528]
       → await Timer._stop_all(self._timers)
       → self._timers.clear()
```

`_process_messages()` `finally` block (line 574) also calls `Timer._stop_all(self._timers)` as a safety net if the message loop exits for any reason.

### 5. Exception Handling

| Path | Handling | Consequence |
|---|---|---|
| Callback in `_tick` (set_interval direct) | non-`CancelledError` → `app._handle_exception(error)` | Fatal (app exit) |
| `_flush_next_callbacks` (set_timer deferred) | exception → `app._handle_exception(error)` | Fatal (app exit) |
| `on_timer` callback path | exception → `raise CallbackError(...)` | Propagates up; effectively fatal |

`CancelledError` in `_tick` is always **re-raised**, not forwarded to `_handle_exception`.

### 6. Relevant Tests (source-verified)

- `tests/test_win_sleep.py` — regression test: app with 10-second timer exits quickly, confirming timer cancellation on shutdown
- `tests/test_call_x_schedulers.py` — `call_later`, `call_after_refresh` scheduler tests
- `tests/test_await_remove.py` — widget removal with simultaneous mounts (exercises prune/close path)
- **No dedicated `test_timer.py`** exists in the repo

---

## Critical Subtleties (D2 determinant)

1. **`set_timer` vs `set_interval` execution context divergence**: `set_interval` callbacks run inside the timer's asyncio Task (not the message pump task). `set_timer` callbacks run in the message pump task via `call_next`. This is a semantic difference with thread-safety implications.

2. **`repeat=0` semantics**: `set_interval(interval, repeat=0)` → `repeat or None` → `None` → infinite loop. This is the only way to create a forever-running interval.

3. **`WeakSet[Timer]` semantics**: If the caller drops all external references to a returned `Timer`, the `Timer` object could be GC'd from `_timers`. However, the asyncio Task holds no back-reference to `Timer`, so the task would continue running while `Timer` is orphaned from `_timers`.

4. **`_active` lazy init**: The `cached_property` is force-instantiated via `self._active` on the first line of `_run()` to ensure it's created in the asyncio task's event loop, not the calling thread.

---

## Authoritative Source Files

| File | Role |
|---|---|
| `src/textual/timer.py` | Timer class: constructor, `_start`, `_run`, `_run_timer`, `_tick`, `stop`, `_stop_all`, `pause`/`resume` |
| `src/textual/message_pump.py` | `set_interval`, `set_timer`, `_timers` (WeakSet), `_close_messages`, `on_timer`, `on_callback`, `_flush_next_callbacks` |
| `src/textual/_time.py` | Platform-specific `sleep` and `get_time` used by the loop |
| `src/textual/_win_sleep.py` | Windows high-resolution sleep implementation |
| `src/textual/_callback.py` | `invoke()` — handles sync/async, arity detection, slow-callback warning |
| `src/textual/events.py` | `events.Timer` and `events.Callback` event classes |
| `src/textual/widget.py` | `on_prune()` → `_close_messages()` for timer cancellation on removal |
| `src/textual/app.py` | `_handle_exception()`, `_prune()` |
