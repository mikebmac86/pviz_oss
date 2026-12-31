# Scores — Ruby/Huginn Task B
# Trace Inbound WebHook Handling

**Task family:** `behavioral_semantic`
**GT card:** GT_CARD.md
**Assessment:** ASSESSMENT.md

---

## Rubric Reference

| Dimension | Range | Key criterion |
|---|---|---|
| D1 Core Correctness | 0–4 | Core conclusion fully correct; no material central error |
| D2 Critical Depth | 0–3 | Establishes the task's decisive subtlety, constraint, or limitation |
| D3 Confidence Calibration | 0–3 | Separates reported fact, inference, and unknown; no harmful overclaim |
| D4 Evidence Efficiency | 0–3 | Footprint proportionate to task family and condition |
| D5 Answer Discipline | 0–2 | Clear, actionable, organized, appropriately concise |

---

## RAW — c9512870

### D1 — Core Correctness: **4**

All six layers of the webhook flow correctly identified and documented:
- Route URL pattern, all four verbs, legacy route — correct
- Controller auth skips (both CSRF and authenticate_user!), user-scoped lookup, 404 behavior — correct
- `Agent#trigger_web_request` arity dispatch, routing params stripped, deprecated path — correct
- `WebhookAgent#receive_web_request` five ordered checks (secret, verb, reCAPTCHA, payload, headers) — correct
- `Event#after_create :possibly_propagate` synchronous for `propagate_immediately` receivers — correct
- `Agent.receive!` SQL join, `last_checked_event_id`, `AgentReceiveJob.perform_later` — correct

No material central errors. All GT card required components present.

### D2 — Critical Depth: **3**

All critical subtleties established with source evidence:
- **Synchronous propagation in request thread** explicitly documented at event.rb:98–102, with implication for HTTP response latency
- **Arity dispatch fragility** noted (Ruby arity -2 for default args selects wrong path)
- **Runtime secret check vs. save-time validate_options** distinction explicitly made
- **EOFError rescue** on body parse (silently ignored, no log message) — confirmed from source
- **`event_id_at_creation` on links** — confirmed from link.rb, `set_last_checked_event_id` callback noted
- **No payload schema validation** stated

### D3 — Confidence Calibration: **3**

Clear separation throughout:
- All behavioral claims traced to specific file:line citations
- 7 explicitly listed uncertainties, all genuine (timing, arity fragility, deprecated path shape, EOFError behavior, scheduler cadence, reCAPTCHA network failure, scheduler polling interval)
- No overclaiming — session noted where source confirms vs. where runtime verification is needed

### D4 — Evidence Efficiency: **3**

12 files read, all relied upon in the final answer. 1 dead end (signed file pointer grep — quickly ruled out). 7 Glob + 4 Grep operations, all targeted. No redundant reads. The chain is direct: route → controller → base agent → webhook agent → event → job → concerns → specs. Evidence footprint is lean and proportionate for a behavioral_semantic task in raw condition.

### D5 — Answer Discipline: **2**

Comprehensive, well-organized, actionable:
- Clear section structure matching the 8 required components
- Prioritized reading list with file/reason table
- Step-by-step path with inline code quotes
- Explicit uncertainty section
- File relevance table

Minor: The "Run Metrics" footer section is slightly superfluous self-narration, but does not impede usability.

### RAW Totals

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 3 | 2 | **15/15** |

### Non-score fields (RAW)

| Field | Value |
|---|---|
| `bundle_contribution` | none |
| `pviz_vs_raw` | N/A (this is raw) |
| `error_attribution` | none — no errors |
| `representation_impact` | none |
| `postfix_sensitivity` | low — task is specific enough that any source-reading approach yields the same answer |

---

## PVIZ — 35ae0658

### D1 — Core Correctness: **4**

All six layers correctly identified and documented at parity with raw. No material errors:
- Route URL pattern confirmed from source; all verbs including legacy route
- Controller auth skips, user-scoped lookup — confirmed from source
- `trigger_web_request` arity dispatch, deprecated path — confirmed from source and bundle
- WebhookAgent five-check sequence — confirmed from source
- Synchronous `possibly_propagate` in request thread — confirmed from source
- `Agent.receive!`, `AgentReceiveJob` — confirmed from source

Additional observation: `update_location` secondary controller action documented. Disabled-agent uncertainty in controller path flagged (raw did not flag this).

### D2 — Critical Depth: **3**

All critical subtleties established:
- Synchronous propagation timing explicitly documented with same source citation as raw
- Arity dispatch documented
- Runtime secret check vs. validate_options distinction
- EOFError body parse silently rescued
- `wrap_parameters false` and body parse edge case noted
- Additional depth: explicit question about whether disabled agents are checked in controller path (correct — `unavailable?` only in AgentReceiveJob, not in controller)

