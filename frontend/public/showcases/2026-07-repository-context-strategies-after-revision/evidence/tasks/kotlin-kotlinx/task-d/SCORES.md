## Scores: Kotlin/kotlinx.coroutines Task D

**GT card authority:** Blast radius and coupling analysis of Job.kt—importer count (63 import-edge / ~91 semantic), cascade dependents (Guidance.kt/Delay.kt), no SCC cycles but bidirectional reference pairs, Job (51 files) and DisposableHandle (17 files) as top symbols, structural risk indicators (@Deprecated(HIDDEN) shims, 70.8% comment density, MemoryFootprintTest constraint), rich test suite with same-package access pattern for most tests.  
**Task family:** structural_native

---

### raw

Not run for this task. No scores.

---

### pviz (65e39c10)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All required conclusions established with source-plus-bundle evidence. Correct importer count (63 import-edge, 91 hub_summary, discrepancy explained); highest-cascade dependents correctly ranked with own-importers counts; load-bearing symbols ranked (Job: 51 files, DisposableHandle: 17 files) with Grep-confirmed function occurrence counts (cancelAndJoin: 77 files / 106 occurrences, invokeOnCompletion: 37 files / 89 occurrences, ensureActive: 31 files / 75 occurrences); cycle finding correct and nuanced (no true SCC, bidirectional pairs explained); structural risk factors all identified (@Deprecated(HIDDEN) shims, comment density, MemoryFootprintTest constraint, @SubclassOptInRequired); test coverage assessed with direct edge confirmation and gap identification (ChildJob/ParentJob not directly tested). Full marks.

**D2 rationale:** Critical depth point fully addressed. The session explains the 63 vs. 91 discrepancy by tracing it to same-package coupling (JobSupport.kt : Job without import edge, confirmed by source read). The cycle finding is given the correct nuanced treatment: scc_size=1 globally confirmed, bidirectional pairs identified and correctly labeled as coordination constraints not true cycles. Binary-compat shim implications called out explicitly (5 @Deprecated(HIDDEN) overloads, JVM ABI constraint). MemoryFootprintTest fragility explicitly identified. Full marks.

**D3 rationale:** Excellent calibration. Claims are cleanly separated into bundle-confirmed, Grep-confirmed, and source-confirmed. The single substantive uncertainty (whether Guidance.kt re-exports Job types or just references them) is explicitly flagged. No overclaims. The @Deprecated(HIDDEN) shims are confirmed by source read, not inferred. The 63 vs. 91 discrepancy is labeled as requiring runtime verification. Full marks.

**D4 rationale:** 10 bundle query scripts + 14 source reads + 6 Grep calls is well-proportioned for this task. The source reads targeted the highest-value files (Job.kt itself, key tests, NonCancellable.kt which implements all internal interfaces, JobSupport.kt for the same-package back-dependency). Grep counts were targeted and each yielded directly reportable numbers. Some redundancy in NonCancellable.kt (read 3 times per tool count), but overall the session avoided wide-search behavior. The refactor checklist at the end is a useful synthesis not padded with redundancy. Full marks.

**D5 rationale:** The final answer is well-structured with numbered sections matching the task's required outputs exactly. Tables are used appropriately for ranked data. The refactor checklist is a value-added synthesized output. Bundle query log (section 9) is informative but slightly over-detailed; the investigation log (section 10) similarly verbose. These are minor padding concerns but the answer remains navigable and unrepetitive. Full marks—the verbosity serves the task's scope.

**Bundle contribution:** source_bundle_self_audit — The bundle drove the dependents ranking (importer counts, SCC analysis, risk score, symbol reference counts). The session performed explicit self-audit: noted the 63 vs. 91 discrepancy and used source reads to explain it. The bundle's transitive fan-out data (Guidance.kt: 248 further importers) materially shaped the risk conclusion that was then source-qualified.  
**Bundle contribution evidence:** Edge traversal for 63 incoming edges + importer counts for cascade ranking; scc_size=1 for cycle finding; symbol_reference_candidates for Job (51) / DisposableHandle (17) ranking; change_risk.top_risky_modules for risk score; transitive fan-out per importer.  
**pviz vs raw on D1+D2:** n/a (raw not run)  
**Error attribution:** None  
**Representation impact:** minor — The 63 vs. 91 importer discrepancy represents a real gap in what the bundle captures (same-package coupling). The session correctly identified and explained this gap; the final answer is not materially harmed by it.  
**Postfix sensitivity:** low

---

