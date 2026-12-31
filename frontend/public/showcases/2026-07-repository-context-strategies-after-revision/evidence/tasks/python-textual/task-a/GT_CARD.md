## GT Card: Python / Textual Task A

**Task prompt (verbatim or condensed):** Trace a key press from receipt by the running App through dispatch to the focused widget and handler invocation, then through widget re-render. Identify main files, classes, and functions; cover async behavior, tests, and uncertainties.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
A key press flows through six stages: (1) a background OS thread in `LinuxDriver.run_input_thread()` reads raw bytes via `selectors.SelectSelector`; (2) `XTermParser.feed()` converts raw bytes to an `events.Key` object using ANSI/Kitty lookup tables; (3) `Driver.send_message()` crosses the thread boundary via `asyncio.run_coroutine_threadsafe()`, posting the `Key` event to the App's asyncio queue; (4) `App.on_event()` checks priority bindings first, then calls `focused_widget._forward_event(event)` (or `screen._forward_event` if nothing is focused); (5) the widget's message pump calls `Widget._on_key()` → `handle_key()` → `dispatch_key(self, event)`, which looks up `key_<name>` methods by name via `getattr`; the event then bubbles (Key.bubble=True) up the DOM through `_bubble_to(parent)` until App's `_on_key` checks non-priority bindings; (6) `widget.refresh()` sets `_repaint_required=True`, triggers `check_idle()` → `_on_idle()` → `_check_refresh()` which posts `messages.Update(widget)` to Screen; Screen's `_on_update()` accumulates `_dirty_widgets`, `_update_timer` fires `_on_timer_update()`, which calls `_compositor.update_widgets(dirty_widgets)` then `_compositor_refresh()` → `_compositor.render_update()` → `app._display()`.

**Critical depth point:**
Three non-obvious mechanisms must be established to score D2=3:
1. **Thread-to-asyncio bridge**: the input thread crosses into asyncio via `asyncio.run_coroutine_threadsafe()` in `Driver.send_message()` — not a simple queue.put().
2. **Two-pass binding check**: App checks priority bindings *before* forwarding to the focused widget, then non-priority bindings are checked *after* bubbling back up to App — the order is consequential for binding precedence.
3. **Idle/timer-deferred rendering**: `refresh()` does not render immediately; it defers through `check_idle()` → `_on_idle()` → `messages.Update` → Screen accumulates dirty set → `_update_timer` fires → compositor runs. The render is deliberately rate-limited.

**Required conclusions:**
- Input read loop runs on a background OS thread (not the asyncio loop).
- `XTermParser` converts raw bytes to `events.Key` objects.
- `Driver.send_message()` bridges thread→asyncio via `asyncio.run_coroutine_threadsafe()`.
- `App.on_event()` is the key-routing entry point; it checks priority bindings before forwarding.
- `_forward_event()` marks the event forwarded and posts it to the focused widget's queue.
- `dispatch_key()` (`_dispatch_key.py`) is the `key_<name>` method lookup engine; it is used by both App and Widget.
- `Key` has `bubble=True`; after handling, the event propagates up through DOM parents via `_bubble_to()`.
- `widget.refresh()` sets a dirty flag and defers via idle machinery — rendering is timer-gated.
- Screen's compositor (`_compositor.py`) computes line diffs and writes `Strip`-based output through the driver's writer thread.

**Disallowed claims:**
- That Screen (rather than App) is responsible for the initial key routing to the focused widget.
- That `refresh()` triggers immediate rendering (it is deferred via idle and timer).
- That bubbling requires explicit return values from handlers (it is controlled by `event.bubble` and `event._stop_propagation` flags).
- Conflating `dispatch_key()` (key_<name> method lookup) with `_check_bindings()` (binding string lookup); these are separate paths.

**Acceptable evidence by condition:**
- raw: n/a (not performed in this experiment)
- pviz: Source reads of core files (`_dispatch_key.py`, `app.py`, `message_pump.py`, `widget.py`, `screen.py`, `driver.py`, `linux_driver.py`, `events.py`, `message.py`) plus bundle queries for navigation. Line-level claims are expected and verifiable.
- solo: Structural import-based inference is acceptable. Bundle can establish file LOC, class names, import relationships, and which files import `dispatch_key`. Exact function bodies, line numbers, and internal algorithms require explicit uncertainty statements.

**Known representation limits:**
The bundle carries import edges, class names, globals, LOC, and importer counts — but not function bodies, line numbers, parameter names, or return values. The full rendering sub-chain (exact handler names in Screen, `_on_update` method, dirty-widget accumulation logic) is not verifiable from import structure alone. The two-pass binding order (priority-first, then post-bubble) is a behavioral subtlety that requires reading `app.py`.

**Expected solo ceiling:**
Solo can correctly name the key files (`_dispatch_key.py`, `_xterm_parser.py`, `message_pump.py`, `screen.py`, `widget.py`, `_compositor.py`), identify that `_dispatch_key.dispatch_key` is imported by both `app.py` and `widget.py`, confirm the async event queue architecture, identify `messages.Update`/`messages.Layout` as re-render signals, and enumerate relevant tests by name. Solo cannot establish the thread-to-asyncio bridge mechanism specifically, the two-pass binding order, or the exact idle/timer rendering chain without explicit caveats.

**Source authority:**
- `src/textual/_dispatch_key.py` — central dispatch function (68 LOC)
- `src/textual/app.py` — `on_event()`, `_check_bindings()`, `_on_key()` (routing logic)
- `src/textual/message_pump.py` — `_on_message()`, `_process_messages_loop()`, bubbling at ~line 834
- `src/textual/widget.py` — `_on_key()`, `handle_key()`, `refresh()`, `_check_refresh()`, `_on_idle()`
- `src/textual/screen.py` — `_on_update()`, `_on_idle()`, `_on_timer_update()`, `_compositor_refresh()`
- `src/textual/drivers/linux_driver.py` — `run_input_thread()`, `asyncio.run_coroutine_threadsafe` usage
- `src/textual/driver.py` — `send_message()`, `process_message()`
- `src/textual/_xterm_parser.py` — `feed()`, `_parse_extended_key()`
- `src/textual/events.py` — `Key` class with `bubble=True`
- `tests/test_message_pump.py` — `dispatch_key` unit tests, `DuplicateKeyHandlers`
