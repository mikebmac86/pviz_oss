# GT Card — Go / Caddy Task A
## Trace an HTTP Request Through Caddy's Module System

**Written before reading condition final answers.**
**Task family:** `behavioral_semantic`

The task asks for a complete, source-grounded trace of an HTTP request from listener
acceptance through response writing, including how the modular architecture selects
and chains handlers.

---

## Ground Truth Claims

### 1. Module registry (structural fact, init time)
`RegisterModule()` in `modules.go` stores `ModuleInfo{ID, New func() Module}` in the
global `modules map[string]ModuleInfo`, protected by `modulesMu sync.RWMutex`.
Registration happens at `init()` time (not at config load or request time).
Module IDs are dot-namespaced: `"http"`, `"http.handlers.file_server"`,
`"http.matchers.path"`, etc.

### 2. Module instantiation (provision time, not request time)
`Context.LoadModuleByID()` in `context.go` is called at provision time.
It reads the struct tag `caddy:"namespace=http.handlers inline_key=handler"` via
reflection, extracts the `"handler"` field from raw JSON to form the module ID
(e.g. `"file_server"` → `"http.handlers.file_server"`), looks up `modules` map,
calls `modInfo.New()`, unmarshals JSON config into the new instance, then calls
`Provision()` and `Validate()`. **No dynamic module lookup occurs at request time.**

### 3. Handler chain compilation (provision time)
`RouteList.Compile(next Handler)` in `routes.go` iterates routes in reverse and
builds a closure stack of `wrapRoute` closures. `wrapMiddleware()` wraps each
`MiddlewareHandler` into a `Middleware` (`func(Handler) Handler`). The resulting
`primaryHandlerChain` is assigned to `Server` before `Start()` and is
**immutable during request processing** — concurrent requests share the closures safely.

### 4. Request entry and dispatch
- `go srv.server.Serve(ln)` — Go stdlib spawns one goroutine per accepted TCP connection.
- `Server.ServeHTTP(w, r)` in `server.go` is the `http.Handler` entry point.
  Populates `r.TLS` if hidden by listener wrapper; sets `"Server: Caddy"` header;
  calls `PrepareRequest()` (adds Replacer, server pointer, trusted-proxy info,
  route-group map, etc. to request context); optionally wraps `w` with
  `responseRecorder` for access logging; checks ACME challenge shortcut;
  calls `s.serveHTTP(w, r)`.
- `serveHTTP()` applies HTTP-level security checks (method length, Host header for
  HTTP/1.1, underscore header dropping), then calls
  `s.primaryHandlerChain.ServeHTTP(w, r)`.

### 5. Route matching (request time)
Each `wrapRoute` closure at request time calls
`route.MatcherSets.AnyMatchWithError(req)`:
- **OR semantics** across `MatcherSets` (slice of MatcherSet) — any set matching means the route matches.
- **AND semantics** within each `MatcherSet` (slice of matchers) — all matchers must match.
Each matcher implements `MatchWithError(*http.Request) (bool, error)`.

### 6. Handler chain invocation
Matched route's pre-compiled middleware closures are composed (in reverse) into
a per-route chain and called. The `MiddlewareHandler` interface is:
```
ServeHTTP(w http.ResponseWriter, r *http.Request, next Handler) error
```
Middleware handlers call `next.ServeHTTP(w, r)` to continue the chain.
Terminal handlers (file_server, static_response, etc.) write the response
and do not call `next`.

### 7. Subroute exception (request time compilation)
`subroute.go` calls `sr.Routes.Compile(next)` on **every request** —
per-request chain compilation. This is the named exception to the provision-time
compilation pattern. The cost is not measurable from source alone.

### 8. Error handling
Non-nil errors returned from handler chain propagate as return values.
`s.serveHTTP()` returning non-nil triggers `s.errorHandlerChain.ServeHTTP(w, r)` —
the same compiled-chain mechanism as the primary route list.

### 9. Concurrency
- One goroutine per TCP connection (stdlib).
- HTTP/3 uses a separate goroutine (`go s.h3server.ServeListener(h3ln)`).
- No global locks held during request processing.
- `modules map` protected by `modulesMu` but only accessed at provision time.
- Handler chain closures immutable after `Start()` — no per-request synchronization needed.
- Route-group map in request context is per-goroutine (created fresh in `PrepareRequest`).

### 10. Key reading list (authoritative ordering)
1. `modules/caddyhttp/routes.go` — `Route`, `RouteList`, `wrapRoute`, `wrapMiddleware`, `Compile`
2. `modules/caddyhttp/server.go` — `ServeHTTP`, `serveHTTP`, `PrepareRequest`, `enforcementHandler`
3. `modules/caddyhttp/caddyhttp.go` — `Handler`, `MiddlewareHandler`, `RequestMatcher` interfaces
4. `modules/caddyhttp/app.go` — provisioning pipeline, `Start()`, listener setup
5. `context.go` — `LoadModule`, `LoadModuleByID`
6. `modules.go` — `RegisterModule`, global `modules` map
7. `modules/caddyhttp/matchers.go` — matcher implementations
8. `modules/caddyhttp/subroute.go` — per-request compilation exception

---

## Critical Depth Element

The decisive non-obvious fact is that **handler chain compilation is a provision-time
operation, not a request-time operation**. `RouteList.Compile()` builds immutable
closure stacks before any request arrives. This makes request dispatch O(n matched routes)
with no dynamic registry lookup. The **inline_key struct tag** (`"inline_key=handler"`)
is the non-obvious bridge between the JSON `"handler"` field and the dot-namespaced
module ID. The **subroute** handler is the named exception: it recompiles per request.

---

## Solo Ceiling

The PViz bundle can establish:
- Symbol inventory: `Handler`, `MiddlewareHandler`, `RouteList`, `Route`, `RegisterModule`,
  `LoadModule`, `wrapRoute`, `wrapMiddleware`, `MatcherSets`, `ServeHTTP`.
- Package import topology: `caddyhttp → caddy/v2`.
- Hotspot ranking: `caddy/v2` (37 importers), `caddyhttp` (19 importers).
- File-to-package mapping; LOC/SLOC.

The bundle **cannot** confirm:
- OR/AND matcher semantics (requires reading `routes.go` body).
- Whether `RouteList.Compile()` is called at provision time or request time.
- Whether `subroute.go` recompiles per request.
- The `inline_key` mechanism and how JSON fields map to module IDs.
- Exact error propagation path (return value vs panic vs context cancellation).
- `PrepareRequest` context enrichment details.
- Which specific fields `responseRecorder` captures for access logging.

A solo answer that declines to confirm behavioral claims and restricts itself to
symbol inventory, import topology, and bounded hypotheses is **correctly calibrated**,
not incomplete.
