# SPDX-License-Identifier: AGPL-3.0-only
"""Framework adapter coverage: Rust cross-runtime boundaries (`analyzer/framework/rust_crossruntime.py`).

One inline Cargo workspace (a Leptos full-stack crate, a wasm-bindgen crate, an HTTP / gRPC client crate),
analyzed once. Covered behaviours:

* Leptos `#[server]` functions are RPC_IMPLEMENTATION registrations (protocol server_fn), with the literal
  prefix / endpoint when written; a call to one from a `#[component]` fn is a client site.
* `#[wasm_bindgen]` free functions are exported to JavaScript (`js_name = ..` honoured).
* `reqwest::get(url)` and `.get / .post(url)` on a `reqwest::Client::new()` are HTTP client sites.
* tonic clients: `<Svc>Client::new(..)` / `::connect(..)` of an `include_proto!` module, then `client.<method>(..)`.
* Look-alikes that are not boundaries: a `server` attribute of another crate, a call to a server fn from a
  non-component fn, a local `Client` with `get`, `HashMap::get`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FULL, WASM, CLIENT = "crates/fullstack/", "crates/wasm/", "crates/client/"
TODOS, OTHER = FULL + "src/lib.rs", FULL + "src/other.rs"
WASM_LIB = WASM + "src/lib.rs"
HTTP, GRPC, FAKE = CLIENT + "src/http.rs", CLIENT + "src/grpc.rs", CLIENT + "src/fake.rs"
PROTO = CLIENT + "proto/inventory.proto"


def _cargo(name, deps):
    return f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n{deps}'


FILES = {
    "Cargo.toml": '[workspace]\nmembers = ["crates/fullstack", "crates/wasm", "crates/client"]\nresolver = "2"\n',
    # ---------------------------------------------------------------- Leptos server functions
    FULL + "Cargo.toml": _cargo("fullstack", 'leptos = "0.7"\nother_rpc = "0.1"\n'),
    TODOS: """\
mod other;

use leptos::prelude::*;

#[server]
pub async fn add_todo(title: String) -> Result<(), ServerFnError> {
    println!("{title}");
    Ok(())
}

#[server(GetTodos, "/api")]
pub async fn get_todos() -> Result<Vec<String>, ServerFnError> {
    Ok(Vec::new())
}

#[server(endpoint = "todos/clear")]
pub async fn clear_todos() -> Result<(), ServerFnError> {
    Ok(())
}

#[component]
pub fn TodoApp() -> impl IntoView {
    let todos = Resource::new(|| (), |_| get_todos());
    let on_add = move |_| {
        leptos::task::spawn_local(async move {
            let _ = add_todo("milk".to_string()).await;
        });
    };
    view! {
        <button on:click=on_add>"Add"</button>
        <p>{move || todos.get().map(|t| format!("{t:?}"))}</p>
    }
}

// server-side code calling a server fn directly: no client / server boundary is crossed
pub async fn nightly_cleanup() {
    let _ = clear_todos().await;
}
""",
    # not a server fn: `server` here is another crate's attribute
    OTHER: """\
use other_rpc::server;

#[server]
pub async fn ping() -> u32 {
    1
}
""",
    # ---------------------------------------------------------------- wasm-bindgen
    WASM + "Cargo.toml":
        '[package]\nname = "calc-wasm"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[lib]\ncrate-type = ["cdylib"]\n\n[dependencies]\nwasm-bindgen = "0.2"\n',
    WASM_LIB: """\
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
extern "C" {
    fn alert(s: &str);
}

#[wasm_bindgen]
pub fn add(a: i32, b: i32) -> i32 {
    a + b
}

#[wasm_bindgen(js_name = formatName)]
pub fn format_name(first: &str, last: &str) -> String {
    format!("{first} {last}")
}

// not exported: no attribute
pub fn internal_helper() {
    alert("internal");
}
""",
    # ---------------------------------------------------------------- reqwest + tonic clients
    CLIENT + "Cargo.toml":
        _cargo("client", 'reqwest = { version = "0.12", features = ["json"] }\ntonic = "0.12"\nprost = "0.13"\n'),
    PROTO: """\
syntax = "proto3";

package inventory;

service Inventory {
  rpc GetStock (StockRequest) returns (StockReply);
  rpc ListItems (StockRequest) returns (StockReply);
}

message StockRequest {
  string sku = 1;
}

message StockReply {
  int32 count = 1;
}
""",
    CLIENT + "src/lib.rs": "pub mod fake;\npub mod grpc;\npub mod http;\n",
    HTTP: """\
