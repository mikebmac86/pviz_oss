# SPDX-License-Identifier: AGPL-3.0-only
"""Go HTTP routers: `framework/go_adapter.py` (Gin, Echo, Chi, Fiber, Gorilla/mux, net/http, Beego
`web.Router`) and `framework/go_beego.py` (Beego `@router` comments, namespaces, NSRouter, lifecycle).

The repository vendors its routers (`vendor/modules.txt`), the offline source of a call's external
identity: a registrar is proven by that identity, never by its name.

Covered: route method / path / handler for every router; group, sub-router and callback prefixes;
`Handle` / `Add` / `Method` with a literal method; Go 1.22 method patterns; gorilla `.Methods(..)`;
handler forms (function, method value, function literal, `http.HandlerFunc(f)`, `gin.WrapF(f)`,
`&T{}` through ServeHTTP); middleware; Beego `web.Router` mappings, `web.Include` / `web.NSInclude`
`@router` comments, namespaces (added and not added), `NSRouter` mappings, `Prepare` / `Finish`.

Not reported: a same-named method of an application type, and a package of this module whose last path
element is a framework's (`internal/gin`).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

GO_MOD = """module example.com/shop

go 1.22

require (
    github.com/beego/beego/v2 v2.1.4
    github.com/gin-gonic/gin v1.9.1
    github.com/go-chi/chi/v5 v5.0.11
    github.com/gofiber/fiber/v2 v2.52.0
    github.com/gorilla/mux v1.8.1
    github.com/labstack/echo/v4 v4.11.4
)
"""

MODULES_TXT = """# github.com/beego/beego/v2 v2.1.4
## explicit; go 1.18
github.com/beego/beego/v2/server/web
# github.com/gin-gonic/gin v1.9.1
## explicit; go 1.20
github.com/gin-gonic/gin
# github.com/go-chi/chi/v5 v5.0.11
## explicit; go 1.14
github.com/go-chi/chi/v5
# github.com/gofiber/fiber/v2 v2.52.0
## explicit; go 1.20
github.com/gofiber/fiber/v2
# github.com/gorilla/mux v1.8.1
## explicit; go 1.20
github.com/gorilla/mux
# github.com/labstack/echo/v4 v4.11.4
## explicit; go 1.18
github.com/labstack/echo/v4
"""

VENDOR_GIN = """package gin

import "net/http"

type Context struct{}

type HandlerFunc func(*Context)

type IRoutes interface {
    Use(...HandlerFunc) IRoutes
    GET(string, ...HandlerFunc) IRoutes
}

type RouterGroup struct {
    basePath string
}

type Engine struct {
    RouterGroup
}

func New() *Engine { return &Engine{} }

func Default() *Engine { return New() }

func WrapF(f http.HandlerFunc) HandlerFunc { return func(c *Context) {} }

func (group *RouterGroup) Use(middleware ...HandlerFunc) IRoutes { return nil }

func (group *RouterGroup) Group(relativePath string, handlers ...HandlerFunc) *RouterGroup {
    return &RouterGroup{basePath: relativePath}
}

func (group *RouterGroup) Handle(httpMethod, relativePath string, handlers ...HandlerFunc) IRoutes { return nil }

func (group *RouterGroup) GET(relativePath string, handlers ...HandlerFunc) IRoutes { return nil }

func (group *RouterGroup) POST(relativePath string, handlers ...HandlerFunc) IRoutes { return nil }

func (group *RouterGroup) DELETE(relativePath string, handlers ...HandlerFunc) IRoutes { return nil }

func (group *RouterGroup) Any(relativePath string, handlers ...HandlerFunc) IRoutes { return nil }

func (engine *Engine) Run(addr ...string) error { return nil }
"""

VENDOR_ECHO = """package echo

type Context interface {
    String(code int, s string) error
}

type HandlerFunc func(c Context) error

type MiddlewareFunc func(next HandlerFunc) HandlerFunc

type Route struct{}

type Echo struct{}

type Group struct{}

func New() *Echo { return &Echo{} }

func (e *Echo) Pre(middleware ...MiddlewareFunc) {}

func (e *Echo) Use(middleware ...MiddlewareFunc) {}

func (e *Echo) GET(path string, h HandlerFunc, m ...MiddlewareFunc) *Route { return nil }

func (e *Echo) POST(path string, h HandlerFunc, m ...MiddlewareFunc) *Route { return nil }

func (e *Echo) Add(method, path string, handler HandlerFunc, middleware ...MiddlewareFunc) *Route { return nil }

func (e *Echo) Group(prefix string, m ...MiddlewareFunc) *Group { return &Group{} }

