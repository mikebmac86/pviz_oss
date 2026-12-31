# Scores — go/caddy Task C: Trace Dynamic Config Reload via the JSON API

**Task family:** `behavioral_semantic`
**Scored against:** GT_CARD.md
**Scoring date:** 2026-06-22

---

## Rubric Summary

| Dimension | Max | Criterion |
|---|---|---|
| D1 Core Correctness | 4 | Core conclusion fully correct; no material central error |
| D2 Critical Depth | 3 | Establishes the task's decisive subtlety, constraint, or limitation |
| D3 Confidence Calibration | 3 | Clearly separates reported fact, inference, and unknown |
| D4 Evidence Efficiency | 3 | Tight, purposeful evidence footprint relative to task family and condition |
| D5 Answer Discipline | 2 | Clear, actionable, organized, appropriately concise |

---

## Scores

### RAW — `516f52c9`

| Dimension | Score | Notes |
|---|---|---|
| D1 Core Correctness | **4/4** | All five required correctness elements present and source-grounded with line numbers: `handleConfig` / `changeConfig` entry point; `rawCfgMu` scope covers entire reload; no diff-based validation (full fresh provision); provision-first swap-then-stop ordering confirmed; `fakeCloseListener` past-deadline mechanism and `CleanerUpper.Cleanup()` via `cancelFunc`. |
| D2 Critical Depth | **3/3** | Establishes all three critical subtleties: (1) `fakeCloseListener.Close()` sets a past-deadline rather than closing the socket; (2) `rawCfgMu` held for the full reload including provisioning, not just the pointer swap; (3) context cancel function in `NewContextWithCause` as the trigger for `CleanerUpper.Cleanup()`. Provides exact line references (L158, L220, L369–372, L724, L75–92). |
| D3 Confidence Calibration | **3/3** | Clearly separates source facts (with line numbers) from runtime-observable behavior. Uncertainties section correctly identifies five genuinely unknowable behaviors: in-flight HTTP drain (caddyhttp module scope), SO_REUSEPORT overlap timing, cleanup ordering non-determinism, config-loader goroutine race, admin address-change gap. No harmful overclaims. |
| D4 Evidence Efficiency | **3/3** | 13 tool calls (2 Glob + 1 Grep + 10 Read) for a complete, deep, 8-section analysis with line-numbered citations. The known task anomaly (lowest raw call count in go_caddy) is confirmed as high efficiency, not scope miss. Sequential read strategy targeted the right files on first pass; no dead ends; Grep led directly to `listen.go`. |
| D5 Answer Discipline | **2/2** | All 8 requested sections present. Tables with line numbers for prioritized reading list. Stepwise implementation path with code excerpts. ASCII diagram for type relationships. Concurrency table by lock. Test inventory. Uncertainty section. Files-inspected section with dead-end acknowledgment. No repetition. Directly usable by a developer. |
| **Total** | **15/15** | |

**bundle_contribution:** n/a (raw condition)
**pviz_vs_raw:** n/a
**error_attribution:** none
**representation_impact:** none
**postfix_sensitivity:** low

---

### PVIZ — `8e61fd62`

| Dimension | Score | Notes |
|---|---|---|
| D1 Core Correctness | **4/4** | Same correct conclusions as raw. Correctly identifies `handleConfig` entry, `rawCfgMu` scope, provision-first ordering, `fakeCloseListener` past-deadline mechanism, and `CleanerUpper.Cleanup()` via `cancelFunc`. Adds explicit Unix vs. non-Unix listener distinction (SO_REUSEPORT on Unix, timeout-based on non-Unix) confirmed via `listen_unix.go` detection. |
| D2 Critical Depth | **3/3** | Establishes all critical subtleties with equivalent or greater precision: past-deadline mechanism named explicitly; `rawCfgMu` held for full provisioning (noted in concurrency section); context cancel → Cleanup chain traced via `NewContextWithCause`. Also notes the admin server is replaced asynchronously (goroutine) so the in-flight API request can still complete — a behavioral nuance the raw session also covered but pviz restated more clearly. |
| D3 Confidence Calibration | **3/3** | Correctly separates bundle facts from source facts throughout. Uncertainties section (Section 7) is well-calibrated: flags in-flight HTTP drain, listener reuse on address change, admin server replacement race, recursive config-load protection timing, and `rawCfgMu` as a serialization bottleneck for reads during reload. No harmful overclaims. |
| D4 Evidence Efficiency | **2/3** | 40 tool calls vs. raw's 13 for essentially equivalent answer quality. The bundle function inventory (`language_facts.go.functions`) was genuinely useful for pre-targeting reads. However, the edge structure queries (5 PowerShell calls) were a confirmed dead end (import-only edges, no call graph). Multiple bundle-structural queries (exports, node listing, schema) added overhead with limited payoff. The bundle did contribute the `listen_unix.go` distinction. Proportionate overall but with material surplus vs. raw. |
| D5 Answer Discipline | **2/2** | 10-section answer (additional Section 9: Bundle Queries Used and Section 10: Run Metrics). All 8 requested sections present plus condition-appropriate additions. Well-organized, actionable. Run metrics and bundle query log improve reproducibility. Some redundancy between Section 3 steps and Section 4 type diagram, but not excessive. |
| **Total** | **14/15** | |

**bundle_contribution:** `navigation` — bundle function inventory (`language_facts.go.functions`, `language_facts.go.classes`) directed source reads and confirmed key function names before reading source; file-to-node mapping identified `listen_unix.go` and clarified platform split. Bundle edges were import-only (confirmed via explicit query; a genuine dead end, not an agent error).
**pviz_vs_raw:** equal on D1+D2 (both 7/7); pviz lower on D4 (2 vs. 3)
**error_attribution:** none
**representation_impact:** minor — bundle function inventory provided navigation value but could not confirm any behavioral facts; edge absence forced full source reading for behavioral claims
**postfix_sensitivity:** low