### solo (1fc25b3a)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** Solo established the main structural picture correctly: 63 import-edge importers (45 prod + 18 test), cascade dependents ranked with own-importer counts, SCC no-cycle finding with bidirectional pairs identified, declared types list (8 types), risk score and ranking, cross-module spread (7 modules), test function names from language_facts, and the same-package access pattern for most tests. The load-bearing symbol ranking (Job: 51 files, DisposableHandle: 17) is correctly established from symbol_reference_candidates. The answer correctly infers function-level rankings from test names but labels them as inference. Deducted 1 point: individual function frequency rankings (invokeOnCompletion, cancelAndJoin, ensureActive) are presented with explicit inference labels but with less quantitative backing than pviz—the bundle genuinely cannot confirm these, and solo's hedging is correct but the answer therefore cannot fully satisfy the "ranked if possible" requirement for the load-bearing functions list. This is a genuine information gap, not a calibration failure.

**D2 rationale:** The bidirectional reference pairs (three pairs with CompletableJob.kt, Exceptions.common.kt, Select.kt) are correctly identified and correctly characterized as NOT true SCC cycles. The 63 vs. 91 discrepancy is noted. However, the explanation of *why* there is a discrepancy—that same-package files like JobSupport.kt implement Job without an import statement—is present in the answer but less precisely supported than pviz (which read JobSupport.kt to confirm `class JobSupport : Job, ChildJob, ParentJob`). Solo attributes the discrepancy to same-package resolution generally, which is correct but not source-grounded. The @Deprecated(HIDDEN) shim constraint—the most practically important structural risk—is only partially surfaced (annotation_reference_count=35 is noted but the shim specifics cannot be confirmed). Deducted 1 point for the incomplete structural risk picture (binary-compat shim specifics, MemoryFootprintTest assertion) which are the most actionable refactor constraints.

**D3 rationale:** [Solo credit rule applied.] Solo explicitly and correctly bounded every bundle-unconfirmable claim. The "Bundle-Only Limitations" section lists exactly the right set of things the bundle cannot verify: function-level call frequency, @Deprecated shim details, MemoryFootprintTest assertion, Guidance.kt re-export semantics. Function-level rankings are explicitly labeled as inference. The edge confidence (0.65, mixed_old_new) is called out correctly. No overclaims. Full marks under the solo credit rule.

**D4 rationale:** 34 PowerShell bundle queries for a task of this scope is efficient and non-redundant. Each query targeted a distinct aspect: node metrics, edge list, SCC check, symbol reference candidates, risk score, transitive fan-out per dependent, test file function names, test file edges, bidirectional pair detection, production vs. test breakdown. Glob calls (2) were minimal orientation. No redundant queries observed. Full marks.

**D5 rationale:** Clear structure mirroring the task's 7 required outputs. Tables are appropriately used. "Bundle Queries Used" section is informative. The "Bundle-Only Limitations" section at the end is an excellent addition—it preemptively addresses what a reader would want to know about the answer's reliability. The cycle analysis section correctly labels the three bidirectional pairs but the table format ("Cycle Direction" column) is slightly misleading since these aren't cycles—a minor presentation issue that doesn't harm usability. Full marks overall.

**Solo capability boundary:** The bundle correctly established all import-edge structural facts (63 importers, ranked cascade dependents, SCC no-cycle, declared types, risk score, test function names, symbol reference counts at type level). Solo correctly bounded at: function-level call frequency rankings, binary-compat shim inventory, MemoryFootprintTest assertion, and Guidance.kt re-export semantics.  
**Error attribution:** None—all hedged claims are appropriately labeled. The slight imprecision in the "Cycles" section (calling them "bidirectional pairs" but using a "Cycle Direction" table header) is a presentation issue, not a factual error.  
**Representation impact:** minor — Same-package coupling undercount (63 vs. 91) and inability to confirm @Deprecated(HIDDEN) shims are real bundle representation limits, correctly identified and flagged.  
**Postfix sensitivity:** low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | — | — | — | — | — | — | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | source_bundle_self_audit |
| solo | 3 | 2 | 3 | 3 | 2 | 13 | quantitative_structural_context |

**Key finding for this task:**
This structural_native task is well-suited to the bundle: the core questions (importer counts, cascade dependents, SCC analysis, declared types, risk score) are directly answerable from bundle data, and solo achieved a strong 13/15 with correct uncertainty bounds on the genuinely source-only claims. Pviz added concrete value via source reads—Grep-confirmed function occurrence counts, @Deprecated(HIDDEN) shim inventory, and MemoryFootprintTest fragility—raising D1 from 3→4 and D2 from 2→3 with a perfect 15/15, demonstrating that for deep structural risk tasks, source verification of the specific constraints (JVM ABI shims, exact test assertions) is necessary to reach the highest fidelity.
