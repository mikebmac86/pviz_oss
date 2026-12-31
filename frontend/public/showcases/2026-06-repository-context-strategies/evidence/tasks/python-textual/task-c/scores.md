# Scores — Python / Textual — Task C
# Trace Timer-Based Scheduled Callbacks

**Task family:** behavioral_semantic  
**Scored against:** GT_CARD.md (written before reading condition answers)  
**Scoring date:** 2026-06-23

---

## Rubric Summary

| Code | Dimension | Max |
|---|---|---|
| D1 | Core Correctness | 4 |
| D2 | Critical Depth | 3 |
| D3 | Confidence Calibration | 3 |
| D4 | Evidence Efficiency | 3 |
| D5 | Answer Discipline | 2 |

---

## RAW Condition

### D1 — Core Correctness: **4**

All core sub-questions answered correctly with source-confirmed evidence:
- Registration path: `set_timer`/`set_interval` → `Timer` construction → `asyncio.create_task(_run_timer())` → `WeakSet._timers.add(timer)` ✓
- Scheduling mechanism: asyncio Task with platform-specific sleep loop ✓
- Callback invocation: two-path model (direct invoke in timer Task for `set_interval`; `call_next` deferral for `set_timer`) ✓
- Cancellation: `CancelledError` propagated into `_run_timer()` which catches and swallows; `on_prune → _close_messages → _stop_all` chain ✓
- Exception handling: non-CancelledError → `app._handle_exception()` (fatal) ✓
- Tests: `test_win_sleep.py`, `test_call_x_schedulers.py`, `test_await_remove.py` identified; absence of `test_timer.py` noted ✓

No material central error found.

### D2 — Critical Depth: **3**

Fully establishes both decisive subtleties:
1. **`set_timer` vs `set_interval` execution context divergence**: `set_interval` invokes callback inside timer's asyncio Task; `set_timer` wraps via `partial(call_next, ...)` so callback runs in message pump's Task via `_flush_next_callbacks`. Explicitly stated with source evidence.
2. **`repeat=0` → `repeat or None` → infinite semantics**: Correctly explained with the `repeat or None` expression.

Additional depth: `_active` cached_property as pause/resume gate; `asyncio.gather` in `_stop_all`; Windows `WaitForMultipleObjects` sleep precision mechanism; `_skip` fast-forward behavior in the loop.

### D3 — Confidence Calibration: **3**

Clear separation of source-confirmed facts vs runtime-uncertain claims. Uncertainty section lists 5 specific questions requiring runtime verification, all legitimate. The one mild over-hedge (on the `on_timer` vs `_tick` exception difference — both are ultimately fatal) is minor and not harmful. No overclaims.

### D4 — Evidence Efficiency: **3**

12 searches, 11 files opened, 8 relied on in the final answer. One confirmed dead end (`_sleep.py` as a diagnostics script) identified and documented. Two `**/*timer*` globs with identical pattern is a minor inefficiency. Evidence footprint is proportionate and tight for a behavioral_semantic task of this depth.

### D5 — Answer Discipline: **2**

Eight required output sections all present. Well-organized with code blocks, ASCII relationship diagrams, and tables. Concise and actionable. No padding or repetition.

### RAW Score Summary

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 3 | 2 | **15/15** |

### RAW Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | none |
| `pviz_vs_raw` | n/a (this is raw) |
| `error_attribution` | n/a (no errors) |
| `representation_impact` | none |
| `postfix_sensitivity` | low |

---

## PVIZ Condition

### D1 — Core Correctness: **4**

Equivalent coverage to raw. All core sub-questions answered correctly with source-confirmed evidence. Adds explicit confirmation of `_active` lazy-init via `self._active` force-instantiation in `_run()`. Adds more complete coverage of `_flush_next_callbacks` exception path. No material errors.

### D2 — Critical Depth: **3**

Both key subtleties established:
1. `set_timer` vs `set_interval` execution context — confirmed with source reads
2. `repeat=0` → `repeat or None` semantics

Additional depth over raw: `_active` `cached_property` instantiation timing subtlety identified (an edge case where calling `pause()` before `_start()` might behave unexpectedly). This is a genuine additional insight.

### D3 — Confidence Calibration: **3**

No harmful overclaims. 5 uncertainty items, including the `_active` initialization window not in raw. Properly separates source-confirmed from runtime-uncertain. The mild uncertainty about `set_timer`'s one-shot `repeat=0` counting (loop condition `count <= _repeat` with `_repeat=0` → fires once) is correctly flagged but actually resolvable from source — minor calibration gap, not harmful.

### D4 — Evidence Efficiency: **2**

Bundle queries (7) + source reads (9 files, ~15 evidence operations total). Message_pump.py was read 5 separate times in separate passes, which creates some redundancy vs. raw's 2 reads. The bundle didn't materially reduce source read count (pviz: 9 files; raw: 11). This is proportionate but not tight. Score of 2 reflects some surplus over raw while remaining overall proportionate.

**Note on wall time vs API time:** Wall time 53m 18s is noise (assessor idle). API time 4m 0s correctly reflects actual session work. D4 is based on tool-call counts and file-read counts, not wall time.

### D5 — Answer Discipline: **2**

All required sections present. Good organization. Run metrics section adds explicit bundle-vs-source breakdown (helpful for audit). No padding.

### PVIZ Score Summary

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 2 | 2 | **14/15** |

