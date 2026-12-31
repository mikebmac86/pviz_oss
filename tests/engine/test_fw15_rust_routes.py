# SPDX-License-Identifier: AGPL-3.0-only
"""Framework adapter coverage: Rust attribute-macro routes (`analyzer/framework/rust_declarative.py`) and the
receiver-chain forms of the imperative Rust adapter (`analyzer/framework/rust_adapter.py`).

One inline Cargo workspace with one crate per web framework, analyzed once. Covered behaviours:

* Actix Web: `#[get("/p")]` / `#[post]` / `#[route(.., method = ..)]` attribute routes composed under the
  `App` / `web::scope("/api")` they are `.service(..)`d in, and a route fn that is never mounted.
* Rocket: `#[get("/p/<x>")]` routes (crate-wide `#[macro_use] extern crate rocket;` and an explicit
  `use rocket::get`) composed under `.mount("/base", routes![..])`, an unmounted route, `#[launch]`.
* poem-openapi: `#[OpenApi(prefix_path = ..)]` + `#[oai(path = .., method = ..)]` methods of a library crate
  whose service is mounted elsewhere (mount prefix unknown).
* Warp: `warp::path("x").and(warp::get()).map(h)` filter chains.
* Look-alikes that are not routes: `Iterator::map`, an attribute named `get` of another crate.

Not exercised here: the method-router forms `.route(p, get(h))` / `.at(p, get(h))` (Axum, Poem, Actix
builder) and `OpenApiService::new(..)`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ACT, RKT, POEM, WARP, PLAIN = ("crates/actix-api/", "crates/rocket-api/", "crates/poem-api/", "crates/warp-api/",
                               "crates/plain/")
ACT_MAIN = ACT + "src/main.rs"
RKT_MAIN, RKT_ADMIN = RKT + "src/main.rs", RKT + "src/admin.rs"
POEM_LIB = POEM + "src/lib.rs"
WARP_MAIN = WARP + "src/main.rs"
PLAIN_LIB = PLAIN + "src/lib.rs"


def _cargo(name, deps):
    return f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n{deps}'


FILES = {
    "Cargo.toml":
        '[workspace]\nmembers = ["crates/actix-api", "crates/rocket-api", "crates/poem-api", "crates/warp-api", '
        '"crates/plain"]\nresolver = "2"\n',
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

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    HttpServer::new(|| {
        App::new()
            .service(index)
            .service(echo)
            .service(web::scope("/api").service(get_item).service(multi))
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
        _cargo("poem-api", 'poem = "3"\npoem-openapi = "5"\n'),
    POEM_LIB: """\
use poem_openapi::payload::PlainText;
use poem_openapi::OpenApi;

pub struct Api;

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


def test_detected_frameworks(framework):
    got = sorted((d["framework"], d["scope"], d["status"]) for d in framework["population"]["detections"])
    assert got == [("actix_web", "crates/actix-api", "EXACT"), ("poem", "crates/poem-api", "EXACT"),
                   ("rocket", "crates/rocket-api", "EXACT"), ("tokio", "crates/warp-api", "EXACT"),
                   ("warp", "crates/warp-api", "EXACT")]


# ---------------------------------------------------------------------------------------------------- Actix Web
def test_actix_attribute_routes_compose_under_their_service_mount(framework):
    a = ACT_MAIN + "#"
    assert _routes(framework, "actix_web") == sorted([
        ("GET", "/", "EXACT", a + "index", "EXACT"),                     # App::new().service(index)
        ("POST", "/echo", "EXACT", a + "echo", "EXACT"),
        ("GET", "/api/items/{id}", "EXACT", a + "get_item", "EXACT"),    # web::scope("/api").service(get_item)
        ("GET", "/api/multi", "EXACT", a + "multi", "EXACT"),            # #[route(.., method = "GET", method = "HEAD")]
        ("HEAD", "/api/multi", "EXACT", a + "multi", "EXACT"),
        ("DELETE", "/{?}/orphan", "PARTIAL", a + "orphan", "EXACT"),     # never passed to `.service(..)`
    ])
    for r in _route(framework, a + "get_item"):
        assert (r["provenance"]["rule"], r["site"]["registrar"]) == ("actix_web.attribute.get", "actix_web::get")
        assert r["attributes"]["route"]["local_path"] == "/items/{id}"
    assert {r["provenance"]["rule"] for r in _route(framework, a + "multi")} == {"actix_web.attribute.route"}


