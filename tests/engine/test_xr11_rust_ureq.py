# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Rust: `ureq` request functions are client sites (REMEDIATION_PLAN Phase 7, step 5).

Rust had reqwest and tonic clients. `ureq::get(url).call()` names its verb in the function and its URL in the
first argument; the proof is the use-path of the call (`ureq::get`, also through `use ureq;` or an alias), never
a function of the crate with the same name.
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
use axum::{routing::get, Router};

async fn list_orders() -> &'static str {
    "[]"
}

async fn create_order() -> &'static str {
    "ok"
}

#[tokio::main]
async fn main() {
    let app: Router = Router::new().route("/api/orders", get(list_orders).post(create_order));
    let listener = tokio::net::TcpListener::bind("0.0.0.0:3000").await.unwrap();
    axum::serve(listener, app).await.unwrap();
}
""",
    "client/Cargo.toml": '[package]\nname = "client"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nureq = "2"\n',
    CLIENT: """\
use ureq::post as send;

fn get(url: &str) -> String {
    url.to_string()
}

fn list() {
    let _ = ureq::get("http://localhost:3000/api/orders").call(); // UREQ-GET
}

fn create() {
    let _ = send("http://localhost:3000/api/orders").send_string("{}"); // UREQ-POST-ALIAS
}

fn dynamic(url: &str) {
    let _ = ureq::get(url).call(); // UREQ-PARAMETER
}

fn own() {
    let _ = get("http://localhost:3000/api/orders"); // OWN-FUNCTION
}

fn main() {
    list();
    create();
    dynamic("x");
    own();
}
""",
}


def _line(marker):
    return next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr11")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr11-rust-ureq")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == _line(marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker,handler", [("UREQ-GET", "list_orders"), ("UREQ-POST-ALIAS", "create_order")])
def test_a_ureq_call_joins_the_route_that_serves_it(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT" and row["server"]["handler"].endswith(handler), row
    assert row["client"]["framework"] == "ureq" and row["server"]["file"] == SERVER


def test_a_url_that_is_a_parameter_is_dynamic(calls):
    row = _at(calls, "UREQ-PARAMETER")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "dynamic_expression"), row


def test_a_function_of_the_crate_named_get_is_not_a_client(calls):
    line = _line("OWN-FUNCTION")
    assert not [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
