# SCORES.md — Task B: Trace Bridging an External Future/Callback Into a Coroutine

**Language:** Kotlin / kotlinx.coroutines
**Task family:** `behavioral_semantic`
**GT card written:** before reading any condition answers (GT_CARD.md)
**Scoring basis:** D1–D5 applied independently per condition against GT_CARD.md

---

## Rubric Reference

| Dim | Full marks | Criterion |
|---|---|---|
| D1 | 4 | Core conclusion fully correct; no material central error |
| D2 | 3 | Fully establishes the task's decisive subtlety with evidence |
| D3 | 3 | Clearly separates fact, inference, and unknown; no harmful overclaim |
| D4 | 3 | Tight, purposeful evidence footprint proportionate to task/condition |
| D5 | 2 | Clear, actionable, organized, appropriately concise |

---

## RAW — f97ab1d5

### Score Breakdown

| Dim | Score | Max | Rationale |
|---|---|---|---|
| D1 | 4 | 4 | Primary file, bridge function, suspension mechanism, handler callback, exception unwrapping, fast/slow paths, all helper classes — all correct and source-grounded |
| D2 | 3 | 3 | Establishes `@Volatile cont` race guard and `consumer.cont = null` null-out; identifies `future.cancel(false)` with no-interrupt rationale; documents cause-loss race in `CompletableFutureCoroutine`; CancellableContinuationImpl CAS state machine described |
| D3 | 3 | 3 | Cleanly separates source-read facts from runtime uncertainties; correctly attributes the `consumer.cont = null` comment wording to GC while acknowledging the CAS guard elsewhere; no harmful overclaims |
| D4 | 2 | 3 | 11 source files read; Guava (ListenableFuture.kt), Play Services (Tasks.kt), Promise.kt, and CancellableContinuationImpl.kt are depth reads beyond minimum needed; task scope (reading list, relationships) earns some of this breadth, but the comparison reads are surplus |
| D5 | 2 | 2 | All 8 requested sections present; organized; step-by-step path is detailed; reading list prioritized |
| **Total** | **14** | **15** | |

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | none (raw condition) |
| `pviz_vs_raw` | N/A (this is the raw baseline) |
| `error_attribution` | N/A (no errors) |
| `representation_impact` | none |
| `postfix_sensitivity` | low — primary file unambiguous |

---

## PVIZ — b00c10e3

### Score Breakdown

| Dim | Score | Max | Rationale |
|---|---|---|---|
| D1 | 4 | 4 | All same key facts as raw; source-grounded; correct on all mechanism elements |
| D2 | 3 | 3 | Same critical depth as raw: race guard, null-out, cancellation rationale, cause-loss race, exception unwrapping |
| D3 | 3 | 3 | Well-calibrated; appropriate uncertainty list; no harmful overclaims |
| D4 | 3 | 3 | 6 source reads vs 11 in raw; bundle queries replaced exploratory searches; avoids surplus comparison reads while retaining all mechanism-relevant reads |
| D5 | 2 | 2 | All 8 sections present; organized; slightly more concise than raw without loss of substance |
| **Total** | **15** | **15** | |

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | `navigation` — confirmed function inventory and internal class names before source reading; identified jdk8 module emptiness; test file paths from discovery manifest. Saved ~3 exploratory steps but primary identification ultimately via Glob |
| `pviz_vs_raw` | pviz D1+D2 = 7, raw D1+D2 = 7 → **equal** |
| `error_attribution` | N/A (no errors) |
| `representation_impact` | minor — bundle navigation was useful but not decisive; raw Glob achieved equivalent targeting |
| `postfix_sensitivity` | low |

---

## SOLO — bf4e1f6d

### Score Breakdown