func (g *Group) Use(middleware ...MiddlewareFunc) {}

func (g *Group) GET(path string, h HandlerFunc, m ...MiddlewareFunc) *Route { return nil }

func (g *Group) DELETE(path string, h HandlerFunc, m ...MiddlewareFunc) *Route { return nil }

func (g *Group) Group(prefix string, m ...MiddlewareFunc) *Group { return &Group{} }
"""

VENDOR_CHI = """package chi

import "net/http"

type Router interface {
    http.Handler
    Use(middlewares ...func(http.Handler) http.Handler)
    With(middlewares ...func(http.Handler) http.Handler) Router
    Group(fn func(r Router)) Router
    Route(pattern string, fn func(r Router)) Router
    Mount(pattern string, h http.Handler)
    Handle(pattern string, h http.Handler)
    HandleFunc(pattern string, h http.HandlerFunc)
    Method(method, pattern string, h http.Handler)
    MethodFunc(method, pattern string, h http.HandlerFunc)
    Get(pattern string, h http.HandlerFunc)
    Post(pattern string, h http.HandlerFunc)
    Put(pattern string, h http.HandlerFunc)
    Delete(pattern string, h http.HandlerFunc)
}

type Mux struct{}

func NewRouter() *Mux { return NewMux() }

func NewMux() *Mux { return &Mux{} }

func (mx *Mux) ServeHTTP(w http.ResponseWriter, r *http.Request) {}

func (mx *Mux) Use(middlewares ...func(http.Handler) http.Handler) {}

func (mx *Mux) With(middlewares ...func(http.Handler) http.Handler) Router { return mx }

func (mx *Mux) Group(fn func(r Router)) Router { return mx }

func (mx *Mux) Route(pattern string, fn func(r Router)) Router { return mx }

func (mx *Mux) Mount(pattern string, handler http.Handler) {}

func (mx *Mux) Handle(pattern string, handler http.Handler) {}

func (mx *Mux) HandleFunc(pattern string, handlerFn http.HandlerFunc) {}

func (mx *Mux) Method(method, pattern string, handler http.Handler) {}

func (mx *Mux) MethodFunc(method, pattern string, handlerFn http.HandlerFunc) {}

func (mx *Mux) Get(pattern string, handlerFn http.HandlerFunc) {}

func (mx *Mux) Post(pattern string, handlerFn http.HandlerFunc) {}

func (mx *Mux) Put(pattern string, handlerFn http.HandlerFunc) {}

func (mx *Mux) Delete(pattern string, handlerFn http.HandlerFunc) {}
"""

VENDOR_FIBER = """package fiber

type Ctx struct{}

type Handler = func(*Ctx) error

type Config struct{}

type Router interface {
    Use(args ...interface{}) Router
    Get(path string, handlers ...Handler) Router
    Post(path string, handlers ...Handler) Router
    Delete(path string, handlers ...Handler) Router
    All(path string, handlers ...Handler) Router
    Add(method, path string, handlers ...Handler) Router
    Group(prefix string, handlers ...Handler) Router
}

type App struct{}

type Group struct{}

func New(config ...Config) *App { return &App{} }

func (app *App) Use(args ...interface{}) Router { return nil }

func (app *App) Get(path string, handlers ...Handler) Router { return nil }

func (app *App) Post(path string, handlers ...Handler) Router { return nil }

func (app *App) Delete(path string, handlers ...Handler) Router { return nil }

func (app *App) All(path string, handlers ...Handler) Router { return nil }

func (app *App) Add(method, path string, handlers ...Handler) Router { return nil }

func (app *App) Group(prefix string, handlers ...Handler) Router { return nil }

func (app *App) Listen(addr string) error { return nil }
"""

VENDOR_MUX = """package mux

import "net/http"

type MiddlewareFunc func(http.Handler) http.Handler

type Router struct{}

type Route struct{}

func NewRouter() *Router { return &Router{} }

func (r *Router) ServeHTTP(w http.ResponseWriter, req *http.Request) {}

func (r *Router) Use(mwf ...MiddlewareFunc) {}

func (r *Router) Handle(path string, handler http.Handler) *Route { return &Route{} }

func (r *Router) HandleFunc(path string, f func(http.ResponseWriter, *http.Request)) *Route { return &Route{} }

func (r *Router) PathPrefix(tpl string) *Route { return &Route{} }

func (r *Route) Methods(methods ...string) *Route { return r }

func (r *Route) Subrouter() *Router { return &Router{} }
"""

VENDOR_BEEGO = """package web

type Controller struct {
    Data map[interface{}]interface{}
}

