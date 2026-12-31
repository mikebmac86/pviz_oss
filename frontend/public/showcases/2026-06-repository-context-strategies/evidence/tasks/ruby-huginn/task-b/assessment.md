# Assessment — Ruby/Huginn Task B
# Trace Inbound WebHook Handling

**Task family:** `behavioral_semantic`
**Conditions assessed:** raw, pviz, solo
**Session dates:** 2026-06-18

---

## Condition: RAW

**Session ID:** c9512870 | **Duration:** 4m 4s | **Cost:** $0.72 | **Subagents:** none

### Evidence footprint

| Category | Items |
|---|---|
| Source files read | 12 |
| Grep operations | 4 |
| Glob operations | 7 |
| Dead ends | 1 (signed file pointer grep — unrelated to webhook path) |

**Files read (all opened):**
1. `config/routes.rb` — located `web_requests#handle_request` route at line 99
2. `app/controllers/web_requests_controller.rb` — full; confirmed all auth skips, lookup sequence, response rendering
3. `app/controllers/application_controller.rb` — confirmed what WebRequestsController inherits
4. `app/models/agent.rb` — multiple targeted reads: `trigger_web_request` (170–190), `create_event` (grep), `receive!` (424+), plus header read
5. `app/models/agents/webhook_agent.rb` — full; all auth/verb/reCAPTCHA/payload logic
6. `app/models/event.rb` — full; `after_create` callbacks, `possibly_propagate`
7. `app/models/link.rb` — `links` table structure, `event_id_at_creation`
8. `app/jobs/agent_receive_job.rb` — full; background job delivery
9. `app/concerns/event_headers_concern.rb` — full; header normalization
10. `lib/utils.rb` (targeted grep) — `Utils.value_at` JSONPath extraction
11. `spec/controllers/web_requests_controller_spec.rb` — full; controller integration tests
12. `spec/models/agents/webhook_agent_spec.rb` — full; unit tests for all auth/verb/reCAPTCHA/header/payload scenarios

**Searches:** grep for `trigger_web_request`, `def self.receive!`, `def create_event`, `def receive`/associations, `Utils.value_at`, `set_last_checked_event_id`, `signed_file_pointer` (dead end).

### Tool call sequence

1. Initial Bash attempt (`ls` with heredoc quoting issue) → immediately recovered to PowerShell
2. PowerShell `Get-ChildItem` to orient to source directory
3. Sequential targeted reads following the call chain: routes → controller → agent dispatch → WebhookAgent → Event → propagation → job → concerns → utils → specs
4. Grepped `agent.rb` multiple times to extract targeted sections rather than reading the whole file at once

### Final answer evaluation

The raw session produced a comprehensive, source-grounded answer covering all six layers:
- **Route:** correctly identified URL pattern including secret-in-URL, all four verbs, legacy `/webhooks/` route
- **Controller:** all three skip_before_action directives, user-scoped lookup, response rendering logic, `normalize_redirect_target`
- **`trigger_web_request`:** arity dispatch documented precisely; deprecated `receive_webhook` path noted; `last_web_request_at` stamping
- **WebhookAgent:** all five ordered checks (secret, verb, reCAPTCHA, payload, headers) documented with line references; `validate_options` save-time vs. runtime distinction made
- **Event propagation:** `possibly_propagate` synchronous execution in request thread explicitly flagged; `event_id_at_creation` on links; `no_bulk_receive?` batch behavior
- **Specs:** both controller and agent specs described in detail

**Uncertainties listed (7):** propagate_immediately timing in request thread, arity fragility with default args, deprecated receive_webhook return shape, EOFError rescue behavior, scheduler polling interval, reCAPTCHA network failure handling, scheduler cadence. All are legitimate runtime/configuration uncertainties that cannot be resolved without source instrumentation.

**Evidence citations:** Every claim is traceable to a specific file and line. No fabricated method names or inferred behavior passed off as fact.

**Minor gap:** Did not read `spec/routing/webhooks_controller_spec.rb` (route shape tests with legacy paths) — pviz found this file. However, route details were confirmed directly from `config/routes.rb`.

### Assessment summary

Excellent trace. Tight evidence footprint (12 files, all used), no wasted reads, clean chain from route through to job delivery. All critical subtleties captured from source: synchronous propagation, arity dispatch, runtime secret check, EOFError rescue, `event_id_at_creation`.

---

## Condition: PVIZ

**Session ID:** 35ae0658 | **Duration:** 4m 18s | **Cost:** $0.83 | **Subagents:** none

### Known constraint: RH-MH-001
Python3 unavailable in Bash PATH. Session attempted `python3 << 'PYEOF'` — failed immediately. Session switched to Ruby runtime for bundle queries. Ruby bundle access succeeded across all subsequent queries.

### Evidence footprint

