# SPDX-License-Identifier: AGPL-3.0-only
"""Go RPC services and generated code: the IDL part of `framework/go_persistence.py` (gRPC-Go, Kratos,
go-zero, go-kit, generated files) and `framework/go_crossruntime.py` (net/http and gRPC client sites).

The repository has a `.proto` with its generated Go twins (`protoc-gen-go`, `-go-grpc`, `-go-http`
headers), a go-zero gateway (`.api` file and goctl-generated `routes.go`) and a go-kit transport. gRPC,
Kratos, go-zero and go-kit are vendored, so their registrars have their external identity.

Covered: `Register<Svc>Server(s, impl)` proven by the generated file it resolves to; the implementation
type from `&T{}` and from a constructor result; one RPC_IMPLEMENTATION per IDL method (declared method,
embedded `Unimplemented<Svc>Server` stub) and RPC_IMPLEMENTS relations; an implementation passed as an
interface value (two satisfiers); Kratos `Register<Svc>HTTPServer` routes from `google.api.http`; a
`.proto` service without generated code; a hand-written `Register<X>Server`; IDL_SERVICE and
GENERATED_FILE declarations and GENERATED_BINDING relations; go-zero `AddRoutes` elements with
`rest.WithPrefix` and the `.api` service; go-kit `NewServer` endpoints; net/http client calls.

Not reported: a `NewServer` / `AddRoutes` / `Get` of an application type or package.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

GO_MOD = """module example.com/platform

go 1.22

require (
    github.com/go-kit/kit v0.13.0
    github.com/go-kratos/kratos/v2 v2.7.2
    github.com/zeromicro/go-zero v1.6.2
    google.golang.org/grpc v1.61.0
)
"""

MODULES_TXT = """# github.com/go-kit/kit v0.13.0
## explicit; go 1.17
github.com/go-kit/kit/endpoint
github.com/go-kit/kit/transport/http
# github.com/go-kratos/kratos/v2 v2.7.2
## explicit; go 1.19
github.com/go-kratos/kratos/v2/transport/http
# github.com/zeromicro/go-zero v1.6.2
## explicit; go 1.19
github.com/zeromicro/go-zero/rest
# google.golang.org/grpc v1.61.0
## explicit; go 1.19
google.golang.org/grpc
"""

VENDOR_GRPC = """package grpc

import "context"

type ServerOption interface{}

type CallOption interface{}

type DialOption interface{}

type ServiceDesc struct {
    ServiceName string
}

type ServiceRegistrar interface {
    RegisterService(desc *ServiceDesc, impl interface{})
}

type ClientConnInterface interface {
    Invoke(ctx context.Context, method string, args interface{}, reply interface{}, opts ...CallOption) error
}

type Server struct{}

type ClientConn struct{}

func NewServer(opt ...ServerOption) *Server { return &Server{} }

func (s *Server) RegisterService(sd *ServiceDesc, ss interface{}) {}

func Dial(target string, opts ...DialOption) (*ClientConn, error) { return &ClientConn{}, nil }

func (cc *ClientConn) Invoke(ctx context.Context, method string, args, reply interface{}, opts ...CallOption) error {
    return nil
}
"""

VENDOR_KRATOS_HTTP = """package http

type ServerOption func(*Server)

type Server struct{}

func NewServer(opts ...ServerOption) *Server { return &Server{} }
"""

VENDOR_GOZERO_REST = """package rest

import "net/http"

type RestConf struct {
    Port int
}

type Route struct {
    Method  string
    Path    string
    Handler http.HandlerFunc
}

type RouteOption func(r *featuredRoutes)

type featuredRoutes struct {
    prefix string
}

type Server struct{}

func MustNewServer(c RestConf) *Server { return &Server{} }

func WithPrefix(group string) RouteOption { return func(r *featuredRoutes) {} }

func (s *Server) AddRoutes(rs []Route, opts ...RouteOption) {}

func (s *Server) AddRoute(r Route, opts ...RouteOption) {}

func (s *Server) Start() {}
"""

VENDOR_KIT_ENDPOINT = """package endpoint

import "context"

type Endpoint func(ctx context.Context, request interface{}) (response interface{}, err error)
"""

VENDOR_KIT_HTTP = """package http

import (
    "context"
    "net/http"

    "github.com/go-kit/kit/endpoint"
)

type DecodeRequestFunc func(context.Context, *http.Request) (request interface{}, err error)

type EncodeResponseFunc func(context.Context, http.ResponseWriter, interface{}) error

type ServerOption func(*Server)

type Server struct{}

func NewServer(e endpoint.Endpoint, dec DecodeRequestFunc, enc EncodeResponseFunc, options ...ServerOption) *Server {
    return &Server{}
}