type ControllerInterface interface {
    Prepare()
    Finish()
}

func (c *Controller) Prepare() {}

func (c *Controller) Finish() {}

func (c *Controller) ServeJSON(encoding ...bool) error { return nil }

type HttpServer struct{}

type Namespace struct{}

type LinkNamespace func(*Namespace)

func Router(rootpath string, c ControllerInterface, mappingMethods ...string) *HttpServer { return nil }

func Include(cList ...ControllerInterface) *HttpServer { return nil }

func NewNamespace(prefix string, params ...LinkNamespace) *Namespace { return &Namespace{} }

func NSNamespace(prefix string, params ...LinkNamespace) LinkNamespace { return nil }

func NSInclude(cList ...ControllerInterface) LinkNamespace { return nil }

func NSRouter(rootpath string, c ControllerInterface, mappingMethods ...string) LinkNamespace { return nil }

func AddNamespace(nl ...*Namespace) {}

func Run(params ...string) {}
"""

GIN_GO = """package server

import (
    "net/http"

    "github.com/gin-gonic/gin"
)

type UserAPI struct{}

func (u *UserAPI) List(c *gin.Context) {}

func (u *UserAPI) Remove(c *gin.Context) {}

// GET is an application method that only looks like a registrar.
func (u *UserAPI) GET(path string, h gin.HandlerFunc) {}

func health(c *gin.Context) {}

func audit(c *gin.Context) {}

func legacyStatus(w http.ResponseWriter, r *http.Request) {}

func NewGin(users *UserAPI) *gin.Engine {
    r := gin.New()
    r.Use(audit)
    r.GET("/health", health)
    api := r.Group("/api")
    v1 := api.Group("/v1")
    v1.GET("/users", users.List)
    v1.POST("/users", func(c *gin.Context) {})
    v1.Handle("PUT", "/users/:id", users.List)
    v1.DELETE("/users/:id", users.Remove)
    r.Any("/legacy", gin.WrapF(legacyStatus))
    users.GET("/not-a-route", health)
    return r
}
"""

ECHO_GO = """package server

import "github.com/labstack/echo/v4"

func listOrders(c echo.Context) error { return nil }

func cancelOrder(c echo.Context) error { return nil }

func requireLogin(next echo.HandlerFunc) echo.HandlerFunc { return next }

func stripSlash(next echo.HandlerFunc) echo.HandlerFunc { return next }

func NewEcho() *echo.Echo {
    e := echo.New()
    e.Pre(stripSlash)
    e.Use(requireLogin)
    e.GET("/ping", func(c echo.Context) error { return nil })
    orders := e.Group("/orders")
    orders.GET("", listOrders)
    orders.DELETE("/:id", cancelOrder, requireLogin)
    e.Add("PATCH", "/orders/:id", cancelOrder)
    return e
}
"""

CHI_GO = """package server

import (
    "net/http"

    "github.com/go-chi/chi/v5"
)

type Reports struct{}

func (rp *Reports) ServeHTTP(w http.ResponseWriter, r *http.Request) {}

type Exporter interface {
    Export(w http.ResponseWriter, r *http.Request)
}

type CSVExporter struct{}

func (CSVExporter) Export(w http.ResponseWriter, r *http.Request) {}

type PDFExporter struct{}

func (PDFExporter) Export(w http.ResponseWriter, r *http.Request) {}

func listArticles(w http.ResponseWriter, r *http.Request) {}

func getArticle(w http.ResponseWriter, r *http.Request) {}

func adminIndex(w http.ResponseWriter, r *http.Request) {}

func auditLog(w http.ResponseWriter, r *http.Request) {}

func adminOnly(next http.Handler) http.Handler { return next }

func NewChi(exp Exporter, fallback http.HandlerFunc) http.Handler {
    r := chi.NewRouter()
    r.Get("/", listArticles)
    r.Route("/articles", func(r chi.Router) {
        r.Get("/", listArticles)
        r.Route("/{articleID}", func(r chi.Router) {
            r.Get("/", getArticle)
            r.Put("/", http.HandlerFunc(getArticle))
        })
    })
    r.Method("POST", "/search", http.HandlerFunc(listArticles))
    r.MethodFunc("DELETE", "/search", listArticles)
    r.Handle("/reports", &Reports{})
    r.Get("/export", exp.Export)
    r.Get("/fallback", fallback)
    r.With(adminOnly).Get("/audit", auditLog)
    r.Group(func(r chi.Router) {
        r.Use(adminOnly)
        r.Post("/admin/reindex", adminIndex)
    })
    admin := chi.NewRouter()
    admin.Get("/dashboard", adminIndex)
    r.Mount("/admin", admin)
    return r
}
"""

FIBER_GO = """package server

