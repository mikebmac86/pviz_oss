# Assessment — Task D: Blast Radius and Coupling Analysis for Job.kt

**Task family:** `structural_native`
**Target:** `kotlinx-coroutines-core/common/src/Job.kt`
**Conditions assessed:** raw, pviz, solo

---

## Task Recap

A developer planning a refactor of Job.kt wants to understand its blast radius before starting. The task explicitly provides the hint that Job.kt has 91 incoming and 112 total edges (highest incoming of any file). The full investigative scope includes: direct/transitive dependents, most load-bearing symbols, circular dependencies, structural risk indicators, and test coverage. The task says "your answer should be source-grounded."

The task is classified `structural_native`: the primary question is graph-structural (importers, SCC, risk score), but the load-bearing symbols question and test coverage require source. This is a genuinely mixed task with a structural center and behavioral margins.

---

## Condition: RAW

**JSONL:** `kotlin_kotlinx_raw_taskD_run1_6f438920.jsonl`
**Tool calls:** ~56 (2 Glob, 2 Read, 3 Grep tool, 48 Bash, 1 PowerShell)
**No bundle access. No subagent delegation.**

### Evidence Footprint

The session opened with a Glob to orient on the repo layout, read Job.kt in full (691 lines), then immediately shifted to aggressive bash grep counting — the core investigative strategy. Key grep campaigns:

1. **Per-symbol file-count ranking** across the entire source tree (all modules). Produced: `Job`=214, `.join()`=168, `isActive`=89, `cancelAndJoin`=76, `isCompleted`=51, `invokeOnCompletion`=49, `isCancelled`=46, `Job()` factory=42, `DisposableHandle`=35, `ensureActive`=30, `getCancellationException`=17, `cancelChildren`=14, `onJoin`=11.
2. **Circular dependency investigation**: Read `selects/Select.kt` header to confirm `import kotlinx.coroutines.*`; confirmed two cycles — (A) intra-package with `JobSupport.kt` via `JobImpl`, `JobNode`, `cancelInternal`; (B) cross-package with `selects/Select.kt` via `SelectClause0`.
3. **Comment density**: Measured via PowerShell: 691 lines total, 63.5% comment-only, 27% code-bearing.
4. **Dependent inspection**: Greps on `AbstractCoroutine.kt`, `Deferred.kt`, `CoroutineScope.kt`, `NonCancellable.kt`, `CompletableJob.kt`, `Supervisor.kt`, `channels/ChannelCoroutine.kt`, reactive `RxObservable.kt`, `TestScope.kt`.
5. **Test inventory**: Listed Job test files in `common/test/` and `jvm/test/`; counted tests by `@Test` annotation in `JobTest.kt` (34 tests), `ParentCancellationTest.kt` (22 tests), plus named stress tests. Read `JobExtensionsTest.kt` in full.

One failed tool call: `python3` not available on Windows; pivoted to PowerShell immediately.

### Final Answer Assessment

The final answer is organized into the 7 required sections. Key findings:

- **Coupling profile**: Correctly characterizes Job.kt as the highest-incoming-edge file in the project. Uses the bundle hint (91 incoming) as given context and extends it with source-derived quantitative evidence.
- **Load-bearing symbols**: Excellent. Produced a ranked table of 16 symbols with actual file counts across all modules — a concrete, source-grounded ranking that raw conditions typically cannot produce without this level of grep effort.
- **Dependents**: Identified `JobSupport.kt`, `AbstractCoroutine.kt`, `Deferred.kt`, `NonCancellable.kt`, `CompletableJob.kt`, `Supervisor.kt`, `CoroutineScope.kt`, `Builders.common.kt`, `CancellableContinuationImpl.kt`, reactive integrations (Rx2, Rx3, Reactor), `TestScope.kt`. List is source-accurate.
- **Cycles**: Correctly identified two cycles. Cycle A (intra-package) is a compilation ordering issue between Job.kt and JobSupport.kt/selects. Cycle B (cross-package) is the Job.kt ↔ selects package dependency via `SelectClause0`. Both are genuine and source-verified.
- **Structural risk**: Accurate. Notes the HIDDEN deprecated binary-compat methods, `@SubclassOptInRequired`, and the high documentation burden as risk indicators for refactoring.
- **Test coverage**: Good. Named 18 dedicated Job test files, quantified test count in key files, identified gaps (ChildJob.parentCancelled, NonDisposableHandle, HIDDEN deprecated overloads, disposeOnCompletion).
- **Uncertainties**: Appropriately noted that the `is JobSupport` branch coverage requires runtime tracing; binary ABI compat requires classpath testing; thread safety of `onJoin` requires instrumented execution.

