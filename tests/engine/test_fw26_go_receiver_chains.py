# SPDX-License-Identifier: AGPL-3.0-only
"""Registrars reached through a typed chain: `analyzer/go/go_static_chain.py` (GoChainEvaluator), as the
Go framework adapters (`framework/go_adapter.py`, `framework/go_crossruntime.py`) depend on it.

A registrar is proven by the static type of its receiver. Here the receiver is never a plain local
variable assigned from a constructor: it is a struct field, a nested or promoted field, a getter's
result, a function result (one of two results), a package-level variable (typed, or typed by its
initializer), a map / slice element, a `range` variable, a channel receive, a call through a
func-typed variable or field, a field of a named slice type, an interface method's result (declared or
inherited from an embedded interface), a field of a function-local type, a field of a generic struct,
and a package-level variable of an external package (`http.DefaultServeMux`, `http.DefaultClient`).
Each form registers one Gin or net/http route (or one HTTP client site) with its own path.

Not reported: the same chains ending in an application type with a `GET` method.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

GO_MOD = """module example.com/portal

go 1.22

require github.com/gin-gonic/gin v1.9.1
"""

MODULES_TXT = """# github.com/gin-gonic/gin v1.9.1
## explicit; go 1.20
github.com/gin-gonic/gin
"""

VENDOR_GIN = """package gin

type Context struct{}

type HandlerFunc func(*Context)

type IRoutes interface {
    GET(string, ...HandlerFunc) IRoutes
}

type RouterGroup struct {
    basePath string
}

type Engine struct {
    RouterGroup
}

func New() *Engine { return &Engine{} }

func (group *RouterGroup) Group(relativePath string, handlers ...HandlerFunc) *RouterGroup {
    return &RouterGroup{basePath: relativePath}
}

func (group *RouterGroup) GET(relativePath string, handlers ...HandlerFunc) IRoutes { return nil }

func (group *RouterGroup) POST(relativePath string, handlers ...HandlerFunc) IRoutes { return nil }
"""

TYPES_GO = """package app

import (
    "net/http"

    "github.com/gin-gonic/gin"
)

type Deps struct {
    Router *gin.Engine
}

type Base struct {
    engine *gin.Engine
}

type groupList []*gin.RouterGroup

type engineFactory func() *gin.Engine

type Server struct {
    Base
    router  *gin.Engine
    deps    Deps
    groups  map[string]*gin.RouterGroup
    stack   []*gin.RouterGroup
    named   groupList
    build   func() *gin.Engine
    client  *http.Client
    pending chan *gin.Engine
}

type Box[T any] struct {
    engine *gin.Engine
    value  T
}

type Provider interface {
    Router() *gin.Engine
}

type NamedProvider interface {
    Provider
    Name() string
}

var defaultEngine = gin.New()

var sharedMux *http.ServeMux

var makeEngine engineFactory

func newEngine() *gin.Engine {
    return gin.New()
}

func openEngine() (*gin.Engine, error) {
    return gin.New(), nil
}

func (s *Server) Engine() *gin.Engine {
    return s.router
}

func handle(c *gin.Context) {}

func serve(w http.ResponseWriter, r *http.Request) {}
"""

ROUTES_GO = """package app

import (
    "net/http"

    "github.com/gin-gonic/gin"
)

func (s *Server) routes() {
    s.router.GET("/field", handle)
    s.deps.Router.GET("/nested-field", handle)
    s.engine.GET("/promoted-field", handle)
    s.Engine().GET("/getter", handle)
    newEngine().GET("/function-result", handle)
    defaultEngine.GET("/package-var", handle)
    s.groups["admin"].GET("/map-element", handle)
    s.stack[0].GET("/slice-element", handle)
    s.named[1].GET("/named-slice-element", handle)
    s.build().GET("/func-field", handle)
    makeEngine().GET("/func-variable", handle)
    for _, g := range s.stack {
        g.GET("/range-slice", handle)
    }
    for _, g := range s.groups {
        g.GET("/range-map", handle)
    }
    e := <-s.pending
    e.GET("/channel-receive", handle)
    opened, err := openEngine()
    if err != nil {
        return
    }
    opened.GET("/first-of-two-results", handle)
    sharedMux.HandleFunc("/typed-package-var", serve)
    http.DefaultServeMux.HandleFunc("/external-package-var", serve)
}

func mount(p Provider, np NamedProvider) {
    p.Router().GET("/interface-result", handle)
    np.Router().GET("/inherited-interface-result", handle)
}

func boxed(b Box[string]) {
    b.engine.GET("/generic-struct-field", handle)
}

func scoped() {
    type holder struct {
        engine *gin.Engine
    }
    h := holder{engine: newEngine()}
    h.engine.GET("/local-type-field", handle)
}

func (s *Server) ping() error {
    _, err := s.client.Get("http://status.internal/field-client")
    if err != nil {
        return err
    }
    _, err = http.DefaultClient.Get("http://status.internal/default-client")
    return err
}
"""

# The same chains ending in an application type: nothing here is a route.
LOOKALIKE_GO = """package app

type Registry struct{}

func (r *Registry) GET(path string, h func()) {}

func (r *Registry) HandleFunc(path string, h func()) {}

type Catalog struct {
    registry *Registry
    all      []*Registry
    byName   map[string]*Registry
}

var defaultRegistry = &Registry{}

func newRegistry() *Registry { return &Registry{} }

func (c *Catalog) Registry() *Registry { return c.registry }

func noop() {}