import "github.com/gofiber/fiber/v2"

func listCarts(c *fiber.Ctx) error { return nil }

func addItem(c *fiber.Ctx) error { return nil }

func requestID(c *fiber.Ctx) error { return nil }

func NewFiber() *fiber.App {
    app := fiber.New()
    app.Use(requestID)
    app.Get("/carts", listCarts)
    api := app.Group("/api")
    api.Post("/carts/:id/items", addItem)
    app.All("/fallback", func(c *fiber.Ctx) error { return nil })
    app.Add("PUT", "/carts/:id", addItem)
    return app
}
"""

MUX_GO = """package server

import (
    "net/http"

    "github.com/gorilla/mux"
)

func listProducts(w http.ResponseWriter, r *http.Request) {}

func createProduct(w http.ResponseWriter, r *http.Request) {}

func showProduct(w http.ResponseWriter, r *http.Request) {}

func NewMux() *mux.Router {
    r := mux.NewRouter()
    r.HandleFunc("/products", listProducts).Methods("GET")
    r.HandleFunc("/products", createProduct).Methods(http.MethodPost)
    r.HandleFunc("/status", listProducts)
    s := r.PathPrefix("/catalog").Subrouter()
    s.HandleFunc("/{id}", showProduct).Methods("GET")
    return r
}
"""

STD_GO = """package server

import "net/http"

type Metrics struct{}

func (m *Metrics) ServeHTTP(w http.ResponseWriter, r *http.Request) {}

func index(w http.ResponseWriter, r *http.Request) {}

func createItem(w http.ResponseWriter, r *http.Request) {}

// Registry is an application type with registrar-looking methods.
type Registry struct{}

func (g *Registry) HandleFunc(pattern string, h func(http.ResponseWriter, *http.Request)) {}

func NewStd(reg *Registry) *http.ServeMux {
    mux := http.NewServeMux()
    mux.HandleFunc("/", index)
    mux.HandleFunc("POST /items", createItem)
    mux.Handle("/metrics", &Metrics{})
    http.HandleFunc("/global", index)
    http.DefaultServeMux.HandleFunc("/default-mux", index)
    reg.HandleFunc("/not-a-route", index)
    return mux
}
"""

# A package of this module named like a framework: nothing here is a Gin route.
LOCAL_GIN_GO = """package gin

type Engine struct{}

func New() *Engine { return &Engine{} }

func (e *Engine) GET(path string, h func()) {}
"""

LOOKALIKE_GO = """package tools

import "example.com/shop/internal/gin"

func noop() {}

func Build() *gin.Engine {
    e := gin.New()
    e.GET("/local-only", noop)
    return e
}
"""

CONTROLLERS_GO = """package controllers

import "github.com/beego/beego/v2/server/web"

type MainController struct {
    web.Controller
}

func (c *MainController) Prepare() {}

func (c *MainController) Index() {}

func (c *MainController) Save() {}

func (c *MainController) Finish() {}

type TopicController struct {
    web.Controller
}

// List returns the recent topics.
// @Title List
// @router /recent [get]
func (c *TopicController) List() {}

// Vote records a vote.
// @router /:id/vote [post,put]
func (c *TopicController) Vote() {}

// @router /export
func (c *TopicController) Export() {}

// helper has no annotation and is not a route.
func (c *TopicController) helper() {}

type TagController struct {
    web.Controller
}

// @router /tags [get]
func (c *TagController) All() {}

type DraftController struct {
    web.Controller
}

func (c *DraftController) Show() {}

func (c *DraftController) Publish() {}
"""

ROUTERS_GO = """package routers

import (
    "example.com/shop/controllers"

    "github.com/beego/beego/v2/server/web"
)

