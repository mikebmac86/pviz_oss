# SPDX-License-Identifier: AGPL-3.0-only
"""Framework coverage: declared schemas, IDL ingestion and generated-file detection
(analyzer/framework/idl.py).

The module is language independent (the Go, Rust, TS/JS and JVM persistence adapters call it), so its readers
are exercised directly, in-process, on small inline documents:

  .proto    package, options, imports, messages, services and rpc methods (input / output message, client and
            server streaming, the `google.api.http` rule), service / method ids, the IDL_SERVICE declarations
            of every .proto under a root (dependency directories pruned), the go_package / package indexes.
  .prisma   generator and datasource blocks, models (scalar / list / optional fields, `@relation(fields,
            references)`, `@@map`), enums.
  .api      go-zero API files: `@handler` + verb + path inside `service { }` only.
  headers   the generator header of a generated file (Go `// Code generated .. DO NOT EDIT.` + `// source:`,
            prost / tonic `@generated`, Diesel CLI, TanStack Router), the generator families, GENERATED_FILE
            declarations (linked / unlinked) and `generated_absent` rows.

Negative cases: a hand-written file that only mentions "DO NOT EDIT" in prose, a header below the scanned
region, a route line outside a service block, files under `node_modules` / `vendor`.
"""
from __future__ import annotations

import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

PROTO = (
    "syntax = \"proto3\";\n\n"
    "package shop.v1;\n\n"
    "import \"google/api/annotations.proto\";\n\n"
    "option go_package = \"example.com/shop/gen/shopv1;shopv1\";\n"
    "option java_package = \"com.example.shop\";\n\n"
    "message GetOrderRequest {\n  string id = 1;\n}\n\n"
    "message Order {\n  string id = 1;\n}\n\n"
    "service OrderService {\n"
    "  rpc GetOrder(GetOrderRequest) returns (Order) {\n"
    "    option (google.api.http) = {\n      get: \"/v1/orders/{id}\"\n    };\n"
    "  }\n"
    "  rpc WatchOrders(GetOrderRequest) returns (stream Order);\n"
    "  rpc Upload(stream Order) returns (Order);\n"
    "  rpc Chat(stream Order) returns (stream Order) {}\n"
    "  rpc CreateOrder(Order) returns (Order) {\n"
    "    option (google.api.http) = {\n      post: \"/v1/orders\"\n      body: \"*\"\n    };\n"
    "  }\n"
    "}\n\n"
    "service Health {\n"
    "  rpc Check(.shop.v1.GetOrderRequest) returns (Order);\n"
    "}\n"
)

PRISMA = (
    "generator client {\n  provider = \"prisma-client-js\"\n  output   = \"../generated/client\"\n}\n\n"
    "datasource db {\n  provider = \"postgresql\"\n  url      = env(\"DATABASE_URL\")\n}\n\n"
    "model User {\n"
    "  id    Int     @id @default(autoincrement())\n"
    "  email String  @unique\n"
    "  name  String?\n"
    "  posts Post[]\n\n"
    "  @@map(\"users\")\n"
    "}\n\n"
    "model Post {\n"
    "  id       Int    @id\n"
    "  authorId Int\n"
    "  author   User   @relation(fields: [authorId], references: [id])\n"
    "  status   Status\n"
    "}\n\n"
    "enum Status {\n  DRAFT\n  PUBLISHED\n}\n"
)

GOCTL_API = (
    "syntax = \"v1\"\n\n"
    "type LoginReq {\n    Name string `json:\"name\"`\n}\n\n"
    "get /outside/service\n\n"
    "service user-api {\n"
    "    @handler Login\n"
    "    post /users/login (LoginReq) returns (LoginReq)\n\n"
    "    @doc \"profile\"\n"
    "    @handler Profile\n"
    "    get /users/:id\n\n"
    "    delete /users/:id\n"
    "}\n"
)


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def idl():
    from analyzer.framework import idl as module
    return module


@pytest.fixture(scope="module")
def proto(idl):
    parsed = idl.parse_proto(PROTO)
    assert parsed is not None, "the proto grammar is not available"
    return parsed


def test_proto_file_level_facts(proto):
    assert proto["package"] == "shop.v1"
    assert proto["imports"] == ["google/api/annotations.proto"]
    assert proto["options"] == {"go_package": "example.com/shop/gen/shopv1;shopv1", "java_package": "com.example.shop"}
    assert proto["messages"] == ["GetOrderRequest", "Order"]
    assert [s["name"] for s in proto["services"]] == ["OrderService", "Health"]
    assert proto["services"][0]["line"] == PROTO.splitlines().index("service OrderService {") + 1