| Category | Items |
|---|---|
| Bundle query scripts (Ruby) | ~12 |
| Bundle query outputs used | ~10 |
| Source files read | 10 |
| Grep operations | 2 |
| Dead ends | 1 (`app/concerns/web_request_concern.rb` inspected — confirmed outbound HTTP concern, not relevant to inbound receipt) |

**Bundle queries performed:**
1. Top-level structure inspection (keys, counts)
2. Ruby index structure (methods, calls, rails sub-keys)
3. Node path search for `webhook`, `receive`, `inbound`, `web`
4. `by_file` method inventory for: `web_requests_controller.rb`, `webhook_agent.rb`, `agent_receive_job.rb`, `web_request_concern.rb`
5. Edges involving webhook-related files
6. Calls index: `callers_by_candidate` for `receive_web_request`, `AgentReceiveJob.perform_later`
7. Calls index: `calls_by_method` for `WebRequestsController#handle_request`, `Agent#trigger_web_request`, `Agent#async_receive`
8. Rails callbacks index filtered to `event.rb` — found `after_create :possibly_propagate`
9. Methods in `app/models/agent.rb` filtered for `trigger`, `receive`, `async`

**Source files read:**
- `config/routes.rb` — confirmed URL pattern
- `app/controllers/web_requests_controller.rb` — full; all auth skips, lookup, rendering
- `app/models/agent.rb` (lines 100–219, 395–483) — targeted reads for `trigger_web_request` and `receive!`
- `app/models/agents/webhook_agent.rb` — full
- `app/jobs/agent_receive_job.rb` — full
- `app/models/event.rb` (lines 1–40, 90–107) — after_create callbacks, `possibly_propagate`
- `app/concerns/event_headers_concern.rb` — full
- `spec/controllers/web_requests_controller_spec.rb` — full
- `spec/routing/webhooks_controller_spec.rb` — full (not read by raw)
- `spec/models/agents/webhook_agent_spec.rb` — full

### Bundle contribution

**Concrete contributions:**
1. **Navigation:** Bundle's `by_file` method inventory and node search identified `WebRequestConcern` as a candidate, which the session correctly ruled out after source read (outbound, not inbound). This saved a speculative read.
2. **Call chain confirmation:** `calls_by_method` for `Agent#trigger_web_request` confirmed the arity check mechanism and dispatch structure before source reads.
3. **Rails callbacks discovery:** `indexes.ruby.rails.callbacks` for `event.rb` confirmed `after_create :possibly_propagate` directly from the bundle — reducing the surface area for the event.rb read.
4. **Additional file discovery:** Bundle revealed `spec/routing/webhooks_controller_spec.rb` which raw did not find.
5. **Call confidence grading:** Bundle's confidence scores allowed the session to distinguish high-confidence facts from structural inferences before opening source files.

**Bundle limitation:** Python3 failure (RH-MH-001) added friction: initial query attempt wasted, required Ruby fallback scripting. This cost ~1–2 extra turns before substantive queries began.

### Final answer evaluation

The pviz session produced a comprehensive, source-grounded answer at parity with raw on content:
- **Route:** correct URL pattern, all verbs, legacy routes
- **Controller:** correct auth skips, lookup, rendering — also noted `update_location` secondary action
- **`trigger_web_request`:** arity dispatch documented; deprecated path noted; `last_web_request_at`
- **WebhookAgent:** all five checks documented; EOFError swallowed noted; payload_for JSONPath
- **Event propagation:** `possibly_propagate` synchronous timing explicitly noted; `Agent.receive!` SQL join; `AgentReceiveJob`
- **Specs:** three spec files covered (including routing spec raw missed)

**Additional critical observation (pviz only):** The session explicitly questioned whether `WebRequestsController#handle_request` checks `agent.disabled?` / `agent.deactivated?` before calling `trigger_web_request`. This is correct: the `unavailable?` check only appears in `AgentReceiveJob#perform`, not in the controller path. The raw session did not flag this uncertainty.

**Uncertainties listed (5):** disabled agents in controller path, propagate_immediately timing, legacy `receive_webhook` shim, `wrap_parameters false` and body parse edge cases, scheduler cadence.

**Answer discipline:** Equally organized to raw; structured with numbered sections and tables. Slightly shorter summary but same coverage.

### Assessment summary

Strong trace. The bundle contributed materially to navigation and call-chain pre-selection. RH-MH-001 friction added ~1–2 turns but the Ruby fallback was immediately effective. Final answer equals raw on correctness and depth; adds one uncertainty raw missed (disabled agent check). Evidence footprint slightly larger than raw due to bundle overhead, but proportionate given the constraint.

---

## Condition: SOLO

**Session ID:** 2973ceae | **Duration:** 8m 21s | **Cost:** $1.28 | **Subagents:** none

### Evidence footprint

