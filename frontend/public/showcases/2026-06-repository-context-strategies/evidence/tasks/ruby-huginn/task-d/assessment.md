# Task D Assessment — Ruby / Huginn
## Blast Radius and Coupling Analysis for app/models/agent.rb

**Task family:** mixed  
**Sessions:** raw (3ee70970), pviz (4654f2b9), solo (36a498dc)  
**All sessions:** has_subagents=false, status=valid

---

## Task Prompt (extracted from raw JSONL, first user message)

> A developer is planning a significant refactor of app/models/agent.rb — specifically,
> they want to understand how risky and far-reaching this change would be before starting.
>
> Investigate and report: [1] files that depend on agent.rb (directly and transitively);
> [2] which of agent.rb's methods/constants are most load-bearing; [3] circular dependencies
> involving agent.rb; [4] structural risk indicators; [5] test coverage for highest-risk areas.
>
> Final answer must include: (1) coupling profile summary, (2) highest-impact dependents,
> (3) most heavily-used methods/constants ranked, (4) cycles, (5) test coverage assessment,
> (6) uncertainties requiring runtime verification, (7) files inspected.

---

## Condition: raw (3ee70970)

### Session Metadata
- Tool calls: 55 (25 Read, 18 Grep, 9 Bash, 3 Glob)
- Cost: $1.19 | Duration: 4m 58s API / 5m 35s wall
- No subagents

### Evidence Trace

**Initial navigation:** Globbed `source/**/*` (wrong root, 0 results), then Bash'd the actual
project directory structure to find the source root at `raw source files/`.

**Core reads:** Read `app/models/agent.rb` in full (527 lines). Listed `app/models/agents/`
— confirmed 75 agent subclass files. Listed `app/concerns/`.

**Dependent enumeration:**
- Grepped for `< Agent$|\< Agent\b` and related patterns — identified all files
  inheriting from Agent.
- Grepped for `AgentReceiveJob|AgentCheckJob` — found 7 files.
- Read all 4 job files in full: `agent_check_job.rb`, `agent_receive_job.rb`,
  `agent_propagate_job.rb`, `agent_run_schedule_job.rb`.
- Read `agents_controller.rb`, `web_requests_controller.rb`, `dry_runs_controller.rb`.
- Read `agent_controller_concern.rb`, `assignable_types.rb`, `working_helpers.rb`,
  `dry_runnable.rb`, `long_runnable.rb`, `liquid_interpolatable.rb` (partial — 130 lines),
  `file_handling.rb` (partial).
- Read `event.rb`, `agent_log.rb`, `scenario.rb`, `user.rb` (partial).
- Read `scenario_import.rb` (partial).

**Quantitative searches:**
- `create_event` grep across all `.rb` files → 167 occurrences in 79 files.
- `working?` grep across `app/**/*.rb` → found 80 occurrences in 77 files.
- `SCHEDULES|EVENT_RETENTION_SCHEDULES` grep → found 2 view files + `scenario_import.rb`.
- `Agent::SCHEDULES|Agent::EVENT_RETENTION` in erb files → confirmed form views.
- Multiple Grep count queries for `log`, `error`, `create_event`, `interpolated`.

**Cycle investigation:** Read `event.rb` in full — found `Event#possibly_propagate` calls
`Agent.receive!` at line 101, and `Event.cleanup_expired!` calls `Agent.where` at line 88.
Combined with `agent.rb`'s `has_many :events`, confirmed bidirectional AR/functional cycle.
Also found `LiquidInterpolatable::Context` at line 116 calling `Agents::KeyValueStoreAgent`
by name — a hidden concern-level coupling.

**Private method coupling:** Read `long_runnable.rb` — found `Worker#boolify` delegates to
`agent.send(:boolify, value)`, bypassing Ruby's visibility rules. This was flagged as a
risk since renaming a private method normally wouldn't require updating callers.

**Test coverage:** Read `spec/models/agent_spec.rb` in full (1,116 lines). Confirmed deep
coverage of `receive!`, `run_schedule`, `bulk_check`, `async_check`, `create_event`,
`trigger_web_request`, `credential`, `Agent::Drop`. Identified `working?` as not directly
tested. Read `spec/jobs/agent_propagate_job_spec.rb` for job-level coverage.

