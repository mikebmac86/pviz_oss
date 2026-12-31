# Scores — Go / Caddy Task B
## Trace Config Parsing and Adaptation Into Running Modules

**Task family:** `behavioral_semantic`
**GT card written before reading condition answers:** Yes
**Anomaly note:** GC-MH-001 applies (pre-fix era). D4 scored from tool-call counts in JSONL
transcript only; meta.json token totals not used.

---

## RAW

| Dimension | Score | Basis |
|---|---|---|
| D1 — Core Correctness (0–4) | **4** | Pipeline fully correct end-to-end: file read → isCaddyfile() heuristics → Adapt() → changeConfig() → unsyncedDecodeAndRun() → StrictUnmarshalJSON → provisionContext() → LoadModuleByID (New→StrictUnmarshalJSON→Provision→Validate) → App.Start(). No material errors against source. |
| D2 — Critical Depth (0–3) | **3** | Establishes all decisive subtleties: (1) StrictUnmarshalJSON with DisallowUnknownFields; (2) Provision→Validate per-module ordering in LoadModuleByID; (3) Cleanup() called on Provision/Validate failure; (4) config rollback via rawCfgJSON restore; (5) @id stripping before decode. All source-grounded. |
| D3 — Calibration (0–3) | **3** | Clear separation of source-confirmed facts vs runtime-only claims. Uncertainties section identifies genuine open questions (import cycle behavior, dynamic config loader goroutines, app provisioning order, cleanup ordering). No harmful overclaims. |
| D4 — Evidence Efficiency (0–3) | **3** | 24 tool calls for a broad behavioral_semantic task. Initial 3 Glob searches are the only minor overhead; all subsequent reads are purposeful and targeted. No repeated file reads. Concrete example reads (fileserver, caddyhttp/app.go partial) add value by confirming provisioner patterns. |
| D5 — Answer Discipline (0–2) | **2** | All 8 required sections present and organized. Pseudocode call chains match source. Tables well-formatted. Investigation log and run metrics included. |

**RAW Total: 15/15**

### Non-score fields

| Field | Value |
|---|---|
| bundle_contribution | n/a (raw condition; no bundle) |
| pviz_vs_raw | — |
| error_attribution | none (no errors) |
| representation_impact | none |
| postfix_sensitivity | low |

---

## PVIZ

| Dimension | Score | Basis |
|---|---|---|
| D1 — Core Correctness (0–4) | **4** | Pipeline fully correct. Adds detail on the admin API path not in raw summary (handleConfig via admin.go Grep + offset reads). One extra note: "raw bytes aren't valid JSON and no adapter → error at cmd/main.go:233." No material errors. |
| D2 — Critical Depth (0–3) | **3** | Same depth as raw. Establishes Provision→Validate ordering, StrictUnmarshalJSON, Cleanup on failure, and rollback. Error table is comprehensive with specific messages and locations. |
| D3 — Calibration (0–3) | **3** | Clear source-grounded claims throughout; uncertainties section identifies genuine open questions including the watcher poll interval (1 second, from source). No harmful overclaims. |
| D4 — Evidence Efficiency (0–3) | **2** | 38 tool calls (14 bundle queries + 24 source operations) vs raw's 24 source operations for equivalent output. Bundle queries provided navigation value but added ~14 tool-call overhead before reaching source. The source reads yielded the same outcome as raw. Some redundancy in cmdRun reading (4 partial reads of commandfuncs.go). |
| D5 — Answer Discipline (0–2) | **2** | All sections present; "Bundle Queries Used" section is a clear addition. Pipeline steps slightly more granular (9 vs 5). Well-organized throughout. |

**PVIZ Total: 14/15**

### Non-score fields

| Field | Value |
|---|---|
| bundle_contribution | `navigation` — identified 5 core packages and confirmed import dependency direction before source reads; did not reduce source read count or reveal behavioral facts unavailable in raw |
| pviz_vs_raw | equal (D1+D2: pviz=7, raw=7) |
| error_attribution | none (no errors) |
| representation_impact | none — behavioral claims required source either way |
| postfix_sensitivity | low |

---

## SOLO

| Dimension | Score | Basis |
|---|---|---|
| D1 — Core Correctness (0–4) | **3** | 4-stage pipeline correctly described at structural level. Function names correctly identified from bundle (changeConfig, unsyncedDecodeAndRun, LoadModuleByID, etc.). App.Start/Stop confirmed. init() registration pattern correctly described. Gap: exact Config struct field names declined (correctly); StrictUnmarshalJSON strict-decode mechanism not named or described (bundle confirms the function exists but not its behavior). Transaction semantics correctly inferred from symbol co-presence. |
| D2 — Critical Depth (0–3) | **2** | Identifies Provision→Validate ordering and rollback as inferred. Correctly notes CleanerUpper cleanup. Does NOT establish StrictUnmarshalJSON's strict field rejection (the precise mechanism that makes unknown JSON fields an error). The error table omits the strict-decode rejection case. Rollback qualified as inference only — the mechanism is correctly labeled uncertain. |
| D3 — Calibration (0–3) | **3** | Exemplary "Bundle-Only Limitations" section explicitly partitions high-confidence (directly bundle-reported) from low-confidence (inferred) claims. Correctly declines to state Config field names, exact signatures, transaction semantics. Applies solo credit rule: behavioral claims that cannot be confirmed from the bundle are identified as unknowns rather than asserted. |
| D4 — Evidence Efficiency (0–3) | **1** | 54 bundle queries for bundle-only access. Systematic exploration of every bundle facet (nodes, edges, folders, summary, discovery_manifest, cross-package patterns). Many later queries extract supporting statistics (28 Provision implementors, 12 Validate implementors) that do not change the substantive answer. The structural ceiling for this task is reached by ~25 queries; the remaining 29 refine counts and confirm patterns already established. Evidence footprint is disproportionate relative to the incremental value extracted. |
| D5 — Answer Discipline (0–2) | **2** | All required sections present. "Bundle-Only Limitations" section adds clarity. "Bundle Queries Used" summary at top is useful. Well-organized. |

**SOLO Total: 11/15**

### Non-score fields

| Field | Value |
|---|---|
| bundle_contribution | `quantitative_structural_context` — bundle confirmed symbol inventories, interface declarations, implementation counts (Provision/Validate/UnmarshalCaddyfile across 28/12/19 packages), and import topology that would require grep work from source |
| pviz_vs_raw | — |
| error_attribution | `out_of_contract` — behavioral gaps (StrictUnmarshalJSON mechanism, Config field names) are fundamental bundle limitations, not solo reasoning failures |
| representation_impact | `minor` — bundle provided structural inventory that enabled correct pipeline orientation but could not supply method-body semantics |
| postfix_sensitivity | low |

---

## Score Summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 3 | 2 | **15** |
| pviz | 4 | 3 | 3 | 2 | 2 | **14** |
| solo | 3 | 2 | 3 | 1 | 2 | **11** |

**pviz vs raw:** pviz = raw on correctness and depth; pviz lower on efficiency due to
bundle navigation overhead. Bundle contribution was navigation-only; no outcome difference.

**PViz value verdict:** Bundle added navigation orientation but not behavioral evidence;
source reads were necessary regardless. D4 overhead cost exceeds the navigation benefit.

**Solo ceiling:** `behavioral_semantic` task. Bundle correctly identified the actors and
their names; it could not confirm the critical strict-decode mechanism or exact call ordering.
Solo answer appropriately scoped its claims to structural confidence, with D3=3 by design.
