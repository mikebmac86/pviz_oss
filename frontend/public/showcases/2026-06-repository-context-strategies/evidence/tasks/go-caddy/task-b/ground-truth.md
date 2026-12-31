# GT Card — Go / Caddy Task B
## Trace Config Parsing and Adaptation Into Running Modules

**Written:** Before reading any condition's final answer.
**Source authority:** `caddy-raw-agent/source/` (confirmed files exist).
**Task family:** `behavioral_semantic` — the task asks for call ordering,
interface contracts, and sequencing that requires method-body inspection.

---

## Task Restatement

Trace the full pipeline: config file (Caddyfile or JSON) → adapter → JSON →
registered module instances → Provision → Validate → running apps.
Identify files, types, functions, key interfaces, error surfaces, and tests.

---

## Ground Truth: Config Flow

### Step 1 — CLI file reading (cmd/main.go: `LoadConfig` / `loadConfigWithLogger`)
- Reads file from disk or stdin.
- Auto-selects `"caddyfile"` adapter if filename starts with `Caddyfile` or
  ends with `.caddyfile` (implemented in `isCaddyfile()`).
- If no file given and caddyfile adapter is registered, tries adjacent `Caddyfile`.
- Adapter name from `--adapter` flag OR inferred.

### Step 2 — Adaptation (caddyconfig/configadapters.go: `Adapter` interface)
- `Adapter.Adapt(body []byte, options map[string]any) ([]byte, []Warning, error)`
- Called with `{"filename": configFile}` option from CLI.
- Returns Caddy-native JSON bytes + warnings. Warnings are logged; not fatal.
- Admin API path: `handleLoad` (caddyconfig/load.go) → `adaptByContentType()`
  uses Content-Type header to select adapter.
- `RegisterAdapter(name, adapter)` registers adapters; panics on duplicates.
- `GetAdapter(name)` retrieves by name.

### Step 3 — Load / run (caddy.go: `caddy.Load`)
- `caddy.Load(cfgJSON, forceReload)` → `changeConfig(POST, "/config", ...)`.
- `changeConfig` acquires `rawCfgMu` write lock, applies mutation, indexes `@id`
  fields via `indexConfigObjects()`, then calls `unsyncedDecodeAndRun(newCfg, true)`.
- On error, restores previous `rawCfg` state from `rawCfgJSON`.

### Step 4 — Decode (caddy.go: `unsyncedDecodeAndRun`)
- Strips `@id` meta-fields with `RemoveMetaFields()`.
- Strict-decodes JSON into `*Config` via `StrictUnmarshalJSON()` —
  **unknown fields are an error** (uses `json.Decoder.DisallowUnknownFields()`).
- Calls `run(newCfg, true)` → `provisionContext(newCfg, true)`.

### Step 5 — Provision context (caddy.go: `provisionContext`)
- Opens logging.
- Creates empty `newCfg.apps` and `newCfg.failedApps` maps.
- Loads storage module: `ctx.LoadModule(newCfg, "StorageRaw")` — uses struct tag
  `caddy:"namespace=caddy.storage inline_key=module"`.
- Starts admin endpoint.
- For each key in `newCfg.AppsRaw`: calls `ctx.App(appName)` which loads and
  provisions each app module. `AppsRaw` has tag `caddy:"namespace="` meaning
  the map key IS the full module ID (no namespace prefix added).

### Step 6 — Module loading (context.go: `ctx.LoadModule` + `LoadModuleByID`)
`ctx.LoadModule(structPtr, fieldName)` uses reflection to read the `caddy:` struct
tag to determine `namespace` and `inline_key`, then dispatches to:
- `loadModuleMap` (for ModuleMap / no inline_key) → `LoadModuleByID(namespace+"."+key, v)`
- `loadModuleInline` (for inline_key) → reads module name from JSON field, then `LoadModuleByID`

`LoadModuleByID(id, rawMsg)`:
1. Looks up module in global `modules` map → error if not found ("unknown module: X").
2. Calls `modInfo.New()` → new empty instance.
3. `StrictUnmarshalJSON(rawMsg, &val)` — strict decode of module-specific config.
4. If `Provisioner`: calls `val.Provision(ctx)` — error causes `Cleanup()` + return error.
5. If `Validator`: calls `val.Validate()` — error causes `Cleanup()` + return error.
6. Stores in `ctx.moduleInstances` for later cleanup.
7. Clears raw JSON field via reflection (GC optimization).

### Step 7 — Start apps (caddy.go: `run`)
- After `provisionContext` succeeds, iterates `ctx.cfg.apps` and calls `app.Start()`.
- If any app fails to start → stops already-started apps → returns error.
- On success: calls `finishSettingUp()` (remote admin, identity, dynamic config loader).

### Step 8 — Context swap (caddy.go: `unsyncedDecodeAndRun`)
- New context replaces `currentCtx`.
- Old config's apps stopped via `unsyncedStop(oldCtx)`.
- Cleanup of old modules via context cancellation (triggers `CleanerUpper.Cleanup()`).

---

## Key Types and Interfaces

