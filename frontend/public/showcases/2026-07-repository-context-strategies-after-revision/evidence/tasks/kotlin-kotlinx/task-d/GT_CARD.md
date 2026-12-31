## GT Card: Kotlin/kotlinx.coroutines Task D

**Task prompt (verbatim condensed):** Blast radius and coupling analysis for `kotlinx-coroutines-core/common/src/Job.kt`. Investigate: (1) direct and transitive dependents; (2) most load-bearing types/functions/constants; (3) circular dependencies/cycles; (4) structural risk indicators (commenting density, file size, dependency count); (5) tests that must pass and whether they cover the highest-risk areas. Answer must be source-grounded. Output format: coupling summary, highest-impact dependents list, ranked symbols, cycles, test coverage assessment, uncertainties, inspected-files list.

**Task family:** structural_native

**Core mechanism / structural conclusion:**
`Job.kt` is the foundational interface file for the entire kotlinx-coroutines ecosystem, defining `Job`, `Deferred`, `DisposableHandle`, `ChildJob`, `ParentJob`, `ChildHandle`, and 22+ extension functions. The bundle reports 63 import-edge importers (63 being the floor; the task prompt's hub_summary shows 91 edges including same-package semantic references not captured as import edges). The file has 691 LOC / 628 SLOC, 70.8% comment density, risk score 199.8 (8th highest in repo). SCC analysis confirms `scc_size=1`—no true circular dependency cycles. The highest-cascade dependents are `Guidance.kt` (248 own importers) and `Delay.kt` (190 own importers), meaning a breaking change to `Job.kt` could cascade to nearly the entire codebase. The `Job` interface itself is referenced by 51 of 63 importers, making it the single most load-bearing type. `DisposableHandle` is a distant second at 17 files.

**Critical depth point:**
The cycle question requires distinguishing between **true SCCs** (none—`scc_size=1` for all relevant files, `largest_scc_size=0` globally) and **bidirectional symbol-reference pairs** (e.g., `Job.kt ↔ CompletableJob.kt`, `Job.kt ↔ Exceptions.common.kt`, `Job.kt ↔ Select.kt`). These bidirectional pairs exist but are NOT cycles per SCC analysis. A complete answer must also note the 63 vs. 91 importer discrepancy and attribute it to same-package files that access `Job` types without an explicit import statement (e.g., `JobSupport.kt`, `AbstractCoroutine.kt`)—the bundle's import-edge analysis cannot capture same-package coupling, making the true dependency count higher than 63.

**Required conclusions:**
- **Direct dependents:** 63 import-edge importers confirmed by bundle; true count higher (~91 per hub_summary) due to same-package coupling
- **Transitive blast radius:** Dominated by Guidance.kt (248 further importers) and Delay.kt (190); a two-hop breaking change could touch the majority of the codebase
- **Load-bearing types (ranked):** #1 `Job` interface (51 files), #2 `DisposableHandle` (17 files), then `ChildJob`/`ParentJob`/`ChildHandle` (internal, 1 file each)
- **Load-bearing functions:** `invokeOnCompletion`, `cancelAndJoin`, `ensureActive`, `cancel`, `cancelChildren` are highest-use extension functions (confirmable by source grep; bundle reports function names but not per-function call counts)
- **Cycles:** None (scc_size=1, global largest_scc_size=0); bidirectional reference pairs exist but are not true cycles
- **Structural risk indicators:** 70.8% comment density (non-obvious semantic contracts), @Deprecated(HIDDEN) binary-compat shims (JVM ABI constraint), @SubclassOptInRequired guard on `Job` interface, multiple @InternalCoroutinesApi-marked public members
- **Test coverage:** Rich test suite (JobTest.kt, JobStatesTest.kt, JobExtensionsTest.kt, CompletableJobTest.kt, JobDisposeStressTest.kt, JobHandlersUpgradeStressTest.kt); key gap: most tests access Job via same-package resolution (no direct bundle edge to Job.kt except JobHandlersUpgradeStressTest and JobDisposeStressTest); ChildJob/ParentJob/ChildHandle interfaces not directly tested; MemoryFootprintTest.kt asserts exact 24-byte layout of JobImpl

**Disallowed claims:**
- That Job.kt has cycles (SCC analysis is unambiguous—no cycles)
- That there are exactly 91 importers (91 is the hub_summary edge count including same-package; import-edge count is 63)
- That JobTest.kt directly imports Job.kt (bundle shows no direct edge; access is via same-package)
- That per-function call frequency rankings are bundle-confirmed (bundle provides type-level symbol_reference_candidates, not function-level call counts)

**Acceptable evidence by condition:**
- raw: n/a (raw not run for this task)
- pviz: Bundle queries (edge traversal, SCC data, risk scores, symbol_reference_candidates) combined with source reads of Job.kt, test files, and dependent files; Grep for function occurrence counts
- solo: Bundle queries only; can confirm import-edge counts, SCC analysis, declared types, LOC metrics, test file existence and function names, symbol_reference_candidates type-level counts; cannot confirm function-level frequency or read source file contents

**Known representation limits:**
Same-package Kotlin files that reference `Job` types without an explicit import statement are invisible to the bundle's import-edge analysis. This means `JobSupport.kt`, `AbstractCoroutine.kt`, and files in the `kotlinx.coroutines` package that use `Job` types are underrepresented in the 63-importer count. The bundle cannot determine per-function call frequency within `Job.kt`—only which types are referenced how many times. All edges carry `confidence: 0.65` (`evidence_class: mixed_old_new`), which is mid-confidence.

**Expected solo ceiling:**
Solo can correctly establish: import-edge importer count (63), top cascade dependents (Guidance.kt, Delay.kt) with their own importers counts, SCC status (no cycles), declared types in Job.kt, LOC/comment metrics, risk score ranking, cross-module spread (7 modules), test file existence and function-name lists from language_facts, symbol-level reference counts (Job: 51 files, DisposableHandle: 17 files), and the 63 vs. 91 discrepancy observation. Solo cannot read source to confirm @Deprecated(HIDDEN) shims, exact extension function rankings by call frequency, or MemoryFootprintTest assertions—these require source handoff or explicit hedging.

**Source authority:**
`kotlinx-coroutines-core/common/src/Job.kt` (primary), `common/src/JobSupport.kt` (implementation), `common/src/NonCancellable.kt` (implements ChildJob/ParentJob/ChildHandle), `common/test/JobTest.kt`, `jvm/test/JobDisposeStressTest.kt`, `jvm/test/JobHandlersUpgradeStressTest.kt`, `jvm/test/MemoryFootprintTest.kt`. For cycle verification: `common/src/CompletableJob.kt`, `common/src/Exceptions.common.kt`, `common/src/selects/Select.kt`.
