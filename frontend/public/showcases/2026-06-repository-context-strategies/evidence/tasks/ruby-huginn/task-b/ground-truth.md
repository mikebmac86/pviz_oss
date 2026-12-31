# GT Card — Ruby/Huginn Task B
# Trace Inbound WebHook Handling

**Written from:** task prompt + raw source reads (routes.rb, web_requests_controller.rb,
agent.rb, webhook_agent.rb, event.rb, agent_receive_job.rb, link.rb,
event_headers_concern.rb, webhook_agent_spec.rb, web_requests_controller_spec.rb)

**Task family:** `behavioral_semantic`

**Solo ceiling:** Can identify the architectural actors (controller, Agent model, WebhookAgent, Event, job)
and make structural inferences. Cannot confirm: exact URL pattern, auth bypass mechanism (CSRF/Devise skips),
arity dispatch specifics, EOFError rescue, `event_id_at_creation` semantics, or whether `propagate_immediately`
runs synchronously in the request thread.

---

## Core Correct Answer

### Route entry point
`config/routes.rb:99–101`:
```ruby
match "/users/:user_id/web_requests/:agent_id/:secret" => "web_requests#handle_request",
      :as => :web_requests,
      :via => [:get, :post, :put, :delete]
post  "/users/:user_id/webhooks/:agent_id/:secret" => "web_requests#handle_request"   # legacy
```
All four HTTP verbs accepted. Secret is part of the URL (not a header).

### Controller: `WebRequestsController#handle_request`
- Skips CSRF verification (`skip_before_action :verify_authenticity_token`)
- Skips session auth (`skip_before_action :authenticate_user!`) — no login required
- `wrap_parameters false` — no Rails auto-wrapping
- Lookup: `User.find_by_id(params[:user_id])` → 404 if absent
- Scoped lookup: `user.agents.find_by_id(params[:agent_id])` → 404 if absent or belongs to different user
- Delegates to `agent.trigger_web_request(request)`
- Renders based on returned `[content, status, content_type, headers]` tuple

### `Agent#trigger_web_request` (agent.rb:170–190)
- Strips `:action, :controller, :agent_id, :user_id, :format` from params
- Deprecated legacy path: checks `respond_to?(:receive_webhook)` first
- **Arity dispatch:** `method(:receive_web_request).arity == 1` → sends full request object;
  else sends 3-arg form `(params, method, format)` — enables backward compatibility
- Stamps `last_web_request_at = Time.now; save!` after every call

### `WebhookAgent#receive_web_request` (webhook_agent.rb:59–134)
Ordered checks:
1. **Secret:** `request.path_parameters[:secret]` == `interpolated['secret']` → 401 on mismatch
2. **Verb:** configurable `verbs` option (default `"post"`), comma-split and lowercased → 401 if not matched
3. **reCAPTCHA** (optional): Faraday POST to Google siteverify; v3 checks score threshold (default 0.5) → 401 on failure
4. **Payload:** `Utils.value_at(params, interpolated['payload_path'])` — JSONPath extraction; `.` = all params; array result → one Event per element
5. **Headers:** `event_headers_payload(headers)` via `EventHeadersConcern` — normalizes `HTTP_X_FOO_BAR` env keys to `X-Foo-Bar` style under configurable key
6. **create_event:** per payload element

### Event creation and propagation
`agent.rb:134–142`: `create_event` → `build_event` → `event.save!`

`event.rb:26–27` after_create callbacks:
- `update_agent_last_event_at` — touches agent.last_event_at
- `possibly_propagate` — **key: synchronous fan-out for `propagate_immediately: true` receivers in the HTTP request thread**

`possibly_propagate` (event.rb:98–102):
```ruby
propagate_ids = agent.receivers.where(propagate_immediately: true).pluck(:id)
Agent.receive!(only_receivers: propagate_ids) unless propagate_ids.empty?
```

`Agent.receive!` (agent.rb:404–447):
- SQL JOIN across links, agents, events
- Filters by receiver not disabled/deactivated; event ID newer than `links.event_id_at_creation`; newer than `last_checked_event_id`
- Updates `last_checked_event_id` per receiver
- Calls `Agent.async_receive` → `AgentReceiveJob.perform_later`
- `no_bulk_receive?` agents get one job per event

`AgentReceiveJob#perform`:
- Checks `agent.unavailable?` before processing
- Calls `agent.receive(Event.where(id: event_ids).order(:id))`

Non-`propagate_immediately` receivers polled by scheduler (`bin/schedule.rb`).

---

## Critical Subtleties

1. **Synchronous propagation in request thread**: `possibly_propagate` calls `Agent.receive!`
   synchronously when any receiver has `propagate_immediately: true`. This can add latency to the HTTP response.

2. **Arity dispatch for backward compatibility**: The `method(:receive_web_request).arity == 1` check
   lets the full `request` object be passed to newer agents while preserving the 3-arg form for older ones.
   Ruby arity `-2` for default args would silently select the wrong path.

3. **Secret check is runtime, not save-time**: `validate_options` enforces that a secret is configured,
   but the actual comparison happens inside `receive_web_request`, not in the controller. A misconfigured
   secret fails at request time, not agent-save time.

4. **EOFError rescue on body parse** (webhook_agent.rb:67–68): silently ignores malformed/empty bodies;
   merged params then contain only query parameters with no log message.

5. **`event_id_at_creation` on links**: New receiver links do not pick up events that predate the link.
   `Link#store_event_id_at_creation` sets the lower-bound event ID at link creation time.

6. **No payload schema validation**: Any JSON-parseable body is accepted verbatim.

---

## Required Answer Components

| # | Requirement | Source grounding |
|---|---|---|
| 1 | Flow summary (HTTP → route → controller → agent → event → job) | All six layers |
| 2 | Prioritized reading list | Yes |
| 3 | Route/controller/model/agent path step-by-step | routes.rb, web_requests_controller.rb, agent.rb, webhook_agent.rb |
| 4 | Validation, transformation, storage | webhook_agent.rb, event.rb, utils.rb |
| 5 | Event creation and downstream propagation | event.rb:26–27, agent.rb:404–453, agent_receive_job.rb |
| 6 | Relevant specs/tests | webhook_agent_spec.rb, web_requests_controller_spec.rb |
| 7 | Uncertainties / runtime verification needed | Yes |
| 8 | Files inspected | Yes |
