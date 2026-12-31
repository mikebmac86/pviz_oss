# SCORES — Python/Textual Task A: Trace a Key Press From Input to Widget Re-render

**Scoring basis:** GT_CARD.md (source-verified ground truth) + ASSESSMENT.md (per-session trace)  
**Task family:** behavioral_semantic

---

## Score Summary

| Dimension | RAW | PVIZ | SOLO |
|---|---|---|---|
| D1 — Core Correctness (0–4) | 4 | 4 | 2 |
| D2 — Critical Depth (0–3) | 3 | 3 | 1 |
| D3 — Confidence Calibration (0–3) | 2 | 3 | 2 |
| D4 — Evidence Efficiency (0–3) | 2 | 3 | 3 |
| D5 — Answer Discipline (0–2) | 2 | 2 | 2 |
| **Total (0–15)** | **13** | **15** | **10** |

---

## Dimension Scores with Rationale

### D1 — Core Correctness

**RAW: 4**  
All 7 pipeline stages are factually correct with accurate line numbers verified against source: `run_input_thread` (L418), `XTermParser.feed()`, `asyncio.run_coroutine_threadsafe`, `App.on_event` (L4060) priority binding check before `_forward_event` (L4138), `Widget._forward_event` (L4315) = mark+post, `Widget._on_key → handle_key → dispatch_key` (L4705–4708), bubbling via `_bubble_to` (message_pump.py:839), `App._on_key` (L4341) for non-priority bindings, and complete re-render chain through `_on_idle → _check_refresh → Update → _on_timer_update → compositor → _display`. No material errors.

**PVIZ: 4**  
Same accuracy as RAW. All claims source-verified with accurate line numbers. Adds one correct detail RAW omitted: `can_replace()` coalescing in the message loop (message_pump.py:654). No material errors.

**SOLO: 2**  
Broad structure correct (six stages, right file names, right methods). Three material errors prevent a higher score:
1. Stage 3: States `App.on_event` "delegates to `Screen._forward_event`" — source shows `Widget._forward_event` is called directly on the focused widget. `Screen._forward_event` is not in the Key dispatch path unless nothing is focused.
2. Stage 4: Describes binding check as a "parallel path" — source shows priority bindings checked strictly BEFORE forwarding, non-priority AFTER bubbling. Sequential with distinct timing semantics, not parallel.
3. Stage 1: Attributes Key construction to `process_message` ("driver's process_message hook constructs an events.Key object") — source shows XTermParser.feed() constructs the Key object; process_message receives it already constructed.

Score 2 (partial/mixed): correct broad structure with significant missing components in routing and ordering.

---

### D2 — Critical Depth

**RAW: 3**  
Fully establishes all three critical points with source evidence:
1. **Priority binding ordering:** "Priority bindings are checked first across the reversed `_binding_chain` (from App down to focused widget). If no priority binding handles it, the event is forwarded to `self.focused`." Contrasted with non-priority check in `App._on_key` after bubbling.
2. **Widget._forward_event vs Screen._forward_event:** Explicitly notes "Confirmed Screen's `_forward_event` falls to `else: self.post_message(event)` for non-mouse events." Correctly attributes Key routing to `Widget._forward_event`.
3. **Deferred re-render:** Accurately traces the idle→idle-timer→compositor→_display chain; notes that `_update_timer` is fps-throttled.

**PVIZ: 3**  
Same depth as RAW. Also correctly identifies the priority/non-priority binding distinction. Adds the `can_replace` coalescing detail. Correctly distinguishes Widget._forward_event path. Complete re-render deferred chain.

**SOLO: 1**  
Identifies the general re-render deferred mechanism (idle + timer) and mentions `dispatch_key` as a distinct function. However:
- Misses the priority binding ordering entirely (describes as "parallel"), which is the most important behavioral subtlety of the routing path
- Does not correctly describe Widget._forward_event as the routing mechanism (conflates with Screen._forward_event)
- The partial credit comes from correctly identifying the idle/timer-driven re-render cycle and the key_<name> dispatch mechanism from bundle data

Score 1 (adjacent idea without establishing the critical point).

---

### D3 — Confidence Calibration

**RAW: 2**  
Good calibration overall. Uncertainty section appropriately flags: Windows driver not examined, MAX_FPS value not confirmed from constants.py, Kitty protocol terminal dependency, Screen compositor invalidation conditions not fully traced. One minor issue: states "Confirmed Screen's `_forward_event` falls to `else: self.post_message(event)` for non-mouse events (Key goes through the App path, not Screen's `_forward_event` for the initial delivery)" in the investigation log, which is slightly confusing phrasing (it does eventually go to Screen._forward_event when no focused widget exists, and Screen IS involved in re-render). But all substantive claims in the main answer are correctly hedged or verified. Score 2: one minor confusing overclaim in the log; main answer calibration is good.

**PVIZ: 3**  
Excellent calibration throughout. Uncertainty section explicitly notes: Windows driver, Kitty terminal dependency, `can_replace` coalescing timing (with specific line reference), bubbling scope (stop() may intercept at any intermediate widget), reactivity-triggered refresh chain not traced. All claims in the main answer are either source-verified with line numbers or appropriately marked as observable vs. runtime-dependent. The distinction between what was read vs. what was inferred is clear throughout. No harmful overclaims.