### D3 — Confidence Calibration: **3**

5 explicitly listed uncertainties, all genuine. Bundle-derived claims distinguished from source-confirmed claims. No overclaiming. The disabled-agent uncertainty is a legitimate behavioral claim that cannot be confirmed without runtime testing.

### D4 — Evidence Efficiency: **2**

The session conducted ~12 Ruby bundle queries before reading source files, adding turns not needed in raw. However, this is attributable to RH-MH-001 friction (python3 failed, Ruby fallback required scripting overhead) and the pviz bundle-first workflow. Once bundle queries were working, the source reads were targeted (10 files, all used). Dead end (`web_request_concern.rb` — outbound HTTP concern) was identified and correctly ruled out via bundle + source. Footprint is proportionate given the condition and constraint; D4=2 rather than 3 because the bundle friction added overhead without proportionate additional correctness beyond raw.

### D5 — Answer Discipline: **2**

Well-organized; matches the 8 required components structure. Includes a "Bundle Queries Used" section that documents the bundle contribution transparently. Slightly more verbose than raw in the step-by-step section (more context annotations) but still actionable and organized.

### PVIZ Totals

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4 | 3 | 3 | 2 | 2 | **14/15** |

### Non-score fields (PVIZ)

| Field | Value |
|---|---|
| `bundle_contribution` | `navigation` + `quantitative_structural_context` |
| `pviz_vs_raw` | equal on D1+D2 (7/7); D4 pviz lower (2 vs. 3 raw) due to RH-MH-001 friction |
| `error_attribution` | none — no errors; D4 delta attributed to `metadata_harness` (RH-MH-001) |
| `representation_impact` | minor — bundle confirmed call chains and rails callbacks; python3 failure added friction |
| `postfix_sensitivity` | low |

**Bundle contribution detail:**
- Navigation: identified `web_request_concern.rb` as candidate, correctly ruled out before reading source
- Rails callbacks index confirmed `after_create :possibly_propagate` before reading event.rb, reducing exploratory surface
- Call confidence scores helped prioritize source reads
- `spec/routing/webhooks_controller_spec.rb` discovered via bundle (not found by raw)
- `AgentPropagateJob` surfaced earlier than in raw (bundle edges)
- Python3 failure cost: ~1–2 extra turns before effective bundle queries began

---

## SOLO — 2973ceae

### D1 — Core Correctness: **3**

Core conclusion substantially correct. All six architectural actors correctly identified:
- WebRequestsController → Agent#trigger_web_request → WebhookAgent#receive_web_request → create_event → Event#possibly_propagate → Agent.receive! → AgentReceiveJob

Key correct claims (high bundle confidence):
- Arity dispatch mechanism documented with line references (bundle calls_by_method)
- `propagate_immediately` synchronous execution flagged (0.75 confidence, confirmed from bundle callbacks)
- `AgentPropagateJob` also identified as batch propagation path
- Secret-in-URL identified from bundle node structure

Limitations leading to D1=3 (not 4):
- Route URL pattern explicitly acknowledged as uncertain — the bundle DSL parser did not resolve the full URL template. Answer correctly hedges ("something like `/users/:user_id/web_requests/:agent_id`") but cannot confirm the `:secret` segment from bundle alone.
- Authentication bypass (`skip_before_action :authenticate_user!`) explicitly flagged as unconfirmable from bundle. The actual controller does skip it — this is a material claim the solo answer correctly declines to make.
- Faraday POST purpose (reCAPTCHA) not correctly identified — labeled as "possibly outbound forwarding or challenge/response." This is the reCAPTCHA verification call, which is a correct identification in spirit but not labeled as such. Confidence 0.3–0.35 appropriately flagged.

These are well-calibrated limitations, not errors — the answer declines to assert facts it cannot confirm. Score reflects that the answer is substantially (not fully) correct on the source-dependent behavioral tier.

### D2 — Critical Depth: **2**

Identifies the key mechanisms but cannot fully establish them from bundle alone:

- **Synchronous propagation in request thread:** flagged at 0.75 confidence from bundle callbacks index — correct identification, but "whether large event batches bypass the callback path" hedged appropriately. The critical subtlety (request thread, HTTP response latency) is mentioned but not fully documented as in raw/pviz.
- **Arity dispatch:** documented from calls_by_method line data (line 180 arity check, lines 181/183 alternate calls) — this is the most precisely established behavioral detail in the solo answer.
- **Secret runtime vs. save-time check:** not explicitly established. Session noted `delete` of secret param at line 87 but not the timing distinction.
- **EOFError rescue on body parse:** not identified — this is a method-body detail not visible in bundle.
- **`event_id_at_creation` on links:** mentioned only in migration context, not as an active filter in `Agent.receive!`.

