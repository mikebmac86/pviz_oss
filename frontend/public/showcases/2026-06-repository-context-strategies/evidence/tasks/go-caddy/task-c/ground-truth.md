# GT Card — go/caddy Task C: Trace Dynamic Config Reload via the JSON API

**Written before reading condition answers.**
**Task family:** `behavioral_semantic`
**Ground truth source:** Task prompt + source files as read by raw and pviz sessions.

---

## Task Restatement

Trace the full implementation path by which Caddy applies a configuration change submitted at runtime via its JSON API (`POST/PUT/PATCH/DELETE /config/`) without dropping existing connections. Identify: API reception and parsing, new-config validation, the old→new transition mechanism, in-flight connection handling, module cleanup, and relevant tests.

---

## Ground Truth

### 1. API Layer (admin.go)

- `/config/` is registered in `newAdminHandler()` and dispatched to `handleConfig()`.
- `/id/<name>` is handled by `handleConfigID()`, which resolves the ID via `rawCfgIndex` and redirects to `handleConfig`.
- For mutating methods (POST/PUT/PATCH/DELETE), `handleConfig` reads the body (up to 100 MB), validates `Content-Type: application/json`, optionally sets `forceReload = true` from `Cache-Control: must-revalidate`, then calls `changeConfig(method, path, body, ifMatchHeader, forceReload)`.

### 2. No Diff-Based Validation Against Running Config

There is **no comparison of the new config's content against the currently running config** (other than the ETag/If-Match mechanism). The new config is provisioned entirely fresh. "Validation" means:
- Optional **If-Match / ETag** check at the start of `changeConfig`: computes an xxhash of the config sub-tree at the specified path; returns HTTP 412 if the hash doesn't match the client's header.
- **Byte-identity short-circuit**: after mutating `rawCfg` and re-marshaling, `bytes.Equal(rawCfgJSON, newCfg)` returns `errSameConfig` with no reload if content is unchanged and `forceReload` is false.
- Per-module **`Provisioner.Provision(ctx)` → `Validator.Validate()`** validates each module individually in the new context — this is not a diff against the running config.

### 3. Transition Mechanism (provision-first, swap-then-stop)

`changeConfig` holds `rawCfgMu.Lock()` for the **entire reload**, including provisioning. The sequence inside `unsyncedDecodeAndRun`:

1. Strip `@id` meta-fields; strict-unmarshal into new `*Config`.
2. Call `run(newCfg, true)` → `provisionContext(newCfg, true)`:
   - Creates new `Context` with `NewContextWithCause` (where the cancel function triggers `CleanerUpper.Cleanup()` on all tracked modules).
   - Sets up logging, storage, admin server.
   - For each app in `AppsRaw`: `ctx.LoadModuleByID()` → `Provision()` → `Validate()`.
   - Calls `App.Start()` on all new apps.
3. Under `currentCtxMu.Lock()`:
   - `oldCtx := currentCtx; currentCtx = ctx` — the new config is now authoritative.
4. `unsyncedStop(oldCtx)`:
   - Emits "stopping" event.
   - Calls `App.Stop()` on all old apps (in random map-iteration order).
   - Calls `oldCtx.cfg.cancelFunc(err)` → triggers `cleanupFuncs` + `CleanerUpper.Cleanup()` on every tracked module instance.

**Critical ordering**: New apps `Start()` **before** old apps `Stop()`. Both configs are simultaneously active between the context swap and `unsyncedStop`.

### 4. In-Flight Connection Preservation

Handled entirely by the listener pool, not by the application layer:
- `listenerPool` is a global `UsagePool` (reference-counted shared resource pool).
- New config calls `listenReusable()` → `listenerPool.LoadOrNew(addr, ...)` → gets a `sharedListener` wrapping the existing OS socket; reference count incremented.
- Old config's `fakeCloseListener.Close()` does **not** close the underlying socket — it sets a past-deadline on `sharedListener` (to unblock `Accept()`), which decrements the reference count. The socket closes only when the count reaches zero.
- On Linux/Unix: `SO_REUSEPORT` allows the old and new server to accept from the same port concurrently during the overlap window.
- On non-Unix: the timeout-based fake-close is the fallback mechanism.

### 5. Module Cleanup Mechanism

`context.go:NewContextWithCause` wraps the context cancel function:
```
wrappedCancel(cause):
  cancel(cause)                          // cancels context.Context
  for _, f := range ctx.cleanupFuncs    // OnCancel() callbacks
  for each module in ctx.moduleInstances:
    if CleanerUpper: cu.Cleanup()
```
This is invoked by `oldCtx.cfg.cancelFunc(err)` in `unsyncedStop`.

### 6. Key Source Files

| File | Role |
|---|---|
| `caddy.go` | `changeConfig`, `unsyncedDecodeAndRun`, `run`, `provisionContext`, `unsyncedStop`, `finishSettingUp`, global state vars |
| `admin.go` | `handleConfig`, `handleConfigID`, `adminHandler.ServeHTTP`, `replaceLocalAdminServer` |
| `context.go` | `NewContextWithCause` (cancel = cleanup), `LoadModuleByID`, `App()` |
| `listen.go` | `fakeCloseListener`, `sharedListener`, `listenReusable`, `listenerPool` |
| `usagepool.go` | `UsagePool`, `LoadOrNew`, `Delete`, `Destructor` |
| `modules.go` | `Provisioner`, `Validator`, `CleanerUpper` interfaces |

### 7. Relevant Tests

| Test | File | What it covers |
|---|---|---|
| `TestUnsyncedConfigAccess` | `admin_test.go:67` | Full path/method matrix for in-memory config tree mutations |
| `TestLoadConcurrent` | `admin_test.go:163` | Concurrent `Load()` calls (race detector) |
| `TestETags` | `admin_test.go` | If-Match ETag conditional update mechanism |
| `TestReplaceRemoteAdminServer` | `admin_test.go:752` | Admin server hot-swap including TLS |

No test in the core package directly asserts zero connection drops during reload — that is integration-level behavior.

### 8. Legitimate Uncertainties

- **In-flight HTTP request drain**: `App.Stop()` behavior for `caddyhttp` is in `modules/caddyhttp`, not in core. Whether there's a graceful drain depends on that module.
- **Module cleanup ordering**: Both `App.Stop()` and `CleanerUpper.Cleanup()` calls occur in random map-iteration order (Go map non-determinism).
- **SO_REUSEPORT overlap window**: The exact timing of when the old port stops accepting new connections during the overlap is platform-dependent and runtime-observable only.

---

## What a Complete Answer Must Establish

To score D1=4, an answer must correctly identify:
1. `handleConfig` / `changeConfig` as the entry point and that `rawCfgMu` holds for the full reload.
2. No diff-based validation against running config; ETag is the only cross-config check.
3. The provision-first, swap-then-stop sequence (new apps `Start()` before old `Stop()`).
4. `fakeCloseListener` + `sharedListener` + `UsagePool` as the connection-preservation mechanism (past-deadline, not actual socket close).
5. `CleanerUpper.Cleanup()` triggered via `cancelFunc` in the old context.

To score D2=3, an answer must also establish:
- The past-deadline mechanism in `fakeCloseListener.Close()` (not a real close).
- That `rawCfgMu` scope covers the entire reload including provisioning (not just the pointer swap).
- The context cancel function as the trigger for `CleanerUpper.Cleanup()`.
