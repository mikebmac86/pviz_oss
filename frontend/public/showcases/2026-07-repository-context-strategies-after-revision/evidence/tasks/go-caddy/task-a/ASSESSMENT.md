## Assessment: Go/Caddy Task A

**Task:** Trace an incoming HTTP request through Caddy's module system end-to-end — from listener acceptance through response writing.

---

### pviz (456523c7)

**Approach:** Bundle-first navigation, then deep source reads. The session opened with Glob and Bash directory listing to locate the bundle file, then ran 13 PowerShell scripts querying `caddy_bundle_standard.json` for structure, caddyhttp type/function names, import edges, and core caddy functions. Bundle results guided a targeted sequence of 19 source file reads covering all critical paths.

**Tool counts:** Read=19, PowerShell=13, Bash=6, Grep=1, Glob=1 (total=40)

**Source files read:**
- `modules.go` — module registry
- `modules/caddyhttp/server.go` — runtime entry point
- `modules/caddyhttp/routes.go` — routing and chaining core
- `modules/caddyhttp/app.go` — provision and startup (read in 3 chunks: lines 0–200, 200–500, 500–700)
- `modules/caddyhttp/caddyhttp.go` — interface definitions
- `context.go` — module loading (read in 3 chunks)
- `modules/caddyhttp/subroute.go` — nested routing
- `caddy.go` — top-level lifecycle (read in 3 chunks at different offsets)
- `modules/caddyhttp/matchers.go` — first 100 lines for type names
- `modules/caddyhttp/responsewriter.go` — first 80 lines for wrapper types
- `modules/caddyhttp/invoke.go` — named route invocation
- `modules/caddyhttp/server_test.go` — first 80 lines for test inventory
- `modules/caddyhttp/http2listener.go` — first 80 lines for connection acceptance

14 distinct source files. Partial reads on matchers.go, responsewriter.go, http2listener.go were appropriate (only type names/function signatures needed).

**Bundle queries:** 13 (all PowerShell targeting `caddy_bundle_standard.json`):
- Top-level key discovery and schema version
- First node sample (to understand node schema)
- caddyhttp node with repeated field-filter refinements (functions, classes, types) — approximately 7 queries
- Edges (first 5 for schema), then edges filtered to caddyhttp src/dst
- caddy/v2 core node

Bundle queries were focused on caddyhttp and core packages; results directly guided which source files to read.

**Evidence mode:** source_plus_bundle

**What the session established:**

All eight required output sections were delivered with source-verified claims:

1. **Module registry**: `RegisterModule()`/`init()` pattern, global `modules map[string]ModuleInfo` protected by `modulesMu` (`modules.go:138–161` cited). `Context.LoadModuleByID` as the provisioning lookup path.

2. **Pre-compilation**: `App.Provision()` compiles the entire route tree into `Server.primaryHandlerChain` via `RouteList.Compile()` at startup — this critical fact was explicitly established from `app.go` and `routes.go:239–249`.

3. **Route execution model**: Correctly identified that routes evaluate in order; non-Terminal routes do not stop the chain; `Terminal=true` sets `nextCopy = emptyHandler`; `Group` uses `routeGroupCtxKey` map in context for mutual exclusion. This is the subtlest behavioral point and was established from source.

4. **MatcherSets semantics**: OR-of-AND correctly described (`AnyMatchWithError`, `MatcherSet.MatchWithError`); both `RequestMatcher.Match` and `RequestMatcherWithError.MatchWithError` paths described.

5. **MiddlewareHandler interface**: Correctly identified as 3-arg (`ServeHTTP(w, r, next Handler) error`), distinct from 2-arg `Handler`. The `wrapMiddleware` closure pattern was traced (`routes.go:331`).

6. **Subroute exception**: Explicitly established that `Subroute.ServeHTTP` calls `Routes.Compile(next)` at request time (not provision time) to capture the outer `next` — labeled as deliberate.

7. **Concurrency**: Per-connection goroutines from stdlib; compiled chain is read-only and goroutine-safe; per-request state (vars map, replacer, route-group map) allocated fresh via `PrepareRequest`; `atomic.Pointer[time.Time]` for shutdown; `EnableFullDuplex` path described.

8. **Tests, file list, uncertainties**: All present and accurate. 7 runtime uncertainty items appropriately flagged.

9. **Security note**: Identified the underscore-header stripping security measure (`GHSA-f59h-q822-g45g`) from `server.go` — not required but relevant bonus detail.

**What the session missed or could not establish:**

Nothing material. The answer is complete with respect to all GT card required conclusions. Minor gap: the answer mentions `PrepareRequest` injects `routeGroupCtxKey` with a "fresh map" but does not state the initialization explicitly (though it correctly describes its per-request allocation). The matchers.go read was only 100 lines (type definitions only) but the GT card does not require full matcher implementation details.

**Confidence calibration:**