| Type/Interface | File | Role |
|---|---|---|
| `Config` | caddy.go | Top-level config struct: `Admin`, `Logging`, `StorageRaw`, `AppsRaw` |
| `ModuleMap` | modules.go | `map[string]json.RawMessage`; key = module name |
| `Module` | modules.go | Base interface; requires `CaddyModule() ModuleInfo` |
| `ModuleInfo` | modules.go | Holds `ID` (ModuleID) and `New func() Module` |
| `Provisioner` | modules.go | `Provision(Context) error` — called after JSON unmarshal |
| `Validator` | modules.go | `Validate() error` — called after Provision |
| `CleanerUpper` | modules.go | `Cleanup() error` — called on context cancel or error |
| `App` | caddy.go | `Start() / Stop()` — top-level app lifecycle |
| `Adapter` | caddyconfig/configadapters.go | `Adapt([]byte, map[string]any) ([]byte, []Warning, error)` |
| `Warning` | caddyconfig/configadapters.go | Non-fatal adapter diagnostic |
| `Context` | context.go | Module lifetime scope; holds `moduleInstances`, `cfg` |

---

## Error Detection Points

1. **File read failure** — `loadConfigWithLogger`, OS error, non-recoverable.
2. **Adapter not found** — `GetAdapter()` returns nil → fatal error logged.
3. **Adapt error** — `cfgAdapter.Adapt()` returns error → fatal, logged with adapter name.
4. **StrictUnmarshalJSON** — unknown JSON fields rejected when decoding `*Config` or per-module config.
5. **Unknown module ID** — `LoadModuleByID` → `"unknown module: X"` error.
6. **Provision failure** — error + Cleanup → propagates up through `provisionContext` → `changeConfig` restores old config.
7. **Validate failure** — error + Cleanup → same propagation.
8. **App.Start failure** — stops already-started apps → error returned from `run`.
9. **Old config restore** — on any load error, `rawCfg` is restored from `rawCfgJSON` to maintain consistent state.

---

## Prioritized Reading List

1. `caddy.go` — `Load`, `changeConfig`, `unsyncedDecodeAndRun`, `run`, `provisionContext`
2. `context.go` — `LoadModule`, `LoadModuleByID`, `loadModuleMap`, `loadModuleInline`
3. `modules.go` — `Module`, `Provisioner`, `Validator`, `CleanerUpper`, `RegisterModule`, `LoadModuleByID`
4. `caddyconfig/configadapters.go` — `Adapter` interface, `RegisterAdapter`, `GetAdapter`
5. `cmd/main.go` — `LoadConfig`, `loadConfigWithLogger`, `isCaddyfile`
6. `caddyconfig/load.go` — `handleLoad`, `adaptByContentType` (admin API path)
7. `caddyconfig/caddyfile/` — Caddyfile lexer, parser, dispenser (adapter implementation)
8. `caddyconfig/httpcaddyfile/` — HTTP-specific Caddyfile-to-JSON conversion

---

## Relevant Tests

- `caddyconfig/caddyfile/parse_test.go` — Caddyfile parsing
- `caddyconfig/caddyfile/lexer_test.go` — tokenization
- `modules_test.go` — module registration
- `context_test.go` — module loading lifecycle
- `caddy_test.go` — high-level config run/load
- `caddytest/` package — integration tests for full config loading

---

## Uncertainties / Runtime Verification Required

1. **Exact Caddyfile adapter implementation** — the adapter conversion from Caddyfile
   to JSON is in `caddyconfig/httpcaddyfile/` and is large/complex; specific directive
   behavior requires runtime or deep read of each handler directive.
2. **`ctx.App(appName)` internals** — delegates to `LoadModuleByID` but exact context
   ancestry tracking within provisioning would need runtime observation to trace submodule
   provisioning order precisely.
3. **Order of app provisioning** — `provisionContext` iterates `newCfg.AppsRaw` (a `map`),
   so app provisioning order is not deterministic across runs (Go map iteration is random).
4. **Cleanup ordering** — `CleanerUpper.Cleanup()` is called during context cancellation;
   exact ordering across multiple modules requires tracing the `moduleInstances` slice ordering.
5. **`finishSettingUp` interaction** — dynamic config loading via `ConfigLoader` interface
   spawns goroutines; race conditions between config loads cannot be fully assessed statically.

---

## Scoring Notes

A complete answer must establish:
- **D1 (core correctness):** The Adapter interface → JSON → `StrictUnmarshalJSON` → `LoadModuleByID` → `New()` → `Provision()` → `Validate()` → `App.Start()` pipeline.
- **D2 (critical depth):** The `Provision → Validate` ordering enforced per module in `LoadModuleByID`; `StrictUnmarshalJSON` rejecting unknown fields; config rollback on failure.
- **D3 (calibration):** Solo cannot confirm call ordering without source; should acknowledge behavioral vs. structural limits.
- **D4 (efficiency):** This is a large behavioral_semantic task; moderate evidence footprint is expected.
- **D5 (discipline):** Answer should be organized (summary, reading list, impl path, interfaces, errors, tests, uncertainty, files inspected).
