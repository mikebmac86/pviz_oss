# SPDX-License-Identifier: AGPL-3.0-only
"""Regression: Rust routes registered through a method-router value were all lost.

`Router::new().route("/h", get(h))` (Axum), `Route::new().at("/h", get(h))` (Poem), `.route("/m", web::get().to(h))`
and `web::resource("/u").route(web::post().to(h))` (Actix Web) and `OpenApiService::new(Api, ..)` (poem-openapi)
make the Rust adapter mark its sites (`_spec`, `record_root`, `_raw_args`). `imperative.Site` is a slotted
dataclass that had no such fields, so the first of these calls in a repository raised AttributeError and the
whole imperative Rust adapter returned nothing: no Axum, Poem or Warp route, Actix attribute routes without their
mount, and only a low-severity entry in `meta.pipeline_degradations` to show for it.

One inline Cargo workspace with one crate per web framework, analyzed once.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

AX, ACT, RKT, POEM, WARP, PLAIN = ("crates/axum-api/", "crates/actix-api/", "crates/rocket-api/", "crates/poem-api/",
                                   "crates/warp-api/", "crates/plain/")
AX_MAIN, AX_HANDLERS, AX_LOCAL = AX + "src/main.rs", AX + "src/handlers.rs", AX + "src/local.rs"
ACT_MAIN = ACT + "src/main.rs"
RKT_MAIN, RKT_ADMIN = RKT + "src/main.rs", RKT + "src/admin.rs"
POEM_MAIN = POEM + "src/main.rs"
WARP_MAIN = WARP + "src/main.rs"
PLAIN_LIB = PLAIN + "src/lib.rs"


def _cargo(name, deps):
    return f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n{deps}'


FILES = {
    "Cargo.toml":
        '[workspace]\nmembers = ["crates/axum-api", "crates/actix-api", "crates/rocket-api", "crates/poem-api", '
        '"crates/warp-api", "crates/plain"]\nresolver = "2"\n',
    # ---------------------------------------------------------------- Axum
    AX + "Cargo.toml": _cargo("axum-api", 'axum = "0.7"\ntokio = { version = "1", features = ["full"] }\n'),
    AX_MAIN: """\
mod handlers;
mod local;

use axum::extract::Request;
use axum::middleware::{self, Next};
use axum::response::Response;
use axum::routing::{get, post};
use axum::Router;

async fn health() -> &'static str {
    "ok"
}

async fn auth(request: Request, next: Next) -> Response {
    next.run(request).await
}

fn api() -> Router {
    Router::new()
        .route("/users", get(handlers::list_users).post(handlers::create_user))
        .route("/users/:id", get(handlers::get_user))
        .route("/login", post(handlers::login))
        .route(
            "/users/:id/roles",
            get(handlers::list_roles).put(handlers::set_roles).delete(handlers::clear_roles).patch(handlers::add_role),
        )
}

#[tokio::main]
async fn main() {
    let app = Router::new()
        .route("/health", get(health))
        .route("/inline", get(|| async { "inline" }))
        .nest("/api", api())
        .layer(middleware::from_fn(auth));
    let listener = tokio::net::TcpListener::bind("0.0.0.0:3000").await.unwrap();
    axum::serve(listener, app).await.unwrap();
    let _ = local::build();
}
""",
    AX_HANDLERS: """\
pub async fn list_users() -> &'static str {
    "[]"
}

pub async fn create_user() -> &'static str {
    "created"
}

pub async fn get_user() -> &'static str {
    "{}"
}

pub async fn login() -> &'static str {
    "token"
}

pub async fn list_roles() -> &'static str {
    "[]"
}

pub async fn set_roles() -> &'static str {
    "ok"
}

pub async fn clear_roles() -> &'static str {
    "ok"
}

pub async fn add_role() -> &'static str {
    "ok"
}
""",
    # not Axum: a home-made router with the same method names, and a local `get`
    AX_LOCAL: """\