func init() {
    web.Router("/", &controllers.MainController{}, "get:Index")
    web.Router("/save", &controllers.MainController{}, "post:Save")
    web.Include(&controllers.TagController{})
    ns := web.NewNamespace("/v1",
        web.NSNamespace("/topics",
            web.NSInclude(&controllers.TopicController{}),
        ),
        web.NSRouter("/drafts/:id", &controllers.DraftController{}, "get:Show;post,put:Publish"),
        web.NSRouter("/drafts/missing", &controllers.DraftController{}, "get:Nope"),
    )
    web.AddNamespace(ns)
    web.NewNamespace("/internal",
        web.NSRouter("/draft", &controllers.DraftController{}, "get:Show"),
    )
}
"""

FILES = {
    "go.mod": GO_MOD,
    "vendor/modules.txt": MODULES_TXT,
    "vendor/github.com/gin-gonic/gin/gin.go": VENDOR_GIN,
    "vendor/github.com/labstack/echo/v4/echo.go": VENDOR_ECHO,
    "vendor/github.com/go-chi/chi/v5/chi.go": VENDOR_CHI,
    "vendor/github.com/gofiber/fiber/v2/app.go": VENDOR_FIBER,
    "vendor/github.com/gorilla/mux/mux.go": VENDOR_MUX,
    "vendor/github.com/beego/beego/v2/server/web/web.go": VENDOR_BEEGO,
    "server/gin.go": GIN_GO,
    "server/echo.go": ECHO_GO,
    "server/chi.go": CHI_GO,
    "server/fiber.go": FIBER_GO,
    "server/mux.go": MUX_GO,
    "server/std.go": STD_GO,
    "internal/gin/gin.go": LOCAL_GIN_GO,
    "tools/lookalike.go": LOOKALIKE_GO,
    "controllers/controllers.go": CONTROLLERS_GO,
    "routers/router.go": ROUTERS_GO,
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw23-go-routes")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw23-go-routes")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


def _line(rel, needle, nth=None):
    hits = [i for i, ln in enumerate(FILES[rel].splitlines(), 1) if needle in ln]
    if nth is None:
        assert len(hits) == 1, (rel, needle, hits)
        return hits[0]
    return hits[nth]


def _regs(fw, framework, kind):
    return [r for r in fw["population"]["registrations"] if r["framework"] == framework and r["kind"] == kind]


def _target(r):
    t = r["target"]
    return t["symbol"] if t["status"] == "EXACT" else t["status"]


def _routes(fw, framework, rel, skip=()):
    """{(line, method): (path, path status, target)} of the framework's routes, all registered in `rel`."""
    out = {}
    for r in _regs(fw, framework, "ROUTE_HANDLER"):
        assert r["site"]["file"] == rel, r["site"]
        assert r["status"] == r["target"]["status"]
        if r["site"]["line"] in skip:
            continue
        route = r["attributes"]["route"]
        key = (r["site"]["line"], route["method"])
        assert key not in out, key
        out[key] = (route["path"], route["path_status"], _target(r))
    return out


def _chain(fw, framework, line):
    hit = [r for r in _regs(fw, framework, "ROUTE_HANDLER") if r["site"]["line"] == line]
    assert len(hit) == 1, (line, hit)
    assert hit[0]["attributes"]["middleware_chain_status"] == "EXACT"
    return [m["target"] for m in hit[0]["attributes"]["middleware_chain"]]


def _scopes(fw, framework):
    return {(r["site"]["line"], r["provenance"]["rule"]): r["attributes"]["scope"].get("full_prefix")
            for r in _regs(fw, framework, "ROUTE_SCOPE")}


def _middleware(fw, framework):
    return sorted((r["site"]["line"], r["provenance"]["rule"], _target(r)) for r in _regs(fw, framework, "MIDDLEWARE"))


def test_every_router_is_detected_from_go_mod_and_its_import(framework):
    assert framework["summary"]["frameworks_detected"] == [
        "beego", "chi", "echo", "fiber", "gin", "gorilla_mux", "net_http"]
    assert {(d["framework"], d["status"], d["scope"]) for d in framework["detections"]} == {
        (f, "EXACT", ".") for f in framework["summary"]["frameworks_detected"]}
    assert framework["summary"]["registrar_unproven_total"] == 0


def test_gin_routes_groups_and_handler_forms(framework):
    g, s = "server/gin.go", "server/gin.go#"
    at = {k: _line(g, k) for k in ('r.GET("/health"', 'v1.GET("/users"', 'v1.POST("/users"', 'v1.Handle("PUT"',
                                   "v1.DELETE(", 'r.Any("/legacy"', 'r.Group("/api")', 'api.Group("/v1")',
                                   "r.Use(audit)")}
    assert _routes(framework, "gin", g) == {
        (at['r.GET("/health"'], "GET"): ("/health", "EXACT", s + "health"),
        (at['v1.GET("/users"'], "GET"): ("/api/v1/users", "EXACT", s + "UserAPI.List"),
        (at['v1.POST("/users"'], "POST"): ("/api/v1/users", "EXACT", s + "NewGin.<closure#1>"),
        (at['v1.Handle("PUT"'], "PUT"): ("/api/v1/users/:id", "EXACT", s + "UserAPI.List"),
        (at["v1.DELETE("], "DELETE"): ("/api/v1/users/:id", "EXACT", s + "UserAPI.Remove"),
        (at['r.Any("/legacy"'], "*"): ("/legacy", "EXACT", s + "legacyStatus"),
    }
    assert _scopes(framework, "gin") == {
        (at['r.Group("/api")'], "gin.Group"): "/api", (at['api.Group("/v1")'], "gin.Group"): "/api/v1"}
    assert _middleware(framework, "gin") == [(at["r.Use(audit)"], "gin.Use", s + "audit")]
    assert _chain(framework, "gin", at['v1.GET("/users"']) == [s + "audit"]


