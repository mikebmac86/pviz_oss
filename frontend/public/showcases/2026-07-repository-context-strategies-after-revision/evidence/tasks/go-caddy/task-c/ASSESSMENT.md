## Assessment: Go/Caddy Task C — Dynamic Config Reload via JSON API

**Note:** No raw JSONL is present in this task directory. Assessment covers pviz and solo only. See ANOMALIES.md.

---

### pviz (c0f2e464)

**Approach:** Started by locating the `caddy_bundle_standard.json` bundle, ran 13 Node.js scripts to query bundle structure, hotspots, and the root `caddy/v2` package's function/type/global inventory. Used bundle findings to navigate directly to the highest-signal source files; then read admin.go, caddy.go (multiple offset/limit passes), context.go, modules.go, listen.go, listen_unix.go, listeners.go, usagepool.go, modules/caddyhttp/app.go, admin_test.go, caddy_test.go, and caddytest/caddytest.go. Bundle-guided navigation; source reads did the substantive work.

**Tool counts:** Glob=3, Bash=13, Read=34, Grep=10

**Source files read:**
- source/admin.go (4× passes)
- source/caddy.go (8× passes with offsets)
- source/context.go (3× passes)
- source/modules.go (2× passes)
- source/listen.go (2× passes)
- source/listen_unix.go (2× passes)
- source/listeners.go (2× passes)
- source/usagepool.go (2× passes)
- source/admin_test.go (2× passes)
- source/caddy_test.go (1× pass)
- source/caddytest/caddytest.go (1× pass)
- source/modules/caddyhttp/app.go (1× pass)

**Bundle queries:** 13 (all Bash calls target caddy_bundle_standard.json; used to inspect top-level structure, root-package functions/types/globals, edge graph, hotspot ranking, test enumeration)

**Evidence mode:** source_plus_bundle

**What the session established:**
- Complete step-by-step function call chain: `handleConfig` → `changeConfig` → `unsyncedConfigAccess` → `unsyncedDecodeAndRun` → `run` → `provisionContext` → ctx.App() for each app → `App.Start()` → atomic `currentCtx` swap → `unsyncedStop` → `App.Stop()` → context cancel → `CleanerUpper.Cleanup()`
- Exact locking model: `rawCfgMu` write-lock held for the entire reload; `currentCtxMu` only for the brief swap
- Listener reuse mechanism confirmed from source: `UsagePool` / `listenerPool` / `sharedListener` / `fakeCloseListener` — OS socket not closed during reload; `fakeCloseListener.Close()` decrefs the pool and sets a deadline, `sharedListener.Destruct()` closes the OS socket only when refs==0
- HTTP graceful drain confirmed from `caddyhttp/app.go`: `http.Server.Shutdown()` with `GracePeriod`; `finishedShutdown.Wait()` explicitly NOT called on non-exit reloads (only when `caddy.Exiting()` is true)
- `ShutdownDelay` condition confirmed: only applied when `ListenerUsage < 2`
- No diff logic: every reload provisions entirely fresh module instances
- Admin server replacement is asynchronous (goroutine) and not rolled back on config-load failure
- Module lifecycle interfaces (`Provisioner`, `Validator`, `CleanerUpper`, `App`) defined in modules.go; `CleanerUpper.Cleanup()` invoked via `NewContextWithCause` wrappedCancel
- Tests: `TestLoadConcurrent` (line 162, admin_test.go), `TestUnsyncedConfigAccess` (line 67), `TestETags` (line 188), `BenchmarkLoad` (line 222), `caddytest.Tester.InitServer` integration harness
- `caddytest/integration/listener_test.go` and `h2listener_test.go` identified as covering listener reuse across reloads
- ETag-based cache validation (`changeConfig` checks If-Match header)
- `rawCfgJSON` byte-equality fast-path: if config unchanged, `errSameConfig` returned immediately
- Brief window where both old and new apps run concurrently (new started, old still stopping)

**What the session missed or could not establish:**
- Nothing materially missing. All 8 required output sections addressed. The 5 uncertainty items listed (in-flight drain duration for long-lived connections, ShutdownDelay effectiveness in practice, admin server rollback asymmetry, partial provisioning failure cleanup, module state across reloads) are genuinely runtime-verification concerns — the session correctly flagged them rather than overclaiming.

**Confidence calibration:**
Excellent. Session consistently grounded claims in specific file reads and line numbers. Explicitly separated confirmed source facts from runtime-verification items. Did not make unsupported behavioral claims. The uncertainty section is substantive and correct (each item genuinely requires runtime testing).

**Bundle contribution (pviz only):** navigation
The bundle provided the initial roadmap: identifying `admin.go` as the highest-importer-count file (37 importers), confirming `caddy/v2` is the root package, and surfacing the function/type/global inventory so the session could target the right files immediately. The bundle did not provide any substantive behavioral content — all key facts (finishedShutdown.Wait() non-enforcement, ShutdownDelay condition, fakeCloseListener semantics) required source reads. Bundle contribution is navigation, not quantitative_structural_context, because the bundle's structural facts alone would not have produced a complete answer.

**Anomalies:** None.

---

### solo (8d3fa5b0)

