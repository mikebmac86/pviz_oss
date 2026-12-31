# SPDX-License-Identifier: AGPL-3.0-only
"""Framework adapter coverage: Rust IDL bindings and ORM declarations (`analyzer/framework/rust_persistence.py`).

One inline Cargo workspace with one crate per framework, analyzed once. Covered behaviours:

* tonic: `tonic::include_proto!("helloworld")` in an inline module maps the .proto package to the generated
  module; `Server::builder().add_service(GreeterServer::new(v))` registers one RPC_IMPLEMENTATION per IDL
  method, bound to the methods of the `impl Greeter for T` of the constructed value (`T::default()`,
  `T::new(..)`; + RPC_IMPLEMENTS relations), AMBIGUOUS over the crate's implementations for a generic value.
  A service that is implemented but never added to a server gets no registration.
* Diesel: `diesel::table!` tables and `joinable!` relations of a generated `schema.rs`, model structs by their
  Diesel derives with `#[diesel(table_name = ..)]` or the naming convention, `#[diesel(belongs_to(..))]`, and
  `embed_migrations!` as ordered migration entries run by the caller of `run_pending_migrations`.
* SeaORM: `DeriveEntityModel` entities, `enum Relation` variants (`has_many` / `belongs_to`), and
  `ActiveModelBehavior` hooks.
* Look-alikes that are not the framework: a `Queryable` derive of another crate, a struct with no ORM derive, a
  home-made `table!` macro, text in a comment and in a string literal.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

GRPC, STORE, ENT = "crates/grpc/", "crates/store/", "crates/entities/"
PROTO = GRPC + "proto/helloworld.proto"
SERVER, LOUD = GRPC + "src/main.rs", GRPC + "src/loud.rs"
SCHEMA, MODELS, STORE_LIB = STORE + "src/schema.rs", STORE + "src/models.rs", STORE + "src/lib.rs"
LEGACY = STORE + "src/legacy.rs"
CAKE, FRUIT = ENT + "src/cake.rs", ENT + "src/fruit.rs"
MIG = STORE + "migrations/"

FILES = {
    "Cargo.toml":
        '[workspace]\nmembers = ["crates/grpc", "crates/store", "crates/entities"]\nresolver = "2"\n',
    # ---------------------------------------------------------------- tonic
    GRPC + "Cargo.toml":
        '[package]\nname = "grpc"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\ntonic = "0.12"\nprost = "0.13"\ntokio = { version = "1", features = ["full"] }\n\n'
        '[build-dependencies]\ntonic-build = "0.12"\n',
    GRPC + "build.rs":
        'fn main() -> Result<(), Box<dyn std::error::Error>> {\n'
        '    tonic_build::compile_protos("proto/helloworld.proto")?;\n    Ok(())\n}\n',
    PROTO: """\
syntax = "proto3";

package helloworld;

service Greeter {
  rpc SayHello (HelloRequest) returns (HelloReply);
  rpc SayGoodbye (HelloRequest) returns (HelloReply);
}

service Admin {
  rpc Shutdown (HelloRequest) returns (HelloReply);
}

message HelloRequest {
  string name = 1;
}

message HelloReply {
  string message = 1;
}
""",
    SERVER: """\
mod loud;

use tonic::transport::Server;
use tonic::{Request, Response, Status};

pub mod hello_world {
    tonic::include_proto!("helloworld");
}

use hello_world::admin_server::Admin;
use hello_world::greeter_server::{Greeter, GreeterServer};
use hello_world::{HelloReply, HelloRequest};

#[derive(Debug, Default)]
pub struct MyGreeter {}

#[tonic::async_trait]
impl Greeter for MyGreeter {
    async fn say_hello(&self, request: Request<HelloRequest>) -> Result<Response<HelloReply>, Status> {
        let reply = HelloReply { message: format!("Hello {}!", request.into_inner().name) };
        Ok(Response::new(reply))
    }

