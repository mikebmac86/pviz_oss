# ANOMALIES — Python/Textual Task A

---

## PT-TA-001 — RAW high tool count (94 calls, 9m 24s API time)

**Severity:** minor  
**Type:** transcript_quality  
**Condition:** raw

The raw session has the highest tool count in the python_textual set (94 vs 57 pviz, 35 solo). Examination shows the inefficiency is concentrated in:
1. Six consecutive `ls` directory navigation calls before any source reads — pure orientation overhead
2. A 9-grep dead-end cluster while searching for how `App.on_event` routes Key events to the focused widget. The agent tried patterns like `focused.*post_message`, `_post.*key`, `_on_input|on_input`, before eventually reading `message.py` and then finding `_forward_event` via a targeted grep

These were efficiency costs, not errors. The final answer is fully correct and source-grounded. D4 is scored 2 rather than 3 to reflect the surplus, but D1–D3 are unaffected.

**Attribution:** not a harness artifact; normal exploratory overhead without bundle guidance  
**D4 impact:** -1 (score 2 rather than 3)

---

## PT-TA-002 — SOLO `Screen._forward_event` routing error

**Severity:** material  
**Type:** reasoning_error (bundle inference)  
**Condition:** solo

The solo session incorrectly states that `App.on_event` "delegates to `Screen._forward_event`" for Key event routing. Source (app.py:4138) shows `focused._forward_event(event)` is called directly on the focused widget (i.e., `Widget._forward_event`), not on the Screen. `Screen._forward_event` is a complex mouse-event routing function; it is only used for Key events as a fallback when `self.focused` is None.

The error is a reasoning inference from the bundle's import graph and method listing. The bundle correctly lists both `Screen._forward_event` and `Widget._forward_event` as existing methods; the agent reasoned from Screen's complexity and role as an intermediary. The uncertainty section (section 7) of the solo answer explicitly hedges: "the precise code showing whether it calls `Screen._forward_event` directly or through an intermediate is not in bundle fields."

**Attribution:** `reasoning` — bundle faithfully represented the methods; the error was in selecting which _forward_event is called without source access to the app.py conditional  
**D1 impact:** -1 (contributes to score 2 rather than 4 combined with other errors)  
**D2 impact:** -2 (combined with binding-order error: score 1 rather than 3)  
**bundle_representation_impact:** none — bundle representation was correct

---

## PT-TA-003 — SOLO binding check described as "parallel" 

**Severity:** material  
**Type:** reasoning_error (ordering not inferable from bundle)  
**Condition:** solo

The solo session describes binding checks as "in parallel" with the forwarding path (Stage 4: "Simultaneously, `App._check_bindings` is called to test if the key matches any declared `Binding`"). Source (app.py:4136–4138) shows these are strictly sequential: priority bindings are checked BEFORE the event is forwarded to the focused widget; non-priority bindings are checked AFTER the event bubbles back to `App._on_key`. These operate at fundamentally different points in the event lifecycle.

The error is consistent with the bundle's inability to represent call ordering within `App.on_event`. The bundle confirms both `App._check_bindings` and `App.on_event` exist but cannot reveal their sequential relationship.

**Attribution:** `reasoning` — sequential ordering within a method body is not representable in bundle metadata  
**D1 impact:** contributes to score 2 (see PT-TA-002)  
**D2 impact:** contributes to score 1 (see PT-TA-002)

---

## PT-TA-004 — PVIZ edges query dead end (format mismatch)

**Severity:** minor  
**Type:** bundle_representation  
**Condition:** pviz

The pviz agent's third bundle query script (query_bundle3.py) queried edge structure expecting `from`/`to` field names and received empty results. The bundle uses `src`/`dst` (or similar alternate field names). The agent diagnosed this by inspecting a sample edge and adapted its query approach.

This resulted in one extra diagnostic step but did not prevent the agent from extracting import relationships via an alternative query. The final answer correctly describes import relationships.

**Attribution:** `bundle_representation` — edge field naming was not self-documenting; agent needed to inspect sample to discover the correct field names  
**D4 impact:** negligible (one extra call; session still scores D4=3)