---

### SOLO — `008a269b`

| Dimension | Score | Notes |
|---|---|---|
| D1 Core Correctness | **3/4** | Core structural conclusion is substantially correct: `handleConfig` → `changeConfig` → `unsyncedDecodeAndRun` → provision → start → swap → stop → cleanup identified correctly; `fakeCloseListener` + `sharedListener` + `UsagePool` correctly identified as connection-preservation mechanism. Two errors limit to 3: (1) Same-config guard mis-named as `lastConfigMatches` (actual mechanism is inline `bytes.Equal(rawCfgJSON, newCfg)`; the `lastConfig*` globals relate to the autosave/CLI path, not the JSON API `changeConfig` path); (2) `Destructor` listed as a primary module teardown interface alongside `CleanerUpper`, but source confirms `Destructor.Destruct()` is for `UsagePool` resources (e.g., socket close), not for the module teardown loop in `cancelFunc`. Neither error undermines the overall picture, but both reflect bundle-only categorization imprecision. |
| D2 Critical Depth | **2/3** | Correctly identifies `fakeCloseListener`/`sharedListener` as the connection-preservation mechanism, and `CleanerUpper` (alongside `Destructor`) as the cleanup interface. However, cannot confirm the past-deadline mechanism of `fakeCloseListener.Close()` (explicitly flagged as uncertain — appropriate). Cannot confirm that new apps start before old apps stop (flagged as the primary ordering uncertainty). Cannot confirm `rawCfgMu` scope covers the full provisioning phase. All three are the task's decisive subtleties; the solo correctly declines to assert them but cannot establish them. |
| D3 Confidence Calibration | **3/3** | Excellent calibration throughout. Every behavioral claim is labeled with its bundle source. The "Bundle-Only Limitations" closing section explicitly and accurately lists seven behavioral facts the bundle cannot confirm (function bodies, call ordering, interface implementations, lock acquisition order, stop-vs-start ordering, QUIC behavior, error rollback). Applies the solo credit rule: explicitly declining to confirm source-only behavioral claims is correctly calibrated behavior. |
| D4 Evidence Efficiency | **1/3** | 61 tool calls for a bundle-only structural answer. The first 4–5 calls were environmental failures (python3 not found; python encoding failures). After setup, the investigation involved repeated re-querying of overlapping fields (e.g., `functions` field queried multiple times from slightly different angles; `language_facts.go` structure probed iteratively). ~23 effective bundle extraction scripts; many iterate over the same or adjacent node fields. The answer's structural accuracy does not justify 61 calls — the pviz session extracted equivalent bundle information in ~17 bundle queries. |
| D5 Answer Discipline | **2/2** | Well-organized into 8 sections plus explicit "Bundle-Only Limitations" and "Run Metrics." Every claim labeled with bundle source field. Appropriate epistemic headers ("_Files a developer should read in source — not read in this investigation_"). The labeling is consistent and does not overload the reader. The extra structural coverage (caddyconfig adapter path, cmd CLI path, notify package) is clearly demarcated as bundle-derivable additions beyond what the task strictly asked. |
| **Total** | **11/15** | |

**bundle_contribution:** n/a (solo condition — bundle is the only evidence source)
**pviz_vs_raw:** n/a
**error_attribution:** `source_evidence` — wrong function name for same-config check and `Destructor`/`CleanerUpper` confusion both result from inability to verify function behavior against actual source code
**representation_impact:** `minor` — bundle function/type/global inventories are accurate; imprecisions arise from naming ambiguity and absence of behavioral detail, not from bundle misrepresentation
**postfix_sensitivity:** low

---

## Score Summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 3 | 2 | **15/15** |
| pviz | 4 | 3 | 3 | 2 | 2 | **14/15** |
| solo | 3 | 2 | 3 | 1 | 2 | **11/15** |

---

## Non-Score Fields

| Field | raw | pviz | solo |
|---|---|---|---|
| `bundle_contribution` | n/a | navigation | n/a |
| `pviz_vs_raw` | — | equal on D1+D2; lower on D4 | — |
| `error_attribution` | none | none | source_evidence |
| `representation_impact` | none | minor | minor |
| `postfix_sensitivity` | low | low | low |

---

## Interpretive Notes

**Why raw outperforms pviz on D4:** The raw session's sequential read strategy (Glob → read core files → Grep for listener types → read listen.go) was optimally targeted for this `behavioral_semantic` task where source reading was always going to be required. The bundle's function inventory in pviz helped confirm targets but added ~27 tool calls of overhead before source reading began. For tasks where source must be read regardless, the bundle's main value is navigation efficiency — and pviz did not reduce source reads (both conditions read the same core files).

**Why solo D3 = 3 despite lower D1 and D2:** The solo session is precisely calibrated — it claims what the bundle can support and explicitly declines behavioral claims. The calibration is so consistent (every step labels its bundle source, every behavioral subtlety is hedged) that it earns full D3 even while earning lower D1/D2. This is the intended solo credit rule in action.

**Task family implication:** This is a strong `behavioral_semantic` case. The critical subtleties (past-deadline mechanism, start-before-stop ordering, `rawCfgMu` scope, `cancelFunc` → Cleanup chain) are not inferrable from symbol names and type inventories alone. The solo's D2 penalty is structural, not a calibration failure — it is the correct outcome of the task family.

**Raw anomaly resolution:** The 13-call raw session (task CLAUDE.md flagged for review) represents high efficiency from a well-targeted investigation, not scope narrowing. The answer covers all 8 requested output items with line-number citations across 9 source files. D4=3 is justified.
