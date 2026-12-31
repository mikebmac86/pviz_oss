## Assessment: Ruby/Huginn Task B

**Task:** Trace inbound WebHook handling from HTTP request → Rails → Agent/Event behavior.
**Conditions present:** pviz, solo (raw JSONL path listed as TBD — not assessed).

---

### pviz (ruby_huginn_pviz_taskB_run1_4b7a0d44)

**Approach:** The session started by using Glob to locate the bundle JSON file, then ran 11 Bash/node scripts to explore the bundle structure (keys, file index, webhook-relevant declarations, call edges for propagation paths). After bundle navigation identified the key files and confirmed their call relationships, the session pivoted to reading 11 source files directly. All behavioral conclusions in the final answer are grounded in source content.

**Tool counts:** Read=12, Bash=11, Glob=2
**Source files read:**
- `config/routes.rb`
- `app/controllers/web_requests_controller.rb`
- `app/models/agent.rb`
- `app/models/agents/webhook_agent.rb`
- `app/models/event.rb`
- `app/concerns/event_headers_concern.rb`
- `app/jobs/agent_receive_job.rb`
- `app/jobs/agent_propagate_job.rb`
- `spec/routing/webhooks_controller_spec.rb`
- `spec/controllers/web_requests_controller_spec.rb`
- `spec/models/agents/webhook_agent_spec.rb` (first 237 lines)

**Bundle queries:** 11 (node key exploration, file index, webhook declarations, call/edge data for agent, event, and propagation files)
**Evidence mode:** source_plus_bundle

**What the session established:**
The session produced a complete, accurate, and well-cited account of the entire inbound webhook flow:
- Exact route (`/users/:user_id/web_requests/:agent_id/:secret`, GET/POST/PUT/DELETE; legacy POST alias `/webhooks/...`)
- Controller behavior: CSRF skip, auth skip, `wrap_parameters false`, user lookup, scoped agent lookup, `trigger_web_request` call, response rendering
- The `trigger_web_request` arity dispatch (arity-1 → full request; arity-3 → params/method/format; deprecated `receive_webhook` path)
- Full `WebhookAgent#receive_web_request` logic: secret check, param assembly with `EOFError` rescue, header normalization from Rack env, verb whitelist, reCAPTCHA v2/v3 (with score threshold), `Utils.value_at` JSONPath payload extraction, `create_event` per element, custom response/code/headers
- `Event#possibly_propagate` after_create callback: synchronous immediate propagation for `propagate_immediately: true` receivers via `Agent.receive!`
- `AgentPropagateJob` periodic path → `Agent.receive!` → `AgentReceiveJob.perform_later` → `agent.receive(events)` pipeline
- `validate_options` checks in WebhookAgent
- Spec coverage across all three spec files; correctly notes spec stubs (`WebRequestReceiver`, `WebRequestReceiverAgent`)

**What the session missed or could not establish:**
- Did not read `lib/utils.rb` — correctly flagged `Utils.value_at` JSONPath semantics as an uncertainty
- Did not read `WebRequestConcern` for inbound path (not actually relevant; correctly noted it handles outbound reCAPTCHA calls)
- Did not read `spec/models/agents/webhook_agent_spec.rb` beyond line 237 (noted as partial)
- `LiquidInterpolatable` context for `interpolated(params)` not traced (correctly flagged as uncertainty)
These are minor gaps in a highly complete answer.

**Confidence calibration:**
Excellent. The session consistently cited file paths and line numbers for factual claims, reserved uncertainties for genuinely unread sections (Faraday timeout, JSONPath semantics, Liquid evaluation context), and listed three "files considered but not relevant" with reasoning. No overclaims detected.

**Bundle contribution (pviz):** navigation
The bundle's primary contribution was file discovery (locating the webhook-relevant files among the full repository) and edge confirmation (verifying that `agent.rb` calls `AgentReceiveJob.perform_later`, `event.rb` has `after_create` propagation, `webhook_agent.rb` includes `EventHeadersConcern`). The bundle enabled the session to identify the right 11 files without brute-force grep. Behavioral content came entirely from direct source reads.

**Anomalies:** None.

---

### solo (ruby_huginn_solo_taskB_run1_61e7aa23)

**Approach:** The session ran 64 PowerShell/node scripts querying the bundle JSON across 18 distinct query categories: node key searches, node facts (LOC, imports, exports), edge lookups by source/destination file, declaration index searches, migration node inspection. No source files were available or read. One Glob call was made (presumably to locate the bundle file). All claims are bundle-derived with explicit confidence citations.

**Tool counts:** PowerShell=65, Glob=1
**Source files read:** None
**Bundle queries:** 64 (18 distinct query categories covering node metadata, call/include/inherit edges, declaration index, migration nodes)
**Evidence mode:** bundle_only

