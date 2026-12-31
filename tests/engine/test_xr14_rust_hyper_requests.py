# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Rust: http / hyper requests are client sites (REMEDIATION_PLAN Phase 7, step 5: "Rust hyper request
builders").

    Request::post("http://localhost:3000/api/orders")                        // http's per-method constructors
    Request::builder().method("POST").uri("http://localhost:3000/api/orders") // the builder chain

hyper takes an `http::Request` (hyper re-exports it as `hyper::Request`). A constructor names its method; in a
`Request::builder()` chain the `.uri(url)` call is the client site and a `.method(..)` anywhere in the chain (a
string or `Method::X`, before or after `.uri`) gives the method, GET by default as in the http crate. The proof is
the use-path (`http::Request` / `hyper::Request`), never a type of the repository with the same name. Before this
change none of these was a client site.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/src/main.rs"
CLIENT = "client/src/main.rs"
FILES = {
    "Cargo.toml": '[workspace]\nmembers = ["server", "client"]\nresolver = "2"\n',
    "server/Cargo.toml": '[package]\nname = "server"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n'
                         'axum = "0.7"\ntokio = { version = "1", features = ["full"] }\n',
    SERVER: """\
use axum::{routing::{delete, get}, Router};

async fn list_orders() -> &'static str {
    "[]"
}

async fn create_order() -> &'static str {
    "ok"
}

async fn clear_orders() -> &'static str {
    "ok"
}

#[tokio::main]
async fn main() {
    let app: Router = Router::new()
        .route("/api/orders", get(list_orders).post(create_order))
        .route("/api/orders", delete(clear_orders));
    let listener = tokio::net::TcpListener::bind("0.0.0.0:3000").await.unwrap();
    axum::serve(listener, app).await.unwrap();
}
""",
    "client/Cargo.toml": '[package]\nname = "client"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n'
                         'hyper = "1"\nhttp = "1"\n',
    CLIENT: """\
use http::Method;
use hyper::Request;

mod own {
    pub struct Request;
    impl Request {
        pub fn get(_url: &str) -> Self {
            Request
        }
    }
}

fn constructors() {
    let _a = Request::get("http://localhost:3000/api/orders").body(()); // CONSTRUCTOR-GET
    let _b = http::Request::post("http://localhost:3000/api/orders").body(()); // CONSTRUCTOR-POST
}

fn builders() {
    let _c = Request::builder().method("POST").uri("http://localhost:3000/api/orders").body(()); // BUILDER-METHOD-FIRST
    let _d = Request::builder().uri("http://localhost:3000/api/orders").method(Method::DELETE).body(()); // BUILDER-METHOD-AFTER
    let _e = Request::builder().uri("http://localhost:3000/api/orders").body(()); // BUILDER-DEFAULT-GET
}

fn not_a_client() {
    let _f = own::Request::get("http://localhost:3000/api/orders"); // OWN-TYPE
}

fn main() {
    constructors();
    builders();
    not_a_client();
}
""",
}


def _line(marker):
    return next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr14")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr14-rust-hyper")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == _line(marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("CONSTRUCTOR-GET", "list_orders"),
    ("CONSTRUCTOR-POST", "create_order"),
    ("BUILDER-METHOD-FIRST", "create_order"),
    ("BUILDER-METHOD-AFTER", "clear_orders"),
    ("BUILDER-DEFAULT-GET", "list_orders"),
])
def test_a_request_joins_the_route_that_serves_it(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT" and row["server"]["handler"].endswith(handler), row
    assert row["server"]["file"] == SERVER


def test_a_type_of_the_repository_named_request_is_not_a_client(calls):
    line = _line("OWN-TYPE")
    assert not [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