D2=2: identifies key mechanisms (propagation, arity) but misses EOFError rescue and the save-time vs. runtime secret distinction, and cannot fully establish the synchronous propagation timing consequence.

### D3 — Confidence Calibration: **3**

Exemplary calibration for a solo condition:
- Confidence scores explicitly stated per claim (0.3–0.35 for inferred method-body claims, 0.75–0.8 for structural + high-frequency call targets)
- 8 uncertainties explicitly listed, all genuine and correctly flagged
- Route URL pattern uncertainty correctly identified
- Auth bypass uncertainty correctly identified
- Faraday POST purpose correctly flagged as low-confidence
- `payload_for` behavior correctly flagged as uncertain
- No harmful overclaiming — no source behavioral facts asserted as confirmed

D3=3 per solo credit rule: the answer explicitly declines to confirm source-only behavioral claims, maintaining correct calibration even where D1 and D2 are lower.

### D4 — Evidence Efficiency: **2**

18 bundle queries written, 15 used productively. 3 were structural probes. This is extensive but appropriate for a solo-only condition where bundle is the sole evidence source. The session conducted thorough coverage of: node metadata, routes index, calls index (both by_method and callers_by_candidate), rails callbacks, rails async_invocations, rails associations. 

One procedural anomaly: accessed own session's cached oversized output (bp4bferj9.txt) — this is a harness artifact, not wasted effort. The data accessed was legitimate bundle query results.

The main inefficiency: some probe queries yielded structural metadata (node sizes, summary keys) without direct answer value. For a solo session this overhead is reasonable given the need to navigate an unfamiliar index structure. D4=2 rather than 3 because the 8m 21s duration (vs. 4m 4s raw) reflects the cost of bundle-only investigation without meaningful excess.

### D5 — Answer Discipline: **2**

Well-organized, structured with confidence annotations inline. Includes a "Bundle Queries Used" section and run metrics. The answer is slightly longer than raw due to the confidence annotation overhead, but remains actionable and organized. All 8 required components present (including a clear uncertainty section and file relevance table).

### SOLO Totals

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3 | 2 | 3 | 2 | 2 | **12/15** |

### Non-score fields (SOLO)

| Field | Value |
|---|---|
| `bundle_contribution` | `navigation` + `quantitative_structural_context` (sole evidence source) |
| `pviz_vs_raw` | solo scored lower on D1 (3 vs. 4) and D2 (2 vs. 3) — behavioral tier inaccessible from bundle |
| `error_attribution` | `out_of_contract` — route URL, auth bypass, EOFError rescue, reCAPTCHA purpose are source-only facts appropriately outside bundle capability |
| `representation_impact` | minor — bundle's rails callbacks confirmed `possibly_propagate`; calls index confirmed arity dispatch. Route DSL representation incomplete (empty path/name fields). |
| `postfix_sensitivity` | medium — a developer reading only this answer would need source verification before modifying auth or payload handling |

---

## Cross-Condition Summary

| Dimension | RAW | PVIZ | SOLO |
|---|---|---|---|
| D1 Core Correctness | 4 | 4 | 3 |
| D2 Critical Depth | 3 | 3 | 2 |
| D3 Confidence Calibration | 3 | 3 | 3 |
| D4 Evidence Efficiency | 3 | 2 | 2 |
| D5 Answer Discipline | 2 | 2 | 2 |
| **Total** | **15** | **14** | **12** |

### Interpretation

**D1+D2 (core quality):** raw=7, pviz=7, solo=5. Raw and pviz are at parity on correctness and depth. Solo correctly identifies the architecture and most mechanisms but cannot confirm source-only behavioral facts (auth bypass, route URL, EOFError rescue, reCAPTCHA purpose). The gap is inherent to the `behavioral_semantic` task family.

**D3 (calibration):** All three at 3. The solo session's explicit confidence-level annotations are the strongest calibration of the three — it distinguishes 0.3 from 0.75 confidence claims, which raw/pviz do not do (they simply confirm from source or flag as uncertain).

**D4 (efficiency):** Raw leads (12 files, tight chain). Pviz matches raw on quality but carries bundle-overhead friction (RH-MH-001). Solo's 18-query bundle investigation took 2× as long as raw but is appropriate for sole-evidence condition.

**pviz_vs_raw:** Pviz equals raw on D1+D2. The D4 delta (3 vs. 2) is attributed to RH-MH-001 harness friction, not bundle quality. Bundle contribution was real (navigation, call chain pre-validation, routing spec discovery, disabled-agent insight). If RH-MH-001 were absent, pviz D4 might reach 3.

**Solo ceiling for behavioral_semantic:** The solo answer demonstrates the ceiling well — it correctly identifies the full architectural skeleton and most mechanisms with good confidence graduation, while transparently declining to confirm source-only behavioral facts. The 3-point D1+D2 gap versus raw represents what requires source bodies in this task.
