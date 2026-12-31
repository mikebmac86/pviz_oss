# Assessment: Kotlin/kotlinx.coroutines Task D

**Task:** Blast radius and coupling analysis for `kotlinx-coroutines-core/common/src/Job.kt`  
**Conditions run:** pviz, solo (raw not performed)

---

## Conditions

### pviz (65e39c10)

**Approach:** Bundle-first strategy: discovered bundle at `kotlinx_bundle_standard.json`, wrote 10 Python query scripts (query1.py–query10.py) and ran them via PowerShell to extract Job.kt node metrics, edge traversal, SCC analysis, symbol reference counts, risk rankings, and transitive fan-out. Then pivoted to source reads of Job.kt (691 lines), key test files, and selected dependent files. Ran Grep for function occurrence counts (invokeOnCompletion, DisposableHandle, cancelAndJoin, ensureActive, cancelChildren). Encountered a false start (tried python3 but only python was available in the session shell).

**Tool counts:** Read=14, Grep=6, Glob=4, Bash=2, PowerShell=15, Write=10  
**Source files read:** Job.kt, JobTest.kt, JobExtensionsTest.kt, JobStatesTest.kt, JobDisposeStressTest.kt, JobHandlersUpgradeStressTest.kt, NonCancellable.kt, Deferred.kt, CancellableContinuation.kt, JobSupport.kt, SelectJobTest.kt, MemoryFootprintTest.kt (12 unique files)  
**Bundle queries:** 10 (10 Python scripts written and run via PowerShell, each querying the bundle JSON)  
**Evidence mode:** source_plus_bundle

**What the session established:**
- LOC/SLOC/comment density: 691/628/70.8% (bundle + source confirmed)
- 63 direct import-edge importers; acknowledged 91 in task prompt and attributed discrepancy to same-package coupling not captured by import analysis
- Highest-cascade dependents: Guidance.kt (248 importers), Delay.kt (190 importers), with transitive estimate of ~378 additional files
- Load-bearing types ranked: Job (51 files), DisposableHandle (17 files)—from symbol_reference_candidates; extension function rankings (invokeOnCompletion: 37 files/89 occurrences, cancelAndJoin: 77 files/106 occurrences, ensureActive: 31 files/75 occurrences) from Grep across source
- No true cycles: SCC analysis confirmed scc_size=1 for Job.kt; global largest_scc_size=0; explained same-package reverse dependency (JobSupport.kt extends Job without import edge)
- Structural risk: 70.8% comment density, @Deprecated(HIDDEN) binary-compat shims (5 overloads), @SubclassOptInRequired guard, @InternalCoroutinesApi public members, MemoryFootprintTest asserting 24-byte JobImpl layout
- Test coverage: enumerated 17 test files including stress tests; confirmed JobHandlersUpgradeStressTest and JobDisposeStressTest have direct bundle edges to Job.kt; identified ChildJob/ParentJob/ChildHandle as not directly tested; noted MemoryFootprintTest fragility
- Risk score: 199.8, 8th highest in repo

**What the session missed or could not establish:**
- Nothing material missed. The session correctly established all GT-required conclusions with source-confirmed evidence.
- One minor imprecision: the session's dependents table lists "Guidance.kt" with 248 importers as having the highest transitive fan-out—bundle-confirmed—but source read of Guidance.kt was not performed; the session assumed these were real transitive dependents rather than checking if Guidance.kt is a re-export barrel. This is noted in the uncertainties section.
- The session noted the 63 vs. 91 importer discrepancy but did not definitively resolve it (correctly hedged as an uncertainty).

**Confidence calibration:**
Excellent. The session explicitly separated bundle-confirmed facts (SCC size, importer counts, LOC, declared types) from Grep-confirmed facts (occurrence counts) from source-confirmed facts (test structure, @Deprecated shims) from inferences (Guidance.kt transitive amplification). All major claims are traceable to specific tool results. The one explicit hedge—that same-package coupling makes 63 an undercount—is correct and well-explained.