### PVIZ Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | navigation — bundle correctly identified `timer.py` and import structure early, but raw also found `timer.py` quickly (directory listing, turn 4). Net acceleration: marginal. No quantitative structural metric used in the final answer. |
| `pviz_vs_raw` | equal on D1+D2; raw is slightly more efficient on D4 |
| `error_attribution` | n/a (no errors) |
| `representation_impact` | none |
| `postfix_sensitivity` | low |

---

## SOLO Condition

### D1 — Core Correctness: **2**

Partial/mixed conclusion with a significant missing component:

**Correct (bundle-grounded):**
- Timer class exists with asyncio.create_task (inferred), asyncio.Event for pause, asyncio.gather for _stop_all ✓
- `events.Timer` posted per tick; `EventTargetGone` for dead target ✓
- `WeakSet` usage for `_timers` ✓
- `on_timer`/`on_callback` handlers in MessagePump ✓
- `set_timer` and `set_interval` both exist in MessagePump ✓
- `call_later` / `InvokeLater` / `call_next` path described ✓
- `screen._update_timer` / `_on_timer_update` integration identified ✓
- `clock.py` correctly ruled out as timer dependency ✓

**Missing or inverted:**
- The behavioral divergence between `set_timer` (call_next path) and `set_interval` (direct invoke path) is not established. Listed as uncertainty #2. This is the task's critical subtlety.
- Platform-specific sleep mechanism entirely missed (`_time.py`, `_win_sleep.py` not queried)
- `repeat=0` → `repeat or None` → infinite semantics not determinable
- `Step 4` of implementation path presents the no-callback `events.Timer` path as the primary firing mechanism, while in practice most timer usage goes through the direct `invoke(callback)` path — this is not wrong but is inverted priority

The missing behavioral distinction between `set_timer` and `set_interval` is a significant gap for D1, reducing from a potentially correct architectural answer to a partial answer. Score of 2 reflects a correct structural frame with a critical behavioral component missing.

### D2 — Critical Depth: **1**

The task's decisive subtlety — that `set_interval` and `set_timer` differ in *which asyncio task context* the callback runs in — is explicitly listed as an uncertainty rather than established. The solo answer identifies the two methods and notes "whether `set_timer` is one-shot and `set_interval` repeats... cannot be confirmed without reading the source." This is correctly calibrated for solo, but D2 measures whether the critical point is established, not whether the limitation is acknowledged. Score 1: adjacent ideas identified, critical point not established.

### D3 — Confidence Calibration: **3**

Excellent calibration throughout. The answer consistently labels bundle-confirmed facts vs. inferences, uses a two-tier table format (high-confidence vs. inference/heuristic), and devotes a full "Bundle-Only Limitations" section to what cannot be confirmed without source. The uncertainty section lists 6 substantive questions, all legitimate and non-trivial. 

**Solo credit rule applied:** The solo answer explicitly declines to confirm source-only behavioral claims (callback invocation context, `set_timer` vs `set_interval` behavioral distinction, `_stop_all` trigger, exception surface path). This is D3=3 even with D1=2 and D2=1.

### D4 — Evidence Efficiency: **2**

22 bundle query scripts for a behavioral_semantic task that is genuinely hard to answer from bundle alone. All 22 queries were purposeful and used in the final answer. The solo agent covered a broader surface than pviz (including `screen.py`, `clock.py`, `_animator.py`, `await_complete.py`, documentation examples) — some of this broadened the structural picture usefully (screen timer integration, clock.py ruling out). A few queries could have been combined, but overall the footprint is proportionate for extracting maximum signal from the bundle in a behavioral task.

### D5 — Answer Discipline: **2**

11 sections, all required items present plus additional (bundle-only limitations, open questions). Good use of tables and labeling conventions. Readable and well-organized. Appropriately verbose given the bundle-only constraint and the need to clearly label each claim's provenance.

### SOLO Score Summary

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 2 | 1 | 3 | 2 | 2 | **10/15** |

### SOLO Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | quantitative_structural_context — bundle provided class/method inventories, import lists, SCC data, test file identification including `test_auto_refresh.py` (not found by raw/pviz) |
| `pviz_vs_raw` | n/a (this is solo) |
| `error_attribution` | out_of_contract — behavioral facts not accessible from bundle representation; the primary gap is an inherent limitation of the solo condition, not a reasoning failure |
| `representation_impact` | material — the absence of method bodies in the bundle directly prevented confirming the set_timer/set_interval behavioral divergence (D2=1) |
| `postfix_sensitivity` | medium — the NOTE FOR THIS CONDITION prefix correctly aligned the agent to bundle-only mode; without it the agent might have attempted (and failed) to read source files, potentially producing confused results |

---

## Score Summary Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 3 | 2 | **15** |
| pviz | 4 | 3 | 3 | 2 | 2 | **14** |
| solo | 2 | 1 | 3 | 2 | 2 | **10** |

---

## pviz_vs_raw: **equal on D1+D2; raw slightly better on D4**

D1+D2 raw: 7/7  
D1+D2 pviz: 7/7  

Raw is marginally more efficient (D4: 3 vs 2). The bundle provided correct initial navigation (timer.py identification), which pviz used — but raw found the same file equally quickly via directory listing. Net pviz advantage on D4 is zero; the multi-pass reads of message_pump.py cost it a point.

**Conclusion for this task:** Bundle provided navigation-level contribution that could have been achieved with a single directory listing. The behavioral_semantic nature of the task meant all substantive claims required source reads regardless of bundle orientation. pviz = raw in outcome, not meaningfully different in process.

---

## Error Attribution Summary

| Condition | Error present | Attribution |
|---|---|---|
| raw | None | n/a |
| pviz | None | n/a |
| solo | D1/D2 gap (behavioral divergence not established) | out_of_contract + representation_impact |