    async fn say_goodbye(&self, request: Request<HelloRequest>) -> Result<Response<HelloReply>, Status> {
        let reply = HelloReply { message: format!("Bye {}!", request.into_inner().name) };
        Ok(Response::new(reply))
    }
}

// implemented, but no server ever adds AdminServer::new(..): it is not reachable over gRPC
#[derive(Debug, Default)]
pub struct MyAdmin {}

#[tonic::async_trait]
impl Admin for MyAdmin {
    async fn shutdown(&self, _request: Request<HelloRequest>) -> Result<Response<HelloReply>, Status> {
        Err(Status::unimplemented("add_service(AdminServer::new(MyAdmin::default()))"))
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let addr = "[::1]:50051".parse()?;
    Server::builder()
        .add_service(GreeterServer::new(MyGreeter::default()))
        .serve(addr)
        .await?;
    Ok(())
}
""",
    LOUD: """use tonic::transport::Server;
use tonic::{Request, Response, Status};

use crate::hello_world::greeter_server::{Greeter, GreeterServer};
use crate::hello_world::{HelloReply, HelloRequest};

pub struct LoudGreeter {
    volume: u8,
}

impl LoudGreeter {
    pub fn new(volume: u8) -> Self {
        LoudGreeter { volume }
    }
}

#[tonic::async_trait]
impl Greeter for LoudGreeter {
    async fn say_hello(&self, request: Request<HelloRequest>) -> Result<Response<HelloReply>, Status> {
        let name = request.into_inner().name.to_uppercase();
        Ok(Response::new(HelloReply { message: format!("HELLO {name} x{}", self.volume) }))
    }

    async fn say_goodbye(&self, _request: Request<HelloRequest>) -> Result<Response<HelloReply>, Status> {
        Err(Status::unimplemented("never says goodbye"))
    }
}

pub async fn serve_loud() -> Result<(), tonic::transport::Error> {
    let addr = "[::1]:50052".parse().unwrap();
    Server::builder()
        .add_service(GreeterServer::new(LoudGreeter::new(11)))
        .serve(addr)
        .await
}

// the implementation is a struct literal
pub async fn serve_literal() -> Result<(), tonic::transport::Error> {
    let addr = "[::1]:50053".parse().unwrap();
    Server::builder()
        .add_service(GreeterServer::new(LoudGreeter { volume: 3 }))
        .serve(addr)
        .await
}

// the implementation is whatever the caller passes in: either of the crate's two Greeter impls
pub async fn serve_any<G: Greeter>(greeter: G) -> Result<(), tonic::transport::Error> {
    let addr = "[::1]:50053".parse().unwrap();
    Server::builder()
        .add_service(GreeterServer::new(greeter))
        .serve(addr)
        .await
}
""",
    # ---------------------------------------------------------------- Diesel
    STORE + "Cargo.toml":
        '[package]\nname = "store"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\ndiesel = { version = "2.2", features = ["postgres"] }\ndiesel_migrations = "2.2"\n'
        'serde = { version = "1", features = ["derive"] }\nother_orm = "0.3"\n',
    STORE + "diesel.toml": '[print_schema]\nfile = "src/schema.rs"\n',
    MIG + "00000000000000_diesel_initial_setup/up.sql": "CREATE OR REPLACE FUNCTION diesel_manage_updated_at() ...;\n",
    MIG + "00000000000000_diesel_initial_setup/down.sql": "DROP FUNCTION IF EXISTS diesel_manage_updated_at();\n",
    MIG + "2024-01-10-120000_create_users/up.sql": "CREATE TABLE users (id SERIAL PRIMARY KEY, name VARCHAR NOT NULL);\n",
    MIG + "2024-01-10-120000_create_users/down.sql": "DROP TABLE users;\n",
    MIG + "2024-02-03-090000_create_posts/up.sql":
        "CREATE TABLE posts (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users (id), title VARCHAR);\n",
    STORE_LIB: """\
pub mod joins;
pub mod legacy;
pub mod models;
pub mod schema;

use diesel::pg::PgConnection;
use diesel_migrations::{embed_migrations, EmbeddedMigrations, MigrationHarness};

pub const MIGRATIONS: EmbeddedMigrations = embed_migrations!("migrations");

pub fn migrate(conn: &mut PgConnection) {
    conn.run_pending_migrations(MIGRATIONS).expect("migrations failed");
}
""",
    # a `joinable!` kept apart from the schema, in a file that sorts before it
    STORE + "src/joins.rs": "diesel::joinable!(posts -> users (editor_id));\n",
    SCHEMA: """\
// @generated automatically by Diesel CLI.

diesel::table! {
    users (id) {
        id -> Int4,
        name -> Varchar,
    }
}

diesel::table! {
    posts (id) {
        id -> Int4,
        user_id -> Int4,
        title -> Varchar,
    }
}

diesel::joinable!(posts -> users (user_id));

diesel::allow_tables_to_appear_in_same_query!(posts, users,);
""",
    MODELS: """\
use diesel::prelude::*;
use serde::Serialize;

use crate::schema::{posts, users};

#[derive(Queryable, Selectable, Identifiable, Serialize)]
#[diesel(table_name = users)]
pub struct User {
    pub id: i32,
    pub name: String,
}

#[derive(Insertable)]
#[diesel(table_name = crate::schema::users)]
pub struct NewUser<'a> {
    pub name: &'a str,
}