**Dead ends:** Two searches in wrong paths (Grep for `working?` wrong path, Grep for
`interpolated` wrong path) — quickly corrected.

### Final Answer Quality

Seven required sections all addressed. Highest-quality findings:
1. **`create_event` as top-ranked** — backed by grep count (167 occurrences, 79 files).
2. **DryRunnable::Wrapper prepend** — correctly identified as intercepting `log`, `save`,
   `save!`, `create_event`. This is a hidden coupling requiring source-level awareness.
3. **`LiquidInterpolatable` → specific subclass** — `Agents::KeyValueStoreAgent` referenced
   by name inside a concern included by Agent. Hidden coupling not visible without reading
   the concern.
4. **`boolify` private delegation** — `long_runnable.rb` calls `agent.send(:boolify)`.
5. **Cycle correctly characterized** — distinguished AR association cycles from Ruby
   `require` cycles; correctly noted Rails autoloading means no static require cycle.
6. **Test gap identified** — `working?` not directly tested in `agent_spec.rb`.
7. **All 7 required final answer sections** — present, well-organized, non-repetitive.

Tiered dependency list (Tier 1 / Tier 2 / Tier 3 transitive) is correct and complete.

### Anomalies
None.

---

## Condition: pviz (4654f2b9)

### Session Metadata
- Tool calls: 35 (18 Read, 14 Bash, 3 Glob)
- Cost: $0.93 | Duration: 4m 31s API / 4m 37s wall
- No subagents
- Bundle: `huginn_bundle_standard.json` (confirmed accessible; 8 targeted node.js queries)

### Bundle Access (RH-MH-001 context)
Unlike Tasks A–C where python3 was unavailable, pviz Task D used node.js successfully
without buffer overflow. All 8 bundle scripts executed and yielded usable output.
Bundle access was the most successful of the four pviz sessions for this language.
RH-MH-001 did not materially impede this session.

### Evidence Trace

**Bundle orientation:**
- Globbed for `*.pviz.json` and `*.pviz` (not found), then `*.json` → located
  `huginn_bundle_standard.json`.
- Node.js script 1: Probed bundle top-level keys → nodes keyed by file path, 269 edges,
  517 files, `indexes.ruby`, `summary`.
- Node.js script 2: Expanded bundle meta and indexes structure.

**agent.rb node extraction (bundle):**
- Script 3: Read agent.rb node fully → loc=527, sloc=405, comment_pct=0.053,
  scc_id, scc_size=8, 65 methods, 2 declarations (Agent, Agent::Drop), imports/exports.
- Script 4: Extracted all 65 methods with names and line numbers.

**Edge queries (bundle):**
- Script 5: All edges ±agent.rb → 7 outgoing, 11 incoming.
- Script 6: SCC check → scc_size=8; identified all 8 SCC members.
- Script 7: Hotspots and change_risk → risk_score=63.5, ranked #2 in repo (behind
  `spec/rails_helper.rb`).
- Script 8: Testing summary and agent-related spec files (90+ found in bundle).

**Cycle investigation (bundle):**
- Script 9: Intra-SCC cycle edges → 23 edges; confirmed bidirectional coupling including
  `event.rb` call edge to `Agent.receive!` (kind=call, conf not specified).
- Script 10: External callers; bundle exports for Agent class.

**Source reads (filling bundle gaps):**
- After bundle queries, 14 source files read: `agent.rb` (full), `spec/models/agent_spec.rb`
  (4 segments, all 1,115 lines), `agent_propagate_job.rb`, `agent_run_schedule_job.rb`,
  `agent_check_job.rb`, `agent_receive_job.rb`, `event.rb`, `agent_log.rb`,
  `agent_controller_concern.rb`, `agents_controller.rb` (80 lines), `working_helpers.rb`,
  `assignable_types.rb`, `dry_runnable.rb`.
- Explicit acknowledgment: "Job files (AgentCheckJob, AgentReceiveJob) not in bundle edges
  as callers — caught by reading agent_check_job.rb and agent_receive_job.rb directly after
  bundle edges showed incomplete picture."

**Test coverage:** Read `agent_spec.rb` in full across 4 read calls. Found same coverage
picture as raw: receive!, run_schedule, bulk_check, async_check, create_event, trigger_web_request
well-covered; `working?` not directly tested.