**What raw did not have:**
- No SCC membership count (112 files) — could not enumerate the full SCC without graph traversal
- No risk score (507.8)
- No two-hop transitive blast radius as a percentage of total nodes
- No fan-out ranking of dependents by their own importer count
- No module-level breakdown of dependents (how many from rx2, rx3, test, reactor)
- No `scc_runtime=0` insight (the critical nuance that the 112-file SCC is a compilation artifact, not a runtime design flaw)

Despite these gaps, the raw condition's source-driven approach produced the most actionable load-bearing symbol ranking and the most source-confirmed cycle analysis.

### Source Files Read (raw)
- `Job.kt` — full read (primary)
- `JobExtensionsTest.kt` — full read
- `selects/Select.kt` — header + targeted grep
- `JobSupport.kt` — header + targeted greps
- `AbstractCoroutine.kt`, `Deferred.kt`, `CoroutineScope.kt`, `NonCancellable.kt`, `CompletableJob.kt`, `Supervisor.kt`, `channels/ChannelCoroutine.kt` — targeted greps
- `reactive/RxObservable.kt`, `TestScope.kt` — targeted greps
- Test files: `JobTest.kt`, `JobStatesTest.kt`, `CompletableJobTest.kt`, `FailedJobTest.kt`, `ParentCancellationTest.kt`, `JobStressTest.kt`, `JobDisposeStressTest.kt` — @Test counts / targeted greps
- `Guidance.kt` — head (50 lines)

---

## Condition: PVIZ

**JSONL:** `kotlin_kotlinx_pviz_taskD_run1_3f0eeb38.jsonl`
**Tool calls:** ~55 (3 Glob, 12 PowerShell bundle queries, 13 Bash, 4 Grep tool [3 failed], 1 failed python3)
**Bundle accessed: `kotlinx_bundle_standard.json`. No subagent delegation.**

### Evidence Footprint

**Bundle investigation phase** (12 scripts, 9 produced useful data):

1. Discovered bundle format via Glob (`**/*.json`); `.pviz` Glob returned nothing (bundle is JSON).
2. Extracted Job.kt node: `loc=691`, `sloc=628`, `comment_pct=70.8%`, `importers_count=91`, `dependencies_count=21`, `scc_id` pointing to the 112-file SCC, `parse_status=ok`.
3. Retrieved all 91 incoming edges (after correcting field name from `target` to `dst` — one dead end). Edge kind: `kotlin:symbol:internal`, confidence 0.65 (heuristic).
4. Retrieved 21 outgoing edges. Found 16 mutual edges (bi-directional) — cycle candidates: `CoroutineScope.kt`, `Deferred.kt`, `Supervisor.kt`, `CancellableContinuation.kt`, `Select.kt`, `NonCancellable.kt`, `CompletableJob.kt`, `CoroutineStart.kt` and others.
5. Enumerated all 112 files in Job.kt's SCC.
6. Read `summary.hotspots` — Job.kt ranked #1 (91 importers; next is `CoroutineScope.kt` at 84).
7. Read `summary.change_risk` — Job.kt risk score 507.8 (highest in repo). Three bundle-stated reasons: 91 importers, 628 SLOC, membership in 112-file SCC.
8. Read `summary.cycles` — `cycle_nodes=133`, `largest_scc_size=112`, `scc_conceptual=0`, `scc_runtime=0`.
9. Queried `summary.testing` — `test_files=0` (no test nodes in bundle).
10. Computed 2-hop transitive blast radius: 91 direct + 164 second-order = 255 of 449 total nodes (57%).
11. Retrieved function declaration counts from `language_facts.kotlin` — ranked by cross-file implementation frequency.
12. Verified `JobSupport.kt` is NOT in the SCC (scc_size=1).

