## GT Card: Go/Caddy Task A

**Task prompt (verbatim or condensed):**
Trace an incoming HTTP request through Caddy's module system end-to-end — from listener acceptance through response writing — identifying the main files, types, and functions involved in: accepting connections, matching requests to site/route configurations, selecting and invoking registered handler modules, middleware-style handler chaining (calling next), writing responses, and any relevant tests. The final answer must include: (1) end-to-end summary, (2) prioritized reading list, (3) step-by-step implementation path, (4) relationships between key types/interfaces, (5) concurrency/goroutine behavior, (6) relevant tests, (7) uncertainties requiring runtime verification, (8) file list with rationale.

**Task family:** behavioral_semantic

**Core mechanism / structural conclusion:**
Caddy's HTTP request pipeline has two distinct phases that must both be identified:

**Phase 1 — Provision time (startup, not per-request):**
`RegisterModule()` (called from each package's `init()`) populates the global `modules map[string]ModuleInfo` protected by `modulesMu`. When `caddy.Load()` runs, `Context.LoadModuleByID()` instantiates each module (unmarshal → Provision → Validate). `App.Provision()` in `caddyhttp` iterates routes, calls `Routes.ProvisionHandlers()` and `Routes.ProvisionMatchers()` to load handler/matcher modules via struct-tag reflection (`caddy:"namespace=http.handlers inline_key=handler"`), and **pre-compiles the entire route tree into `Server.primaryHandlerChain`** via `RouteList.Compile()` using `wrapRoute` and `wrapMiddleware` closures.

**Phase 2 — Runtime (per-request):**
Go's stdlib `http.Server.Serve(ln)` accepts connections and spawns per-connection goroutines. The stdlib calls `Server.ServeHTTP(w, r)` → internal `serveHTTP(w, r)` → `PrepareRequest()` (injects Replacer, vars, original-request into `context.Context`) → **executes the pre-compiled `primaryHandlerChain`**. The chain is a stack of `wrapRoute` closures; each route closure evaluates its `MatcherSets` (OR-of-AND logic: OR across `MatcherSet`s, AND within each `MatcherSet`), then if matched, executes a per-route handler stack built by chaining `Middleware` (type `func(Handler) Handler`) closures in reverse order. Handlers implement either `Handler` (2-arg: `ServeHTTP(w, r) error`) or `MiddlewareHandler` (3-arg: `ServeHTTP(w, r, next Handler) error`). Unmatched routes pass to `next`; a `Terminal=true` route stops further evaluation. Errors bubble back; `errorHandlerChain` handles them if configured.

Notable exception: `Subroute.ServeHTTP` calls `Routes.Compile(next)` **at request time** with the outer `next` handler — not at provision time. This is deliberate so subroutes can capture the caller's continuation.

**Critical depth point:**
The decisive subtlety is the **provision-time pre-compilation of `primaryHandlerChain`**. A naive answer describes module loading and request dispatch but treats them as one unified runtime process, missing that the entire handler chain is a static structure built once at startup. The second non-obvious depth point is that routes are not "first-match-wins" strictly: all route closures are visited in order; a matched route executes, and if it is not `Terminal`, subsequent routes in the chain can also fire. The `Group` mechanism (via `routeGroupCtxKey` in `context.Context`) provides mutual-exclusion grouping without Terminal. Identifying both the pre-compilation pattern and the multi-route execution model (with Terminal/Group as the stopping mechanisms) is required for D2=3.

**Required conclusions:**
- `RegisterModule()` / `init()` pattern populates the global `modules` registry; `context.LoadModuleByID` is the lookup path at provision time
- Handler modules are provisioned via struct-tag reflection on the `caddy:` tag (namespace + inline_key), not via hand-coded switch statements
- `RouteList.Compile()` pre-builds `primaryHandlerChain` at provision time; the chain is read-only at runtime and goroutine-safe
- `MatcherSets` is OR-of-AND: `[]MatcherSet`, each `MatcherSet` is AND-logic; `RequestMatcherWithError.MatchWithError` is preferred over `RequestMatcher.Match`
- `MiddlewareHandler` interface is 3-arg (`ServeHTTP(w, r, next Handler) error`); `Handler` is 2-arg
- `wrapRoute` and `wrapMiddleware` closures chain handlers; `wrapPrimaryRoute` wraps the first route
- Routes execute in order; non-Terminal matched routes do not stop the chain; `Terminal=true` or `Group` are the stopping mechanisms
- `Subroute.ServeHTTP` compiles at request time (exception to pre-compilation pattern)
- Per-connection goroutines via Go stdlib; the compiled chain is safely used concurrently with no locking
- Response written via `http.ResponseWriter`; `ResponseWriterWrapper` / `responseRecorder` wrap it for middleware inspection/buffering

**Disallowed claims:**
- That the handler chain is built per-request for normal routes (it is pre-compiled at provision time)
- That route matching is strictly "first match wins" (non-Terminal routes allow the chain to continue)
- That `MiddlewareHandler` is the same as the standard `http.Handler` — it has a third `next Handler` argument
- That `Module.Provision` is called at request time

**Acceptable evidence by condition:**
- pviz: Source reads of `routes.go`, `server.go`, `app.go`, `context.go`, `modules.go`, `caddyhttp.go` establish all required conclusions. Bundle can provide navigation context and structural overview.
- solo: Bundle can establish declared types (`Handler`, `MiddlewareHandler`, `Middleware`, `RouteList`, `MatcherSets`, `RequestMatcher`, `RequestMatcherWithError`, `wrapRoute`, `wrapMiddleware`, `wrapPrimaryRoute`, `Subroute`, `primaryHandlerChain` is not directly in bundle but named functions are). Bundle cannot reliably establish pre-compilation vs per-request compilation, exact route execution semantics (first-only vs waterfall), or `MiddlewareHandler` 3-arg signature. D2 ceiling for solo is appropriately 1-2.

**Known representation limits:**
The PViz bundle declares function/type names but not method signatures or function bodies. The bundle cannot reveal: whether `primaryHandlerChain` is pre-compiled or per-request, the 3-arg `MiddlewareHandler` signature, the Terminal/Group stopping semantics, or the exact closure pattern in `wrapRoute`/`wrapMiddleware`.

**Expected solo ceiling:**
Solo can correctly identify all major types and functions (from bundle declarations), the general two-phase structure (startup vs runtime), the module registry pattern, and the OR-of-AND matcher structure by name. It cannot establish the pre-compilation guarantee, the route execution model (waterfall vs first-match), or method signatures. A well-executed solo may reach D1=3, D2=1-2, D3=3.

**Source authority:**
- `modules/caddyhttp/routes.go` — `wrapRoute`, `wrapMiddleware`, `RouteList.Compile`, `MatcherSets.AnyMatchWithError` — the routing core
- `modules/caddyhttp/server.go` — `Server.ServeHTTP`, `serveHTTP`, `PrepareRequest`, `wrapPrimaryRoute`, `enforcementHandler`
- `modules/caddyhttp/app.go` — `App.Provision` (chain pre-compilation), `App.Start` (listener/goroutine startup)
- `modules/caddyhttp/caddyhttp.go` — `Handler`, `MiddlewareHandler`, `Middleware`, `RequestMatcher`, `RequestMatcherWithError` interface definitions
- `context.go` — `Context.LoadModule`, `LoadModuleByID`, `loadModuleInline`
- `modules.go` — `RegisterModule`, `GetModule`, `modules` map
- `modules/caddyhttp/subroute.go` — request-time compilation exception