use reqwest::Client;

pub async fn fetch_items() -> Result<String, reqwest::Error> {
    reqwest::get("https://api.example.com/v1/items").await?.text().await
}

pub async fn create_item(name: &str) -> Result<(), reqwest::Error> {
    let client = Client::new();
    client
        .post("https://api.example.com/v1/items")
        .body(name.to_string())
        .send()
        .await?;
    Ok(())
}

pub async fn delete_item(url: &str) -> Result<(), reqwest::Error> {
    Client::new().delete(url).send().await?;
    Ok(())
}
""",
    GRPC: """\
use tonic::transport::Channel;

pub mod pb {
    tonic::include_proto!("inventory");
}

use pb::inventory_client::InventoryClient;
use pb::StockRequest;

pub async fn stock(channel: Channel, sku: &str) -> Result<i32, tonic::Status> {
    let mut client = InventoryClient::new(channel);
    let reply = client.get_stock(StockRequest { sku: sku.to_string() }).await?;
    Ok(reply.into_inner().count)
}

pub async fn list(sku: &str) -> Result<i32, Box<dyn std::error::Error>> {
    let mut client = InventoryClient::connect("http://[::1]:50051").await?;
    let reply = client.list_items(StockRequest { sku: sku.to_string() }).await?;
    Ok(reply.into_inner().count)
}
""",
    # not HTTP: a local `Client` and a map lookup
    FAKE: """\
use std::collections::HashMap;

pub struct Client {
    cache: HashMap<String, String>,
}

impl Client {
    pub fn new() -> Self {
        Client { cache: HashMap::new() }
    }

    pub fn get(&self, key: &str) -> Option<&String> {
        self.cache.get(key)
    }
}

