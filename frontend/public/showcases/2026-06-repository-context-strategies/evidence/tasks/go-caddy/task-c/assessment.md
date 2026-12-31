# Assessment — go/caddy Task C: Trace Dynamic Config Reload via the JSON API

**Task family:** `behavioral_semantic`
**Conditions assessed:** raw, pviz, solo
**Assessment date:** 2026-06-22

---

## Session Overview

| Condition | Tool calls | Duration | Cost | has_subagents |
|---|---|---|---|---|
| raw | 13 | 4m 41s wall | $0.89 | false |
| pviz | 40 | 5m 40s wall | $1.43 | false |
| solo | 61 | 14m 32s wall | $1.72 | false |

---

## RAW Condition

**Session ID:** `516f52c9-0669-497b-acaa-daaf870ba184`

### Evidence Footprint

**Tool calls (13 total):**
- Glob × 2: `source/**/*` (directory listing), `source/*.go` (file list)
- Read × 9: `caddy.go`, `admin.go`, `context.go`, `modules.go`, `caddy_test.go`, `admin_test.go`, `listeners.go` (read twice: offset 0+120, offset 120+200), `usagepool.go`, `listen.go`
- Grep × 1: `listenReusable|sharedListener|virtualListener|reusePort` in source/

No dead ends. The Glob established the file list; reads were sequenced logically (core → API → context → module interfaces → tests → listener mechanism). The Grep on listener types led directly to `listen.go` as the final targeted read.

**Files relied on in final answer:** 9 (all reads, plus `listen.go` found via Grep).

### Final Answer

Structured with all 8 requested sections. Key findings:

**Correct claims (source-grounded with line numbers):**
- `handleConfig` at `/config/` (admin.go:1006); `handleConfigID` at `/id/` (admin.go:1091)
- `changeConfig` acquires `rawCfgMu.Lock()` at L158 and holds it for the entire reload including provisioning — not just the pointer swap
- `unsyncedDecodeAndRun` (caddy.go:337) does the strip → unmarshal → run → swap → stop sequence
- Context swap under `currentCtxMu.Lock()`: `oldCtx := currentCtx; currentCtx = ctx`
- `NewContextWithCause` in context.go (L75–92): the wrapped cancel function iterates `moduleInstances` and calls `CleanerUpper.Cleanup()` on every tracked module
- `unsyncedStop` (caddy.go:724): `a.Stop()` → `cancelFunc(err)`
- `fakeCloseListener.Close()` sets a past-deadline on the underlying `sharedListener` (does NOT close the socket); socket only closes when `UsagePool` reference count hits zero
- Same-config short-circuit: `bytes.Equal(rawCfgJSON, newCfg)` at L220
- ETag/If-Match check precedes mutation (L171–203)
- SO_REUSEPORT noted as Linux-specific; `listen.go` confirmed as the cross-platform file
- No diff-based validation against running config (full fresh provision); explicitly stated

**Uncertainties correctly flagged:**
- In-flight HTTP request drain behavior is in `modules/caddyhttp`, not in core
- SO_REUSEPORT overlap window timing is runtime-dependent
- Module cleanup ordering is non-deterministic (random map iteration)
- Config loader goroutine race with user-triggered reloads
- Admin server address-change gap

**No material errors found.**

### Anomalies

- Only 13 tool calls — lowest raw session in go_caddy. The session achieved complete, deep source coverage because it made highly targeted sequential reads without redundant exploration. Two reads of `listeners.go` (split by offset) plus a Grep led to `listen.go` as the decisive mechanism. No wasted calls. See task CLAUDE.md: "Verify whether the answer is complete (high efficiency) or whether scope was missed." Answer is complete.

---

## PVIZ Condition

**Session ID:** `8e61fd62-2fa4-4fbd-a08e-f64bf4537d11`

### Evidence Footprint

**Tool calls (40 total):**

*Bundle queries (17 PowerShell scripts):*
- Inspected top-level bundle structure (schema, keys, counts)
- Queried `nodes.'github.com/caddyserver/caddy/v2'.language_facts.go.functions` — obtained full function inventory including `changeConfig`, `unsyncedDecodeAndRun`, `unsyncedStop`, `handleConfig`, `indexConfigObjects`, `finishSettingUp`
- Queried `language_facts.go.classes` — obtained type inventory: `Config`, `Context`, `App`, `Provisioner`, `CleanerUpper`, etc.
- Queried `language_facts.go.exports` — public API surface
- Queried edge structure and edge kinds — found only `go:import:internal` edges (no call-graph edges); this was a dead end
- Queried all package nodes to map packages to representative files

