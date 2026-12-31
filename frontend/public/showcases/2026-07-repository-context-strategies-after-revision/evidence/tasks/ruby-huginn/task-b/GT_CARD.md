## GT Card: Ruby/Huginn Task B

**Task prompt (verbatim or condensed):** Trace the inbound WebHook handling path in Huginn: from an incoming HTTP request through the Rails application into Agent/Event behavior. Cover routing, agent authorization, payload parsing/validation, Event creation, downstream propagation, background jobs, security checks, and relevant specs.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
An HTTP request arrives at `/users/:user_id/web_requests/:agent_id/:secret`, matched by Rails to `WebRequestsController#handle_request`. The controller finds the user by ID, then scopes the agent lookup to `user.agents.find_by_id` (cross-user isolation). It calls `agent.trigger_web_request(request)` on the base `Agent` model, which dispatches to the agent subclass's `receive_web_request` via arity-based branching (arity-1 receives the full request object; arity-3 receives params/method/format; deprecated `receive_webhook` is also handled). `Agents::WebhookAgent#receive_web_request` verifies the secret token, checks an HTTP verb whitelist, optionally validates a reCAPTCHA token (v2 or v3), extracts a configurable JSONPath payload via `Utils.value_at`, and calls `create_event` for each payload element. Event creation triggers `Event#after_create :possibly_propagate`, which synchronously calls `Agent.receive!` for any receivers with `propagate_immediately: true`. All other receivers are reached by the periodic `AgentPropagateJob`, which calls `Agent.receive!` → `AgentReceiveJob.perform_later` → `agent.receive(events)`.

**Critical depth point:**
Two non-obvious behavioral facts separate a complete answer from a shallow one:
1. **`trigger_web_request` arity dispatch** — `Agent` base class uses `method(:receive_web_request).arity` to decide the call signature. This is the bridge from controller to subclass and is not a standard Rails pattern.
2. **`possibly_propagate` callback timing** — Immediate downstream propagation for `propagate_immediately: true` receivers happens *synchronously* in the same HTTP request thread (after_create callback), not in a background job. The periodic job handles remaining receivers. A complete answer must distinguish these two propagation paths.

**Required conclusions:**
- Route: `/users/:user_id/web_requests/:agent_id/:secret` → `WebRequestsController#handle_request`; also a legacy POST alias for `/webhooks/...`
- Controller skips CSRF and authentication; uses `user.agents.find_by_id` for cross-user isolation
- `Agent#trigger_web_request` performs arity-based dispatch to `receive_web_request`
- `WebhookAgent#receive_web_request` enforces: (1) secret string equality, (2) verb whitelist, (3) optional reCAPTCHA (v2 and v3 with score threshold)
- Payload extracted via `Utils.value_at` (JSONPath) on merged query + body params
- `EventHeadersConcern` normalizes Rack `HTTP_*` env vars into header payloads
- Events persisted via `Agent#create_event` → `event.save!`
- `Event#possibly_propagate` (after_create) handles immediate propagation; `AgentPropagateJob` handles the rest
- Key spec files: `spec/routing/webhooks_controller_spec.rb`, `spec/controllers/web_requests_controller_spec.rb`, `spec/models/agents/webhook_agent_spec.rb`

**Disallowed claims:**
- That the controller handles authentication (it explicitly skips it)
- That `WebRequestConcern` is used for *inbound* request parsing (it provides outbound HTTP/Faraday helpers for reCAPTCHA verification)
- That the route uses a GUID rather than numeric agent ID (the path uses `:agent_id`, a numeric ID)
- That all propagation is asynchronous (immediate path is synchronous in-thread)

**Acceptable evidence by condition:**
- raw: Direct source reads of routes.rb, web_requests_controller.rb, agent.rb, webhook_agent.rb, event.rb, jobs, specs
- pviz: Bundle for file discovery + edge navigation, source files for behavioral detail
- solo: Bundle call edges, node metadata, declaration index, and confidence-rated edges only; must explicitly flag behavioral gaps

**Known representation limits:**
- Bundle does not expose method body content, so arity dispatch logic, secret comparison, verb whitelist, reCAPTCHA implementation, and `possibly_propagate` callback body are not derivable from bundle edges alone
- `config/routes.rb` typically has few outgoing edges in static analysis bundles; route pattern is not confirmable from bundle
- The precise `Utils.value_at` JSONPath semantics require reading `lib/utils.rb`

**Expected solo ceiling:**
Solo can establish: file inventory (web_requests_controller.rb, webhook_agent.rb, agent.rb, event.rb, jobs, specs), inheritance/include chains, some high-confidence call edges (User.find_by_id, AgentReceiveJob.perform_later, Agent.receive!), LOC counts, and the existence of `EventHeadersConcern` and `WebRequestConcern`. It cannot establish method-level behavioral detail, route pattern, secret validation, or the two critical depth points.

**Source authority:**
- `config/routes.rb` — route definition
- `app/controllers/web_requests_controller.rb` — entry point, auth bypass, user/agent lookup
- `app/models/agent.rb` — `trigger_web_request`, `create_event`, `receive!`, `async_receive`
- `app/models/agents/webhook_agent.rb` — `receive_web_request` (all security + payload logic)
- `app/models/event.rb` — `possibly_propagate` callback
- `app/concerns/event_headers_concern.rb` — header normalization
- `app/jobs/agent_receive_job.rb`, `app/jobs/agent_propagate_job.rb` — async propagation
- `spec/controllers/web_requests_controller_spec.rb`, `spec/models/agents/webhook_agent_spec.rb`, `spec/routing/webhooks_controller_spec.rb`