func (c *Catalog) fill() {
    c.registry.GET("/not-a-route/field", noop)
    c.Registry().GET("/not-a-route/getter", noop)
    newRegistry().GET("/not-a-route/result", noop)
    defaultRegistry.GET("/not-a-route/package-var", noop)
    c.all[0].GET("/not-a-route/slice", noop)
    c.byName["x"].HandleFunc("/not-a-route/map", noop)
    for _, r := range c.all {
        r.GET("/not-a-route/range", noop)
    }
}
"""

FILES = {
    "go.mod": GO_MOD,
    "vendor/modules.txt": MODULES_TXT,
    "vendor/github.com/gin-gonic/gin/gin.go": VENDOR_GIN,
    "app/types.go": TYPES_GO,
    "app/routes.go": ROUTES_GO,
    "app/lookalike.go": LOOKALIKE_GO,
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
    tmp = tmp_path_factory.mktemp("fw26-go-chains")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw26-go-chains")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


R = "app/routes.go"

# receiver expression in app/routes.go -> the route it registers, by form
GIN_CHAINS = {
    "struct field": ('s.router.GET("/field"', "/field"),
    "field of a field": ("s.deps.Router.GET(", "/nested-field"),
    "field promoted from an embedded struct": ("s.engine.GET(", "/promoted-field"),
    "method result": ("s.Engine().GET(", "/getter"),
    "function result": ("newEngine().GET(", "/function-result"),
    "package variable typed by its initializer": ("defaultEngine.GET(", "/package-var"),
    "map element": ('s.groups["admin"].GET(', "/map-element"),
    "slice element": ("s.stack[0].GET(", "/slice-element"),
    "element of a named slice type": ("s.named[1].GET(", "/named-slice-element"),
    "call through a func-typed field": ("s.build().GET(", "/func-field"),
    "call through a variable of a named func type": ("makeEngine().GET(", "/func-variable"),
    "range value of a slice": ('g.GET("/range-slice"', "/range-slice"),
    "range value of a map": ('g.GET("/range-map"', "/range-map"),
    "channel receive": ('e.GET("/channel-receive"', "/channel-receive"),
    "first of two results": ("opened.GET(", "/first-of-two-results"),
    "interface method result": (" p.Router().GET(", "/interface-result"),
    "result of a method inherited from an embedded interface": ("np.Router().GET(", "/inherited-interface-result"),
    "field of a generic struct": ("b.engine.GET(", "/generic-struct-field"),
    "field of a function-local type": ("h.engine.GET(", "/local-type-field"),
}


def _line(rel, needle):
    hits = [i for i, ln in enumerate(FILES[rel].splitlines(), 1) if needle in ln]
    assert len(hits) == 1, (rel, needle, hits)
    return hits[0]


def _routes(fw, framework):
    out = {}
    for r in fw["population"]["registrations"]:
        if r["framework"] == framework and r["kind"] == "ROUTE_HANDLER":
            assert r["site"]["line"] not in out
            out[r["site"]["line"]] = r
    return out


def test_gin_and_net_http_are_detected(framework):
    assert framework["summary"]["frameworks_detected"] == ["gin", "net_http"]
    assert framework["summary"]["registrar_unproven_total"] == 0


@pytest.mark.parametrize("form", sorted(GIN_CHAINS))
def test_gin_registrar_proven_through(framework, form):
    needle, local = GIN_CHAINS[form]
    r = _routes(framework, "gin").get(_line(R, needle))
    assert r is not None, (form, needle)
    route = r["attributes"]["route"]
    assert (r["provenance"]["rule"], route["method"], route["local_path"]) == ("gin.GET", "GET", local), route
    assert route["path"].endswith(local)
    assert (r["status"], r["target"]["symbol"]) == ("EXACT", "app/types.go#handle")
    assert r["site"]["file"] == R and r["site"]["registrar"] == "(*github.com/gin-gonic/gin.RouterGroup).GET"


def test_every_gin_route_is_one_of_the_chains(framework):
    got = sorted(r["attributes"]["route"]["local_path"] for r in _routes(framework, "gin").values())
    assert got == sorted(local for _needle, local in GIN_CHAINS.values())


def test_net_http_mux_in_a_typed_package_variable(framework):
    # `http.DefaultServeMux.HandleFunc(..)` is left out: see the report (a variable of an external package)
    r = _routes(framework, "net_http").get(_line(R, "sharedMux.HandleFunc("))
    assert r is not None
    route = r["attributes"]["route"]
    assert (r["provenance"]["rule"], route["method"], route["local_path"]) == (
        "net_http.HandleFunc", "*", "/typed-package-var")
    assert (r["status"], r["target"]["symbol"]) == ("EXACT", "app/types.go#serve")
    assert r["site"]["registrar"] == "(*net/http.ServeMux).HandleFunc"


def test_http_clients_reached_through_a_field_and_an_external_package_variable(framework):
    sites = {s["site"]["line"]: (s["channel"], s["framework"], s["site"]["client"], s["key"], s["key_status"],
                                 s["site"]["caller_symbol"]) for s in framework["population"]["client_sites"]}
    assert sites == {
        _line(R, "s.client.Get("): ("http", "net_http", "(*net/http.Client).Get", "http:GET:/field-client", "EXACT",
                                    R + "#Server.ping"),
        _line(R, "http.DefaultClient.Get("): ("http", "net_http", "(*net/http.Client).Get",
                                             "http:GET:/default-client", "EXACT", R + "#Server.ping"),
    }


def test_the_same_chains_ending_in_an_application_type_register_nothing(framework):
    pop = framework["population"]
    assert not [r for r in pop["registrations"] if r["site"]["file"] == "app/lookalike.go"]
    assert "not-a-route" not in json.dumps(pop["registrations"]) + json.dumps(pop["client_sites"])
    assert not [d for d in pop["diagnostics"] if (d.get("site") or {}).get("file") == "app/lookalike.go"]