**Approach:** Read 2 skill files (.claude/skills/pviz-bundle-only-querying.md, .claude/skills/investigation-audit-bundleonly.md) to orient to bundle-only mode, then ran 27 Python scripts against `caddy_bundle_standard.json`. No source files read. Queried bundle top-level structure, summary highlights, all node paths, root-package functions/types/globals/imports, cmd/caddyconfig/notify/caddytest/integration/caddyhttp/internal packages, edge inventory, hotspot data, discovery_manifest.files, import_summary.

**Tool counts:** Glob=2, Read=2, Bash=27

**Source files read:** None (bundle-only condition)

**Bundle queries:** 27

**Evidence mode:** bundle_only

**What the session established:**
- Correct overall flow: `handleConfig` → `changeConfig` → `unsyncedDecodeAndRun` → new `Context` → provision → validate → start → atomic `currentCtx` swap → old context cancelled → `CleanerUpper`/`Destructor` teardown
- Listener reuse mechanism correctly identified from type names: `UsagePool`, `listenerPool`, `sharedListener`, `fakeCloseListener` — explicitly noted these imply OS socket is not closed during reload
- Full mutex inventory: 8+ global `*Mu` variables identified by name from `language_facts.go.globals` (`rawCfgMu`, `currentCtxMu`, `serverMu`, `lastConfigMu`, `exitFuncsMu`, `modulesMu`, `unixSocketsMu`, `socketFilesMu`, `slogHandlerFactoriesMu`, `defaultLoggerMu`)
- `rawCfgMu` held during provisioning/startup; `currentCtxMu` only for brief swap — correctly inferred from naming
- All major interface types: `Provisioner`, `Validator`, `CleanerUpper`/`Destructor`, `App`, `Module`, `ModuleInfo`
- Correct test list: `TestLoadConcurrent`, `TestUnsyncedConfigAccess`, `TestUnsyncedConfigAccessCanonicalArrayIndices`, `TestReplaceRemoteAdminServer`, `TestAdminHandlerBuiltinRouteErrors`, integration suite in `caddytest/integration/`
- No call edges in bundle confirmed: explicitly reported "No call edges present" (only `go:import:internal` edges at confidence 0.8)
- `notify` sub-package (`notify.Reloading()` / `notify.Ready()`) identified for systemd signaling — a detail pviz did not discuss
- `watchConfigFile` in cmd package noted as a potentially distinct reload path
- ETag mechanism (`errSameConfig` sentinel, `lastConfigMatches`, `ClearLastConfigIfDifferent`) correctly inferred
- Comprehensive confidence framing: high/moderate/low/heuristic tiers applied throughout

**What the session missed or could not establish:**
- `finishedShutdown.Wait()` non-enforcement on non-exit reloads: this detail is not inferable from function names and was not established. The session correctly flagged "ordering of teardown vs startup" as uncertain but did not specifically surface the `finishedShutdown` wait behavior.
- `ShutdownDelay < 2` condition: flagged as uncertain ("fakeCloseListener semantics require source inspection") — appropriate deferral, but means the critical nuance is not established.
- Exact verification that new apps are fully started before old context is cancelled — flagged as uncertain (correct deferral).
- `caddyhttp/app.go` `GracePeriod` / `ShutdownDelay` field semantics: flagged as requiring source.

**Confidence calibration:**
Excellent. This is a model bundle-only calibration. The session maintained three-tier confidence framing throughout (high structural confidence from deterministic parse output, moderate from naming inference, low/heuristic for behavioral details). All source-only behavioral claims were explicitly deferred. The "No call edges present" disclosure is particularly valuable. No overclaims observed. The solo credit rule applies: session correctly identified the capability boundary and deferred on source-only behavioral details.

**Bundle contribution:** n/a (solo condition)

**Anomalies:** None within the solo transcript.

---

### Cross-condition comparison

**Convergence:**
Both conditions reached the same core conclusion about the reload mechanism: `handleConfig` → `changeConfig` → `unsyncedDecodeAndRun` → provision → start → atomic swap → stop old. Both correctly identified the listener reuse mechanism (UsagePool/sharedListener/fakeCloseListener), the module lifecycle interfaces, and the key tests. High convergence on structural claims.

**Evidence that pviz found source raw missed (or vice versa):**
No raw condition present. Comparing pviz vs solo: pviz established three source-only behavioral facts that solo correctly deferred: (1) `finishedShutdown.Wait()` NOT called on non-exit reloads, (2) `ShutdownDelay` only when `ListenerUsage < 2`, (3) new config fully started before old torn down (confirmed from `unsyncedStop` being called after `currentCtx` swap). These three items are the key pviz-over-solo differentiators.

**Solo capability boundary for this task:**
Solo correctly established: overall function-call chain (from naming), all type/interface names, all mutex names, listener reuse mechanism (type names), test names, no-call-edges-in-bundle disclosure. Solo correctly deferred: finishedShutdown.Wait() behavior, ShutdownDelay condition, exact ordering of startup vs teardown, fakeCloseListener semantics. The boundary was drawn at the right place.

**Condition ranking for this task:**
pviz > solo (no raw). pviz produced a fully source-verified, complete answer covering all 8 required sections with specific line numbers and confirmed behavioral details. Solo produced an excellent bundle-only answer that correctly identified its own limits. The gap is exactly the three source-only behavioral depth points that solo appropriately deferred.
