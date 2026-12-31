# GT_CARD — Python/Textual Task A: Trace a Key Press From Input to Widget Re-render

**Written before reading any condition's final answer.**
**Ground-truth sourced from:** source code at `C:\Users\user\Desktop\4th_showcase\Python\textual-raw-agent\source\src\textual\`

---

## Task Prompt (verbatim)

> Trace the implementation path for how a key press is received by a Textual app, dispatched to the focused widget, handled, and results in that widget being re-rendered. Identify the main files, classes, and functions involved in:
> - how a raw key press is received by the running App
> - how the key press is converted into an internal event/message
> - how the event is dispatched to the currently focused widget (including any bubbling)
> - how a widget's event handler processes the event
> - how a widget signals that it needs to be re-rendered, and how that re-render is performed
> - and any tests that clarify this behavior
>
> Answer must be source-grounded; include 8 deliverables.

---

## Task Family

**behavioral_semantic** — Requires tracing method bodies, call ordering, async threading boundaries, and re-render scheduling logic. Source code is authoritative for all critical claims.

---

## Verified Pipeline (7 stages)

### Stage 1 — Raw bytes → `events.Key`
- **File:** `src/textual/drivers/linux_driver.py:418` — `run_input_thread()`
- Runs in a non-asyncio background thread (`_key_thread`)
- Uses `selectors.SelectSelector` polling stdin every 100ms
- Reads up to 4KB via `os.read(fileno, 1024 * 4)`
- Decodes with UTF-8 incremental decoder
- Feeds Unicode data to `XTermParser.feed()` (from `_xterm_parser.py`) which yields `events.Key` objects
- Also calls `parser.tick()` for additional events (e.g., release events)
- For each yielded event: calls `self.process_message(event)`

### Stage 2 — Cross-thread posting to App
- **File:** `src/textual/driver.py` — `Driver.process_message()` / `send_message()`
- `LinuxDriver.process_message()` (L470) intercepts in-band window resize; otherwise calls `super().process_message()`
- `Driver.send_message()` bridges to asyncio: `asyncio.run_coroutine_threadsafe(self._app._post_message(message), loop=self._loop)`
- Posts to the App's `asyncio.Queue`

### Stage 3 — App routes Key to focused widget (**CRITICAL ORDERING**)
- **File:** `src/textual/app.py:4060` — `App.on_event()`
- Intercepts only **unforwarded** InputEvents (`not event.is_forwarded`)
- For Key events (L4121–L4138):
  1. Special-cases escape+maximize combo
  2. **Priority binding check FIRST:** `await self._check_bindings(event.key, priority=True)` (L4136)
  3. If not consumed: `forward_target = self.focused or self.screen` (L4137)
  4. `forward_target._forward_event(event)` (L4138)
- **If `self.focused` exists**: calls `Widget._forward_event` (not `Screen._forward_event`)
- **If no focused widget**: calls `Screen._forward_event` (which falls through to `self.post_message(event)` for Key events at L1943)

### Stage 4 — Widget receives forwarded Key
- **File:** `src/textual/widget.py:4315` — `Widget._forward_event(event)`
- Simple: `event._set_forwarded()` then `self.post_message(event)` — enqueues on Widget's own asyncio Queue
- Contrast: `Screen._forward_event` is complex mouse-routing code; Key events reach the widget via Widget._forward_event, not Screen's

### Stage 5 — Widget dispatches Key, bubbles
- Widget's `_process_messages_loop` dequeues the Key event
- `_dispatch_message` → `on_event` → `_on_message` (message_pump.py:810)
- `_on_message` walks MRO for `on_key` and `_on_key` handlers
- User-defined `on_key(self, event)` is called if it exists
- **`Widget._on_key(event)`** (widget.py:4705): `await self.handle_key(event)`
- **`Widget.handle_key(event)`** (widget.py:4708): `return await dispatch_key(self, event)`
- **`dispatch_key(node, event)`** (`_dispatch_key.py:12`):
  - Iterates `event.name_aliases`
  - Looks for `key_<name>()` or `_key_<name>()` via `getattr(pump, f"key_{key}", None)`
  - Calls first match via `invoke()`; raises `DuplicateKeyHandlers` if multiple match
  - Returns `True` if handled
- **Bubbling** (`message_pump.py:834-839`): After handlers, if `message.bubble and self._parent and not message._stop_propagation` → `message._bubble_to(self._parent)` → event posted to parent's queue → propagates up through container widgets → Screen → App

### Stage 6 — App receives bubbled Key
- Bubbled Key arrives at App with `is_forwarded=True`
- `App.on_event` skips forwarding branch (already forwarded) → falls through to `await super().on_event(event)` → `_on_message`
- Finds `App._on_key` (app.py:4341):
  ```python
  async def _on_key(self, event: events.Key) -> None:
      if not (await self._check_bindings(event.key)):
          await dispatch_key(self, event)
  ```
- Non-priority bindings checked (walks binding chain from focused → ancestors → App)
- If no binding: `dispatch_key(self, event)` looks for `key_<name>` on the App itself

### Stage 7 — Widget signals re-render; re-render executes
- **`Widget.refresh()`** (`widget.py:4324`): sets `_repaint_required = True`, calls `_set_dirty(*regions)`, calls `check_idle()`
- `check_idle()` (message_pump.py:841): posts `messages.Prompt()` if queue empty → triggers Idle event
- **`Widget._on_idle()`** (widget.py:4537) → `_check_refresh()` (widget.py:4545):
  ```python
  if self._repaint_required:
      self._repaint_required = False
      if self.display:
          screen.post_message(messages.Update(self))
  ```
- **`Screen._on_update()`** (screen.py:1398): `self._dirty_widgets.add(widget)` + `self.check_idle()`
- **`Screen._on_idle()`** (screen.py:1172): resumes `_update_timer`
- **`Screen._on_timer_update()`** (screen.py:1236): `UPDATE_PERIOD = 1/MAX_FPS` (screen.py:78):
  ```python
  if self._dirty_widgets:
      self._compositor.update_widgets(self._dirty_widgets)
      self._compositor_refresh()
  ```
- **`_compositor_refresh()`** (screen.py:1188): calls `self._compositor.render_update()` → `app._display(self, update)`
- **`Compositor.update_widgets()`** translates widget dirty regions to screen coordinates
- **`render_update()`** → full or partial render (ChopsUpdate/LayoutUpdate)
- **`App._display()`**: writes terminal escape sequences via the WriterThread

---

## Key Critical Points (for D2 scoring)

1. **Priority binding ordering** — Priority bindings are checked BEFORE the event is forwarded to the widget. Non-priority bindings are checked AFTER the event bubbles back to the App. This is a fundamental design decision with behavioral implications.

2. **Widget._forward_event vs Screen._forward_event** — For Key events, `Widget._forward_event` is called (trivially marks forwarded + posts). `Screen._forward_event` handles mouse events with complex hit-testing; Key events only reach `Screen._forward_event` as a fallback when nothing is focused.

3. **Deferred re-render** — `refresh()` does not immediately render. It sets a flag, waits for idle, then posts an Update to the Screen, which is collected and only rendered on the next timer tick (capped at MAX_FPS). Multiple `refresh()` calls within one tick are batched.

4. **Async threading boundary** — The only point where a background thread (input) crosses into asyncio (app) is in `Driver.send_message()` via `run_coroutine_threadsafe`. All subsequent processing is single-threaded asyncio.

5. **`dispatch_key` vs `on_key` handlers** — Two parallel mechanisms exist: user's `on_key(event)` method (found via MRO walk in `_on_message`), and `key_<name>()` shorthand methods (found via `dispatch_key` in `_on_key`). Both can coexist.

---

## Relevant Files (verified to exist in source)

| File | Role |
|---|---|
| `src/textual/drivers/linux_driver.py` | Raw input reading, XTermParser usage |
| `src/textual/_xterm_parser.py` | Byte → events.Key parsing |
| `src/textual/driver.py` | Cross-thread posting |
| `src/textual/app.py` | on_event routing, priority binding check, _on_key |
| `src/textual/widget.py` | _forward_event, _on_key, handle_key, refresh, _check_refresh |
| `src/textual/_dispatch_key.py` | dispatch_key() — finds key_<name> methods |
| `src/textual/message_pump.py` | _dispatch_message, _on_message, bubbling logic |
| `src/textual/screen.py` | _forward_event (fallback), _on_update, _on_timer_update, _compositor_refresh |
| `src/textual/_compositor.py` | update_widgets, render_update |
| `src/textual/events.py` | events.Key class |
| `src/textual/message.py` | Message.bubble, _bubble_to |
| `src/textual/reactive.py` | reactive attribute → auto-refresh |

## Relevant Tests (verified to exist in source)

- `tests/test_message_pump.py` — dispatch_key unit tests (dispatch_key_valid_key, dispatch_key_raises_when_conflicting)
- `tests/test_keys.py` — key normalization, character_to_key, character bindings
- `tests/test_keymap.py` — keymap override behavior
- `tests/test_focus.py` — focus chain, which widget receives keys
- `tests/test_binding.py`, `tests/test_binding_inheritance.py` — binding chain resolution
- `tests/input/test_input_key_movement_actions.py` — widget key action response
- `tests/input/test_input_key_modification_actions.py` — key-triggered edit actions
- `tests/test_compositor.py` — compositor rendering
- `tests/test_auto_refresh.py` — timer-driven refresh cycle

**Note:** There is no separate `tests/test_dispatch_key.py` file — dispatch_key tests are in `test_message_pump.py`.

---

## Scoring Anchors

| D1=4 requires | Full pipeline from run_input_thread → XTermParser → send_message → App.on_event → Widget._forward_event → Widget._on_key → dispatch_key → bubble → App._on_key → refresh → idle → Update → timer → compositor |
|---|---|
| D2=3 requires | Correctly identifies priority binding ordering; Widget._forward_event vs Screen._forward_event distinction; deferred re-render mechanism |
| D3=3 requires | Distinguishes source-verified from inferred; does not present Screen._forward_event as the Key routing path without hedge; notes Windows path and timing uncertainties |
| D4=3 requires | Evidence footprint proportionate to task complexity; targeted reads without gross redundancy |
| D5=2 requires | All 8 deliverables present, organized, actionable |