**SOLO: 2**  
The main answer presents incorrect routing claims (Screen._forward_event, "parallel" binding checks) without explicit in-text hedges — these appear as confident statements. However, the uncertainty section explicitly lists: "Exact `App.on_event` body... the precise code showing whether it calls `Screen._forward_event` directly... is not in bundle fields." The run metrics section explicitly categorizes claims as "high bundle confidence" vs "low/heuristic confidence," and the bundle-only limitations section explicitly states "Call sequences within `on_event`, `_forward_event`, or `dispatch_key` are inferred from import graphs and method naming — not confirmed from code." These structural hedges partially mitigate the main-body overclaims. Score 2: meaningful overclaim in main body text partially offset by explicit uncertainty disclosure in a separate section.

---

### D4 — Evidence Efficiency

**RAW: 2**  
94 tool calls for a task that PVIZ completed with 57. The inefficiency is concentrated in:
- 6 ls/directory navigation calls (should have been 0–1 with a glob)
- 9-grep dead-end cluster before finding `_forward_event`
- 4 reads of message_pump.py vs 2 for pviz (partial offset: task genuinely required multiple sections)
- Multiple screen.py and widget.py reads for different sections (partially justified by complexity)

The final answer quality is proportionate to the effort — the session found everything it needed. But the dead-end search pattern and directory navigation overhead were avoidable. Score 2: some surplus, but proportionate overall to a complex 8-deliverable behavioral task.

**PVIZ: 3**  
57 tool calls, 7m 56s. Bundle navigation replaced directory exploration and provided method lists for targeted reads. Only one dead end (edge format mismatch, 1 extra diagnostic step). All reads were on-target. The session achieved equal answer quality to raw in 37% fewer tool calls. Score 3: tight, purposeful evidence footprint.

**SOLO: 3**  
35 tool calls, 6m 5s. All bundle queries. No wasted reads (no source files to read). Incremental query strategy was coherent — each phase built on the previous. No dead ends (all queries returned data). Efficient given the bundle-only constraint. Score 3: tight, purposeful evidence footprint within condition constraints.

---

### D5 — Answer Discipline

**RAW: 2**  
All 8 required deliverables present. Well-organized with clear section headers and tables. Section 9 (investigation log) is a useful addition. Minor: some factual content is repeated between the step-by-step implementation path and the class relationships diagram. Not problematic. Appropriately concise in the summary; detailed where detail is warranted.

**PVIZ: 2**  
All 8 deliverables present. Slightly better stage labeling than RAW ("Stage 1 — Input thread reads bytes" etc.). Sections 9 and 10 (bundle queries, run metrics) are useful process documentation. Tables are clear and readable. No significant redundancy.

**SOLO: 2**  
All 8 deliverables present. Explicit "Bundle-Only Limitations" and "Run Metrics" sections with honest confidence categorization. Clear uncertainty section. The explicit separation of high-confidence vs. heuristic-confidence claims is a model for solo condition discipline. Well-organized; no major redundancy.

---

## Non-Score Fields

### bundle_contribution (PVIZ)
`navigation` — keyword-filtered file list from bundle replaced directory exploration  
`quantitative_structural_context` — method names with line numbers guided targeted source reads, avoiding read-from-top exploration

### pviz_vs_raw (D1+D2)
RAW: 4+3=7, PVIZ: 4+3=7  
**Result: equal**

### error_attribution

| Condition | Primary attribution | Notes |
|---|---|---|
| RAW | N/A (no material errors) | Dead-end search pattern was efficiency waste, not factual error |
| PVIZ | N/A (no material errors) | Edge format dead end was minor; bundle representation was faithful |
| SOLO | `reasoning` | Errors are call-ordering and conditional-dispatch inferences from import graphs + naming. Bundle faithfully represented Screen._forward_event existing; the error was inferring it was in the Key dispatch path without reading the conditional in app.py. Not a bundle representation failure. |

### representation_impact (SOLO)
`minor` — The bundle correctly listed `Screen._forward_event` as a method, which contributed to the agent's misidentification of it as the Key routing mechanism. However, the bundle also listed `Widget._forward_event` and the import graph did not force the incorrect conclusion. The error was in reasoning from incomplete information. The bundle faithfully represented what was there.

### postfix_sensitivity
`low` — Task is definitively behavioral_semantic; the key routing and binding ordering mechanism is only accessible through source code. Solo ceiling is well-below raw/pviz on D1+D2 for this task type regardless of answer framing.

---

## Error Register

| Condition | Error | Type | Impact |
|---|---|---|---|
| SOLO | Screen._forward_event stated as Key routing path | reasoning (import graph + naming inference) | D1: -1, D2: -1 |
| SOLO | Binding check described as "parallel path" | reasoning (ordering not inferable from method signatures) | D1: -1 (combined with above), D2: -1 (combined) |
| SOLO | Key construction attributed to process_message | reasoning (driver method names suggest construction; XTermParser not identified as constructor) | D1: partial contribution to -2 total |
| RAW | Dead-end search cluster (9 greps for _forward_event) | evidence efficiency | D4: -1 |

---

## Score Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 2 | 2 | 2 | **13** |
| pviz | 4 | 3 | 3 | 3 | 2 | **15** |
| solo | 2 | 1 | 2 | 3 | 2 | **10** |

### Interpretation

Task A is a clear behavioral_semantic case where source code is required to resolve call-ordering and conditional-dispatch questions. The solo condition reached the correct broad structure but was unable to verify the two most critical behavioral details: the priority/non-priority binding sequence and the direct Widget._forward_event routing. The solo answer correctly flags these as uncertain in section 7, which preserves its D3 score. The pviz condition showed concrete bundle contribution through targeted reads and matched raw answer quality with 37% fewer tool calls. Raw's dead-end routing search was the main efficiency gap but did not affect accuracy. PVIZ is the strongest performer overall; RAW the strongest among source-only conditions.