Excellent. Source claims are traced to specific files and line ranges. The 7 uncertainty items are genuine runtime/behavioral questions not answerable from static source (TLS listener wrapper path, h2/h2c preface discrimination, subroute group semantics, named-route compile cost, auto-HTTPS phase 2, partial-write + error chain, response-write behavior). No overclaims.

**Bundle contribution (pviz):** navigation

The bundle accelerated file selection: instead of grepping the entire repo, the session queried `caddyhttp` package functions/classes from the bundle and got back `serveHTTP`, `wrapRoute`, `wrapMiddleware`, `PrepareRequest`, `Compile`, `ProvisionHandlers`, `ProvisionMatchers` by name, then went directly to `server.go` and `routes.go`. Import edges confirmed that handler subpackages import `caddyhttp`, informing the reading list. The bundle did not provide new information that source could not have provided — it shortened the discovery path. Approximately 3–5 Bash/Grep calls would have been needed without the bundle to locate the same starting files. Contribution level: **navigation** (not quantitative_structural_context, since the actual content was established from source, not bundle values).

**Anomalies:**
None. The `caddy.go` was read in 3 chunks at non-sequential offsets (0–100, 100–250, 484–584) suggesting the session re-read after discovering the `provisionContext` function location from the first reads. This is normal exploratory behavior. One Bash command attempted `node -e` to query the bundle JSON (failed) before switching to PowerShell.

---

### solo (257a3cc1)

**Approach:** Bundle-only investigation. Session opened with Glob to find JSON files, then Glob for pviz-related files, then Read of the `pviz-bundle-only-querying.md` skill. All 23 subsequent tool calls were Bash commands running Python scripts against `caddy_bundle_standard.json`. No source files were read. The session ran 13 distinct bundle queries covering: top-level structure, summary hotspots/change risk, node enumeration, caddyhttp deep dive (classes/functions/exports/globals), caddy/v2 core, caddytls, all edges, caddyhttp/standard imports, cmd package, integration tests, caddyevents, SCC/coupling metrics, and summary aggregates.

**Tool counts:** Bash=23, Glob=2, Read=1 (total=26)

**Source files read:** None (only `.claude/skills/pviz-bundle-only-querying.md`)

**Bundle queries:** 23 Bash/Python executions against `caddy_bundle_standard.json`

**Evidence mode:** bundle_only

**What the session established:**

1. **Module registry**: `RegisterModule`, `LoadModule`, `LoadModuleByID` declared in caddy/v2; `modules` map and `modulesMu` as globals; `CaddyModule` function pattern. Correctly reconstructed the init()/RegisterModule convention.

2. **Major type inventory**: All key types correctly identified by bundle declarations — `Handler`, `MiddlewareHandler`, `Middleware`, `HandlerFunc`, `RouteList`, `Route`, `MatcherSet`, `MatcherSets`, `RequestMatcher`, `RequestMatcherWithError`, `Subroute`, `ResponseWriterWrapper`, `ResponseRecorder`, `ResponseHandler`, etc.

3. **OR-of-AND matcher semantics**: Correctly described (`MatcherSet` as AND, `MatcherSets` as OR) from bundle class declarations. `RequestMatcherWithError.MatchWithError` noted alongside `RequestMatcher.Match`.

4. **Handler chaining mechanism**: Correctly identified `wrapRoute`, `wrapMiddleware`, `wrapPrimaryRoute` as declared functions; inferred that they build a middleware chain. Identified `Middleware` as `func(Handler) Handler`.

5. **Module provisioning flow**: Correctly traced `App.Start()` → `ProvisionMatchers()` → `ProvisionHandlers()` → handler module loading. Used `buildHTTPServer` and `configureServer` from bundle declarations.

6. **MiddlewareHandler vs Handler distinction**: The answer states: "Handler interface: `ServeHTTP(http.ResponseWriter, *http.Request) error`" and "MiddlewareHandler type is a handler that holds a reference to the next handler." This description is conceptually correct but does not establish the 3-arg signature — bundle declarations do not include method signatures. The distinction was characterized structurally ("holds a reference to the next handler") rather than by signature, which is the maximum achievable from bundle data.

7. **Concurrency**: Per-connection goroutines (stdlib), `listenerPool` for zero-downtime reloads, `modulesMu`, `currentCtxMu`/`rawCfgMu`, HTTP/3 goroutine. `logbuffer` identified as high-blast-radius shared resource.

8. **Import graph**: All 205 edges queried; caddyhttp → caddy/v2, caddytls, caddyevents confirmed; `caddyhttp/standard` blank-import pattern established; no cycles (SCC size = 1 for all nodes).

9. **Test inventory**: 88 integration tests enumerated by name; 20+ unit test functions listed. Test purposes inferred from names — accurate.