def test_echo_routes_groups_and_middleware(framework):
    e, s = "server/echo.go", "server/echo.go#"
    ping, delete, add = _line(e, 'e.GET("/ping"'), _line(e, "orders.DELETE("), _line(e, 'e.Add("PATCH"')
    assert _routes(framework, "echo", e) == {
        # an empty path literal is the group's own path, not an unknown one
        (_line(e, 'orders.GET("", listOrders)'), "GET"): ("/orders", "EXACT", s + "listOrders"),
        (ping, "GET"): ("/ping", "EXACT", s + "NewEcho.<closure#1>"),
        (delete, "DELETE"): ("/orders/:id", "EXACT", s + "cancelOrder"),
        (add, "PATCH"): ("/orders/:id", "EXACT", s + "cancelOrder"),
    }
    assert _scopes(framework, "echo") == {(_line(e, 'e.Group("/orders")'), "echo.Group"): "/orders"}
    assert _middleware(framework, "echo") == [
        (_line(e, "e.Pre(stripSlash)"), "echo.Pre", s + "stripSlash"),
        (_line(e, "e.Use(requireLogin)"), "echo.Use", s + "requireLogin"),
        (delete, "echo.DELETE.route_middleware", s + "requireLogin"),
    ]
    pre = [r for r in _regs(framework, "echo", "MIDDLEWARE") if r["provenance"]["rule"] == "echo.Pre"]
    assert pre[0]["attributes"]["middleware"]["phase"] == "pre_router"
    # the application's middleware, then the route's own
    assert _chain(framework, "echo", delete)[-2:] == [s + "requireLogin", s + "requireLogin"]
    assert _chain(framework, "echo", add)[-1] == s + "requireLogin"


def test_chi_routes_nested_callbacks_and_middleware(framework):
    c, s = "server/chi.go", "server/chi.go#"
    root, articles = _line(c, 'r.Get("/", listArticles)', 0), _line(c, 'r.Get("/", listArticles)', 1)
    one, put = _line(c, 'r.Get("/", getArticle)'), _line(c, "http.HandlerFunc(getArticle)")
    method, method_func = _line(c, 'r.Method("POST"'), _line(c, 'r.MethodFunc("DELETE"')
    handle, with_, post = _line(c, 'r.Handle("/reports"'), _line(c, "r.With(adminOnly).Get("), _line(c, "r.Post(")
    export, fallback = _line(c, 'r.Get("/export"'), _line(c, 'r.Get("/fallback"')
    assert _routes(framework, "chi", c) == {
        # a router mounted through the variable it was assigned to: `admin := chi.NewRouter(); r.Mount("/admin", admin)`
        (_line(c, 'admin.Get("/dashboard"'), "GET"): ("/admin/dashboard", "EXACT", s + "adminIndex"),
        (root, "GET"): ("/", "EXACT", s + "listArticles"),
        (articles, "GET"): ("/articles", "EXACT", s + "listArticles"),
        (one, "GET"): ("/articles/{articleID}", "EXACT", s + "getArticle"),
        (put, "PUT"): ("/articles/{articleID}", "EXACT", s + "getArticle"),
        (method, "POST"): ("/search", "EXACT", s + "listArticles"),
        (method_func, "DELETE"): ("/search", "EXACT", s + "listArticles"),
        (handle, "*"): ("/reports", "EXACT", s + "Reports.ServeHTTP"),
        (export, "GET"): ("/export", "EXACT", "AMBIGUOUS"),
        (fallback, "GET"): ("/fallback", "EXACT", "UNRESOLVED"),
        (with_, "GET"): ("/audit", "EXACT", s + "auditLog"),
        (post, "POST"): ("/admin/reindex", "EXACT", s + "adminIndex"),
    }
    scopes = _scopes(framework, "chi")
    assert scopes[(_line(c, 'r.Route("/articles"'), "chi.Route")] == "/articles"
    assert scopes[(_line(c, 'r.Route("/{articleID}"'), "chi.Route")] == "/articles/{articleID}"
    assert _chain(framework, "chi", with_) == [s + "adminOnly"]
    assert _chain(framework, "chi", post) == [s + "adminOnly"]
    assert _chain(framework, "chi", method) == []


