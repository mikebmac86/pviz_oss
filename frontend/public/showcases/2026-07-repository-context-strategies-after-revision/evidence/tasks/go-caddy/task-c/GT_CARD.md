## GT Card: Go/Caddy Task C

**Task prompt (verbatim or condensed):**
Trace dynamic config reload via Caddy's JSON API. Identify files, types, and functions involved in: (1) how an incoming config-change request is received and parsed, (2) how new config is validated against the running config, (3) how the transition from old to new configuration is performed, (4) what happens to in-flight connections during reload, (5) how modules are torn down/cleaned up, (6) any relevant tests.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
Admin API request (`POST/PUT/PATCH/DELETE /config/`) enters `handleConfig` in `admin.go`, which calls `changeConfig` in `caddy.go`. `changeConfig` acquires `rawCfgMu` write-lock and calls `unsyncedConfigAccess` (mutates the in-memory `rawCfg` map according to the HTTP method/path), then re-encodes to canonical JSON and calls `unsyncedDecodeAndRun`. That function strict-unmarshals into a `Config` struct, creates a new `Context` via `NewContextWithCause`, provisions all modules (calling `Provision` then `Validate` on each), starts all apps (`App.Start()`), atomically swaps `currentCtx` under `currentCtxMu`, then calls `unsyncedStop` on the old context (which calls `App.Stop()` on each old app, then cancels the context causing `CleanerUpper.Cleanup()` on every provisioned module). Listeners survive the reload because they are reference-counted in `listenerPool` (a `UsagePool`); `sharedListener`/`fakeCloseListener` intercept `Close()` so the OS socket stays open. HTTP in-flight request drain uses `http.Server.Shutdown()` with optional `GracePeriod`; `finishedShutdown.Wait()` is NOT enforced on non-exit reloads (only on `caddy.Exiting()`).

**Critical depth point:**
The decisive non-obvious facts are: (a) The new config is fully provisioned and **started** before the old one is torn down — there is a brief window where both run concurrently. (b) `finishedShutdown.Wait()` in `caddyhttp.App.Stop()` is skipped on non-exit reloads — long-lived connections (WebSocket, SSE) may linger beyond the grace period without blocking the new config. (c) `ShutdownDelay` is only applied when `ListenerUsage < 2` (i.e., the socket is used exclusively by the old config); shared sockets skip the delay. (d) There is no diff/update-in-place logic — every reload provisions entirely fresh module instances. (e) `rawCfgMu` is held for the entire reload cycle, serializing all concurrent config-change requests.

**Required conclusions:**
- Entry point: `handleConfig` (admin.go) → `changeConfig` (caddy.go) → `unsyncedConfigAccess` → `unsyncedDecodeAndRun` → `run` → `provisionContext`
- New Context fully provisioned+started before old context cancelled (zero-downtime ordering)
- Listener reuse mechanism: `UsagePool` / `listenerPool` / `sharedListener` / `fakeCloseListener` — OS socket stays alive across reloads
- Module lifecycle interfaces: `Provisioner` (Provision), `Validator` (Validate), `CleanerUpper` (Cleanup), `App` (Start/Stop)
- Module cleanup triggered by context cancel in `NewContextWithCause` wrappedCancel
- HTTP graceful drain: `http.Server.Shutdown()` with GracePeriod; `finishedShutdown.Wait()` NOT called on reload (only on exit)
- No diff logic — full reprovision on every reload
- `rawCfgMu` serializes all config changes; `currentCtxMu` only held briefly for atomic swap
- Key test: `TestLoadConcurrent` (race test), `TestUnsyncedConfigAccess`, `TestETags`, integration harness in `caddytest`

**Disallowed claims:**
- That Caddy performs a diff-based or incremental module update
- That `finishedShutdown.Wait()` is called on every reload (it is only called when `caddy.Exiting()` is true)
- That the OS socket is closed and reopened during reload
- That `rawCfgMu` is released before provisioning completes

**Acceptable evidence by condition:**
- raw: n/a (no raw JSONL present in this task run)
- pviz: Source reads of admin.go, caddy.go, context.go, modules.go, listen.go/listen_unix.go, usagepool.go, modules/caddyhttp/app.go; bundle queries used for navigation
- solo: Bundle-derived function/type/global names from `language_facts.go`; no source reads permitted; uncertainties about source-only behavioral details should be flagged

**Known representation limits:**
The bundle contains only `go:import:internal` edges (no call-graph edges at confidence > 0). This means solo cannot establish actual call chains from bundle data — it can only reconstruct them from function naming and must flag them as inferred.

**Expected solo ceiling:**
Solo can correctly identify all major function names, type names, mutex names, and interface names from `language_facts.go`. It can reconstruct the overall flow from naming conventions with moderate confidence. It cannot establish the `finishedShutdown.Wait()` non-enforcement on non-exit reloads, the `ShutdownDelay < 2` condition, or the exact ordering (new fully started before old torn down) — these are source-only behavioral details. Solo should flag all of these as requiring source verification.

**Source authority:**
- `caddy.go`: `Load`, `changeConfig`, `unsyncedDecodeAndRun`, `run`, `provisionContext`, `unsyncedStop` — the core reload orchestration
- `admin.go`: `handleConfig`, `unsyncedConfigAccess`, `replaceLocalAdminServer` — API entry and admin server swap
- `context.go`: `NewContextWithCause`, `LoadModuleByID` — context lifecycle and module Cleanup invocation
- `modules.go`: `Provisioner`, `Validator`, `CleanerUpper` interface definitions
- `modules/caddyhttp/app.go`: `App.Stop()`, `ShutdownDelay`, `GracePeriod`, `finishedShutdown`
- `listen.go` / `listen_unix.go`: `fakeCloseListener`, `sharedListener`, `listenReusable`
- `usagepool.go`: `UsagePool` — reference-counting mechanism
- `admin_test.go`: `TestLoadConcurrent`, `TestUnsyncedConfigAccess`, `TestETags`, `BenchmarkLoad`