10. **Open questions**: Explicitly flagged 11 items that require source, including: route execution semantics (first-only vs waterfall), exact Handler signature, wrapPrimaryRoute vs wrapRoute distinction, ResponseHandler trigger conditions, error propagation mechanics, routeGroupCtxKey behavior. All are genuine limits.

**What the session missed or could not establish:**

- **Pre-compilation of primaryHandlerChain**: The answer describes provisioning as calling `ProvisionHandlers/ProvisionMatchers` then `buildHTTPServer/configureServer`, which is correct. However, it does not establish that `RouteList.Compile()` pre-builds a static chain stored in `primaryHandlerChain`. The phrase "Compile" appears in the caddyhttp function list but is not linked to the pre-compilation guarantee. This is the critical D2 gap.

- **Route execution model (first-match vs waterfall)**: Explicitly listed as open question #1: "Does RouteList execute first matching route only or all matching routes?" This is the correct uncertainty flag — the bundle cannot resolve this.

- **Terminal/Group stopping mechanism**: Neither `Terminal` (field on Route) nor the group mechanism are established. These are route struct fields that may not appear prominently in bundle class/function declarations.

- **Subroute request-time compilation**: The answer identifies `Subroute` as implementing `Handler` with its own `RouteList`, but does not establish that it compiles at request time rather than provision time.

**Confidence calibration:**

Outstanding. The answer consistently labels claims as `[HIGH CONFIDENCE]` (structural declarations) vs `[INFERRED]` (behavioral inference from naming/imports). The 10-item bundle limitations section (Section 8) and 11-item open questions section (Section 11) are accurate and complete — every item listed as unknown genuinely is unknowable from bundle data. No overclaims detected. This is a textbook example of solo calibration.

**Bundle contribution (pviz):** n/a (solo condition)

**Anomalies:**
The solo session made 23 Bash/Python bundle queries vs 13 PowerShell queries for pviz. The higher query count reflects methodical enumeration of all bundle fields rather than targeted navigation (pviz had source as the ground truth; solo had only the bundle). Despite higher query count, the answer quality is lower on D1/D2 due to structural bundle limits — this is expected behavior, not an anomaly. The session read the pviz-bundle-only-querying skill file, which is the correct protocol for solo condition.

---

### Cross-condition comparison

**Convergence:** Both conditions reached the same high-level architecture: module registration via `RegisterModule`/`init()`, module loading via `LoadModule`/`LoadModuleByID`, HTTP server provisioning and startup, `Server.ServeHTTP` as the request entry point, route matching via `MatcherSets` (OR-of-AND), handler chaining via wrappers, response via `ResponseWriterWrapper`/`ResponseRecorder`. Core type names are identical between conditions. Both correctly identified the test inventory and concurrency patterns.

**Divergence:** pviz established the critical depth points that solo could not:
- **Pre-compilation**: pviz read `app.go:239–249` and established `RouteList.Compile()` builds `primaryHandlerChain` at provision time. Solo described provisioning and compilation as part of startup but did not establish the static pre-built chain guarantee.
- **Route execution model (Terminal/Group)**: pviz read `routes.go` and confirmed routes are evaluated in order, non-Terminal matched routes allow the chain to continue, Terminal sets next to `emptyHandler`. Solo explicitly flagged this as unknown.
- **MiddlewareHandler 3-arg signature**: pviz confirmed from `caddyhttp.go`. Solo characterized it conceptually but couldn't confirm the signature.
- **Subroute request-time compilation**: pviz established this from `subroute.go` and labeled it deliberate. Solo identified Subroute but not the compile-time distinction.

**Evidence that pviz found source that solo missed:** pviz read 14 source files with direct line-level claims. The most consequential reads were `routes.go` (wrapRoute/wrapMiddleware closures, Terminal/Group semantics, Compile pre-building) and `app.go` (primaryHandlerChain assignment). These contain information that changes D1 and D2 relative to solo: pviz's D2 should be higher because it established the pre-compilation guarantee and route execution model, both of which solo explicitly could not determine.

**Solo capability boundary for this task:** Solo correctly established: type inventory, high-level flow, module registry pattern, OR-of-AND matcher structure, function names for the chaining mechanism, import graph, test inventory, concurrency patterns (by declaration). Solo correctly bounded its uncertainty on: pre-compilation vs per-request, route execution semantics, method signatures, Terminal/Group mechanics, Subroute compile timing. This is the correct capability boundary — solo hit the ceiling imposed by bundle data representation limits.

**Condition ranking for this task:** pviz > solo. pviz produced a complete, source-verified answer with all required conclusions established and traceable to specific source locations. Solo produced an excellent bundle-constrained answer with accurate confidence calibration but was structurally blocked from establishing the two critical depth points (pre-compilation and route execution model). This is a behavioral_semantic task — the bundle cannot represent runtime execution semantics or method signatures — so the pviz advantage is inherent to the task family rather than a failure of solo execution quality.