*Source reads and greps (23):*
- Glob: `*.go` in source/
- Read: `caddy.go`, `admin.go` (4 reads with offsets), `context.go`, `listeners.go`, `listen.go`
- Grep × 5: listener types, test function names, `BenchmarkLoad`, `UsagePool` types, lifecycle interfaces
- Read: `admin_test.go` (offset), `caddy_test.go`, `usagepool.go` (partial)
- Grep: `replaceLocalAdminServer`, `TestReplaceRemoteAdminServer`, `BenchmarkRun`

**Dead ends:** Edge queries (import-only, no call edges); `caddy_test.go` (confirmed no reload tests).

### Bundle Contribution

The bundle's function inventory (`language_facts.go.functions`) directly named the key reload functions (`changeConfig`, `unsyncedDecodeAndRun`, `handleConfig`, `handleConfigID`, `indexConfigObjects`, `finishSettingUp`) before any source was read. This gave the session a confirmed target list for source reads. The file-to-node mapping also confirmed `listen_unix.go` as a separate file alongside `listen.go`, which led the pviz answer to explicitly distinguish Unix (SO_REUSEPORT) from non-Unix (timeout-based fake close) — a behavioral nuance the raw session mentioned but less explicitly.

The bundle did NOT provide call-graph edges (only import edges), which was confirmed via explicit query and was a genuine investigative dead end.

**Classification:** `navigation` — the bundle directed source reads but did not provide structural metrics used in the answer.

### Final Answer

Structurally equivalent to raw in correctness and depth. Additional specificity over raw:

