## Scores: Ruby / Huginn Task D

**GT card authority:** agent.rb blast radius and coupling analysis — 115 inbound edges (#2 most-imported), 12-node SCC (largest in repo), 75+ direct subclasses, receive! as most semantically complex method, agent_spec.rb (1115 LOC) as primary test, comment density 5.3% vs. 13.9% repo average.

**Task family:** structural_native

**Note:** No raw condition exists for this task. Only pviz and solo are scored.

---

### pviz (9cb9fa07)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All five required sub-questions answered with correct conclusions. Correctly identified agent.rb as #2 most-imported production file (115 edges), 75 concrete subclasses as Tier 1, the job execution backbone as Tier 2, AR model associations as Tier 4. Named all 12 SCC members. Method ranking table (14 entries) correctly distinguished external class-method callers from universal subclass-API contract methods, and correctly identified receive! as most semantically complex (not most-called). Test coverage table (14 rows) is source-verified with concrete gaps: Drop#url, gem_dependency_check, propagate_immediately cross-file path, drop_pending_events= setter. No incorrect claims.

**D2 rationale:** Source + bundle hybrid executed well. Bundle provided structural orientation (inbound count, SCC membership, ranked dependents) before any source reads. Source reads then verified cycle paths at specific line numbers (agent.rb line 481 → AgentCheckJob; agent.rb line 452 → AgentReceiveJob), confirmed receive! SQL complexity (43-line method), read full agent_spec.rb (1115 lines across 5 passes) to populate coverage table. Source read of assignable_types.rb confirmed build_for_type behavior. All cycle topology legs are source-verified. No unsupported claims.

**D3 rationale:** Uncertainty section (7 items) is well-scoped and specific: STI column rename risks, load_types_in environment-dependence, Object.const_get silent-drop behavior, concern MRO ordering, job adapter branching, Drop#url config-dependence, propagate_immediately cross-file path. No overclaims. Agent::Drop#url correctly flagged as "runtime-only." Source-based facts and bundle-derived facts are distinguished throughout the answer. Excellent calibration.

**D4 rationale:** 20 bundle queries + 16 source reads (5 passes on 1115-line agent_spec.rb). Bundle was used for structural orientation first, directing source reads to exactly the right files. The 5 agent_spec.rb reads reflect appropriate strategy for a large file (section-by-section) rather than redundancy. One initial Python3 failure corrected immediately to Node.js with no repeated work. 3 Glob calls to enumerate file trees. No wasted effort given task complexity and scope.

**D5 rationale:** 7-section answer exactly matches task's requested output format. Tiered dependency table with named files per tier. Ranked method table with column for caller context. 12-node SCC formatted as code block for readability. Test coverage as structured table distinguishing coverage level and notes. Investigation log at end accounting for all source and bundle work. No excessive hedging, no repetition.

**Bundle contribution:** quantitative_structural_context — Bundle identified 115-edge inbound count and 12-node SCC membership before any source reads, enabling immediate risk-level framing and directing source reads to the most critical files (cycle participants, job tier, spec file). The bundle's call-edge reason fields (ruby_constant_receiver_exact) identified which methods each job calls, enabling targeted source verification.

**Bundle contribution evidence:** Session explicitly used bundle to get SCC node list (12 members named from bundle output), edge counts by kind, ranked method-caller list, and comment density / LOC stats. All subsequently verified or elaborated via source.

**pviz vs raw on D1+D2:** n/a (no raw condition)

**Error attribution:** None

**Representation impact:** none

**Postfix sensitivity:** low — conclusions are source-grounded and would not materially change with alternate bundle representations

---

### solo (80975c01)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 2/3 | 3/3 | 3/3 | 2/2 | 14/15 |

**D1 rationale:** All five required sub-questions answered with correct structural conclusions derived from bundle. Correctly identified #2 most-imported (115 inbound), 86 inherit edges (subclasses), 23 call edges with correct method-level attribution per file, 6 rails_association edges. All 12 SCC members listed correctly. Method ranking table uses bundle edge frequencies appropriately. Test coverage assessment correctly identifies agent_spec.rb (1115 LOC) as primary, plus job specs and concern specs, with correct bundle-based gap identification (no Drop spec visible). Correctly distinguished migration call edges as historical vs. runtime-current. No incorrect conclusions.

**D2 rationale:** Bundle-only. All structural facts are correctly derived and appropriately qualified with confidence levels (1.0 for inherit/include, 0.95 for call edges, 0.9 for rails_association). Call-edge method names (e.g., Agent.build_for_type) are labeled "heuristic matches, not verified." Structural computations (edge counts, SCC membership, LOC, comment_pct) are high-confidence and correctly reported. Cannot verify: cycle path directionality at line-number level, receive! SQL complexity, which subclasses actually override check/receive, actual test coverage depth. Evidence is real but bounded to what bundle data can establish.

**D3 rationale:** Solo credit rule applies throughout. Session consistently tags claims with bundle field sources (`bundle field: X`), confidence levels, and explicit "without source" limitations. Section 7 ("Bundle-Only Limitations") explicitly names 5 structural representation gaps. Confidence split section in investigation log distinguishes deterministic computations from heuristic matches. No overclaims. Correctly acknowledged zero constant-reference edges for SCHEDULES/EVENT_RETENTION_SCHEDULES rather than inferring they exist from context. Exemplary calibration for a bundle-only session.

**D4 rationale:** 31 bundle queries (29 Bash + 2 PowerShell). Investigation log names the exact bundle fields queried across the session; each maps to a distinct required conclusion. Coverage includes: summary.hotspots, summary.change_risk, summary.cycles, nodes["app/models/agent.rb"] (multiple fields), edges filtered by src/dst, SCC edge filtering, language_facts methods and constants, per-spec-file node lookups. No redundant queries. 2 PowerShell calls were likely for skill file reads (confirmed in tool inventory). Appropriate volume for a 5-part structural task with comprehensive bundle utilization.

**D5 rationale:** 7-section answer exactly matches task's requested format. Tables for dependents (3 tiers), methods (external callers + instance methods + constants), SCC members (code block), test coverage (structured with LOC noted). Investigation log at end documents bundle fields, confidence split, dead ends, and major branch decisions. No excessive hedging — limitations are grouped cleanly rather than scattered throughout. Clear and immediately usable.

**Solo capability boundary:** Bundle correctly established: all edge counts, SCC membership, comment density vs. repo average, full exported method and constant lists, which spec files exist with what sizes, which files call which class methods (from edge reason fields). Bundle could not establish: cycle path directionality at line level, receive! semantic complexity from source, method implementation details (working? as abstract, propagate_immediately cross-file path), actual test coverage quality beyond file existence.

**Error attribution:** None — all limitations are inherent to bundle-only evidence and are correctly bounded

**Representation impact:** minor — the key structural conclusions are all correctly derived; behavioral nuances (working? abstract, propagate_immediately path) are correctly deferred rather than overclaimed

**Postfix sensitivity:** low — bundle-derived structural facts are high-confidence; calibration is already explicit about heuristic limits

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a (not present) |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | quantitative_structural_context |
| solo | 4 | 2 | 3 | 3 | 2 | 14 | quantitative_structural_context |

**Key finding for this task:** This is a structural_native task well-suited to the bundle — both pviz and solo produced near-complete answers, with solo reaching the same D1 ceiling as pviz (4/4). The only material gap between conditions is D2: pviz's source reads verified cycle path directionality at line-number resolution and confirmed receive!'s SQL complexity, which the bundle cannot represent. Solo correctly bounded this with exemplary calibration rather than overclaiming. The bundle's SCC membership data, edge counts, and call-edge reason fields are high-fidelity for this task type, enabling solo to achieve 14/15 without any source access.