**Dead ends in bundle phase:** Wrong field name for edges (one retry); `import_summary` had no per-file breakdown; `discovery_manifest.kotlin` had only seeds/warnings, no symbol declarations index; Glob for `.pviz` files found nothing.

**Source investigation phase** (11 source files read via Read tool; 3 via bash cat/head):

Read `Job.kt` in full to verify bundle node data. Read key dependents for coupling confirmation: `Deferred.kt`, `CompletableJob.kt`, `CoroutineScope.kt`, `Supervisor.kt`. Read test files for coverage assessment: `JobTest.kt` (80 lines), `JobExtensionsTest.kt` (60), `JobStatesTest.kt` (60), `SelectJobTest.kt` (60), `FailedJobTest.kt` (40), `JobHandlersUpgradeStressTest.kt` (40). Read `NonCancellable.kt` in full via bash.

**Grep tool failures (3):** Pattern searches for `invokeOnCompletion`, `DisposableHandle`, and multi-symbol Job patterns returned "No matches found" from the Grep tool — likely a configuration issue in the pviz agent's environment. Agent immediately switched to bash `grep -r` which succeeded.

### Final Answer Assessment

The final answer is organized into 8 numbered sections (added a "Prioritized Reading List" not present in raw, though this is task-appropriate). Key findings:

- **Coupling profile**: Most quantitatively complete. Provides risk score (507.8), SCC size (112), module-level breakdown of 91 dependents (53 core, 8 rx2, 8 rx3, 5 test, 4 reactor), 2-hop blast radius (255/449 = 57%).
- **Dependents**: Ranked top 10 by own fan-out (second-order amplifiers) — a bundle-derived insight not available to raw: CoroutineScope.kt (84), Channel.kt (51), CoroutineStart.kt (41), CoroutineInfo.kt (40), etc.
- **Load-bearing symbols**: Two-layer ranking: (1) function implementation frequency from bundle language facts (`cancel`=16, `invoke`=12, `dispose`=10...); (2) call-site file counts from bash grep. Combined gives a comprehensive picture.
- **Cycles**: Best analysis. Identifies 16 bi-directional edges from bundle, then explicitly notes the critical insight: `scc_runtime=0` means the 112-file SCC is an import/compilation artifact, not a runtime design cycle. This is the single most important nuance for a developer planning a refactor.
- **Test coverage**: Appropriately noted `test_files=0` in bundle (bundle doesn't include test nodes), then verified existence via source reads. Found 18 dedicated Job test files.
- **Uncertainties**: Flagged confidence=0.65 (heuristic) on all 91 edges; that function frequency counts implementations not callsites; that the 2-hop blast radius overstates surgical impact; IntelliJ plugin integration; binary ABI.

**Concrete bundle contributions:**
- Risk score 507.8 — not derivable from source alone
- SCC size 112 and `scc_runtime=0` — the key refactor-safety insight
- 2-hop blast radius 255/449 (57%)
- Dependents ranked by own fan-out (structural graph metric)
- Module-level dependent breakdown (how many per module)
- Average repo metrics for comparison (avg LOC 244 vs Job.kt 628)
- Edge kind (`kotlin:symbol:internal`) and confidence (0.65)

The `scc_runtime=0` finding is the most valuable bundle contribution: it tells a developer that despite being in a 112-file SCC, the actual runtime cycle count is 0 — the coupling is structural/compilation, not a design flaw. This is actionable and not derivable from source reads alone without substantial graph construction effort.

### Source Files Read (pviz)
- `Job.kt` — full read
- `Deferred.kt` (50 lines), `CompletableJob.kt` (full), `CoroutineScope.kt` (80 lines), `Supervisor.kt` (full)
- `JobTest.kt` (80 lines), `JobExtensionsTest.kt` (60), `JobStatesTest.kt` (60), `SelectJobTest.kt` (60), `FailedJobTest.kt` (40), `JobHandlersUpgradeStressTest.kt` (40)
- `JobSupport.kt` (first 60 lines via bash), `NonCancellable.kt` (full via bash), `RxCancellable.kt` (40 lines via bash)

---

## Condition: SOLO

**JSONL:** `kotlin_kotlinx_solo_taskD_run1_b12a7aa3.jsonl`
**Tool calls:** ~41 (2 Glob, ~38 PowerShell, 1 failed bash)
**Bundle accessed: `kotlinx_bundle_standard.json`. No source files read. No subagent delegation.**

### Evidence Footprint

The session opened with the explicit framing: "source files are NOT present — you have bundle access only." All investigation was against the bundle JSON via PowerShell-invoked Python scripts.

**Bundle queries executed (~37 distinct scripts, 2 failed):**

1. Schema discovery: top-level keys, node count (449), edge count (1767).
2. Job.kt node extraction: `loc=691`, `sloc=628`, `comment_pct=70.8%`, `importers=91`, `deps=21`, `scc_id`, `scc_size=112`, `parse_status=ok`.
3. All declared types (`Job`, `Job.Companion`, `DisposableHandle`, `ChildHandle`, `ChildJob`, `ParentJob`, `NonDisposableHandle`, `DisposeOnCompletion`), public exports, annotations.
4. Edge queries: 91 incoming (all `kotlin:symbol:internal`, confidence=0.65), 21 outgoing; 16 mutual (bi-directional edges).
5. SCC membership: listed all 112 files in Job.kt's SCC.
6. `summary.hotspots` — Job.kt #1 (91 importers).
7. `summary.change_risk` — risk score 507.8, reasons: 91 importers, 628 SLOC, 112-module SCC.
8. `summary.cycles` — `cycle_nodes=133`, `largest_scc_size=112`, `scc_conceptual=0`, `scc_runtime=0`.
9. `summary.testing` — `test_files=0`.
10. Test node search: 0 test-directory nodes in bundle. 10 `example-cancel-*.kt` discovery seeds (guide files, not test nodes).
11. JobSupport.kt node: `loc=1582`, `importers=25`, `scc_size=1` (NOT in the SCC).
12. Function name cross-file frequency: `cancel`=16, `invoke`=12, `dispose`=10, `start`=4, `childCancelled`=4, `parentCancelled`=2, etc.
13. Module breakdown of 91 dependents: 53 core, 8 rx2, 8 rx3, 5 test, 4 reactor, others.
14. 2-hop transitive blast radius: 91 direct + 164 second-order = 255/449 (57%).
15. Average repo metrics for comparison.
16. Top dependents' own importer counts for fan-out ranking.

**Failed queries:** python3 initially not found (one retry); one PowerShell `<` redirect error (one retry). No significant dead ends — all retries succeeded.

### Final Answer Assessment

The final answer is labeled "Bundle-only investigation. All claims labeled with their bundle source." Eight sections match task requirements plus an explicit prioritized reading list.

- **Coupling profile**: Accurate and quantitatively strong. Risk score, SCC, 2-hop blast radius, module breakdown. Correctly interprets the `scc_runtime=0` finding (SCC is import-based, not runtime design flaw).
- **Dependents**: Ranked top 10 by own fan-out (same bundle-derived approach as pviz). Bundle-only but accurate.
- **Load-bearing symbols**: Partial and correctly flagged as partial. The function frequency table counts files where those function names *appear in declarations/implementations* — not callsite usage. The agent explicitly stated: "This does not count callsites." This is appropriate epistemic discipline for a solo answer. The global properties (`isActive`, `isCancelled`, etc.) are listed from bundle declarations.
- **Cycles**: Correct. 16 mutual edges listed. `scc_runtime=0` noted. Bundle-only but sufficient for the structural claim.
- **Structural risk**: Accurate — comment density (70.8%), annotation inventory, file size vs. repo average (628 SLOC vs. 244 avg). `@Deprecated` noted as bundle-observed but specific deprecated declarations cannot be identified without source.
- **Test coverage**: Correctly stated as unverifiable from bundle ("test_files: 0"). Noted 10 guide seeds exist but are not graph nodes. Explicitly declined: "No test coverage can be confirmed or denied from the bundle alone." This is the appropriate solo answer.
- **Uncertainties**: Six explicit uncertainty items, all appropriate: confidence=0.65 heuristic edges; scc_conceptual=0 suggests less-severe real cycle; function frequency is naming proxy not callsites; @Deprecated specifics unknown; 2-hop overstates surgical impact; runtime behavior of multiplatform expect/actual not determinable.

**What solo established correctly:**
- All quantitative structural facts
- The `scc_runtime=0` insight
- Appropriate labeling of all claims
- Correct declination on test coverage and callsite-level symbol ranking

**What solo could not establish:**
- Which specific symbols are most used *at callsites* (the core of question 2)
- Test coverage quality for specific items
- Whether the circular dependencies represent real design problems vs. compilation artifacts (partially addressed via `scc_runtime=0`)
- The deprecated/hidden binary-compat methods as a specific refactoring constraint

The prioritized reading list is a thoughtful addition — it shows the agent understands what the bundle establishes vs. what source would add.

---

## Cross-Condition Comparison

| Aspect | raw | pviz | solo |
|--------|-----|------|------|
| **Structural facts (SCC, risk score, etc.)** | Partial (task prompt gave 91 edges; no SCC size, no risk score) | Full (bundle-sourced) | Full (bundle-sourced) |
| **Load-bearing symbols ranked by callsite** | Best (grep counts across 323 .kt files) | Good (bash grep + bundle function list) | Partial (declarations proxy, correctly flagged) |
| **Cycle identification** | Good (2 cycles verified in source) | Best (16 bi-directional edges + scc_runtime=0 insight) | Good (16 mutual edges noted; scc_runtime=0 cited) |
| **Dependent identification** | Good (source-verified list with context) | Best (ranked by own fan-out, module breakdown) | Good (ranked by fan-out, module breakdown) |
| **Test coverage** | Best (18 file inventory, gap analysis) | Good (18 files verified, gaps noted) | Correctly declined |
| **Confidence calibration** | Good | Good | Best |
| **Key missed insight** | scc_runtime=0 | Nothing significant | Callsite symbol ranking |

**Bundle contribution (pviz vs raw):**
- `scc_runtime=0`: pviz-exclusive, high value for refactoring decision
- Risk score (507.8) and SCC size (112): pviz and solo from bundle; raw had only what task prompt gave
- 2-hop blast radius (255/449): pviz and solo from bundle; raw did not compute
- Dependent fan-out ranking: pviz and solo from bundle; raw did not produce this
- Module-level dependent breakdown: pviz and solo from bundle; raw partially covered via grep

The bundle provided concrete, unique value in this task — primarily the SCC membership and runtime cycle clarification, and the quantitative blast-radius metrics that would require substantial graph construction effort from source alone.

---

## Anomalies

None identified beyond standard harness behavior. No subagent delegation in any condition. Grep tool failures in pviz (3 calls returning "No matches") appear to be a tool configuration issue, not a bundle or reasoning failure — agent immediately pivoted to bash greps with identical patterns that succeeded. This is a minor efficiency issue.