- More explicit on the Unix vs. non-Unix listener distinction (`listen_unix.go` for `SO_REUSEPORT`, `listen.go` for past-deadline fake-close)
- Added `caddytest/integration/` as a test source (found via bundle's `caddytest` node)
- Step numbering is slightly more detailed (16 steps vs. raw's 8 steps A–H)
- Correctly identifies `fakeCloseListener.Close()` mechanism (past-deadline, not actual close)
- Correctly identifies `rawCfgMu` scope (entire reload including provisioning)
- No material errors

**Added section (Section 9: Bundle Queries Used):** Documents what the bundle was used for, consistent with the condition. Confirms edges were import-only (a factual contribution about what the bundle cannot provide).

### Anomalies

The bundle exploration involved 7 redundant or dead-end queries before finding the right schema path (particularly the edge kind queries, which established that call edges don't exist). This overhead is the primary cost vs. raw.

---

## SOLO Condition

**Session ID:** `008a269b-aab4-4c99-8f1e-72b638305029`

### Evidence Footprint

**Tool calls (61 total — all bundle queries):**

*Setup failures (4–5 calls):*
- `python3` not found; fell back to `python`
- `python` failed without encoding parameter; retried with `encoding='utf-8'`
- Multiple retries to get bundle structure loaded

*Bundle exploration (~56 effective calls):*
- Listed all node keys (48 packages)
- Inspected core v2 node structure, `language_facts.go` fields
- Queried `classes` (type list), `functions` (all names), `globals` (all names), `exports`
- Queried edges: found only `go:import:internal` (no call edges) — confirmed as dead end
- Queried `summary.hotspots`, `summary.testing`, `summary.change_risk`, `summary.api_surface`
- Queried `cmd`, `caddyhttp`, `caddytls`, `caddyevents`, `notify`, `caddytest`, `caddyconfig` nodes
- Queried `folders.files` for per-file metadata
- Filtered reload-relevant functions, inspected globals, exports

No source files read (correct for solo condition).

### Final Answer

**Structure:** 8 sections plus an explicit "Bundle-Only Limitations" section and run metrics. Every claim labeled with its bundle source field.

**Correct structural claims:**
- Identified all key functions: `handleConfig`, `handleConfigID`, `changeConfig`, `unsyncedDecodeAndRun`, `unsyncedStop`, `NewContext`/`NewContextWithCause`, `LoadModuleByID`, `replaceLocalAdminServer`
- Correct global inventory: `rawCfgMu`, `rawCfg`, `rawCfgJSON`, `rawCfgIndex`, `currentCtxMu`, `currentCtx`, `serverMu`, `localAdminServer`, `listenerPool`, `lastConfigMu`
- Correct type identification: `fakeCloseListener`, `sharedListener`, `UsagePool`, `App`, `Provisioner`, `Validator`, `CleanerUpper`, `Destructor`
- Correct interface list for module lifecycle
- Correct identification of connection preservation mechanism via `fakeCloseListener` + `sharedListener` + `UsagePool`
- Good structural reading list (prioritizes `caddy.go`, `admin.go`, `context.go`, `listeners.go`)
- Correctly identifies `rawCfgMu`, `currentCtxMu`, `lastConfigMu`, `serverMu`, `modulesMu` as the concurrency layer

**Errors and imprecisions:**

1. **Wrong function name for same-config check** (Step D): Claims "`lastConfigMatches` short-circuits the reload if the new config is byte-identical." The actual same-config guard in `changeConfig` is an inline `bytes.Equal(rawCfgJSON, newCfg)` comparison, not a function named `lastConfigMatches`. The bundle globals `lastConfigFile`, `lastConfigAdapter`, `lastConfigMu` relate to the autosave/CLI reload path (`SetLastConfig`, `getLastConfig`, `ClearLastConfigIfDifferent`), not the JSON API same-config check. This is a minor naming error from bundle-only investigation.

2. **`Destructor` prominence**: Solo emphasizes `Destructor.Destruct()` alongside `CleanerUpper.Cleanup()` as the teardown interface. Source-grounded sessions establish that `CleanerUpper.Cleanup()` is the primary cleanup path triggered by the context cancel function in `NewContextWithCause`. `Destructor` is used in `UsagePool` (for `sharedListener.Destruct()` when the ref count hits zero), not in the module teardown loop. This is a category confusion within the cleanup subsystem that doesn't materially undermine the core conclusion.

3. **Behavioral sequencing hedged but correct direction**: The solo correctly flags "whether old stops happen before or after new starts" as uncertain, and proposes both possibilities. Source confirms: new starts before old stops. The hedge is appropriate; the solo does not commit to the wrong ordering.

**Uncertainties correctly flagged:**
- Ordering of Stop vs. Start during reload (correctly identified as requiring source)
- Whether `Provision` is called with old or new context
- `CleanerUpper` vs. `Destructor` semantic distinction
- QUIC connection behavior
- `ConfigAutosavePath` write failure handling
- `RegisterOnShutdown` vs. `RegisterOnStop` distinction

**Extra structural coverage vs. raw/pviz:**
- `caddyconfig` adapter path (for non-JSON content types)
- `cmd/commandfuncs.go` CLI reload path (`cmdReload`, `AdminAPIRequest`)
- `notify` package for systemd sd_notify signals
- `caddyevents.App` as an `App` implementation
- `caddytest/integration/` as integration test location
These are legitimate bundle-derivable additions; raw and pviz focused more narrowly on the JSON API path as asked.

**Calibration:** Excellent. Every behavioral claim is explicitly labeled as "requiring source verification." The "Bundle-Only Limitations" section at the end is explicit and accurate about what the bundle cannot provide. The solo correctly declines to confirm the past-deadline mechanism of `fakeCloseListener.Close()` and the start-before-stop ordering.

### Anomalies

- 4–5 tool calls were environmental failures (python3 not found, encoding errors) — these represent real overhead but are harness/environment artifacts, not investigative failures. Noted under task CLAUDE.md anomalies.
- 61 calls is the highest in this task set; some redundant queries (particularly repeated inspection of the same node fields from different angles). However, solo bundle exploration inherently requires more iteration than source reading.

---

## Cross-Condition Comparison

| Dimension | raw | pviz | solo |
|---|---|---|---|
| Core mechanism correct | Yes | Yes | Largely yes (one function name error) |
| Past-deadline mechanism explicit | Yes (fakeCloseListener.Close) | Yes | Declined to confirm (appropriate) |
| Start-before-stop ordering | Yes | Yes | Hedged (appropriate) |
| rawCfgMu scope correct | Yes | Yes | Structural claim only |
| cancelFunc → Cleanup chain | Yes | Yes | Inferred, hedged |
| Calibration quality | Strong | Strong | Excellent for bundle-only |
| Extra coverage | — | listen_unix.go distinction | caddyconfig, cmd, notify paths |
| Tool efficiency | High (13) | Moderate (40) | Low (61) |

**pviz vs. raw (D1+D2):** Equal. The bundle provided a useful function inventory for targeting reads, but raw's sequential read strategy achieved the same result in fewer calls. The bundle's edge queries were a dead end. pviz added the `listen_unix.go` Unix/non-Unix distinction and `caddytest/integration/` — minor incremental value.

**solo ceiling:** Correctly established the structural scaffold — right functions, types, globals, and interface inventory. Could not confirm behavioral sequencing, the past-deadline mechanism, or the lock scope. Appropriately declined to do so.