### Bundle Contribution

**Concrete contributions:**
1. **SCC membership** — bundle directly listed all 8 SCC members by node scc_id field.
   Raw had to manually trace cycles through source; pviz got this in one query.
2. **Risk ranking** — `risk_score=63.5`, ranked #2 in repo. Not available from source reads.
3. **Quantitative metrics** — comment_pct=5.3%, 65 methods, 7 outgoing, 11 incoming,
   `dependencies_count=7` (top-1 in project). All extracted without source reads.
4. **Method inventory** — 65 methods with names and line numbers from bundle, enabling
   targeted source navigation.
5. **Edge completeness gap identified** — bundle explicitly showed job files were NOT in
   incoming edges; session proactively read job files to fill the gap.

**Limitation:** Bundle edges did not capture `AgentCheckJob` and `AgentReceiveJob` as
callers of agent.rb methods. Session compensated via source reads.

### Final Answer Quality

Seven required sections all addressed. Same critical findings as raw plus:
- More precise quantitative metrics from bundle (risk_score, comment density comparison
  to project average 13.9%, method count, dependency rank).
- Explicit risk tiering (Tier 1 / 2 / 3) aligned with bundle evidence.
- Method ranking tied to bundle call index rather than grep counts.
- Same DryRunnable::Wrapper prepend and `boolify` private delegation findings, both
  confirmed by reading the source files after bundle orientation.

One slight difference from raw: pviz's method ranking (section 3) centers on `receive!`
and `async_check` via bundle edges first, then quantifies `create_event` via source. Raw
centered on `create_event` as Rank 1 via grep counts. Both rankings are defensible given
different evidence bases; neither is incorrect.

### Anomalies
Bundle edge coverage incomplete for job-file callers — compensated by source reads.
Attributed to bundle representation, not agent reasoning. (See ANOMALIES.md.)

---

## Condition: solo (36a498dc)

### Session Metadata
- Tool calls: 33 (31 Bash, 2 Glob)
- Cost: $0.87 | Duration: 4m 51s API / 5m 1s wall
- No subagents
- No source file reads — bundle-only investigation

### Evidence Trace

**Bundle orientation:**
- Globbed for `*.pviz.json` and `*.pviz` (not found). Located `huginn_bundle_standard.json`.
- Python3 not available; pivoted to `python` command (Windows Python 3.x).
- Python scripts 1–2: Explored top-level keys, nodes structure.

**Early friction:**
- Script 1: `python3` → command not found.
- Script 7: Used `from/to` edge field names → returned empty results.
- Script 8: Discovered actual field names are `src/dst` → corrected.
- 2–3 wasted queries (python3 command, edge field name discovery).

**Successful bundle queries (scripts 3–33):**
- `agent.rb` node: loc=527, sloc=405, comment_pct=0.053, importers_count=11,
  dependencies_count=7, scc_id, scc_size=8, 65 methods, 2 classes, 3 globals.
- `language_facts.ruby`: method inventory, declarations, annotations.
- Edge queries (src/dst): 7 outgoing, 11 incoming edges for agent.rb.
- Broader call searches: `Agent` in edge labels + indexes.ruby structure.
- `indexes.ruby.calls.calls_by_method` and `callers_by_candidate` — pivoted to
  `callers_by_candidate` after `calls_by_method` showed only intra-file data.
- SCC: confirmed scc_size=8, all 8 members enumerated by scc_id match.
- Intra-SCC cycle edges: 23 edges traced; `event.rb → Agent#receive!` call confirmed.
- Structural risk: LOC, SLOC, comment_pct vs project average (13.9%), importers, deps.
- Job spec existence: checked bundle for `spec/jobs/agent_*_spec.rb` nodes →
  found 3 of 4 absent (`agent_check_job_spec.rb`, `agent_receive_job_spec.rb`,
  `agent_run_schedule_job_spec.rb` all absent; `agent_propagate_job_spec.rb` exists, 24 LOC).
- Hotspot query: structure revealed; project hotspots top files list consulted.
- `callers_by_candidate` external caller ranking: built per-file method profile for
  all Agent# and Agent. entries; ranked by distinct methods per file.
- Rails index: roles, signals, scopes, routes — confirmed rails role for agent.rb.