**What the session established:**
- File inventory: identified `web_requests_controller.rb`, `webhook_agent.rb`, `agent.rb`, `event.rb`, `event_headers_concern.rb`, `web_request_concern.rb`, all three spec files, both job files, `config/routes.rb`
- Inheritance and include chains: `WebhookAgent → Agent` (conf 1.0), includes `EventHeadersConcern` (conf 1.0), `WebRequestConcern` (conf 1.0), `HasGuid` in `agent.rb` (conf 1.0)
- Controller call chain: `User.find_by_id` (conf 0.95), `ApplicationController` inheritance (conf 1.0)
- Job edges: `AgentReceiveJob.perform_later` called from `agent.rb` (conf 0.95), `Agent.receive!` called from `agent_propagate_job.rb` (conf 0.95), scheduler enqueues `AgentPropagateJob` (conf 0.95)
- LOC / SLOC for all key files
- `Event` JSON serialization include (`JsonSerializedField`)
- Historical context: migration rename from webhooks → web_requests (2014), `propagate_immediately` column added
- The `propagate_immediately` column implies immediate propagation for some receivers (correctly identified from migration, flagged as unconfirmed for WebhookAgent specifically)
- `Utils#value_at` called from `webhook_agent.rb` (low confidence: 0.75, heuristic match — correctly flagged)
- Prioritized reading list and spec file inventory with LOC

**What the session missed or could not establish:**
- Route pattern (URL structure, HTTP verbs, action name) — bundle has no outgoing edges from `routes.rb`
- Secret token validation in `WebhookAgent` — bundle has no call edge from `webhook_agent.rb` to any secret-check method
- Verb whitelist logic — not in bundle
- reCAPTCHA validation — not in bundle call edges
- `trigger_web_request` arity dispatch — method-level behavioral detail not in bundle
- `receive_web_request` method name/signature — inferred from spec stubs, correctly flagged as inference
- `create_event` method — no call edge from `webhook_agent.rb` to `event.rb` in bundle
- `possibly_propagate` callback body — existence of `propagate_immediately` column noted but its role in an after_create callback is not bundle-derivable
- Exact response format from controller

These are the two critical depth points (arity dispatch, possibly_propagate synchronous path) and most of the behavioral detail of `receive_web_request`.

**Confidence calibration:**
Excellent — the best aspect of this session. The session rigorously separated bundle-confirmed facts (with confidence scores), inferences from Huginn convention, and explicitly unknown items. It listed 7 numbered uncertainties requiring source verification, used a "Source note" header, flagged low-confidence heuristic edges, and documented bundle-only limitations explicitly. Applied the solo credit rule correctly (explicitly deferred on all source-only behavioral claims without overclaiming). No unsupported claims detected.

**Bundle contribution (pviz only):** N/A — this is the solo condition. Bundle provided structural scaffold (files, relationships, edges, confidence ratings) but could not deliver behavioral method-level content needed for D1 and D2.

**Anomalies:** 64 PowerShell queries is high volume for a solo session. Individual queries were purposeful and covered distinct aspects, but some overlap is apparent (e.g., querying edges from `webhook_agent.rb` multiple times). This did not materially harm answer quality but contributes to D4 assessment.

---

### Cross-condition comparison

**Convergence:** Both sessions identified the same set of key files and agreed on the general architecture (controller → WebhookAgent → event creation → background propagation). Both correctly identified the job pipeline (`AgentPropagateJob` → `AgentReceiveJob`). Divergence is entirely in behavioral depth: pviz read source and established method-level facts that solo could not reach from the bundle.

**Evidence that pviz found that raw would likely also find:**
Since raw is not present, comparison is to solo. pviz read every file that solo identified as important. pviz additionally read `event_headers_concern.rb` (which solo identified structurally via include edge but could not detail) and `spec/models/agents/webhook_agent_spec.rb` (solo saw 710 LOC in bundle but could not read it). The critical additions in pviz — arity dispatch, `possibly_propagate` callback, secret/verb/reCAPTCHA validation chain — are all source-only facts.

**Solo capability boundary for this task:**
Solo correctly mapped the file graph, inheritance/include chains, high-confidence call edges (User.find_by_id, AgentReceiveJob.perform_later, Agent.receive!), and LOC. It produced a structurally accurate reading list and identified the right files. It could not establish any behavioral implementation detail. The solo session correctly identified its own boundary and explicitly deferred on all method-level claims — a D3=3 performance despite D1=2.

**Condition ranking for this task:**
pviz > solo (raw absent). This is a behavioral_semantic task where the critical answers are in method bodies, callback implementations, and conditional logic. The bundle cannot represent these, so solo's ceiling is structural scaffolding. pviz leveraged the bundle for navigation then read source, producing a near-complete answer. The gap between pviz and solo on D1+D2 is large and expected for this task family.