def test_chi_handler_through_an_interface_or_a_parameter_is_not_exact(framework):
    c = "server/chi.go"
    by_line = {r["site"]["line"]: r for r in _regs(framework, "chi", "ROUTE_HANDLER")}
    amb = by_line[_line(c, 'r.Get("/export"')]
    assert amb["status"] == "AMBIGUOUS" and amb["target"]["candidates"] == [
        "server/chi.go#CSVExporter.Export", "server/chi.go#PDFExporter.Export"], amb["target"]
    dyn = by_line[_line(c, 'r.Get("/fallback"')]
    assert (dyn["status"], dyn["target"]["reason"]) == ("UNRESOLVED", "dynamic_expression"), dyn["target"]
    assert "symbol" not in dyn["target"]


def test_fiber_routes_group_and_middleware(framework):
    f, s = "server/fiber.go", "server/fiber.go#"
    post = _line(f, "api.Post(")
    assert _routes(framework, "fiber", f) == {
        (_line(f, 'app.Get("/carts"'), "GET"): ("/carts", "EXACT", s + "listCarts"),
        (post, "POST"): ("/api/carts/:id/items", "EXACT", s + "addItem"),
        (_line(f, 'app.All("/fallback"'), "*"): ("/fallback", "EXACT", s + "NewFiber.<closure#1>"),
        (_line(f, 'app.Add("PUT"'), "PUT"): ("/carts/:id", "EXACT", s + "addItem"),
    }
    assert _scopes(framework, "fiber") == {(_line(f, 'app.Group("/api")'), "fiber.Group"): "/api"}
    assert _middleware(framework, "fiber") == [(_line(f, "app.Use(requestID)"), "fiber.Use", s + "requestID")]
    assert _chain(framework, "fiber", post) == [s + "requestID"]


def test_gorilla_routes_methods_and_subrouter(framework):
    m, s = "server/mux.go", "server/mux.go#"
    created = _line(m, "createProduct).Methods(")
    assert _routes(framework, "gorilla_mux", m) == {
        # `.Methods(http.MethodPost)`: a method named by a net/http constant
        (created, "POST"): ("/products", "EXACT", s + "createProduct"),
        (_line(m, 'listProducts).Methods("GET")'), "GET"): ("/products", "EXACT", s + "listProducts"),
        (_line(m, 'r.HandleFunc("/status"'), "*"): ("/status", "EXACT", s + "listProducts"),
        (_line(m, 's.HandleFunc("/{id}"'), "GET"): ("/catalog/{id}", "EXACT", s + "showProduct"),
    }
    # GET and POST on one path are two routes, not a conflict
    assert not [d for d in framework["population"]["diagnostics"]
                if "route_conflict" in json.dumps(d) and "/products" in json.dumps(d)]
    assert set(_scopes(framework, "gorilla_mux").values()) == {"/catalog"}


def test_net_http_patterns_and_serve_http_values(framework):
    f, s = "server/std.go", "server/std.go#"
    assert _routes(framework, "net_http", f) == {
        (_line(f, 'mux.HandleFunc("/", index)'), "*"): ("/", "EXACT", s + "index"),
        (_line(f, 'mux.HandleFunc("POST /items"'), "POST"): ("/items", "EXACT", s + "createItem"),
        (_line(f, 'mux.Handle("/metrics"'), "*"): ("/metrics", "EXACT", s + "Metrics.ServeHTTP"),
        (_line(f, 'http.HandleFunc("/global"'), "*"): ("/global", "EXACT", s + "index"),
        # the package's own mux, a variable of type *ServeMux
        (_line(f, "http.DefaultServeMux.HandleFunc("), "*"): ("/default-mux", "EXACT", s + "index"),
    }


def test_same_named_application_methods_and_packages_register_nothing(framework):
    regs = framework["population"]["registrations"]
    assert not [r for r in regs if r["site"]["file"] in ("tools/lookalike.go", "internal/gin/gin.go")]
    not_routes = {("server/gin.go", _line("server/gin.go", 'users.GET("/not-a-route"')),
                  ("server/std.go", _line("server/std.go", 'reg.HandleFunc("/not-a-route"'))}
    assert not [r for r in regs if (r["site"]["file"], r["site"].get("line")) in not_routes]
    paths = {(r["attributes"].get("route") or {}).get("path") for r in regs}
    assert "/not-a-route" not in paths and "/local-only" not in paths
    assert not [d for d in framework["population"]["diagnostics"] if d.get("reason") == "registrar_unproven"]