pub struct Router {
    routes: Vec<(String, fn())>,
}

impl Router {
    pub fn new() -> Self {
        Router { routes: Vec::new() }
    }

    pub fn route(mut self, path: &str, handler: fn()) -> Self {
        self.routes.push((path.to_string(), handler));
        self
    }
}

fn get(handler: fn()) -> fn() {
    handler
}

fn local_handler() {}

pub fn build() -> Router {
    // Router::new().route("/commented", get(local_handler));
    Router::new().route("/local", get(local_handler))
}
""",
    # ---------------------------------------------------------------- Actix Web
    ACT + "Cargo.toml": _cargo("actix-api", 'actix-web = "4"\n'),
    ACT_MAIN: """\
use actix_web::{delete, get, post, route, web, App, HttpResponse, HttpServer, Responder};

#[get("/")]
async fn index() -> impl Responder {
    HttpResponse::Ok().body("index")
}

#[post("/echo")]
async fn echo(body: String) -> impl Responder {
    HttpResponse::Ok().body(body)
}

#[get("/items/{id}")]
async fn get_item(path: web::Path<u32>) -> impl Responder {
    HttpResponse::Ok().body(path.into_inner().to_string())
}

#[route("/multi", method = "GET", method = "HEAD")]
async fn multi() -> impl Responder {
    HttpResponse::Ok().finish()
}

// declared but never passed to `.service(..)`
#[delete("/orphan")]
async fn orphan() -> impl Responder {
    HttpResponse::NoContent().finish()
}

async fn manual() -> impl Responder {
    HttpResponse::Ok().body("manual")
}

async fn upload() -> impl Responder {
    HttpResponse::Ok().body("upload")
}

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    HttpServer::new(|| {
        App::new()
            .service(index)
            .service(echo)
            .service(web::scope("/api").service(get_item).service(multi))
            .route("/manual", web::get().to(manual))
            .service(web::resource("/upload").route(web::post().to(upload)))
    })
    .bind(("127.0.0.1", 8080))?
    .run()
    .await
}
""",
    # ---------------------------------------------------------------- Rocket
    RKT + "Cargo.toml": _cargo("rocket-api", 'rocket = "0.5"\n'),
    RKT_MAIN: """\
#[macro_use]
extern crate rocket;

mod admin;

#[get("/")]
fn index() -> &'static str {
    "Hello, world!"
}

#[get("/hello/<name>?<loud>")]
fn hello(name: &str, loud: Option<bool>) -> String {
    if loud.unwrap_or(false) {
        name.to_uppercase()
    } else {
        name.to_string()
    }
}

#[post("/items", data = "<item>")]
fn create(item: String) -> String {
    item
}

// a route that no `mount` lists
#[get("/unmounted")]
fn unmounted() -> &'static str {
    "never served"
}

#[launch]
fn rocket() -> _ {
    rocket::build()
        .mount("/", routes![index, hello])
        .mount("/api", routes![create, admin::stats])
}
""",
    RKT_ADMIN: """\
use rocket::get;

#[get("/stats")]
pub fn stats() -> &'static str {
    "stats"
}
""",
    # ---------------------------------------------------------------- Poem
    POEM + "Cargo.toml":
        _cargo("poem-api", 'poem = "3"\npoem-openapi = "5"\ntokio = { version = "1", features = ["full"] }\n'),
    POEM_MAIN: """\
use poem::listener::TcpListener;
use poem::web::Path;
use poem::{get, handler, Route, Server};
use poem_openapi::payload::PlainText;
use poem_openapi::{OpenApi, OpenApiService};

#[handler]
fn hello(Path(name): Path<String>) -> String {
    format!("hello: {name}")
}

struct Api;

#[OpenApi(prefix_path = "/v1")]
impl Api {
    #[oai(path = "/ping", method = "get")]
    async fn ping(&self) -> PlainText<&'static str> {
        PlainText("pong")
    }

    #[oai(path = "/items", method = "post")]
    async fn create_item(&self) -> PlainText<String> {
        PlainText("created".to_string())
    }
}