#[derive(Queryable, Identifiable, Associations)]
#[diesel(belongs_to(User))]
#[diesel(table_name = posts)]
pub struct Post {
    pub id: i32,
    pub user_id: i32,
    pub title: String,
}

// no table_name: Diesel's convention is the snake_case plural of the struct name
#[derive(Queryable)]
pub struct AuditEntry {
    pub id: i32,
    pub note: String,
}

// a plain DTO: serde only, never an entity
#[derive(Debug, Clone, Serialize)]
pub struct UserView {
    pub name: String,
}
""",
    # nothing in this file is Diesel: another crate's Queryable derive and a home-made table! macro
    LEGACY: """\
use other_orm::Queryable;

#[derive(Queryable)]
pub struct LegacyRow {
    pub id: i64,
}

macro_rules! table {
    ($name:ident { $($col:ident),* }) => {
        pub const COLUMNS: &[&str] = &[$(stringify!($col)),*];
    };
}

table! {
    ledger { id, amount }
}

// diesel::table! { ghosts (id) { id -> Int4, } }
pub const DOC: &str = "diesel::joinable!(ghosts -> users (user_id));";
pub const SCHEMA_DOC: &str = "diesel::table! { phantom (id) { id -> Int4, } }";
pub const MIGRATE_DOC: &str = "diesel_migrations::embed_migrations!()";
pub const HOME: &str = "https://example.org/legacy"; // a `//` inside a string is not a comment
""",
    # ---------------------------------------------------------------- SeaORM
    ENT + "Cargo.toml":
        '[package]\nname = "entities"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\nsea-orm = { version = "1.0", features = ["sqlx-postgres", "runtime-tokio-rustls"] }\n',
    ENT + "src/lib.rs": "pub mod cake;\npub mod fruit;\n",
    CAKE: """\
use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, DeriveEntityModel)]
#[sea_orm(table_name = "cake")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i32,
    pub name: String,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {
    #[sea_orm(has_many = "super::fruit::Entity")]
    Fruit,
}

impl Related<super::fruit::Entity> for Entity {
    fn to() -> RelationDef {
        Relation::Fruit.def()
    }
}

impl ActiveModelBehavior for ActiveModel {
    fn before_save(self, _insert: bool) -> Result<Self, DbErr> {
        Ok(self)
    }

    fn after_delete(self) -> Result<Self, DbErr> {
        Ok(self)
    }
}
""",
    FRUIT: """\