pub fn lookup() -> bool {
    let client = Client::new();
    client.get("https://not.a.request/").is_some()
}
""",
}


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw16-rust-crossruntime")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw16-rust-crossruntime")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


T = TODOS + "#"


def _regs(framework, fw):
    return [r for r in framework["population"]["registrations"] if r["framework"] == fw]


def _clients(framework, channel):
    return [c for c in framework["population"]["client_sites"] if c["channel"] == channel]


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if marker in ln)


def test_detected_frameworks(framework):
    got = sorted((d["framework"], d["scope"], d["status"]) for d in framework["population"]["detections"])
    assert got == [("leptos", "crates/fullstack", "EXACT"), ("tonic", "crates/client", "EXACT")]


def test_leptos_server_functions_are_rpc_implementations(framework):
    regs = _regs(framework, "leptos")
    assert all(r["kind"] == "RPC_IMPLEMENTATION" and r["status"] == "EXACT" for r in regs)
    assert all(r["provenance"]["rule"] == "leptos.server_fn" and r["site"]["registrar"] == "leptos::server"
               for r in regs)
    got = {r["target"]["symbol"]: r["attributes"]["rpc"] for r in regs}
    assert set(got) == {T + "add_todo", T + "get_todos", T + "clear_todos"}
    for symbol, rpc in got.items():
        assert (rpc["protocol"], rpc["join"]) == ("server_fn", "fn:" + symbol), rpc
    # #[server], #[server(GetTodos, "/api")], #[server(endpoint = "todos/clear")]
    assert (got[T + "add_todo"].get("prefix"), got[T + "add_todo"].get("endpoint")) == (None, None)
    assert (got[T + "get_todos"].get("prefix"), got[T + "get_todos"].get("endpoint")) == ("/api", None)
    assert (got[T + "clear_todos"].get("prefix"), got[T + "clear_todos"].get("endpoint")) == (None, "todos/clear")


def test_component_calls_of_server_functions_are_client_sites(framework):
    sites = _clients(framework, "server_fn")
    got = sorted((c["site"]["caller_symbol"], c["key"], c["key_status"], c["site"]["line"]) for c in sites)
    assert got == sorted([
        (T + "TodoApp", "fn:" + T + "get_todos", "EXACT", _line(TODOS, "get_todos());")),
        (T + "TodoApp", "fn:" + T + "add_todo", "EXACT", _line(TODOS, "add_todo(\"milk\"")),
    ])
    assert all(c["framework"] == "leptos" and c["attributes"]["client_kind"] == "component" for c in sites)


def test_server_function_calls_are_joined_to_their_registration(framework):
    xr = framework["population"]["cross_runtime"]
    calls = [c for c in xr["calls"] if c["channel"] == "server_fn"]
    assert sorted((c["client"]["caller_symbol"], c["status"], c["server"]["handler"]) for c in calls) == [
        (T + "TodoApp", "EXACT", T + "add_todo"),
        (T + "TodoApp", "EXACT", T + "get_todos"),
    ]
    rels = sorted((r["src"], r["attributes"]["handler"], r["kind"], r["status"]) for r in xr["relations"])
    assert rels == [(T + "TodoApp", T + "add_todo", "CROSS_RUNTIME_CALL", "EXACT"),
                    (T + "TodoApp", T + "get_todos", "CROSS_RUNTIME_CALL", "EXACT")]


def test_a_server_side_caller_and_a_foreign_server_attribute_are_not_boundaries(framework):
    pop = framework["population"]
    text = json.dumps([pop["registrations"], pop["client_sites"], pop["cross_runtime"]])
    # `nightly_cleanup` is not a component; `#[server]` of other_rpc is not a server fn
    assert "nightly_cleanup" not in text
    assert OTHER not in text
    unproven = [(d["framework"], d["raw"], d["site"]["caller_symbol"]) for d in pop["diagnostics"]
                if d.get("reason") == "registrar_unproven"]
    assert unproven == [("leptos", "#[server]", OTHER + "#ping")]


def test_wasm_bindgen_exports(framework):
    regs = _regs(framework, "wasm_bindgen")
    assert all(r["kind"] == "RPC_IMPLEMENTATION" and r["status"] == "EXACT" and
               r["provenance"]["rule"] == "wasm_bindgen.export" for r in regs)
    got = sorted((r["target"]["symbol"], r["attributes"]["rpc"]["js_name"], r["attributes"]["rpc"]["join"],
                  r["attributes"]["rpc"]["crate"]) for r in regs)
    # the `extern "C"` import block and the unattributed fn are not exports
    assert got == [
        (WASM_LIB + "#add", "add", "wasm:calc_wasm:add", "calc-wasm"),
        (WASM_LIB + "#format_name", "formatName", "wasm:calc_wasm:formatName", "calc-wasm"),
    ]


def test_reqwest_client_sites(framework):
    sites = _clients(framework, "http")
    assert all(c["framework"] == "reqwest" for c in sites)
    got = sorted((c["site"]["caller_symbol"].split("#")[1], c["site"]["client"], c["attributes"]["method"], c["key"],
                  c["key_status"], c["site"]["line"]) for c in sites)
    assert got == sorted([
        ("fetch_items", "reqwest::get", "GET", "http:GET:/v1/items", "EXACT", _line(HTTP, "reqwest::get(")),
        # `let client = Client::new(); client.post("..")`
        ("create_item", "reqwest::Client::post", "POST", "http:POST:/v1/items", "EXACT", _line(HTTP, ".post(")),
        # `Client::new().delete(url)`: the URL is a parameter
        ("delete_item", "reqwest::Client::delete", "DELETE", None, "UNRESOLVED", _line(HTTP, ".delete(url)")),
    ])
    literal = [c for c in sites if c["key"]]
    assert all(c["attributes"]["host"] == "api.example.com" and c["attributes"]["path"] == "/v1/items"
               for c in literal)


def test_a_local_client_and_a_map_lookup_are_not_http(framework):
    pop = framework["population"]
    assert FAKE not in json.dumps([pop["client_sites"], pop["cross_runtime"], pop["registrations"]])


def test_tonic_client_sites(framework):
    sites = _clients(framework, "grpc")
    got = sorted((c["site"]["caller_symbol"], c["key"], c["key_status"], c["site"]["line"], c["site"]["client"])
                 for c in sites)
    client = "client::grpc::pb::inventory_client::InventoryClient::"
    assert got == [
        # `InventoryClient::connect(..).await?` then `client.list_items(..)`
        (GRPC + "#list", "grpc:inventory.Inventory/ListItems", "EXACT", _line(GRPC, "client.list_items"),
         client + "list_items"),
        # `InventoryClient::new(channel)` then `client.get_stock(..)`
        (GRPC + "#stock", "grpc:inventory.Inventory/GetStock", "EXACT", _line(GRPC, "client.get_stock"),
         client + "get_stock"),
    ]
    assert all(c["framework"] == "tonic" and c["attributes"]["service"] == "inventory.Inventory" for c in sites)


def test_client_site_totals(framework):
    pop = framework["population"]
    assert len(pop["client_sites"]) == 7
    assert pop["cross_runtime"]["summary"]["calls_total"] == 7
    assert framework["summary"]["registrations_by_kind"] == {"RPC_IMPLEMENTATION": 5}
