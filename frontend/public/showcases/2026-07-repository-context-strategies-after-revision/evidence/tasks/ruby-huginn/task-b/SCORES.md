## Scores: Ruby/Huginn Task B

**GT card authority:** Full behavioral trace of inbound WebHook handling: route → WebRequestsController → Agent#trigger_web_request (arity dispatch) → WebhookAgent#receive_web_request (secret/verb/reCAPTCHA/JSONPath) → create_event → Event#possibly_propagate (synchronous immediate path) → AgentPropagateJob (periodic path) → AgentReceiveJob
**Task family:** behavioral_semantic

---

### raw

*Not present — JSONL path listed as TBD in task CLAUDE.md. Not scored.*

---

### pviz (ruby_huginn_pviz_taskB_run1_4b7a0d44)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All eight task sub-questions are answered with source-grounded specificity. The session covered: routing (exact URL pattern, HTTP verbs, legacy alias), controller auth bypass and agent scoping, `trigger_web_request` arity dispatch, the full `receive_web_request` security and parsing chain (secret, verb whitelist, reCAPTCHA v2/v3 with score threshold, JSONPath via `Utils.value_at`, header normalization), `create_event` persistence, `possibly_propagate` after_create callback, `AgentPropagateJob`/`AgentReceiveJob` pipeline, `validate_options` checks, and all three spec files. Minor gaps (Utils.value_at internals, Liquid evaluation context) are correctly flagged as uncertainties and do not reduce coverage.

**D2 rationale:** Both critical depth points are explicitly established from source:
(1) `trigger_web_request` arity dispatch — the session quotes the conditional branching on `method(:receive_web_request).arity`, correctly explaining arity-1 (full request) vs. arity-3 (params/method/format) vs. deprecated `receive_webhook`.
(2) `Event#possibly_propagate` synchronous path — the session identifies the after_create callback, its `propagate_immediately: true` query, and explicitly notes "this runs in the same request/thread," distinguishing it from the periodic job path.
These are the two non-obvious behavioral facts that define the critical depth point.

**D3 rationale:** All factual claims cite file paths and line numbers. Genuine uncertainties (Faraday timeout, JSONPath semantics, Liquid evaluation context) are enumerated with clear explanations of why they require runtime or additional source verification. The session explicitly lists files considered but not read and explains why each was excluded. No unsupported claims detected.

**D4 rationale:** 25 total tool calls (12 Read + 11 Bash + 2 Glob) for an answer covering all 8 sub-questions across 11 files. The 11 Bash bundle queries were purposeful: they navigated from the unknown bundle structure to a targeted list of files and confirmed call relationships. The session did not repeat queries or read irrelevant files. This is efficient source-plus-bundle use for a complex behavioral trace task.

**D5 rationale:** Exceptionally well-organized. Uses numbered sections matching the task's 8 output requirements, tables for the reading list and validation concerns, step-by-step flow with code blocks for key dispatch logic, and a summary of files inspected with reasons. No repetition or excessive hedging.

**Bundle contribution:** navigation — the bundle enabled targeted file discovery and call-edge confirmation, allowing the session to read exactly the right source files without exploratory grep/glob searching. The bundle's edges (agent.rb → AgentReceiveJob, event.rb after_create edges) validated the propagation path before source reads confirmed the details.
**Bundle contribution evidence:** Session's "Investigation Log" explicitly states "Bundle provided sufficient navigation; 0 additional searches performed." The bundle identified `webhook_agent.rb` as including `EventHeadersConcern` and confirmed `agent_receive_job.rb` and `agent_propagate_job.rb` as relevant before any source was read.
**pviz vs raw on D1+D2:** pviz is scored at D1=4, D2=3. Raw is absent; no comparison possible. Expected: raw would reach similar scores with more exploratory tool calls (grep/glob to find files) and no bundle acceleration.
**Error attribution:** None.
**Representation impact:** none
**Postfix sensitivity:** low

---

