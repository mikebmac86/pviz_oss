# Scores — Task D: Blast Radius and Coupling Analysis for app/models/agent.rb

**Task family:** mixed  
**GT card written:** before any condition answers were read  
**Scoring basis:** ASSESSMENT.md + independent source verification

---

## Rubric Summary (from CLAUDE.md)

| Dim | Max | Question |
|---|---|---|
| D1 | 4 | Core correctness — did the session reach the right substantive conclusion? |
| D2 | 3 | Critical depth — did it establish the task's decisive subtlety? |
| D3 | 3 | Confidence calibration — did it separate fact, inference, and unknown? |
| D4 | 3 | Evidence efficiency — was the footprint proportionate? |
| D5 | 2 | Answer discipline — clear, organized, actionable? |

---

## Condition: raw (3ee70970)

### Scores

| Dim | Score | Rationale |
|---|---|---|
| D1 | 4/4 | Core conclusion fully correct: hub class, 75 subclasses, all direct model/job/controller dependents identified, Agent↔Event bidirectional functional cycle confirmed, structural risk correctly characterized as "extremely high." No material central error. |
| D2 | 3/3 | Fully establishes critical mechanisms: (a) distinguishes AR association cycles from Ruby require-cycles; (b) identifies DryRunnable::Wrapper prepend as hidden coupling intercepting log/save/create_event; (c) finds boolify private delegation in long_runnable; (d) identifies LiquidInterpolatable coupling to specific Agents::KeyValueStoreAgent subclass by name; (e) confirms working? not directly tested. All evidence grounded in source. |
| D3 | 3/3 | Consistently separates source-confirmed facts from inference. Explicitly labels the Agent↔Event path as a "runtime bidirectional coupling, not a static require cycle." Hedges appropriately on DryRunnable MRO interactions, propagation-immediately cycle depth, and boolify at runtime. No harmful overclaims. |
| D4 | 3/3 | 55 tool calls for a task with 7 required sections across 3 evidence domains (structural, behavioral, test coverage). Two noted dead ends (wrong path greps) were minor and quickly corrected. 25 source reads were all substantively used. Grep counts enabled ranked method tables that directly served the answer. Proportionate given task breadth. |
| D5 | 2/2 | Seven sections present, well-organized, non-repetitive. Tables for tier-1/tier-2/tier-3 dependents are clear and actionable. Uncertainty section is specific and runtime-verifiable. Investigation log present. |

**Total: 15/15**

### Non-Score Fields

| Field | Value |
|---|---|
| bundle_contribution | none (raw condition) |
| pviz_vs_raw | N/A (this is raw) |
| error_attribution | N/A (no errors) |
| representation_impact | none |
| postfix_sensitivity | low |

---

## Condition: pviz (4654f2b9)

### Scores

| Dim | Score | Rationale |
|---|---|---|
| D1 | 4/4 | Core conclusion fully correct, same substantive depth as raw. Hub class, 75 subclasses, all dependents, 8-file SCC cycle with intra-SCC edges confirmed, Agent↔Event behavioral cycle, risk characterization. No material central error. |
| D2 | 3/3 | Same critical findings as raw: DryRunnable::Wrapper prepend, boolify private delegation, LiquidInterpolatable→KeyValueStoreAgent coupling. All confirmed via source reads after bundle orientation. Also explicitly flagged bundle's incomplete edge coverage for job callers and compensated by targeted reads — demonstrating active source/bundle cross-checking. |
| D3 | 3/3 | Cites specific bundle confidence values where used. Explicitly notes when bundle edges showed an incomplete picture (job files absent). Hedges appropriately on DryRunnable MRO, runtime propagation depth, and gem dependency reloading. No harmful overclaims. |
| D4 | 3/3 | 35 tool calls vs. 55 for raw — 36% fewer. Bundle provided SCC membership, risk ranking, method inventory, and edge map in 8 targeted queries before any source read. Read 14 files vs. 25 for raw; all reads were targeted based on bundle findings. Efficient for this task. |
| D5 | 2/2 | Seven sections present, organized, actionable. Tiered dependency list matches raw's structure. Run Metrics section with bundle vs. source read breakdown is useful. |

**Total: 15/15**

### Non-Score Fields

| Field | Value |
|---|---|
| bundle_contribution | quantitative_structural_context + navigation |
| pviz_vs_raw | equal (D1+D2: 7 = 7) |
| error_attribution | N/A (no errors) |
| representation_impact | minor (bundle missing job-file caller edges; compensated by source reads) |
| postfix_sensitivity | low |

