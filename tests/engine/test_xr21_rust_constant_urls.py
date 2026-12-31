# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Rust clients: a URL built from string constants and `format!` joins (REMEDIATION_PLAN Phase 7,
step 6: "a base that is a constant ... Open: the other languages").

    const BASE: &str = "http://localhost:8000";
    reqwest::get(format!("{}/api/orders", BASE))    reqwest::get(format!("{BASE}/api/orders"))    config::ORDERS

The Rust adapter read only a string literal argument; `format!` reached it as an opaque macro and a constant as
a bare path. The helper now lists module-scope `const` / non-`mut` `static` string literals (with the inline
module they sit in) and the arguments of `format!`; the adapter resolves a constant's path as the call graph
does (`crate::`, `self::`, `super::`, use aliases, child modules) and formats `{}`, `{0}` and `{NAME}`. A piece
with a format spec, a named argument or anything not a literal or constant is not read as exact.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "client/src/lib.rs"
FILES = {
    "server/requirements.txt": "fastapi==0.110.0\n",
    SERVER: """\
from fastapi import FastAPI

app = FastAPI()


@app.get("/api/orders")
def list_orders():
    return []


@app.post("/api/orders")
def create_order():
    return {}
""",
    "client/Cargo.toml": '[package]\nname = "client"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n'
                         'reqwest = { version = "0.12", features = ["blocking"] }\n',
    "client/src/config.rs": """\
pub const ORDERS: &str = "http://localhost:8000/api/orders";
pub static HOST: &str = "http://localhost:8000";
""",
    CLIENT: """\
mod config;

use crate::config::HOST;

const BASE: &str = "http://localhost:8000";
const ORDERS: &str = "http://localhost:8000/api/orders";

mod urls {
    pub const LIST: &str = "http://localhost:8000/api/orders";
}

pub async fn positional() { let _ = reqwest::get(format!("{}/api/orders", BASE)).await; } // POSITIONAL
pub async fn inline() { let _ = reqwest::get(format!("{BASE}/api/orders")).await; } // INLINE
pub async fn constant() { let _ = reqwest::get(ORDERS).await; } // CONSTANT
pub async fn other_module() { let _ = reqwest::get(config::ORDERS).await; } // OTHER-MODULE
pub async fn imported() { let _ = reqwest::get(format!("{0}/api/orders", HOST)).await; } // IMPORTED-STATIC
pub async fn inline_mod() { let _ = reqwest::get(urls::LIST).await; } // INLINE-MODULE
pub fn client() {
    let c = reqwest::blocking::Client::new();
    let _ = c.post(&format!("{}/api/orders", BASE)).send(); // CLIENT-REF
    let _ = c.post(BASE.to_string() + "/x").send(); // NOT-READ
}

pub async fn unknown(id: u32) { let _ = reqwest::get(format!("{}/api/orders/{}", BASE, id)).await; } // UNKNOWN-PIECE
pub async fn spec() { let _ = reqwest::get(format!("{:>5}/api/orders", BASE)).await; } // FORMAT-SPEC
pub async fn named() { let _ = reqwest::get(format!("{b}/api/orders", b = BASE)).await; } // NAMED-ARGUMENT
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr21")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr21-rust-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _hits(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    return [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]


def _at(calls, marker):
    hits = _hits(calls, marker)
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("POSITIONAL", "list_orders"),
    ("INLINE", "list_orders"),
    ("CONSTANT", "list_orders"),
    ("OTHER-MODULE", "list_orders"),
    ("IMPORTED-STATIC", "list_orders"),
    ("INLINE-MODULE", "list_orders"),
    ("CLIENT-REF", "create_order"),
])
def test_a_url_of_constants_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["UNKNOWN-PIECE"])
def test_an_unknown_piece_never_joins(calls, marker):
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row


@pytest.mark.parametrize("marker", ["FORMAT-SPEC", "NAMED-ARGUMENT", "NOT-READ"])
def test_what_is_not_read_never_joins(calls, marker):
    assert not [c for c in _hits(calls, marker) if c["status"] == "EXACT"], _hits(calls, marker)