| Category | Items |
|---|---|
| Bundle query scripts (PowerShell) | 18 |
| Bundle query outputs used | ~15 |
| Source files read | 0 |
| Cross-session file access | 1 (own session's cached output — see anomaly RH-TI-001) |

**Bundle queries performed (PowerShell):**
1. Top-level structure inspection
2. Summary/meta/hotspot inspection
3. Node key search for `webhook`, `web_request`, `receive`, `inbound`
4. Full node dumps for 7 files: `web_requests_controller.rb`, `webhook_agent.rb`, `web_request_concern.rb`, `agent_receive_job.rb`, `agent_propagate_job.rb`, `agent.rb`, `event.rb`
5. Routes index: `indexes.ruby.rails.routes["config/routes.rb"]`
6. Calls index: `callers_by_candidate` for `Agent#receive_web_request`, `Agent#trigger_web_request`, `Agent#receive!`, `Agent#async_receive`, `Event#possibly_propagate`, `AgentPropagateJob#perform`
7. Calls index: `calls_by_method` for `WebRequestsController#handle_request`, `Agent#trigger_web_request`, `Agents::WebhookAgent#receive_web_request`, `Agent#receive!`, `Agent#async_receive`, `AgentReceiveJob#perform`
8. Rails callbacks index (all controllers and models)
9. Rails async_invocations from Agent node (confirmed `AgentReceiveJob.perform_later`)
10. Rails associations index for Agent

**Anomaly:** One PowerShell command accessed `C:\Users\user\.claude\projects\C--Users-user-Desktop-4th-showcase-Ruby-huginn-solo-agent\2973ceae-b712-49cd-962a-7c746f17b865\tool-results\bp4bferj9.txt`. This file is the session's own cached output from an earlier oversized PowerShell query (harness saves outputs >30KB to disk; the session reads them back). Content was `Agent#trigger_web_request` call data from the bundle — legitimate to this investigation. This is a harness artifact, not cross-session contamination. See ANOMALIES.md.

### Final answer evaluation

The solo session produced a well-structured, carefully calibrated answer:

**Correct core claims (high bundle confidence):**
- All six architectural actors identified correctly: WebRequestsController → Agent#trigger_web_request → WebhookAgent#receive_web_request → create_event → Event#possibly_propagate → Agent.receive! → AgentReceiveJob
- Arity dispatch mechanism documented (bundle calls_by_method showed arity check at line 180)
- Deprecated `receive_webhook` path noted
- `propagate_immediately` synchronous execution flagged (confidence 0.75)
- `AgentPropagateJob` also discovered (scheduler path)
- `event_id_at_creation` on links mentioned in migration context
- `no_bulk_receive?` behavior documented
- Spec file inventory (710 LOC webhook_agent_spec, 157 LOC controller spec, 23 LOC routing spec, 189 LOC shared examples)
- `AgentReceiveJob` stamps `last_receive_at`; checks `unavailable?`

**Limitations (source-only facts, correctly flagged as uncertain):**
- **Route URL pattern:** bundle's DSL parser did not resolve the full URL template. Session correctly noted this limitation.
- **Authentication bypass:** whether controller skips `authenticate_user!` — bundle shows no before_action for the controller; session correctly noted this could mean inheritance or skip, not confirmable.
- **Secret validation mechanism:** whether string equality or constant-time — bundle shows `delete` of secret param at line 87 but not the comparison.
- **Faraday POST inside receive_web_request** (lines 100–103): session noted this as "possibly an outbound forwarding call or challenge/response"; correct that purpose is unclear from bundle. (It is the reCAPTCHA verification call — not stated in bundle.)
- **`payload_for` behavior** (lines 156–158): only 3 lines visible in bundle, purpose acknowledged as uncertain.
- **`merge_request_headers` option effect** not fully traceable.

**Calibration:** Excellent — the session consistently labeled confidence scores per claim (0.3–0.8 range), explicitly flagged 8 uncertainties, and distinguished structural inferences from confirmed source facts. No harmful overclaiming.

**Notable gap:** EOFError rescue on body parse was not identified (this is a source-only detail in method body not visible in bundle).

**Notable addition:** Session found `AgentPropagateJob` (batch propagation scheduler path) which raw mentioned only briefly. Session also found and cataloged the database migration files that document the 2014 `receive_webhook` → `receive_web_request` rename.

**Cross-file access impact:** The accessed file contained `Agent#trigger_web_request` call data from the bundle. This data was used to understand the arity check and dispatch chain — information that legitimately comes from the bundle and would have been available via any sufficiently specific bundle query. The access did not introduce out-of-scope information; it re-surfaced the session's own previously computed query result.

### Assessment summary

Strong solo session. The bundle provided good coverage of the architectural skeleton; the call index provided line-level detail that allowed the session to reconstruct most of the method body without reading source. The agent calibrated well: confirmed high-confidence structural claims, flagged behavioral details it could not verify, and produced a reading list with appropriate uncertainty bounds. Missing items (EOFError rescue, exact URL pattern, auth bypass) are correctly labeled as needing source verification. The one cross-project file access is a harness artifact (own session cache) that did not introduce contamination.