def test_proto_rpc_messages_and_streaming(proto):
    methods = {m["name"]: m for m in proto["services"][0]["methods"]}
    assert list(methods) == ["GetOrder", "WatchOrders", "Upload", "Chat", "CreateOrder"]

    def shape(name):
        m = methods[name]
        return m["input"], bool(m["client_streaming"]), m["output"], bool(m["server_streaming"])

    assert shape("GetOrder") == ("GetOrderRequest", False, "Order", False)
    assert shape("WatchOrders") == ("GetOrderRequest", False, "Order", True)
    assert shape("Upload") == ("Order", True, "Order", False)
    assert shape("Chat") == ("Order", True, "Order", True)
    # a fully qualified message name loses its leading dot only
    check = proto["services"][1]["methods"][0]
    assert (check["name"], check["input"], check["output"]) == ("Check", "shop.v1.GetOrderRequest", "Order")


def test_proto_http_rule(proto):
    methods = {m["name"]: m for m in proto["services"][0]["methods"]}
    assert methods["GetOrder"]["http"] == {"method": "GET", "path": "/v1/orders/{id}", "path_status": "EXACT"}
    assert methods["CreateOrder"]["http"] == {"method": "POST", "path": "/v1/orders", "path_status": "EXACT"}
    for name in ("WatchOrders", "Upload", "Chat"):
        assert "http" not in methods[name], name