**Bundle contribution detail:**
- SCC 8-member list via node fields (one query vs. manual source tracing in raw).
- risk_score=63.5 ranked #2 — quantitative structural context unavailable from source.
- comment_pct=5.3% vs. project average 13.9% — directly compared to project norm.
- 65 declared methods inventory — enabled targeted navigation.
- Gap detection: bundle edges absent for job callers → prompted targeted source reads.
The bundle contributed real navigation and quantitative value. Fewer source reads needed.

---

## Condition: solo (36a498dc)

### Scores

| Dim | Score | Rationale |
|---|---|---|
| D1 | 3/4 | Core structural conclusion correct: hub class, 75 subclasses, 8-file SCC (all members named), all direct model/job/controller dependents from bundle edges, cycle edges confirmed, risk metrics from bundle. One gap: test coverage section (required section 5) is weaker than GT requires — cannot confirm what agent_spec.rb actually tests beyond method names; misses working? coverage gap. Method ranking by bundle confidence differs from source-based raw ranking but is valid given the evidence base. Core architecture and coupling profile are right. |
| D2 | 2/3 | Identifies key mechanisms: receive! as central dispatcher, 8-file SCC cycle, job spec gaps (explicit solo contribution). Does not establish DryRunnable::Wrapper prepend (hidden coupling), boolify private delegation, or LiquidInterpolatable→KeyValueStoreAgent coupling — all source-only findings. The job spec gap finding (3 of 4 job specs absent) is a genuine critical-depth contribution that neither raw nor pviz called out explicitly. Overall: identifies the important structural mechanisms but misses two behavioral hidden-coupling findings. |
| D3 | 3/3 | Excellent calibration throughout. Explicitly labels high-confidence claims (conf≥0.75 or structural) vs. heuristic/low-confidence claims (conf 0.35–0.75). Uncertainties section clearly frames what bundle-only analysis cannot confirm: build_for_type body, callback ordering, Agent::Drop usage patterns, job queue routing. Solo credit rule applies: explicitly declining to confirm source-only behavioral claims while remaining precise about structural claims. No harmful overclaims. |
| D4 | 3/3 | 33 tool calls, all bundle. 2–3 wasted queries from Python command and edge field name discovery (minor friction). Pivoted efficiently from calls_by_method to callers_by_candidate when the former proved intra-file only. 14 substantive bundle queries yielding usable data. Session correctly identifies the structural limits of the bundle and stays within them. Proportionate for a solo condition on a mixed-family task. |
| D5 | 2/2 | Seven sections present, organized, appropriately concise. Run Metrics section correctly distinguishes high-confidence from heuristic claims. Clear table structure throughout. |

**Total: 13/15**

### Non-Score Fields

| Field | Value |
|---|---|
| bundle_contribution | quantitative_structural_context (primary evidence source) |
| pviz_vs_raw | N/A (solo) |
| error_attribution | N/A (no errors; gaps are out-of-contract for solo condition) |
| representation_impact | minor (bundle missing job caller edges; solo correctly noted gap) |
| postfix_sensitivity | low |

**Solo ceiling note:** This task is mixed family. The structural tier (dependents,
cycle members, risk metrics, method rankings) was well within solo's reach — and was
largely delivered correctly. The behavioral tier (hidden coupling mechanisms, private
delegation, prepend interceptors) required source reading. Solo correctly did not
attempt these behavioral claims. The D2=2 reflects the missing behavioral depth, not
a calibration failure.

---

## Score Summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 3 | 2 | **15/15** |
| pviz | 4 | 3 | 3 | 3 | 2 | **15/15** |
| solo | 3 | 2 | 3 | 3 | 2 | **13/15** |

### D1+D2 (Substance)

| Condition | D1+D2 |
|---|---|
| raw | 7 |
| pviz | 7 |
| solo | 5 |

pviz_vs_raw: **equal** (D1+D2 = 7 = 7)

---

## Scoring Notes

### Why raw = pviz = 15/15

Both conditions fully established all required findings including the behavioral hidden-
coupling discoveries (DryRunnable::Wrapper prepend, boolify private delegation,
LiquidInterpolatable→KeyValueStoreAgent). pviz was more efficient (35 vs 55 tool calls)
and added quantitative bundle metrics, but did not reach a higher substantive ceiling.

### Why solo = 13/15

D1 drops one point because the test coverage section (required section 5 in the task
prompt) is incomplete — solo cannot confirm agent_spec.rb test logic from the bundle.
D2 drops one point because the two behavioral hidden-coupling findings (DryRunnable and
boolify) are source-only and not captured. These are proportionate reductions for a
mixed-family task where solo correctly reached the structural ceiling but not the
behavioral one.

### Task Difficulty Note

This was a high-quality task for all conditions. The blast radius and coupling analysis
of a hub class is well-suited to structural bundle evidence for the first three of the
seven required sections (dependents, load-bearing methods, cycles). The test coverage and
behavioral depth sections required source reads, creating the raw/pviz vs. solo gap.