**Bundle contribution (pviz only):**
quantitative_structural_context — The bundle provided: (a) the 63-importer count and edge list enabling ranked dependents table; (b) SCC membership (scc_size=1) enabling the cycle finding; (c) risk score and ranking (199.8, #8) enabling the structural risk summary; (d) symbol_reference_candidates for type-level ranking (Job: 51, DisposableHandle: 17); (e) transitive fan-out per direct importer (Guidance.kt: 248, Delay.kt: 190). The session demonstrated source_bundle_self_audit at one point: noting the bundle's 63 importer count contradicts the task prompt's 91 and explaining why. The bundle materially shaped the final ranking tables and risk assessment in ways that source reads alone could not have achieved efficiently.

**Anomalies:**
- Write=10 is unusual but explained: the session wrote Python query scripts to disk and ran them via PowerShell, a reasonable workaround for the Bash/python3 failure.
- The session report mentions "query1.py through query10.py" but only 5 PowerShell calls contained inline python bundle queries per the tool count analysis; the remainder ran the written script files. No anomaly—this is a coherent workflow.

---

### solo (1fc25b3a)

**Approach:** Bundle-only strategy. Located bundle at `kotlinx_bundle_standard.json`, then ran 34 PowerShell calls executing Python inline commands (`python -c "..."`) to systematically query the bundle. Queried: bundle structure, Job.kt node metrics, incoming/outgoing edges, SCC analysis, symbol_reference_candidates, change_risk summary, transitive fan-out per dependent, test file details (LOC, functions, dependencies), bidirectional edge pairs, and final production vs. test edge breakdown.

**Tool counts:** Glob=2, PowerShell=34  
**Source files read:** none  
**Bundle queries:** 34  
**Evidence mode:** bundle_only

**What the session established:**
- LOC/SLOC/comment density: 691/628/70.8% (bundle confirmed)
- 63 direct importers (45 production + 18 test); cross-module spread across 7 distinct modules
- Highest-cascade dependents correctly ranked: Guidance.kt (248), Delay.kt (190), Timeout.kt (46), Select.kt (46), CancellableContinuation.kt (39), Deferred.kt (20)
- Load-bearing types: Job (51 files), DisposableHandle (17 files)—from symbol_reference_candidates
- Declared types list: ChildHandle, ChildJob, DisposableHandle, DisposeOnCompletion, Job, Job.Companion, NonDisposableHandle, ParentJob
- Extension function names from language_facts (22 functions), globals (children, isActive, isCancelled, isCompleted, job, onJoin, parent)
- No true SCC cycles: confirmed scc_size=1, global largest_scc_size=0; identified three bidirectional reference pairs (Job.kt ↔ CompletableJob.kt, Exceptions.common.kt, Select.kt) but correctly labeled them NOT true cycles per SCC analysis
- Risk score: 199.8, #8 in repo (change_risk summary)
- Test file function names from language_facts (JobTest.kt: 17 functions, JobStatesTest.kt: 4 functions, JobExtensionsTest.kt: 6 functions)
- Confirmed only 2 test files have direct bundle edges to Job.kt: JobHandlersUpgradeStressTest.kt and JobDisposeStressTest.kt
- Correctly identified that JobTest.kt, JobStatesTest.kt, JobExtensionsTest.kt have no direct edge to Job.kt (access via same-package)
- Explicit uncertainty on function-level call frequency (cannot rank individual functions within Job.kt)
- Noted all edges carry confidence: 0.65 (mixed_old_new evidence class)

**What the session missed or could not establish:**
- Could not confirm @Deprecated(HIDDEN) binary-compat shims—mentioned annotation_reference_count (35) but could not read the actual shim declarations
- Could not confirm MemoryFootprintTest's 24-byte layout assertion (source required)
- Function-level call frequency rankings for invokeOnCompletion, cancelAndJoin, ensureActive are inferred from test function names and stated as inference, not bundle-confirmed (correctly flagged)
- Could not read Guidance.kt to confirm whether it re-exports Job types or just references them (correctly noted as uncertainty)
- Correctly identified the 63 vs. 91 discrepancy but attributed it less definitively than pviz (which had source to confirm JobSupport.kt implements Job without import edge)

**Confidence calibration:**
Strong. The session consistently separated bundle-confirmed claims from inferences. Explicitly labeled "This ranking is inference from test function names and common API knowledge — not directly bundle-confirmed" for function-level rankings. Flagged confidence: 0.65 on all edges as a material caveat. Applied solo credit rule correctly: reported bundle-only limitations in the "Bundle-Only Limitations" section at the end. No overclaims observed.

**Bundle contribution:** n/a (solo condition)

**Anomalies:**
None. 34 bundle queries is high but non-redundant—each query targeted a distinct aspect of the analysis (node metrics, edges, SCC, symbols, test details, production vs. test breakdown, etc.).

---

### Cross-condition comparison

**Convergence:** Both conditions converged on the same core conclusions: 63 import-edge importers (+ same-package undercount), Guidance.kt/Delay.kt as highest-cascade dependents, Job and DisposableHandle as top types, no SCC cycles, bidirectional reference pairs identified, risk score 199.8 / #8, rich test suite with JobHandlersUpgradeStressTest and JobDisposeStressTest being the only tests with direct Job.kt edges. Both explicitly addressed the 63 vs. 91 discrepancy.

**Evidence that pviz found source raw missed (or vice versa):**
Raw was not run. Pviz found via source reads:
- Actual @Deprecated(HIDDEN) binary-compat shims (5 overloads) in Job.kt—not directly derivable from bundle (annotation_reference_count=35 exists but not broken down by annotation type)
- MemoryFootprintTest.kt assertion that JobImpl layout is exactly 24 bytes
- Exact Grep-based function occurrence counts (invokeOnCompletion: 89 occurrences / 37 files; cancelAndJoin: 106 occurrences / 77 files; ensureActive: 75 occurrences / 31 files)—solo could only infer from test names
- Source confirmation that JobSupport.kt's `class JobSupport : Job, ChildJob, ParentJob` explains the same-package back-dependency
- NonCancellable.kt implementing ChildJob, ChildHandle directly verified from source

Solo correctly bounded its uncertainty for all of these: inferred or flagged as unconfirmable, never overclaimed.

**Solo capability boundary for this task:**
Solo correctly established all bundle-extractable structural data (importer counts, cascade dependents, SCC analysis, declared types, risk score, test file inventories, symbol reference counts). It hit the expected ceiling: function-level call frequency, binary-compat shim details, MemoryFootprintTest assertion content, and Guidance.kt re-export semantics all required source reads and were correctly hedged as bundle limitations.

**Condition ranking for this task:**
pviz > solo (no raw). Pviz produced a materially richer answer due to source reads: Grep-confirmed function occurrence rankings, @Deprecated(HIDDEN) shim inventory, MemoryFootprintTest assertion, and source-verified same-package coupling. Solo produced a complete bundle-grounded analysis with appropriate uncertainty bounds. The gap is real (source reads added quantitative function-level evidence and qualitative risk details) but solo's answer remains highly useful and well-calibrated.