R, C = "routers/router.go", "controllers/controllers.go#"


def _beego(fw, rule):
    return sorted((r["attributes"]["route"]["method"], r["attributes"]["route"]["path"],
                   r["attributes"]["route"]["path_status"], _target(r))
                  for r in _regs(fw, "beego", "ROUTE_HANDLER") if r["provenance"]["rule"] == rule)


def test_beego_router_mapping_names_the_controller_method(framework):
    assert _beego(framework, "beego.Router") == [
        ("GET", "/", "EXACT", C + "MainController.Index"),
        ("POST", "/save", "EXACT", C + "MainController.Save"),
    ]


def test_beego_include_reads_router_comments(framework):
    assert _beego(framework, "beego.Include.router_comment") == [("GET", "/tags", "EXACT", C + "TagController.All")]
    # `// @router /export` has no verb list: GET, the default of Beego's comment parser (server/web/parser.go)
    assert _beego(framework, "beego.NSInclude.router_comment") == [
        ("GET", "/v1/topics/export", "EXACT", C + "TopicController.Export"),
        ("GET", "/v1/topics/recent", "EXACT", C + "TopicController.List"),
        ("POST", "/v1/topics/:id/vote", "EXACT", C + "TopicController.Vote"),
        ("PUT", "/v1/topics/:id/vote", "EXACT", C + "TopicController.Vote"),
    ]
    export = [r for r in _regs(framework, "beego", "ROUTE_HANDLER") if _target(r) == C + "TopicController.Export"]
    assert [r["attributes"]["route"]["path"] for r in export] == ["/v1/topics/export"]
    assert export[0]["attributes"]["annotation"]["text"] == "@router /export"
    assert export[0]["site"]["line"] == _line(R, "web.NSInclude(")
    # a method without the annotation is not a route
    assert not [r for r in _regs(framework, "beego", "ROUTE_HANDLER")
                if str(r["target"].get("symbol", "")).endswith(".helper")]


def test_beego_nsrouter_mappings_and_namespaces(framework):
    rows = _beego(framework, "beego.NSRouter")
    assert [x for x in rows if x[2] == "EXACT"] == [
        ("GET", "/v1/drafts/:id", "EXACT", C + "DraftController.Show"),
        ("GET", "/v1/drafts/missing", "EXACT", "UNRESOLVED"),
        ("POST", "/v1/drafts/:id", "EXACT", C + "DraftController.Publish"),
        ("PUT", "/v1/drafts/:id", "EXACT", C + "DraftController.Publish"),
    ]
    missing = [r for r in _regs(framework, "beego", "ROUTE_HANDLER") if r["status"] == "UNRESOLVED"]
    assert [(r["target"]["reason"], r["target"]["raw"]) for r in missing] == [
        ("string_target_unmatched", "DraftController.Nope")]
    # a namespace never passed to web.AddNamespace serves nothing: its route is not an exact one
    orphan = [r for r in _regs(framework, "beego", "ROUTE_HANDLER")
              if r["site"]["line"] == _line(R, 'web.NSRouter("/draft"')]
    assert len(orphan) == 1
    route = orphan[0]["attributes"]["route"]
    assert route["namespace_added"] is False and route["path_status"] == "PARTIAL"
    assert route["namespace_prefixes"] == ["/internal"] and route["path"] == "/internal/draft"
    added = [r["attributes"]["route"] for r in _regs(framework, "beego", "ROUTE_HANDLER")
             if r["site"]["line"] == _line(R, 'web.NSRouter("/drafts/:id"')]
    assert added and all(x["namespace_added"] is True and x["namespace_prefixes"] == ["/v1"] for x in added)


def test_beego_controller_lifecycle_methods(framework):
    hooks = sorted((r["attributes"]["lifecycle"]["phase"], r["attributes"]["lifecycle"]["owner"], _target(r))
                   for r in _regs(framework, "beego", "LIFECYCLE_HOOK"))
    # only MainController declares Prepare / Finish itself
    assert hooks == [("finish", C + "MainController", C + "MainController.Finish"),
                     ("prepare", C + "MainController", C + "MainController.Prepare")]
    rels = sorted((r["src"], r["dst"], r["attributes"]["phase"], r["order"])
                  for r in framework["population"]["relations"] if r["kind"] == "FRAMEWORK_LIFECYCLE")
    assert rels == [(C + "MainController", C + "MainController.Finish", "finish", 9),
                    (C + "MainController", C + "MainController.Prepare", "prepare", 1)]