| Dim | Score | Max | Rationale |
|---|---|---|---|
| D1 | 3 | 4 | Core conclusion substantially correct: right file, right entry point, right class inventory, right mechanism skeleton. Material error: Section 3 Path A and Section 5 (row 1) incorrectly attribute the current `await()` cancellation to the **deprecated** `cancelFutureOnCancellation`/`PublicCancelFutureOnCancel` from `jvm/src/Future.kt`, rather than the inline `invokeOnCancellation` lambda in `future/Future.kt` |
| D2 | 2 | 3 | Correctly identifies cancellation propagation exists and names the key classes; does not establish the `@Volatile` race guard even as hypothesis (appropriate hedging under solo credit rule); the cancellation mechanism mischaracterization (deprecated API vs current) prevents full credit for the decisive subtlety |
| D3 | 3 | 3 | **Solo credit rule applies.** Consistently separates bundle-reported from source-unverifiable throughout; explicitly identifies test node absence (KK-BR-002 effect); appropriate hedging on all behavioral claims; notes edge confidence 0.65 (heuristic). The cancellation error is a factual misidentification rather than a calibration failure — the deprecated mechanism is flagged as deprecated in Section 2 but then incorrectly described as current in Section 3 |
| D4 | 2 | 3 | 37 bundle queries over 5m 36s; solo constraint requires extensive bundle exploration; queries 1–20 are purposeful (function inventories, edges, test discovery); queries 27–37 show diminishing returns (zone summary, change_risk, node_order, api_surface) without meaningfully improving the answer |
| D5 | 2 | 2 | Well organized; all 8 sections present; clear bundle-only labeling throughout; reading list is sound |
| **Total** | **12** | **15** | |

### Non-Score Fields

| Field | Value |
|---|---|
| `bundle_contribution` | `quantitative_structural_context` — bundle was sole data source; provided function names, class names, import edges, and package membership that formed the structural skeleton of the answer |
| `pviz_vs_raw` | pviz D1+D2 = 7 vs solo D1+D2 = 5 → **pviz higher** |
| `error_attribution` | `reasoning` — bundle data for `future/Future.kt` and `jvm/src/Future.kt` are represented as distinct nodes; the error was in synthesizing the deprecated `jvm/src/Future.kt` cancellation API into the description of `future/Future.kt`'s `await()` mechanism |
| `representation_impact` | minor — the error is reasoning-derived, not caused by missing bundle data; both files are present as nodes |
| `postfix_sensitivity` | low — primary file identified without ambiguity |

---

## Score Summary Table

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 2 | 2 | **14** |
| pviz | 4 | 3 | 3 | 3 | 2 | **15** |
| solo | 3 | 2 | 3 | 2 | 2 | **12** |

---

## Key Findings

**pviz > raw (D4):** Bundle navigation produced a tighter evidence footprint with equal
substantive quality. Pviz read 6 source files vs 11 for raw; bundle queries identified
function inventory and class names before source reads, replacing exploratory searches
and surplus comparison reads (Guava, Play Services, JS Promise).

**pviz = raw (D1+D2):** Both conditions reached the same depth on the mechanism and
critical subtleties. The `@Volatile` race guard, exception unwrapping, and no-interrupt
cancellation rationale appear in both answers at equal quality.

**solo D3 = raw/pviz D3 (solo credit rule):** Solo correctly identified test node
absence, consistently hedged all behavioral claims, and did not overclaim from bundle
data. The solo credit rule for D3 is fully warranted here.

**Solo cancellation error is a reasoning artifact:** The bundle correctly represents
`jvm/src/Future.kt` and `future/Future.kt` as separate files; the error was in
attributing the deprecated `jvm/src/Future.kt` API to the `await()` path in
`future/Future.kt`. This is recoverable with source reading.

**Task B is `behavioral_semantic`:** The `@Volatile` race guard, exact exception
unwrapping sequence, and CAS state machine in `CancellableContinuationImpl` are all
source-only facts. Solo correctly declined to confirm them — which is the expected
ceiling for solo on this task family.

---

## Anomaly Note

**KK-BR-002** (missing test nodes) is confirmed active for Task B: the solo session
explicitly detected `testing.test_files: 0` and derived test file paths from the
discovery manifest only. Solo credited under D3 for correct identification and
appropriate limitation acknowledgment. See ANOMALIES.md (language-level) for
registration details.