#[tokio::main]
async fn main() -> Result<(), std::io::Error> {
    let api_service = OpenApiService::new(Api, "Demo", "1.0").server("http://localhost:3000/api");
    let app = Route::new()
        .at("/hello/:name", get(hello))
        .nest("/api", api_service);
    Server::new(TcpListener::bind("0.0.0.0:3000")).run(app).await
}
""",
    # ---------------------------------------------------------------- Warp
    WARP + "Cargo.toml": _cargo("warp-api", 'warp = "0.3"\ntokio = { version = "1", features = ["full"] }\n'),
    WARP_MAIN: """\
use warp::Filter;

fn greet(name: String) -> String {
    format!("Hello, {name}!")
}

async fn create_todo() -> Result<impl warp::Reply, warp::Rejection> {
    Ok(warp::reply::json(&"created"))
}

fn double(n: u32) -> u32 {
    n * 2
}

#[tokio::main]
async fn main() {
    let hello = warp::path("hello")
        .and(warp::path::param())
        .and(warp::get())
        .map(greet);
    let todos = warp::path("todos")
        .and(warp::post())
        .and_then(create_todo);
    // not a filter chain: an iterator adapter
    let doubled: Vec<u32> = vec![1, 2, 3].into_iter().map(double).collect();
    println!("{doubled:?}");
    warp::serve(hello.or(todos)).run(([127, 0, 0, 1], 3030)).await;
}
""",
    # ---------------------------------------------------------------- a crate with no web framework
    PLAIN + "Cargo.toml": _cargo("plain", 'cache_macros = "0.1"\n'),
    PLAIN_LIB: """\
use cache_macros::get;