def test_proto_ids(idl):
    assert idl.service_id("api/shop.proto", "shop.v1", "OrderService") == "api/shop.proto#shop.v1.OrderService"
    assert idl.method_id("api/shop.proto", "shop.v1", "OrderService", "GetOrder") == \
        "api/shop.proto#shop.v1.OrderService.GetOrder"
    # no package: no leading dot
    assert idl.service_id("a.proto", "", "S") == "a.proto#S"


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    root = tmp_path_factory.mktemp("idl-tree")
    files = {
        "api/shop.proto": PROTO,
        "api/empty.proto": "syntax = \"proto3\";\npackage shop.v1;\nmessage Only {\n}\n",
        "other/ping.proto": "syntax = \"proto3\";\nservice Ping {\n  rpc Do(Req) returns (Res);\n}\n",
        # dependency / build directories are never read
        "node_modules/dep/dep.proto": "syntax = \"proto3\";\nservice Vendored {\n}\n",
        "vendor/x/x.proto": "syntax = \"proto3\";\nservice VendoredToo {\n}\n",
        ".hidden/h.proto": "syntax = \"proto3\";\nservice Hidden {\n}\n",
        "schema/app.prisma": PRISMA,
        "README.md": "proto\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_find_files_is_sorted_and_prunes_dependency_directories(idl, tree):
    assert idl.find_files(tree, (".proto",)) == ["api/empty.proto", "api/shop.proto", "other/ping.proto"]
    assert idl.find_files(tree, (".prisma",), names=("README.md",)) == ["README.md", "schema/app.prisma"]
    assert idl.find_files(tree / "missing", (".proto",)) == []
    assert idl.read_text(tree, "api/empty.proto").startswith("syntax")
    assert idl.read_text(tree, "api/nope.proto") is None


def test_proto_index_declarations(idl, tree):
    index = idl.ProtoIndex(tree)
    assert sorted(index.files) == ["api/empty.proto", "api/shop.proto", "other/ping.proto"]
    assert index.parse_errors == []
    assert [(rel, s["name"]) for rel, _p, s in index.services()] == \
        [("api/shop.proto", "OrderService"), ("api/shop.proto", "Health"), ("other/ping.proto", "Ping")]
    decls = {d["symbol"]: d for d in index.declarations("grpc_go", "go")}
    assert set(decls) == {"api/shop.proto#shop.v1.OrderService", "api/shop.proto#shop.v1.Health",
                          "other/ping.proto#Ping"}
    d = decls["api/shop.proto#shop.v1.OrderService"]
    assert (d["kind"], d["framework"], d["language"], d["status"]) == ("IDL_SERVICE", "grpc_go", "go", "EXACT")
    assert d["evidence"]["file"] == "api/shop.proto" and d["evidence"]["marker"] == "proto:service"
    attrs = d["attributes"]
    assert (attrs["idl"], attrs["package"], attrs["service"]) == ("protobuf", "shop.v1", "OrderService")
    assert attrs["options"] == {"go_package": "example.com/shop/gen/shopv1;shopv1", "java_package": "com.example.shop"}
    methods = {m["name"]: m for m in attrs["methods"]}
    assert methods["GetOrder"] == {"name": "GetOrder", "id": "api/shop.proto#shop.v1.OrderService.GetOrder",
                                   "input": "GetOrderRequest", "output": "Order",
                                   "http": {"method": "GET", "path": "/v1/orders/{id}", "path_status": "EXACT"}}
    # streaming flags are present only when set
    assert methods["WatchOrders"] == {"name": "WatchOrders", "id": "api/shop.proto#shop.v1.OrderService.WatchOrders",
                                      "input": "GetOrderRequest", "output": "Order", "server_streaming": True}
    assert methods["Upload"]["client_streaming"] is True and "server_streaming" not in methods["Upload"]
    # `only` restricts to the services an adapter bound
    only = index.declarations("tonic", "rust", only=["other/ping.proto#Ping"])
    assert [(x["symbol"], x["framework"], x["language"]) for x in only] == [("other/ping.proto#Ping", "tonic", "rust")]


def test_proto_index_package_lookups(idl, tree):
    index = idl.ProtoIndex(tree)
    # `go_package = "path;name"`: the import path is the key
    assert {k: [rel for rel, _p in v] for k, v in index.by_go_package().items()} == \
        {"example.com/shop/gen/shopv1": ["api/shop.proto"]}
    assert {k: [rel for rel, _p in v] for k, v in index.by_package().items()} == \
        {"shop.v1": ["api/empty.proto", "api/shop.proto"], "": ["other/ping.proto"]}


@pytest.fixture(scope="module")
def prisma(idl):
    parsed = idl.parse_prisma(PRISMA)
    assert parsed is not None, "the prisma grammar is not available"
    return parsed


def test_prisma_generator_datasource_and_enums(prisma):
    assert [(g["name"], g["entries"]) for g in prisma["generators"]] == \
        [("client", {"provider": "prisma-client-js", "output": "../generated/client"})]
    assert len(prisma["datasources"]) == 1
    ds = prisma["datasources"][0]
    assert ds["name"] == "db" and ds["entries"]["provider"] == "postgresql"
    # a non-literal value is kept as an expression, never as a literal
    assert ds["entries"]["url"] == {"expr": "env(\"DATABASE_URL\")"}
    assert prisma["enums"] == ["Status"]


def test_prisma_models_fields_and_relations(prisma):
    models = {m["name"]: m for m in prisma["models"]}
    assert list(models) == ["User", "Post"]
    user = models["User"]
    assert (user["map"], user["map_status"]) == ("users", "EXACT")
    fields = {f["name"]: f for f in user["fields"]}
    assert list(fields) == ["id", "email", "name", "posts"]
    assert (fields["id"]["type"], fields["id"]["scalar"], fields["id"]["list"], fields["id"]["optional"]) == \
        ("Int", True, False, False)
    assert fields["id"]["attributes"] == ["id", "default"]
    assert (fields["name"]["type"], fields["name"]["optional"], fields["name"]["list"]) == ("String", True, False)
    assert (fields["posts"]["type"], fields["posts"]["scalar"], fields["posts"]["list"], fields["posts"]["optional"]) == \
        ("Post", False, True, False)
    post = models["Post"]
    assert post["map"] is None
    author = {f["name"]: f for f in post["fields"]}["author"]
    assert (author["type"], author["scalar"], author["list"]) == ("User", False, False)
    assert author["relation"] == {"fields": ["authorId"], "references": ["id"]}
    status = {f["name"]: f for f in post["fields"]}["status"]
    assert status["type"] == "Status" and "relation" not in status


def test_goctl_api_routes_need_a_handler_inside_a_service(idl):
    services = idl.parse_goctl_api(GOCTL_API)
    assert [s["name"] for s in services] == ["user-api"]
    lines = GOCTL_API.splitlines()
    assert services[0]["routes"] == [
        {"handler": "Login", "method": "POST", "path": "/users/login",
         "line": lines.index("    post /users/login (LoginReq) returns (LoginReq)") + 1},
        {"handler": "Profile", "method": "GET", "path": "/users/:id", "line": lines.index("    get /users/:id") + 1},
    ]
    assert idl.parse_goctl_api("") == []


def test_generated_headers(idl):
    go = idl.generated_header(
        "// Code generated by protoc-gen-go-grpc. DO NOT EDIT.\n// versions:\n// - protoc-gen-go-grpc v1.3.0\n"
        "// source: api/shop.proto\n\npackage shopv1\n")
    assert go == {"generator": "protoc-gen-go-grpc", "marker": "go:code_generated", "source": "api/shop.proto",
                  "generator_family": "protobuf"}
    wire = idl.generated_header("// Code generated by Wire. DO NOT EDIT.\n\npackage main\n")
    assert (wire["generator"], wire["generator_family"]) == ("Wire", "wire")
    assert "source" not in wire
    prost = idl.generated_header("// @generated by prost-build\npub struct Order {}\n")
    assert prost == {"generator": "prost-build", "marker": "rust:@generated", "generator_family": "protobuf"}
    diesel = idl.generated_header("// @generated automatically by Diesel CLI.\n\ndiesel::table! {\n}\n")
    assert (diesel["generator"], diesel["generator_family"]) == ("diesel_cli", "diesel")
    tanstack = idl.generated_header(
        "/* eslint-disable */\n// This file was automatically generated by TanStack Router.\nexport const routeTree = 1\n")
    assert (tanstack["generator"], tanstack["marker"], tanstack["generator_family"]) == \
        ("TanStack Router", "ts:tanstack_route_tree", "tanstack_router")
    # an unknown generator is still a generated file, of no known family
    custom = idl.generated_header("// Code generated by mockgen. DO NOT EDIT.\npackage mocks\n")
    assert (custom["generator"], custom["generator_family"]) == ("mockgen", None)


def test_hand_written_files_have_no_generator_header(idl):
    assert idl.generated_header("package main\n\nfunc main() {}\n") is None
    # prose mentioning the phrase is not the Go convention line
    assert idl.generated_header("// This file is hand written; DO NOT EDIT the generated twin.\npackage main\n") is None
    assert idl.generated_header("package main\n\nvar s = \"// Code generated by x. DO NOT EDIT.\"\n") is None
    # only the head of the file is a header
    late = "package main\n" + "// filler\n" * 60 + "// Code generated by late. DO NOT EDIT.\n"
    assert idl.generated_header(late) is None
    assert idl.generated_header("") is None


def test_generator_families(idl):
    assert idl.generator_family("protoc-gen-go") == "protobuf"
    assert idl.generator_family("protoc-gen-go-http v2.7") == "protobuf"
    assert idl.generator_family("tonic-build") == "protobuf"
    assert idl.generator_family("goctl") == "goctl_api"
    assert idl.generator_family("dagger.internal.codegen.ComponentProcessor") == "dagger"
    assert idl.generator_family("dagger.hilt.processor.internal.root.RootProcessor") == "hilt"
    assert idl.generator_family("prisma-client-js") == "prisma"
    assert idl.generator_family("mockgen") is None
    assert idl.generator_family(None) is None


def test_generated_file_declarations(idl):
    header = {"generator": "protoc-gen-go-grpc", "generator_family": "protobuf", "marker": "go:code_generated",
              "source": "api/shop.proto"}
    linked = idl.generated_file_decl(framework="grpc_go", language="go", rel="gen/shop_grpc.pb.go", header=header,
                                     linked=["api/shop.proto#shop.v1.Health", "api/shop.proto#shop.v1.Health",
                                             "api/shop.proto#shop.v1.OrderService"])
    assert (linked["kind"], linked["symbol"], linked["status"]) == ("GENERATED_FILE", "gen/shop_grpc.pb.go", "EXACT")
    assert linked["attributes"] == {
        "generator": "protoc-gen-go-grpc", "generator_family": "protobuf", "marker": "go:code_generated",
        "source": "api/shop.proto", "link_status": "EXACT",
        "linked": ["api/shop.proto#shop.v1.Health", "api/shop.proto#shop.v1.OrderService"]}
    assert linked["evidence"]["file"] == "gen/shop_grpc.pb.go"
    # a header alone links nothing
    unlinked = idl.generated_file_decl(framework="grpc_go", language="go", rel="gen/mock.go",
                                       header={"generator": "mockgen", "generator_family": None,
                                               "marker": "go:code_generated"})
    assert unlinked["status"] == "UNRESOLVED"
    assert unlinked["attributes"] == {"generator": "mockgen", "marker": "go:code_generated",
                                      "link_status": "UNRESOLVED", "reason": "generator_unlinked"}


def test_generated_absent_row(idl):
    row = idl.generated_absent_row(framework="wire", language="go", kind="GENERATED_BINDING", raw="cmd/wire.go",
                                   file="cmd/wire.go", line=None, rule="go.wire.generated", injector="initApp",
                                   empty=None)
    assert row == {"framework": "wire", "language": "go", "kind": "GENERATED_BINDING", "status": "UNRESOLVED",
                   "reason": "generated_absent", "raw": "cmd/wire.go", "site": {"file": "cmd/wire.go"},
                   "rule": "go.wire.generated", "injector": "initApp"}