use sea_orm::entity::prelude::*;

#[derive(Clone, Debug, PartialEq, DeriveEntityModel)]
#[sea_orm(table_name = "fruit")]
pub struct Model {
    #[sea_orm(primary_key)]
    pub id: i32,
    pub name: String,
    pub cake_id: Option<i32>,
}

#[derive(Copy, Clone, Debug, EnumIter, DeriveRelation)]
pub enum Relation {
    #[sea_orm(
        belongs_to = "super::cake::Entity",
        from = "Column::CakeId",
        to = "super::cake::Column::Id"
    )]
    Cake,
}

impl Related<super::cake::Entity> for Entity {
    fn to() -> RelationDef {
        Relation::Cake.def()
    }
}

impl ActiveModelBehavior for ActiveModel {}
""",
}


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw12-rust-persistence")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw12-rust-persistence")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


GREETER = PROTO + "#helloworld.Greeter"


def _regs(framework, fw, kind):
    return [r for r in framework["population"]["registrations"] if r["framework"] == fw and r["kind"] == kind]


def _decls(framework, fw, kind):
    return [d for d in framework["population"]["declarations"] if d["framework"] == fw and d["kind"] == kind]


def _rels(framework, fw, kind):
    return [r for r in framework["population"]["relations"] if r["framework"] == fw and r["kind"] == kind]


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if marker in ln)


def test_each_crate_detects_its_own_framework(framework):
    got = sorted((d["framework"], d["scope"], d["status"]) for d in framework["population"]["detections"])
    assert got == [("diesel", "crates/store", "EXACT"), ("sea_orm", "crates/entities", "EXACT"),
                   ("tokio", "crates/grpc", "EXACT"), ("tonic", "crates/grpc", "EXACT")]


# ---------------------------------------------------------------------------------------------------- tonic
def test_tonic_add_service_registers_every_idl_method(framework):
    regs = _regs(framework, "tonic", "RPC_IMPLEMENTATION")
    got = sorted((r["site"]["caller_symbol"], r["site"]["line"], r["attributes"]["rpc"]["method"], r["status"],
                  r["target"].get("symbol") or tuple(r["target"]["candidates"])) for r in regs)
    main, loud = SERVER + "#", LOUD + "#"

    def both(method):
        return (loud + "LoudGreeter." + method, main + "MyGreeter." + method)

    assert got == sorted([
        # GreeterServer::new(MyGreeter::default())
        (main + "main", _line(SERVER, ".add_service("), "SayHello", "EXACT", main + "MyGreeter.say_hello"),
        (main + "main", _line(SERVER, ".add_service("), "SayGoodbye", "EXACT", main + "MyGreeter.say_goodbye"),
        # GreeterServer::new(LoudGreeter::new(11))
        (loud + "serve_loud", _line(LOUD, "LoudGreeter::new(11)"), "SayHello", "EXACT", loud + "LoudGreeter.say_hello"),
        (loud + "serve_loud", _line(LOUD, "LoudGreeter::new(11)"), "SayGoodbye", "EXACT",
         loud + "LoudGreeter.say_goodbye"),
        # GreeterServer::new(LoudGreeter { volume: 3 }): a struct literal names its type
        (loud + "serve_literal", _line(LOUD, "LoudGreeter { volume: 3 }"), "SayHello", "EXACT",
         loud + "LoudGreeter.say_hello"),
        (loud + "serve_literal", _line(LOUD, "LoudGreeter { volume: 3 }"), "SayGoodbye", "EXACT",
         loud + "LoudGreeter.say_goodbye"),
        # GreeterServer::new(greeter) with `greeter: G` where `G: Greeter`: either implementation
        (loud + "serve_any", _line(LOUD, "GreeterServer::new(greeter)"), "SayHello", "AMBIGUOUS", both("say_hello")),
        (loud + "serve_any", _line(LOUD, "GreeterServer::new(greeter)"), "SayGoodbye", "AMBIGUOUS",
         both("say_goodbye")),
    ])
    for r in regs:
        rpc = r["attributes"]["rpc"]
        assert r["provenance"]["rule"] == "tonic.add_service", r
        assert (rpc["protocol"], rpc["service"], rpc["service_id"], rpc["idl_file"]) == \
            ("grpc", "helloworld.Greeter", GREETER, PROTO), r
        assert rpc["idl_method"] == GREETER + "." + rpc["method"], r
        assert rpc["generated_module"] == "grpc::hello_world::greeter_server", r
        assert r["site"]["registrar"] == "grpc::hello_world::greeter_server::GreeterServer::new", r


def test_tonic_impl_type_is_the_constructed_value(framework):
    by_caller = {}
    for r in _regs(framework, "tonic", "RPC_IMPLEMENTATION"):
        rpc = r["attributes"]["rpc"]
        by_caller.setdefault(r["site"]["caller_symbol"].split("#")[1], set()).add(
            (rpc["impl_type_status"], rpc.get("impl_type")))
    assert by_caller == {
        "main": {("EXACT", SERVER + "#MyGreeter")},
        "serve_loud": {("EXACT", LOUD + "#LoudGreeter")},
        "serve_literal": {("EXACT", LOUD + "#LoudGreeter")},
        "serve_any": {("AMBIGUOUS", None)},
    }


def test_tonic_exact_implementations_implement_the_idl_method(framework):
    got = sorted((r["src"], r["dst"], r["status"]) for r in _rels(framework, "tonic", "RPC_IMPLEMENTS"))
    assert got == sorted([
        (SERVER + "#MyGreeter.say_hello", GREETER + ".SayHello", "EXACT"),
        (SERVER + "#MyGreeter.say_goodbye", GREETER + ".SayGoodbye", "EXACT"),
        # one relation per registration: LoudGreeter is served by `serve_loud` and by `serve_literal`
        (LOUD + "#LoudGreeter.say_hello", GREETER + ".SayHello", "EXACT"),
        (LOUD + "#LoudGreeter.say_goodbye", GREETER + ".SayGoodbye", "EXACT"),
        (LOUD + "#LoudGreeter.say_hello", GREETER + ".SayHello", "EXACT"),
        (LOUD + "#LoudGreeter.say_goodbye", GREETER + ".SayGoodbye", "EXACT"),
    ])


def test_tonic_idl_services_are_declared_and_an_unregistered_service_has_no_registration(framework):
    services = {d["symbol"]: [m["name"] for m in d["attributes"]["methods"]]
                for d in _decls(framework, "tonic", "IDL_SERVICE")}
    assert services == {GREETER: ["SayHello", "SayGoodbye"], PROTO + "#helloworld.Admin": ["Shutdown"]}
    # `impl Admin for MyAdmin` exists, but no server adds AdminServer: nothing serves it
    pop = framework["population"]
    text = json.dumps([pop["registrations"], pop["relations"]])
    assert "MyAdmin" not in text and "Shutdown" not in text and "helloworld.Admin" not in text


def test_tonic_generated_modules_are_reported_absent(framework):
    rows = sorted((d["raw"], d["expected_module"]) for d in framework["population"]["diagnostics"]
                  if d["framework"] == "tonic" and d.get("reason") == "generated_absent")
    assert rows == [(PROTO + "#helloworld.Admin", "grpc::hello_world::admin_server"),
                    (GREETER, "grpc::hello_world::greeter_server")]


# ---------------------------------------------------------------------------------------------------- Diesel
def test_diesel_tables_and_models_are_entities(framework):
    decls = _decls(framework, "diesel", "ORM_ENTITY")
    got = sorted((d["symbol"], d["attributes"]["entity_kind"], d["attributes"]["table"],
                  d["attributes"]["table_status"], d["attributes"].get("table_entity")) for d in decls)
    users, posts = SCHEMA + "#users", SCHEMA + "#posts"
    assert got == sorted([
        (users, "table", "users", "EXACT", None),
        (posts, "table", "posts", "EXACT", None),
        (MODELS + "#User", "model", "users", "EXACT", users),          # #[diesel(table_name = users)]
        (MODELS + "#NewUser", "model", "users", "EXACT", users),       # #[diesel(table_name = crate::schema::users)]
        (MODELS + "#Post", "model", "posts", "EXACT", posts),
        (MODELS + "#AuditEntry", "model", "audit_entries", "PARTIAL", None),   # naming convention, no such table!
    ])
    by_symbol = {d["symbol"]: d["attributes"] for d in decls}
    assert sorted(by_symbol[users]["fields"]) == ["id", "name"]
    assert sorted(by_symbol[posts]["fields"]) == ["id", "title", "user_id"]
    assert sorted(by_symbol[MODELS + "#Post"]["fields"]) == ["id", "title", "user_id"]
    assert by_symbol[MODELS + "#Post"]["derives"] == ["Associations", "Identifiable", "Queryable"]
    assert by_symbol[MODELS + "#NewUser"]["derives"] == ["Insertable"]
    assert by_symbol[MODELS + "#AuditEntry"]["table_source"] == "naming_convention"


def test_diesel_joinable_and_belongs_to_are_relations(framework):
    got = sorted((r["src"], r["dst"], r["attributes"]["cardinality"], r["attributes"]["fk"], r["status"])
                 for r in _rels(framework, "diesel", "ORM_RELATION"))
    assert got == sorted([
        (SCHEMA + "#posts", SCHEMA + "#users", "many_to_one", "user_id", "EXACT"),   # joinable!(posts -> users (user_id))
        # the same in joins.rs, which is read before schema.rs: the tables are those of schema.rs all the same
        (SCHEMA + "#posts", SCHEMA + "#users", "many_to_one", "editor_id", "EXACT"),
        (MODELS + "#Post", MODELS + "#User", "many_to_one", "user_id", "EXACT"),     # #[diesel(belongs_to(User))]
    ])


def test_diesel_generated_schema_file_is_declared(framework):
    gen = _decls(framework, "diesel", "GENERATED_FILE")
    assert [(d["symbol"], d["attributes"]["generator_family"]) for d in gen] == [(SCHEMA, "diesel")]
    assert gen[0]["attributes"]["linked"] == [SCHEMA + "#posts", SCHEMA + "#users"]


def test_diesel_embedded_migrations_are_ordered_entries(framework):
    regs = sorted(_regs(framework, "diesel", "RUNTIME_ENTRY"), key=lambda r: r["order"])
    names = ["00000000000000_diesel_initial_setup", "2024-01-10-120000_create_users", "2024-02-03-090000_create_posts"]
    assert [(r["order"], r["status"], r["target"]["symbol"]) for r in regs] == \
        [(i, "EXACT", MIG + n + "/up.sql") for i, n in enumerate(names, 1)]
    for r, name in zip(regs, names):
        entry = r["attributes"]["entry"]
        assert r["provenance"]["rule"] == "diesel.embed_migrations", r
        assert r["site"]["file"] == STORE_LIB and r["site"]["line"] == _line(STORE_LIB, "embed_migrations!("), r
        assert r["site"]["caller_symbol"] == STORE_LIB + "#MIGRATIONS", r
        assert (entry["entry_kind"], entry["name"], entry["directory"]) == ("migration", name, MIG.rstrip("/")), r
        # `conn.run_pending_migrations(MIGRATIONS)` in `migrate`
        assert entry["runners"] == [STORE_LIB + "#migrate"], r
        assert entry.get("down") == (MIG + name + "/down.sql" if "create_posts" not in name else None), r
    assert [r["attributes"]["entry"]["version"] for r in regs] == \
        ["00000000000000", "2024-01-10-120000", "2024-02-03-090000"]


def test_diesel_look_alikes_are_not_entities(framework):
    pop = framework["population"]
    text = json.dumps([pop["registrations"], pop["relations"], pop["declarations"]])
    # other_orm's Queryable derive, a serde-only DTO, a home-made `table!` macro, and `diesel::table!` /
    # `diesel::joinable!` text inside a comment and a string literal
    for name in ("LegacyRow", "UserView", "ledger", "ghosts", "COLUMNS", "phantom"):
        assert name not in text, name
    # nor do the macros named inside string literals leave a diagnostics row
    assert not [d for d in pop["diagnostics"] if "ghosts" in json.dumps(d) or "phantom" in json.dumps(d)]
    assert not [d for d in pop["diagnostics"] if d["site"]["file"] == LEGACY and "embed_migrations" in json.dumps(d)]
    assert not [d for d in pop["declarations"] if d["evidence"]["file"] == LEGACY]
    unproven = [(d["kind"], d["raw"], d["site"]["line"]) for d in pop["diagnostics"]
                if d.get("reason") == "registrar_unproven" and d["site"]["file"] == LEGACY]
    assert unproven == [("ORM_ENTITY", "table!", _line(LEGACY, "table! {"))]


# ---------------------------------------------------------------------------------------------------- SeaORM
def test_sea_orm_entities(framework):
    got = sorted((d["symbol"], d["attributes"]["table"], d["attributes"]["table_status"],
                  d["attributes"]["entity_module"], tuple(sorted(d["attributes"]["fields"])))
                 for d in _decls(framework, "sea_orm", "ORM_ENTITY"))
    assert got == [
        (CAKE + "#Model", "cake", "EXACT", "entities::cake", ("id", "name")),
        (FRUIT + "#Model", "fruit", "EXACT", "entities::fruit", ("cake_id", "id", "name")),
    ]


def test_sea_orm_relation_variants(framework):
    got = sorted((r["src"], r["dst"], r["attributes"]["variant"], r["attributes"]["cardinality"],
                  r["attributes"].get("fk"), r["attributes"]["owning_side"], r["status"])
                 for r in _rels(framework, "sea_orm", "ORM_RELATION"))
    assert got == [
        # #[sea_orm(has_many = "super::fruit::Entity")] Fruit
        (CAKE + "#Model", FRUIT + "#Model", "Fruit", "one_to_many", None, False, "EXACT"),
        # #[sea_orm(belongs_to = "super::cake::Entity", from = "Column::CakeId", ..)] Cake
        (FRUIT + "#Model", CAKE + "#Model", "Cake", "many_to_one", "cake_id", True, "EXACT"),
    ]


def test_sea_orm_active_model_behavior_hooks(framework):
    hooks = _regs(framework, "sea_orm", "LIFECYCLE_HOOK")
    got = sorted((r["target"]["symbol"], r["attributes"]["lifecycle"]["phase"], r["attributes"]["lifecycle"]["owner"],
                  r["status"], r["provenance"]["rule"]) for r in hooks)
    # the empty `impl ActiveModelBehavior for ActiveModel {}` of fruit declares no hook
    assert got == [
        (CAKE + "#ActiveModel.after_delete", "after_delete", CAKE + "#Model", "EXACT", "sea_orm.after_delete"),
        (CAKE + "#ActiveModel.before_save", "before_save", CAKE + "#Model", "EXACT", "sea_orm.before_save"),
    ]
    life = sorted((r["src"], r["dst"], r["attributes"]["phase"])
                  for r in _rels(framework, "sea_orm", "FRAMEWORK_LIFECYCLE"))
    assert life == [(CAKE + "#Model", CAKE + "#ActiveModel.after_delete", "after_delete"),
                    (CAKE + "#Model", CAKE + "#ActiveModel.before_save", "before_save")]


def test_declaration_totals(framework):
    assert framework["summary"]["declarations_by_kind"] == {"GENERATED_FILE": 1, "IDL_SERVICE": 2, "ORM_ENTITY": 8}