func (s Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {}
"""

GREETER_PROTO = """syntax = "proto3";

package greeter.v1;

import "google/api/annotations.proto";

option go_package = "example.com/platform/api/greeter/v1;greeterv1";

service Greeter {
  rpc SayHello (HelloRequest) returns (HelloReply) {
    option (google.api.http) = {
      get: "/v1/hello/{name}"
    };
  }
  rpc Farewell (HelloRequest) returns (HelloReply) {
    option (google.api.http) = {
      post: "/v1/farewell"
      body: "*"
    };
  }
  rpc StreamHellos (HelloRequest) returns (stream HelloReply);
}

message HelloRequest {
  string name = 1;
}

message HelloReply {
  string message = 1;
}
"""

# The generated code of this service is not in the repository.
BILLING_PROTO = """syntax = "proto3";

package billing.v1;

option go_package = "example.com/platform/api/billing/v1;billingv1";

service Billing {
  rpc Charge (ChargeRequest) returns (ChargeReply);
}

message ChargeRequest {
  int64 cents = 1;
}

message ChargeReply {
  string id = 1;
}
"""

GREETER_PB_GO = """// Code generated by protoc-gen-go. DO NOT EDIT.
// versions:
// 	protoc-gen-go v1.32.0
// source: api/greeter/v1/greeter.proto

package greeterv1

type HelloRequest struct {
    Name string
}

type HelloReply struct {
    Message string
}
"""

GREETER_GRPC_PB_GO = """// Code generated by protoc-gen-go-grpc. DO NOT EDIT.
// versions:
// - protoc-gen-go-grpc v1.3.0
// source: api/greeter/v1/greeter.proto

package greeterv1

import (
    "context"

    "google.golang.org/grpc"
)

type GreeterClient interface {
    SayHello(ctx context.Context, in *HelloRequest, opts ...grpc.CallOption) (*HelloReply, error)
    Farewell(ctx context.Context, in *HelloRequest, opts ...grpc.CallOption) (*HelloReply, error)
}

type greeterClient struct {
    cc grpc.ClientConnInterface
}

func NewGreeterClient(cc grpc.ClientConnInterface) GreeterClient {
    return &greeterClient{cc}
}

func (c *greeterClient) SayHello(ctx context.Context, in *HelloRequest, opts ...grpc.CallOption) (*HelloReply, error) {
    out := new(HelloReply)
    err := c.cc.Invoke(ctx, "/greeter.v1.Greeter/SayHello", in, out, opts...)
    return out, err
}

func (c *greeterClient) Farewell(ctx context.Context, in *HelloRequest, opts ...grpc.CallOption) (*HelloReply, error) {
    out := new(HelloReply)
    err := c.cc.Invoke(ctx, "/greeter.v1.Greeter/Farewell", in, out, opts...)
    return out, err
}

type Greeter_StreamHellosServer interface {
    Send(*HelloReply) error
}

type GreeterServer interface {
    SayHello(context.Context, *HelloRequest) (*HelloReply, error)
    Farewell(context.Context, *HelloRequest) (*HelloReply, error)
    StreamHellos(*HelloRequest, Greeter_StreamHellosServer) error
    mustEmbedUnimplementedGreeterServer()
}

type UnimplementedGreeterServer struct{}

func (UnimplementedGreeterServer) SayHello(context.Context, *HelloRequest) (*HelloReply, error) {
    return nil, nil
}

func (UnimplementedGreeterServer) Farewell(context.Context, *HelloRequest) (*HelloReply, error) {
    return nil, nil
}

func (UnimplementedGreeterServer) StreamHellos(*HelloRequest, Greeter_StreamHellosServer) error {
    return nil
}

func (UnimplementedGreeterServer) mustEmbedUnimplementedGreeterServer() {}

func RegisterGreeterServer(s grpc.ServiceRegistrar, srv GreeterServer) {
    s.RegisterService(&Greeter_ServiceDesc, srv)
}

var Greeter_ServiceDesc = grpc.ServiceDesc{
    ServiceName: "greeter.v1.Greeter",
}
"""

GREETER_HTTP_PB_GO = """// Code generated by protoc-gen-go-http. DO NOT EDIT.
// versions:
// - protoc-gen-go-http v2.7.2
// source: api/greeter/v1/greeter.proto

package greeterv1

import (
    "context"

    "github.com/go-kratos/kratos/v2/transport/http"
)

type GreeterHTTPServer interface {
    SayHello(context.Context, *HelloRequest) (*HelloReply, error)
    Farewell(context.Context, *HelloRequest) (*HelloReply, error)
}

func RegisterGreeterHTTPServer(s *http.Server, srv GreeterHTTPServer) {}
"""

SERVICE_GO = """package service

import (
    "context"

    greeterv1 "example.com/platform/api/greeter/v1"
)

// GreeterService leaves StreamHellos to the generated stub.
type GreeterService struct {
    greeterv1.UnimplementedGreeterServer
}

func NewGreeterService() *GreeterService {
    return &GreeterService{}
}

func (s *GreeterService) SayHello(ctx context.Context, req *greeterv1.HelloRequest) (*greeterv1.HelloReply, error) {
    return &greeterv1.HelloReply{Message: "hello " + req.Name}, nil
}

func (s *GreeterService) Farewell(ctx context.Context, req *greeterv1.HelloRequest) (*greeterv1.HelloReply, error) {
    return &greeterv1.HelloReply{Message: "bye " + req.Name}, nil
}

// LoudGreeter is a second implementation of the service.
type LoudGreeter struct {
    greeterv1.UnimplementedGreeterServer
}

func (s *LoudGreeter) SayHello(ctx context.Context, req *greeterv1.HelloRequest) (*greeterv1.HelloReply, error) {
    return &greeterv1.HelloReply{Message: "HELLO"}, nil
}

func (s *LoudGreeter) Farewell(ctx context.Context, req *greeterv1.HelloRequest) (*greeterv1.HelloReply, error) {
    return &greeterv1.HelloReply{Message: "BYE"}, nil
}

func (s *LoudGreeter) StreamHellos(req *greeterv1.HelloRequest, out greeterv1.Greeter_StreamHellosServer) error {
    return nil
}
"""

GRPC_SERVER_GO = """package server

import (
    billingv1 "example.com/platform/api/billing/v1"
    greeterv1 "example.com/platform/api/greeter/v1"
    "example.com/platform/internal/service"

    "google.golang.org/grpc"
)

func NewGRPCServer() *grpc.Server {
    srv := grpc.NewServer()
    greeterv1.RegisterGreeterServer(srv, &service.GreeterService{})
    return srv
}

func RegisterGreeter(srv *grpc.Server, impl greeterv1.GreeterServer) {
    greeterv1.RegisterGreeterServer(srv, impl)
}

func RegisterBilling(srv *grpc.Server, impl billingv1.BillingServer) {
    billingv1.RegisterBillingServer(srv, impl)
}
"""

HTTP_SERVER_GO = """package server

import (
    greeterv1 "example.com/platform/api/greeter/v1"
    "example.com/platform/internal/service"

    khttp "github.com/go-kratos/kratos/v2/transport/http"
)

func NewHTTPServer() *khttp.Server {
    srv := khttp.NewServer()
    greeterv1.RegisterGreeterHTTPServer(srv, service.NewGreeterService())
    return srv
}

func RegisterGreeterHTTP(srv *khttp.Server, impl greeterv1.GreeterHTTPServer) {
    greeterv1.RegisterGreeterHTTPServer(srv, impl)
}
"""

# A hand-written function with the generated name: not a gRPC registrar.
ADMIN_GO = """package admin

import "google.golang.org/grpc"

type Admin struct{}

type AdminServer interface {
    Reload() error
}

func (a *Admin) Reload() error { return nil }

func RegisterAdminServer(s *grpc.Server, srv AdminServer) {}

func Attach(s *grpc.Server) {
    RegisterAdminServer(s, &Admin{})
}
"""

CLIENT_GO = """package client

import (
    "context"
    "net/http"

    greeterv1 "example.com/platform/api/greeter/v1"

    "google.golang.org/grpc"
)

func Greet(ctx context.Context, conn *grpc.ClientConn) error {
    c := greeterv1.NewGreeterClient(conn)
    _, err := c.SayHello(ctx, &greeterv1.HelloRequest{Name: "ada"})
    return err
}

func FetchHello() error {
    _, err := http.Get("http://greeter.internal/v1/hello/ada")
    return err
}

func PostFarewell(hc *http.Client) error {
    _, err := hc.Post("http://greeter.internal/v1/farewell", "application/json", nil)
    return err
}

func DeleteItem(ctx context.Context) error {
    _, err := http.NewRequestWithContext(ctx, "DELETE", "http://inventory.internal/v1/items/7", nil)
    return err
}

func Probe(method, url string) error {
    _, err := http.NewRequest(method, url, nil)
    return err
}

func PutItem() error {
    _, err := http.NewRequest(http.MethodPut, "http://inventory.internal/v1/items/7", nil)
    return err
}

func Touch(method string) error {
    _, err := http.NewRequest(method, "http://inventory.internal/v1/touch", nil)
    return err
}

// Cache has methods named like net/http's client functions.
type Cache struct{}

func (c *Cache) Get(key string) string { return "" }

func (c *Cache) Post(key, kind string, value interface{}) {}

func Warm(c *Cache) {
    c.Get("http://greeter.internal/v1/hello/cached")
    c.Post("http://greeter.internal/v1/farewell", "application/json", nil)
}
"""

USER_API = """syntax = "v1"

type GetUserReq {
    Id int64 `path:"id"`
}

type GetUserResp {
    Name string `json:"name"`
}

type CreateUserReq {
    Name string `json:"name"`
}

service user-api {
    @handler GetUserHandler
    get /users/:id (GetUserReq) returns (GetUserResp)

    @handler CreateUserHandler
    post /users (CreateUserReq) returns (GetUserResp)
}
"""

ROUTES_GO = """// Code generated by goctl. DO NOT EDIT.
package handler

import (
    "net/http"

    "example.com/platform/gateway/internal/svc"

    "github.com/zeromicro/go-zero/rest"
)

func RegisterHandlers(server *rest.Server, serverCtx *svc.ServiceContext) {
    server.AddRoutes(
        []rest.Route{
            {
                Method:  http.MethodGet,
                Path:    "/users/:id",
                Handler: GetUserHandler(serverCtx),
            },
            {
                Method:  http.MethodPost,
                Path:    "/users",
                Handler: CreateUserHandler(serverCtx),
            },
        },
        rest.WithPrefix("/api"),
    )

    server.AddRoutes(
        []rest.Route{
            {
                Method:  http.MethodGet,
                Path:    "/healthz",
                Handler: healthz,
            },
        },
    )
}
"""

HANDLERS_GO = """package handler

import (
    "net/http"

    "example.com/platform/gateway/internal/svc"
)

func GetUserHandler(svcCtx *svc.ServiceContext) http.HandlerFunc {
    return func(w http.ResponseWriter, r *http.Request) {}
}

func CreateUserHandler(svcCtx *svc.ServiceContext) http.HandlerFunc {
    return func(w http.ResponseWriter, r *http.Request) {}
}

func healthz(w http.ResponseWriter, r *http.Request) {}
"""

SVC_GO = """package svc

type ServiceContext struct {
    Name string
}
"""

# An application router with a go-zero-looking method.
PLAIN_ROUTES_GO = """package plain

type Route struct {
    Method string
    Path   string
}

type Router struct{}

func (r *Router) AddRoutes(rs []Route) {}

func Setup(r *Router) {
    r.AddRoutes([]Route{{Method: "GET", Path: "/plain-only"}})
}
"""

KIT_GO = """package transport

import (
    "context"
    "net/http"

    "github.com/go-kit/kit/endpoint"
    kithttp "github.com/go-kit/kit/transport/http"
)

func sumEndpoint(ctx context.Context, request interface{}) (interface{}, error) {
    return nil, nil
}

func makeConcatEndpoint() endpoint.Endpoint {
    return func(ctx context.Context, request interface{}) (interface{}, error) {
        return nil, nil
    }
}

func decodeRequest(ctx context.Context, r *http.Request) (interface{}, error) {
    return nil, nil
}

func encodeResponse(ctx context.Context, w http.ResponseWriter, response interface{}) error {
    return nil
}

func NewHandler() http.Handler {
    mux := http.NewServeMux()
    sum := kithttp.NewServer(sumEndpoint, decodeRequest, encodeResponse)
    concat := kithttp.NewServer(makeConcatEndpoint(), decodeRequest, encodeResponse)
    mux.Handle("/sum", sum)
    mux.Handle("/concat", concat)
    return mux
}

// NewServer is an application function with go-kit's name.
func NewServer(e endpoint.Endpoint, name string) http.Handler {
    return nil
}

func Local() http.Handler {
    return NewServer(sumEndpoint, "local")
}
"""

FILES = {
    "go.mod": GO_MOD,
    "vendor/modules.txt": MODULES_TXT,
    "vendor/google.golang.org/grpc/grpc.go": VENDOR_GRPC,
    "vendor/github.com/go-kratos/kratos/v2/transport/http/server.go": VENDOR_KRATOS_HTTP,
    "vendor/github.com/zeromicro/go-zero/rest/server.go": VENDOR_GOZERO_REST,
    "vendor/github.com/go-kit/kit/endpoint/endpoint.go": VENDOR_KIT_ENDPOINT,
    "vendor/github.com/go-kit/kit/transport/http/server.go": VENDOR_KIT_HTTP,
    "api/greeter/v1/greeter.proto": GREETER_PROTO,
    "api/greeter/v1/greeter.pb.go": GREETER_PB_GO,
    "api/greeter/v1/greeter_grpc.pb.go": GREETER_GRPC_PB_GO,
    "api/greeter/v1/greeter_http.pb.go": GREETER_HTTP_PB_GO,
    "api/billing/v1/billing.proto": BILLING_PROTO,
    "internal/service/greeter.go": SERVICE_GO,
    "internal/server/grpc.go": GRPC_SERVER_GO,
    "internal/server/http.go": HTTP_SERVER_GO,
    "internal/admin/admin.go": ADMIN_GO,
    "internal/client/client.go": CLIENT_GO,
    "gateway/user.api": USER_API,
    "gateway/internal/handler/routes.go": ROUTES_GO,
    "gateway/internal/handler/handlers.go": HANDLERS_GO,
    "gateway/internal/svc/servicecontext.go": SVC_GO,
    "internal/plain/routes.go": PLAIN_ROUTES_GO,
    "internal/transport/kit.go": KIT_GO,
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw25-go-rpc")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw25-go-rpc")
    out = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert out["meta"]["analysis_health"] == "complete"
    assert out["framework"]["population"]["embedded"] is True
    return out


@pytest.fixture(scope="module")
def framework(bundle):
    return bundle["framework"]


PROTO = "api/greeter/v1/greeter.proto"
GREETER = PROTO + "#greeter.v1.Greeter"
BILLING = "api/billing/v1/billing.proto#billing.v1.Billing"
PB = "api/greeter/v1/"
SVC = "internal/service/greeter.go#"
GRPC_GO, HTTP_GO = "internal/server/grpc.go", "internal/server/http.go"


def _line(rel, needle):
    hits = [i for i, ln in enumerate(FILES[rel].splitlines(), 1) if needle in ln]
    assert len(hits) == 1, (rel, needle, hits)
    return hits[0]


def _regs(fw, framework, kind=None, rel=None, line=None):
    return [r for r in fw["population"]["registrations"]
            if r["framework"] == framework and (kind is None or r["kind"] == kind)
            and (rel is None or r["site"]["file"] == rel) and (line is None or r["site"]["line"] == line)]


def _relations(fw, kind):
    return [r for r in fw["population"]["relations"] if r["kind"] == kind]


def _diags(fw, rule):
    return [(d["framework"], d["kind"], d["status"], d["reason"], d["raw"], d["site"]["file"], d["site"].get("line"))
            for d in fw["population"]["diagnostics"] if d.get("rule") == rule]


def test_rpc_frameworks_are_detected(framework):
    assert framework["summary"]["frameworks_detected"] == ["go_kit", "go_zero", "grpc_go", "kratos", "net_http"]
    assert {d["status"] for d in framework["detections"]} == {"EXACT"}


def test_grpc_registration_implements_every_idl_method(framework):
    line = _line(GRPC_GO, "greeterv1.RegisterGreeterServer(srv, &service.GreeterService{})")
    regs = {r["attributes"]["rpc"]["method"]: r
            for r in _regs(framework, "grpc_go", "RPC_IMPLEMENTATION", GRPC_GO, line)}
    assert sorted(regs) == ["Farewell", "SayHello", "StreamHellos"]
    for name, r in regs.items():
        rpc = r["attributes"]["rpc"]
        assert r["status"] == "EXACT" and r["provenance"]["rule"] == "grpc_go.register_server"
        assert r["site"]["registrar"] == "example.com/platform/api/greeter/v1.RegisterGreeterServer"
        assert r["site"]["caller_symbol"] == GRPC_GO + "#NewGRPCServer"
        assert (rpc["protocol"], rpc["service"], rpc["service_id"], rpc["idl_method"], rpc["idl_file"]) == (
            "grpc", "greeter.v1.Greeter", GREETER, GREETER + "." + name, PROTO)
        # `&service.GreeterService{}`: the implementation type is the literal's type
        assert (rpc["impl_type"], rpc["impl_type_status"]) == (SVC + "GreeterService", "EXACT")
    assert regs["SayHello"]["target"]["symbol"] == SVC + "GreeterService.SayHello"
    assert regs["Farewell"]["target"]["symbol"] == SVC + "GreeterService.Farewell"
    assert "implementation" not in regs["SayHello"]["attributes"]["rpc"]
    # StreamHellos is not declared by GreeterService: the embedded generated stub serves it
    stream = regs["StreamHellos"]
    assert stream["target"]["symbol"] == PB + "greeter_grpc.pb.go#UnimplementedGreeterServer.StreamHellos"
    assert stream["attributes"]["rpc"]["implementation"] == "generated_unimplemented_stub"
    assert stream["attributes"]["rpc"]["server_streaming"] is True
    assert "server_streaming" not in regs["SayHello"]["attributes"]["rpc"]


def test_rpc_implements_relations(framework):
    rels = {(r["framework"], r["src"], r["dst"], r["attributes"]["protocol"], r["status"])
            for r in _relations(framework, "RPC_IMPLEMENTS")}
    assert rels == {
        ("grpc_go", SVC + "GreeterService.SayHello", GREETER + ".SayHello", "grpc", "EXACT"),
        ("grpc_go", SVC + "GreeterService.Farewell", GREETER + ".Farewell", "grpc", "EXACT"),
        ("grpc_go", PB + "greeter_grpc.pb.go#UnimplementedGreeterServer.StreamHellos", GREETER + ".StreamHellos",
         "grpc", "EXACT"),
        ("kratos", SVC + "GreeterService.SayHello", GREETER + ".SayHello", "http", "EXACT"),
        ("kratos", SVC + "GreeterService.Farewell", GREETER + ".Farewell", "http", "EXACT"),
    }


def test_grpc_implementation_passed_as_an_interface_value_lists_the_satisfiers(framework):
    """`impl greeterv1.GreeterServer`: both service types satisfy the generated interface, whose unexported
    `mustEmbedUnimplementedGreeterServer` they get from the embedded `greeterv1.UnimplementedGreeterServer`. An embed
    qualified by another package of the repository used to switch promotion off, so neither type satisfied the
    interface and every method was UNRESOLVED instead of AMBIGUOUS over the two."""
    line = _line(GRPC_GO, "greeterv1.RegisterGreeterServer(srv, impl)")
    regs = {r["attributes"]["rpc"]["method"]: r
            for r in _regs(framework, "grpc_go", "RPC_IMPLEMENTATION", GRPC_GO, line)}
    assert sorted(regs) == ["Farewell", "SayHello", "StreamHellos"]
    for name in ("SayHello", "Farewell"):
        r = regs[name]
        assert r["status"] == "AMBIGUOUS" and "symbol" not in r["target"], r
        assert r["target"]["candidates"] == [SVC + "GreeterService." + name, SVC + "LoudGreeter." + name]
        assert r["attributes"]["rpc"]["impl_type_status"] == "AMBIGUOUS" and "impl_type" not in r["attributes"]["rpc"]
    # GreeterService does not declare StreamHellos: its candidate is the embedded stub's method
    assert regs["StreamHellos"]["target"]["candidates"] == [
        PB + "greeter_grpc.pb.go#UnimplementedGreeterServer.StreamHellos", SVC + "LoudGreeter.StreamHellos"]


def test_kratos_http_routes_come_from_the_proto_http_rules(framework):
    line = _line(HTTP_GO, "greeterv1.RegisterGreeterHTTPServer(srv, service.NewGreeterService())")
    regs = _regs(framework, "kratos", "ROUTE_HANDLER", HTTP_GO, line)
    rows = sorted((r["attributes"]["route"]["method"], r["attributes"]["route"]["path"],
                   r["attributes"]["route"]["path_status"], r["status"], r["target"]["symbol"],
                   r["attributes"]["rpc"]["idl_method"]) for r in regs)
    # StreamHellos has no google.api.http rule: no route
    assert rows == [
        ("GET", "/v1/hello/{name}", "EXACT", "EXACT", SVC + "GreeterService.SayHello", GREETER + ".SayHello"),
        ("POST", "/v1/farewell", "EXACT", "EXACT", SVC + "GreeterService.Farewell", GREETER + ".Farewell"),
    ]
    for r in regs:
        # `service.NewGreeterService()`: the constructor's result type
        assert r["attributes"]["rpc"]["impl_type"] == SVC + "GreeterService"
        assert r["attributes"]["rpc"]["protocol"] == "http"
        assert r["attributes"]["route"]["source"] == "proto:google.api.http"
        assert r["provenance"]["rule"] == "kratos.register_http_server"


def test_kratos_implementation_passed_as_an_interface_value_lists_the_satisfiers(framework):
    line = _line(HTTP_GO, "greeterv1.RegisterGreeterHTTPServer(srv, impl)")
    regs = {r["attributes"]["rpc"]["method"]: r for r in _regs(framework, "kratos", "ROUTE_HANDLER", HTTP_GO, line)}
    assert sorted(regs) == ["Farewell", "SayHello"]
    for name, r in regs.items():
        assert r["status"] == "AMBIGUOUS"
        assert r["target"]["candidates"] == [SVC + "GreeterService." + name, SVC + "LoudGreeter." + name]
        assert r["attributes"]["rpc"]["impl_type_status"] == "AMBIGUOUS"
    assert regs["SayHello"]["attributes"]["route"]["path"] == "/v1/hello/{name}"


def test_service_without_generated_code(framework):
    line = _line(GRPC_GO, "billingv1.RegisterBillingServer(srv, impl)")
    regs = _regs(framework, "grpc_go", "RPC_IMPLEMENTATION", GRPC_GO, line)
    assert [(r["attributes"]["rpc"]["method"], r["attributes"]["rpc"]["idl_method"], r["status"],
             r["target"]["reason"]) for r in regs] == [("Charge", BILLING + ".Charge", "UNRESOLVED", "parameter_value")]
    assert _diags(framework, "go.persistence@1.registrar_generated_absent") == [
        ("grpc_go", "RPC_IMPLEMENTATION", "UNRESOLVED", "generated_absent",
         "example.com/platform/api/billing/v1.RegisterBillingServer", GRPC_GO, line)]
    assert _diags(framework, "go.persistence@1.proto_generated") == [
        ("grpc_go", "GENERATED_BINDING", "UNRESOLVED", "generated_absent", BILLING, "api/billing/v1/billing.proto",
         _line("api/billing/v1/billing.proto", "service Billing"))]


def test_a_hand_written_register_function_is_not_a_grpc_registrar(framework):
    a = "internal/admin/admin.go"
    assert not [r for r in framework["population"]["registrations"] if r["site"]["file"] == a]
    assert _diags(framework, "go.persistence@1.register_not_generated") == [
        ("grpc_go", "RPC_IMPLEMENTATION", "UNRESOLVED", "registrar_unproven", "RegisterAdminServer", a,
         _line(a, "RegisterAdminServer(s, &Admin{})"))]


def test_idl_services_and_generated_files_are_declared(framework):
    decls = framework["population"]["declarations"]
    services = {(d["framework"], d["symbol"], d["attributes"]["idl"], d["status"])
                for d in decls if d["kind"] == "IDL_SERVICE"}
    assert services == {
        ("grpc_go", GREETER, "protobuf", "EXACT"), ("kratos", GREETER, "protobuf", "EXACT"),
        ("grpc_go", BILLING, "protobuf", "EXACT"), ("go_zero", "gateway/user.api#user-api", "goctl_api", "EXACT")}
    greeter = next(d for d in decls if d["kind"] == "IDL_SERVICE" and d["symbol"] == GREETER)
    methods = {m["name"]: m for m in greeter["attributes"]["methods"]}
    assert sorted(methods) == ["Farewell", "SayHello", "StreamHellos"]
    assert methods["SayHello"]["http"] == {"method": "GET", "path": "/v1/hello/{name}", "path_status": "EXACT"}
    assert methods["StreamHellos"].get("server_streaming") is True and "http" not in methods["StreamHellos"]
    assert (methods["Farewell"]["input"], methods["Farewell"]["output"]) == ("HelloRequest", "HelloReply")
    generated = {d["symbol"]: (d["framework"], d["attributes"]["generator"], d["attributes"]["generator_family"],
                               d["attributes"]["linked"], d["status"]) for d in decls if d["kind"] == "GENERATED_FILE"}
    assert generated == {
        PB + "greeter.pb.go": ("grpc_go", "protoc-gen-go", "protobuf", [GREETER], "EXACT"),
        PB + "greeter_grpc.pb.go": ("grpc_go", "protoc-gen-go-grpc", "protobuf", [GREETER], "EXACT"),
        PB + "greeter_http.pb.go": ("kratos", "protoc-gen-go-http", "protobuf", [GREETER], "EXACT"),
        "gateway/internal/handler/routes.go": ("go_zero", "goctl", "goctl_api", ["gateway/user.api#user-api"], "EXACT"),
    }
    by_source = {d["symbol"]: d["attributes"].get("source") for d in decls if d["kind"] == "GENERATED_FILE"}
    assert by_source[PB + "greeter_grpc.pb.go"] == PROTO


def test_generated_bindings_link_idl_to_generated_code(framework):
    rels = {(r["framework"], r["src"], r["dst"], r["attributes"]["binding"], r["status"])
            for r in _relations(framework, "GENERATED_BINDING")}
    assert rels == {
        ("grpc_go", GREETER, PB + "greeter_grpc.pb.go#GreeterServer", "service_interface", "EXACT"),
        ("kratos", GREETER, PB + "greeter_http.pb.go#GreeterHTTPServer", "service_interface", "EXACT"),
        ("go_zero", "gateway/user.api#user-api", "gateway/internal/handler/routes.go#RegisterHandlers",
         "route_registration", "EXACT"),
    }


def test_go_zero_routes_from_the_generated_add_routes_calls(framework):
    r_go, h = "gateway/internal/handler/routes.go", "gateway/internal/handler/handlers.go#"
    regs = _regs(framework, "go_zero", "ROUTE_HANDLER")
    assert {r["site"]["file"] for r in regs} == {r_go}
    assert {r["site"]["registrar"] for r in regs} == {"(*github.com/zeromicro/go-zero/rest.Server).AddRoutes"}
    rows = sorted((r["attributes"]["route"]["method"], r["attributes"]["route"]["path"],
                   r["attributes"]["route"]["path_status"], r["status"],
                   r["target"].get("symbol") or r["target"].get("factory_symbol")) for r in regs)
    assert rows == [
        # `Handler: GetUserHandler(serverCtx)`: the handler is what the factory returns
        ("GET", "/api/users/:id", "EXACT", "UNRESOLVED", h + "GetUserHandler"),
        # no rest.WithPrefix on the second call
        ("GET", "/healthz", "EXACT", "EXACT", h + "healthz"),
        ("POST", "/api/users", "EXACT", "UNRESOLVED", h + "CreateUserHandler"),
    ]
    api = next(d for d in framework["population"]["declarations"] if d["symbol"] == "gateway/user.api#user-api")
    assert api["attributes"]["methods"] == [
        {"name": "GetUserHandler", "http": {"method": "GET", "path": "/users/:id", "path_status": "EXACT"}},
        {"name": "CreateUserHandler", "http": {"method": "POST", "path": "/users", "path_status": "EXACT"}}]
    assert api["evidence"]["line"] == _line("gateway/user.api", "service user-api")


def test_go_kit_servers_name_their_endpoint(framework):
    k = "internal/transport/kit.go"
    regs = {r["attributes"]["rpc"]["server_var"]: r for r in _regs(framework, "go_kit")}
    assert sorted(regs) == ["concat", "sum"]
    for r in regs.values():
        assert (r["kind"], r["provenance"]["rule"]) == ("RPC_IMPLEMENTATION", "go_kit.http.NewServer")
        assert r["site"]["registrar"] == "github.com/go-kit/kit/transport/http.NewServer"
        rpc = r["attributes"]["rpc"]
        assert (rpc["protocol"], rpc["transport"], rpc["decoder"], rpc["encoder"]) == (
            "http", "go-kit", k + "#decodeRequest", k + "#encodeResponse")
    assert (regs["sum"]["status"], regs["sum"]["target"]["symbol"]) == ("EXACT", k + "#sumEndpoint")
    assert regs["sum"]["site"]["line"] == _line(k, "sum := kithttp.NewServer(")
    # `makeConcatEndpoint()`: the endpoint is what the factory returns
    concat = regs["concat"]
    assert (concat["status"], concat["target"]["factory_symbol"]) == ("UNRESOLVED", k + "#makeConcatEndpoint")
    assert concat["attributes"]["rpc"]["endpoint_status"] == "UNRESOLVED"


def test_http_and_grpc_client_sites(framework):
    c = "internal/client/client.go"
    sites = {s["site"]["line"]: s for s in framework["population"]["client_sites"]}
    assert all(s["site"]["file"] == c and s["language"] == "go" for s in sites.values())
    got = {line: (s["channel"], s["framework"], s["site"]["client"], s["key"], s["key_status"])
           for line, s in sites.items()}
    probe = _line(c, "http.NewRequest(method, url, nil)")
    assert got == {
        _line(c, "c.SayHello(ctx"): ("grpc", "grpc_go", PB + "greeter_grpc.pb.go#greeterClient.SayHello",
                                     "grpc:greeter.v1.Greeter/SayHello", "EXACT"),
        _line(c, "http.Get("): ("http", "net_http", "net/http.Get", "http:GET:/v1/hello/ada", "EXACT"),
        _line(c, "hc.Post("): ("http", "net_http", "(*net/http.Client).Post", "http:POST:/v1/farewell", "EXACT"),
        _line(c, "http.NewRequestWithContext("): ("http", "net_http", "net/http.NewRequestWithContext",
                                                  "http:DELETE:/v1/items/:id", "EXACT"),
        # method and URL are parameters: a client site without a key
        probe: ("http", "net_http", "net/http.NewRequest", None, "UNRESOLVED"),
        # the method is a net/http constant
        _line(c, "http.NewRequest(http.MethodPut"): ("http", "net_http", "net/http.NewRequest",
                                                     "http:PUT:/v1/items/:id", "EXACT"),
        # a literal URL with an unknown method: not an exact key, and not a GET
        _line(c, "http.NewRequest(method, \"http://inventory"): ("http", "net_http", "net/http.NewRequest",
                                                                 sites[_line(c, "http.NewRequest(method, \"http://inventory")]["key"],
                                                                 "PARTIAL"),
    }
    assert sites[probe]["attributes"]["method"] == "*" and sites[probe]["attributes"]["method_status"] == "UNRESOLVED"
    assert sites[_line(c, "http.NewRequest(method, \"http://inventory")]["attributes"]["method"] == "*"
    assert sites[_line(c, "http.NewRequest(http.MethodPut")]["attributes"]["method"] == "PUT"
    assert sites[_line(c, "http.Get(")]["attributes"]["host"] == "greeter.internal"
    assert sites[_line(c, "c.SayHello(ctx")]["attributes"] == {"service": "greeter.v1.Greeter", "method": "SayHello"}
    assert sites[_line(c, "c.SayHello(ctx")]["site"]["caller_symbol"] == c + "#Greet"


def test_grpc_client_call_is_joined_to_the_registered_implementation(framework):
    calls = [x for x in framework["population"]["cross_runtime"]["calls"] if x["channel"] == "grpc"]
    assert len(calls) == 1 and calls[0]["key"] == "grpc:greeter.v1.Greeter/SayHello"
    exact = [r["id"] for r in _regs(framework, "grpc_go", "RPC_IMPLEMENTATION")
             if r["status"] == "EXACT" and r["attributes"]["rpc"]["method"] == "SayHello"]
    assert len(exact) == 1
    joined = calls[0].get("candidates") or [calls[0].get("server") or calls[0].get("target")]
    assert exact[0] in json.dumps(joined)


def test_same_named_application_functions_are_not_registrars_or_clients(framework):
    dump = json.dumps(framework["population"]["registrations"]) + json.dumps(framework["population"]["client_sites"])
    for needle in ("/plain-only", "internal/plain/routes.go", "hello/cached", "#Warm", "#Local"):
        assert needle not in dump, needle
    # grpc.NewServer / kratos http.NewServer share go-kit's function name
    assert not [r for r in _regs(framework, "go_kit") if r["site"]["file"] != "internal/transport/kit.go"]
    assert len(_regs(framework, "go_kit")) == 2