// a caching attribute of another crate that happens to be called `get`
#[get("/not/a/route")]
pub fn cached_value() -> u32 {
    42
}
""",
}


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw15-rust-routes")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw15-rust-routes")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    # the adapter ran to its end: nothing of the framework stage is recorded as failed
    assert not [d for d in bundle["meta"].get("pipeline_degradations") or [] if "framework" in json.dumps(d)]
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


def test_placeholder(framework):
    assert framework
@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw17-rust-method-routers")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw17-rust-method-routers")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    # the adapter ran to its end: nothing of the framework stage is recorded as failed
    assert not [d for d in bundle["meta"].get("pipeline_degradations") or [] if "framework" in json.dumps(d)]
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


def _routes(framework, fw):
    regs = [r for r in framework["population"]["registrations"]
            if r["framework"] == fw and r["kind"] == "ROUTE_HANDLER"]
    return sorted((r["attributes"]["route"]["method"], r["attributes"]["route"]["path"],
                   r["attributes"]["route"]["path_status"], r["target"]["symbol"], r["status"]) for r in regs)


def _route(framework, symbol):
    return [r for r in framework["population"]["registrations"]
            if r["kind"] == "ROUTE_HANDLER" and r["target"].get("symbol") == symbol]


def _has(framework, fw, method, path, symbol_end, path_status="EXACT"):
    return any(r[0] == method and r[1] == path and r[2] == path_status and r[3].endswith(symbol_end) and r[4] == "EXACT"
               for r in _routes(framework, fw))


def test_axum_method_router_routes_are_reported(framework):
    assert _has(framework, "axum", "GET", "/health", "main.rs#health")
    assert any(r[0] == "GET" and r[1] == "/inline" and "<closure" in r[3] for r in _routes(framework, "axum"))
    # `get(list_users).post(create_user)`: one route per method of the chained method router
    by_target = {r[3].rsplit("#", 1)[-1]: r for r in _routes(framework, "axum")}
    assert by_target["list_users"][0] == "GET" and by_target["create_user"][0] == "POST"
    assert by_target["get_user"][0] == "GET" and by_target["get_user"][1].endswith("/users/:id")
    assert by_target["login"][0] == "POST"


def test_a_method_router_chaining_four_methods_is_one_route_per_method(framework):
    """`get(list_roles).put(set_roles).delete(clear_roles).patch(add_role)`: the Rust helper counted each receiver of
    the chain as one more nesting level, so the head `get(list_roles)` lost its handler and the route was recorded
    with an unknown method and no handler at all (found 2026-12-02 with three chained methods)."""
    by_target = {r[3].rsplit("#", 1)[-1]: r for r in _routes(framework, "axum")}
    for handler, method in (("list_roles", "GET"), ("set_roles", "PUT"), ("clear_roles", "DELETE"), ("add_role", "PATCH")):
        assert by_target[handler][0] == method and by_target[handler][1].endswith("/users/:id/roles"), by_target
        assert by_target[handler][4] == "EXACT", by_target[handler]


def test_actix_builder_routes_are_reported_beside_the_attribute_routes(framework):
    assert _has(framework, "actix_web", "GET", "/manual", "#manual")          # .route(p, web::get().to(h))
    assert _has(framework, "actix_web", "POST", "/upload", "#upload")         # web::resource(p).route(web::post().to(h))
    # and the attribute routes are composed under their mounts again
    assert _has(framework, "actix_web", "GET", "/api/items/{id}", "#get_item")
    assert _has(framework, "actix_web", "GET", "/", "#index")


def test_poem_routes_and_the_mounted_openapi_service(framework):
    assert _has(framework, "poem", "GET", "/hello/:name", "#hello")           # Route::new().at(p, get(h))
    assert _has(framework, "poem", "GET", "/api/v1/ping", "#Api.ping")        # nest("/api", OpenApiService) + prefix_path
    assert _has(framework, "poem", "POST", "/api/v1/items", "#Api.create_item")


def test_warp_filter_routes_survive_in_the_same_repository(framework):
    targets = {r[3].rsplit("#", 1)[-1] for r in _routes(framework, "warp")}
    assert {"greet", "create_todo"} <= targets


def test_a_local_router_with_the_same_shape_registers_nothing(framework):
    assert not [r for r in framework["population"]["registrations"]
                if r["kind"] == "ROUTE_HANDLER" and (r["site"].get("file") == AX_LOCAL or AX_LOCAL in str(r["target"].get("symbol")))]
    assert not [r for r in framework["population"]["registrations"] if (r["site"].get("file") or "").startswith(PLAIN)]


def test_a_router_nested_as_a_function_result_is_under_the_nest_prefix(framework):
    """`.nest("/api", api())` where `fn api() -> Router` builds one router: its routes are `/api/..`. The mounted
    value was not linked to the router the function builds, so they were `/{?}/users` (PARTIAL)."""
    assert _has(framework, "axum", "GET", "/api/users", "handlers.rs#list_users")
    assert _has(framework, "axum", "POST", "/api/users", "handlers.rs#create_user")
    assert _has(framework, "axum", "GET", "/api/users/:id", "handlers.rs#get_user")
    assert _has(framework, "axum", "POST", "/api/login", "handlers.rs#login")
    scopes = [r["attributes"]["scope"] for r in framework["population"]["registrations"]
              if r["framework"] == "axum" and r["kind"] == "ROUTE_SCOPE"]
    assert [(sc["prefix"], sc["prefix_status"], sc["mount_status"]) for sc in scopes] == [("/api", "EXACT", "EXACT")]


def test_a_middleware_adapter_named_through_a_self_import_wraps_the_repository_function(framework):
    """`use axum::middleware::{self, Next};` then `.layer(middleware::from_fn(auth))`: `middleware` is the module
    `axum::middleware`. The `{self}` import was not read as that, so the layer was an unknown external value
    instead of the repository's `auth`."""
    layers = [r for r in framework["population"]["registrations"] if r["framework"] == "axum" and r["kind"] == "MIDDLEWARE"]
    assert [(r["status"], (r.get("target") or {}).get("symbol")) for r in layers] == [("EXACT", AX_MAIN + "#auth")], layers