### solo (ruby_huginn_solo_taskB_run1_61e7aa23)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 2/4 | 1/3 | 3/3 | 2/3 | 2/2 | 10/15 |

**D1 rationale:** The session correctly identified all key files and their structural roles, the job pipeline (AgentReceiveJob, AgentPropagateJob), inheritance/include chains, and high-confidence call edges (User.find_by_id, AgentReceiveJob.perform_later, Agent.receive!). It produced a valid prioritized reading list and correct spec file inventory. However, it could not establish: the route pattern, HTTP verbs, or action name; the secret token validation logic; the verb whitelist; reCAPTCHA handling; the `trigger_web_request` arity dispatch; `create_event` method name; the `possibly_propagate` callback body; or the exact controller auth bypass. These omissions span sub-questions 2 (payload parsing/validation), 3 (route/controller/model/agent detail), and 5 (event creation mechanism). D1=2 reflects a structurally correct but behaviorally thin answer.

**D2 rationale:** Neither critical depth point is established. The arity dispatch in `trigger_web_request` is entirely absent — the session doesn't identify this method at all, only noting the controller "dispatches to agent." The `possibly_propagate` synchronous path is partially inferred (the `propagate_immediately` migration column is noted, and the session infers "some agents can bypass the scheduler"), but the callback mechanism, the query, and the synchronous execution are not established. D2=1 (acknowledged structural existence of propagation differentiation but couldn't establish the behavioral mechanism).

**D3 rationale:** Solo credit rule fully applies and is earned. The session maintained strict separation between bundle-confirmed facts (with confidence scores cited), Huginn-convention inferences (explicitly labeled), and explicit unknowns (7 numbered uncertainties). It used a "Source note" header, flagged the 0.75-confidence `Utils#value_at` heuristic edge, listed all bundle-only limitations in a dedicated section, and never asserted method-level behavioral claims without flagging them as inference. This is calibration at D3=3 despite D1=2 — the session correctly bounded its own uncertainty.

**D4 rationale:** 64 PowerShell queries + 1 Glob = 65 total tool calls. The 18 distinct query categories covered meaningful ground (node facts, edge tables, declaration index, migration history), but 64 queries for a bundle-only session on a behavioral task where the bundle cannot deliver behavioral content is high overhead. Some queries were repeated across slightly different patterns for the same files. The answer quality (D1=2) does not proportionally justify the query volume. D4=2 reflects productive but somewhat over-queried bundle exploration.

**D5 rationale:** Excellent presentation. The session uses a "Source note" header on every substantive section, separate tables for reading list and spec files, a structured bundle query log, and clear "Bundle-Only Limitations" and "Run Metrics" sections. The confidence-level labeling throughout is clear and systematic. No repetition or disorganization.

**Solo capability boundary:** The bundle correctly established the file graph, structural relationships, and high-confidence call edges for the job pipeline. It could not establish method-level behavioral content for any of the key mechanisms (auth bypass, arity dispatch, secret validation, payload parsing, propagate callback). The session correctly identified this boundary and deferred explicitly.
**Error attribution:** None. All inferences are labeled as such; no overclaims detected.
**Representation impact:** material — the bundle cannot represent method bodies, which is where the behavioral_semantic answer lives. Solo's D1/D2 ceiling is structural by construction for this task family.
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | navigation |
| solo | 2 | 1 | 3 | 2 | 2 | 10 | structural scaffold only |

**Key finding for this task:**
This behavioral_semantic task exposes the hard ceiling of bundle-only analysis: solo correctly mapped the file graph and relationship structure but could not establish any of the method-level behavioral facts that define the answer (arity dispatch, secret/verb/reCAPTCHA chain, possibly_propagate synchronous path). pviz used the bundle efficiently for file navigation then read source to achieve a near-perfect answer, demonstrating that the bundle's primary value for behavioral tasks is orientation, not content. The D3=3 performance by solo on a D1=2 answer is the standout result: the session correctly bounded its own uncertainty throughout, exemplifying the solo credit rule.