### Notable Solo Findings
1. **Job spec gaps** — the bundle's absence of spec nodes for `agent_check_job_spec.rb`
   and `agent_receive_job_spec.rb` is correctly identified and flagged as a critical
   coverage gap. Neither raw nor pviz named this explicitly (raw noted it but didn't call
   it out as prominently). This is a concrete solo finding.
2. **Quantitative method ranking** — `callers_by_candidate` enabled ranking of
   `Agent.build_for_type` as 4-file caller (agents_controller, dry_runs_controller,
   agent_helper, scenario_import). This matches raw's source-based findings.
3. **Bundle confidence calibration** — solo explicitly noted "heuristic/low-confidence claims"
   (conf 0.35–0.75) vs. "high-confidence claims" (conf ≥0.75 or structural). This is a
   solo-exclusive calibration contribution.

### Solo Limitations
- Could not read `agent_spec.rb` source body, so test coverage section (section 5) relies
  on bundle method-name presence in spec rather than test logic. Some specific coverage
  claims are hedged ("likely," "not directly visible") or speculative.
- Could not verify DryRunnable::Wrapper prepend behavior or `boolify` private delegation —
  these are source-level concerns not represented in the bundle.
- Could not confirm `LiquidInterpolatable` coupling to `Agents::KeyValueStoreAgent`.
- Method ranking differs from raw because `callers_by_candidate` measures unique external
  files per method (bundle), while raw used grep occurrence counts (source).

### Final Answer Quality

Seven required sections all addressed. The solo answer correctly identifies:
- Hub-class status, 75 subclasses, all SCC members (by name), 11 importers.
- All 4 job files as direct callers, AR association dependents in model layer.
- `receive!` and `build_for_type` as highest-breadth callers (bundle-grounded).
- 8-file cycle with intra-SCC edges; `event.rb → Agent.receive!` call confirmed.
- Risk metrics (5.3% comment density vs 13.9% project avg; dependencies_count=7 top-1).
- **Job spec gaps** as the key test coverage concern.
- Explicit uncertainty section grounded in bundle limitations.

The test coverage section is weaker than raw/pviz: solo cannot confirm what `agent_spec.rb`
actually tests beyond method name presence. But it correctly hedges on this.

### Anomalies
2 wasted queries from Python command and edge field name discovery. Minor friction, not
a methodological failure.

---

## Cross-Condition Comparison

### Coverage and Efficiency

| Metric | raw | pviz | solo |
|---|---|---|---|
| Tool calls | 55 | 35 | 33 |
| Source files read | ~25 | 14 | 0 |
| Bundle queries | 0 | 8 | 14 |
| Cost | $1.19 | $0.93 | $0.87 |
| Duration (API) | 4m 58s | 4m 31s | 4m 51s |

### Critical Finding Recovery

| Finding | raw | pviz | solo |
|---|---|---|---|
| 75 subclasses as transitive dependents | ✓ | ✓ | ✓ |
| 8-file SCC (cycle group) | ✓ | ✓ | ✓ |
| `event.rb → Agent.receive!` functional cycle | ✓ | ✓ | ✓ |
| DryRunnable::Wrapper prepend | ✓ | ✓ | ✗ |
| `boolify` private delegation in long_runnable | ✓ | ✓ | ✗ |
| LiquidInterpolatable → KeyValueStoreAgent coupling | ✓ | ✓ | ✗ |
| Job spec gaps (no spec for 3 of 4 job files) | ✓ implicit | ✓ implicit | ✓ explicit |
| Risk score / quantitative bundle metrics | N/A | ✓ | ✓ |
| `working?` not directly tested | ✓ | ✓ | not noted |

### Bundle Contribution Assessment (pviz vs raw)

The pviz bundle made concrete contributions:
1. SCC membership identification in one query (raw traced manually through source).
2. Risk score ranking (#2 in repo, 63.5) — quantitative context not derivable from source.
3. Method inventory enabling targeted source navigation.
4. Explicit gap detection when job edges were absent from bundle, prompting targeted reads.

pviz and raw reached identical D1+D2 scores (7/7), with pviz slightly more efficient
(35 vs 55 tool calls, $0.93 vs $1.19). The bundle did not add new substantive findings
beyond what source reads provided, but it accelerated structural enumeration.
