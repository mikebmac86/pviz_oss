## GT Card: Go/Caddy Task B

**Task prompt (verbatim or condensed):**
"Trace Config Parsing and Adaptation Into Running Modules." A developer needs to understand how a Caddy configuration (Caddyfile or JSON) is parsed/adapted and then used to provision and load the actual running module instances. Requires: (1) file reading/parsing, (2) adapter conversion path, (3) JSON→module-type mapping, (4) module provisioning/initialization, (5) validation and error surfacing, (6) tests. Answer must be source-grounded; eight output sections required.

**Task family:** behavioral_semantic

---

**Core mechanism / structural conclusion:**
Caddy's config pipeline operates in two tracks. **Track A (native JSON):** CLI reads bytes → `caddy.Load()` → `unsyncedDecodeAndRun` strips `@id` fields, calls `StrictUnmarshalJSON` (strict, no unknown fields) to decode into `*Config` where `AppsRaw` is `map[string]json.RawMessage` (deferred inflation) → `provisionContext` → for each app: `ctx.App(name)` → `ctx.LoadModuleByID(id, rawMsg)` → looks up registry → calls `New()` → `StrictUnmarshalJSON` into concrete Go struct → `Provision(ctx)` → `Validate()` → if all succeed, `App.Start()`. **Track B (Caddyfile):** CLI calls `isCaddyfile()` (checks adapter name, filename prefix, `.caddyfile` extension) → `caddyconfig.GetAdapter("caddyfile")` → `caddyfile.Adapter.Adapt()` → `caddyfile.Parse` tokenizes (lexer) → parses into `[]ServerBlock` → `httpcaddyfile.ServerType.Setup()` loops over directive registrations → each `UnmarshalFunc` produces `[]ConfigValue` → assembled into `*caddy.Config` → `json.Marshal` → bytes re-enter Track A at `caddy.Load()`. On Provision failure: `Cleanup()` called and error returned; old config continues running. Module and adapter registries use `init()` functions.

**Critical depth point:**
The decisive subtlety is that module loading uses `StrictUnmarshalJSON` (not standard `json.Unmarshal`) — unknown JSON fields cause a hard error. `AppsRaw` is a `map[string]json.RawMessage` that defers module inflation until `ctx.LoadModuleByID` is called, enabling lazy recursive loading. `LoadModule` (higher-level) reads `caddy:""` struct tags via reflection to determine namespace and inline key, dispatching to `loadModuleInline` or `loadModuleMap`. Config rollback is explicit: if `unsyncedDecodeAndRun` fails, `rawCfg` is restored from the old JSON and old apps keep running. These are not inferable from naming alone — they require reading `context.go` and `caddy.go`.

**Required conclusions:**
- Both Caddyfile and native JSON paths must be correctly traced.
- `caddyfile.Adapter.Adapt()` → `Parse` → tokenize/lex → `[]ServerBlock` → `httpcaddyfile.ServerType.Setup()` → directive parsers → marshal to JSON bytes.
- `caddy.Load()` → `changeConfig` → `unsyncedDecodeAndRun` → `StrictUnmarshalJSON` → `provisionContext`.
- `ctx.LoadModuleByID`: registry lookup → `New()` → `StrictUnmarshalJSON` → `Provision` → `Validate`.
- `Provision` failure triggers `Cleanup()` and aborts; `App.Start()` failure stops all previously started apps.
- Config rollback: old config kept running if new config fails.
- Module registry (`modules map[string]ModuleInfo`) and adapter registry (`configAdapters`) populated at `init()`.
- Key interfaces: `Module`, `Provisioner`, `Validator`, `CleanerUpper`, `App`, `caddyconfig.Adapter`, `caddyfile.ServerType`.
- Error surfacing: distinct errors at tokenize, parse, directive, JSON-decode, provision, validate, and start stages.
- At least some relevant tests identified (parse_test.go, httptype_test.go, context_test.go, caddy_test.go).

**Disallowed claims:**
- That `json.Unmarshal` (not strict) is used for module loading.
- That adapters are discovered dynamically at runtime (they are registered at `init()` time).
- That Validate is called before Provision.
- That config rollback does not occur (it does, explicitly in `caddy.go`).
- That `AppsRaw` is a pre-inflated struct rather than `map[string]json.RawMessage`.

**Acceptable evidence by condition:**
- raw: n/a (no raw condition present for this task).
- pviz: source reads plus bundle queries for navigation; line-level references expected.
- solo: bundle-only reconstruction; expected to name correct packages, functions, and interfaces from bundle data; must explicitly flag what cannot be established without source; solo credit rule applies for behavioral claims.

**Known representation limits:**
The bundle cannot supply struct field names/JSON tags, exact interface method signatures, provisioning order details, rollback mechanics, or struct tag contents (the `caddy:""` tag namespace/inline_key convention). Solo cannot confirm `StrictUnmarshalJSON` usage, `ModuleMap` handling, or the exact `isCaddyfile` detection logic.

**Expected solo ceiling:**
Solo can correctly name all packages, key functions, and interfaces; reconstruct the two-track flow; identify the Provision→Validate lifecycle; flag the bundle's representational limits on exact signatures and behavioral details; and enumerate relevant tests. Solo cannot confirm strict-decode behavior, rollback path, struct tag mechanics, or exact error propagation chains.

**Source authority:**
- `caddy.go` — `Config`, `Load`, `changeConfig`, `unsyncedDecodeAndRun`, `run`, `provisionContext`
- `context.go` — `LoadModule`, `LoadModuleByID`, `App()`, cleanup lifecycle, struct-tag reflection
- `modules.go` — registry, `RegisterModule`, `GetModule`, interface definitions
- `caddyconfig/configadapters.go` — `Adapter` interface, `RegisterAdapter`, `GetAdapter`
- `caddyconfig/caddyfile/adapter.go` — `Adapter.Adapt`, `ServerType` interface
- `caddyconfig/caddyfile/parse.go` — `Parse`, `allTokens`, `replaceEnvVars`, `parseAll`
- `caddyconfig/caddyfile/lexer.go` — `Tokenize`, `lexer`, `Token`
- `caddyconfig/httpcaddyfile/httptype.go` — `ServerType.Setup`
- `caddyconfig/httpcaddyfile/directives.go` — `RegisterDirective`, `Helper`
- `cmd/main.go` — `loadConfigWithLogger`, `isCaddyfile`