def test_actix_unmounted_route_says_so(framework):
    (orphan,) = _route(framework, ACT_MAIN + "#orphan")
    route = orphan["attributes"]["route"]
    assert (route["mount_status"], route["mount_note"], route["local_path"]) == \
        ("UNRESOLVED", "actix_service_unproven", "/orphan")
    (index,) = _route(framework, ACT_MAIN + "#index")
    assert "mount_status" not in index["attributes"]["route"]


# ---------------------------------------------------------------------------------------------------- Rocket
def test_rocket_routes_compose_under_their_mount(framework):
    m = RKT_MAIN + "#"
    assert _routes(framework, "rocket") == sorted([
        ("GET", "/", "EXACT", m + "index", "EXACT"),                          # .mount("/", routes![index, hello])
        ("GET", "/hello/<name>", "EXACT", m + "hello", "EXACT"),              # the `?<loud>` query is not path
        ("POST", "/api/items", "EXACT", m + "create", "EXACT"),               # .mount("/api", routes![create, ..])
        ("GET", "/api/stats", "EXACT", RKT_ADMIN + "#stats", "EXACT"),        # listed as `admin::stats`
        ("GET", "/{?}/unmounted", "PARTIAL", m + "unmounted", "EXACT"),       # in no `routes![..]`
    ])
    (unmounted,) = _route(framework, m + "unmounted")
    assert unmounted["attributes"]["route"]["mount_note"] == "rocket_route_mount_unproven"
    (stats,) = _route(framework, RKT_ADMIN + "#stats")
    assert (stats["provenance"]["rule"], stats["site"]["registrar"]) == ("rocket.attribute.get", "rocket::get")


def test_rocket_launch_is_the_runtime_entry(framework):
    regs = [r for r in framework["population"]["registrations"]
            if r["framework"] == "rocket" and r["kind"] == "RUNTIME_ENTRY"]
    assert [(r["target"]["symbol"], r["status"], r["provenance"]["rule"], r["attributes"]["entry"]) for r in regs] == \
        [(RKT_MAIN + "#rocket", "EXACT", "rocket.launch", {"entry_kind": "app", "runtime": "rocket"})]


# ---------------------------------------------------------------------------------------------------- poem-openapi
def test_poem_openapi_routes_carry_the_impl_prefix(framework):
    p = POEM_LIB + "#"
    # the crate only declares the API: where its OpenApiService is mounted is not in this repository
    assert _routes(framework, "poem") == [
        ("GET", "/{?}/v1/ping", "PARTIAL", p + "Api.ping", "EXACT"),
        ("POST", "/{?}/v1/items", "PARTIAL", p + "Api.create_item", "EXACT"),
    ]
    (ping,) = _route(framework, p + "Api.ping")
    assert (ping["provenance"]["rule"], ping["site"]["registrar"]) == ("poem_openapi.oai", "poem_openapi::oai")
    assert (ping["attributes"]["route"]["local_path"], ping["attributes"]["route"]["mount_note"]) == \
        ("/ping", "openapi_service_mount_unproven")
    scopes = [r for r in framework["population"]["registrations"]
              if r["framework"] == "poem" and r["kind"] == "ROUTE_SCOPE"]
    assert [(r["target"]["symbol"], r["attributes"]["scope"]["prefix"], r["attributes"]["scope"]["prefix_status"],
             r["provenance"]["rule"]) for r in scopes] == [(p + "Api", "/v1", "EXACT", "poem_openapi.OpenApi")]


# ---------------------------------------------------------------------------------------------------- Warp
def test_warp_filter_chains(framework):
    w = WARP_MAIN + "#"
    # a filter chain's path is only what the chain's own `warp::path(..)` literals say: PARTIAL by design
    assert _routes(framework, "warp") == [
        ("GET", "/hello", "PARTIAL", w + "greet", "EXACT"),           # warp::path("hello")..and(warp::get()).map(greet)
        ("POST", "/todos", "PARTIAL", w + "create_todo", "EXACT"),    # ..and(warp::post()).and_then(create_todo)
    ]
    for r in _route(framework, w + "greet") + _route(framework, w + "create_todo"):
        assert (r["provenance"]["rule"], r["site"]["caller_symbol"]) == ("warp.filter_chain", w + "main")
        assert r["attributes"]["route"]["path_note"] == "warp_filter_chain"


# ---------------------------------------------------------------------------------------------------- look-alikes
def test_look_alikes_are_not_routes(framework):
    pop = framework["population"]
    text = json.dumps([pop["registrations"], pop["relations"]])
    # `Iterator::map(double)`, and cache_macros' `#[get("/not/a/route")]` in a crate with no web framework
    for name in ("double", "cached_value", "/not/a/route", PLAIN_LIB):
        assert name not in text, name
    assert framework["summary"]["registrations_by_kind"]["ROUTE_HANDLER"] == 15
