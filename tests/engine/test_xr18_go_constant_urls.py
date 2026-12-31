# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Go clients: a URL built from string constants joins (REMEDIATION_PLAN Phase 7, step 6: "a base that
is a constant ... Open: the other languages").

    const base = "http://localhost:8000"
    const orders = base + "/api/orders"
    http.Get(orders)    http.Get(base + "/api/orders")    http.Get(fmt.Sprintf("%s/api/orders", base))
    http.Get(config.Base + "/api/orders")        // a constant of another package of the module

The Go client adapter read only a string literal: a constant, a `+` or a Sprintf left the URL unknown. goextract
already resolved a file's literal constants (`const_ref`) and folded `+` chains of them (`concat`); it now also
folds a const declared as a `+` of others, lists the operands of a `+` (`parts`) and publishes each file's string
constants (`string_consts`), so a constant of another package is read through its import path (go.mod).
A variable is never a constant, nor is a constant whose name a parameter shadows.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "goc/client/c.go"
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
    "goc/go.mod": "module example.com/goc\n\ngo 1.22\n",
    "goc/config/config.go": """\
package config

const Base = "http://localhost:8000"
const Orders = Base + "/api/orders"

var Mutable = "http://localhost:8000"
""",
    CLIENT: """\
package client

import (
	"fmt"
	"net/http"

	"example.com/goc/config"
)

const orders = base + "/api/orders"
const base = "http://localhost:8000"

var host = "http://localhost:8000"

func Concat() { http.Get(base + "/api/orders") } // CONCAT
func Folded() { http.Get(orders) } // FOLDED-CONST
func Sprintf() { http.Get(fmt.Sprintf("%s/api/orders", base)) } // SPRINTF
func Post() { http.Post(orders, "application/json", nil) } // POST
func OtherPkg() { http.Get(config.Base + "/api/orders") } // OTHER-PACKAGE-CONCAT
func OtherPkgConst() { http.Get(config.Orders) } // OTHER-PACKAGE-CONST
func OtherPkgSprintf() { http.Post(fmt.Sprintf("%v/api/orders", config.Base), "", nil) } // OTHER-PACKAGE-SPRINTF
func Request() { http.NewRequest(http.MethodPost, orders, nil) } // REQUEST

func Variable() { http.Get(host + "/api/orders") } // VARIABLE
func OtherVariable() { http.Get(config.Mutable + "/api/orders") } // OTHER-PACKAGE-VARIABLE
func Shadowed(base string) { http.Get(base + "/api/orders") } // SHADOWED
func Unknown(id string) { http.Get(fmt.Sprintf("%s/api/orders/%s", base, id)) } // SPRINTF-UNKNOWN-ARG
func Quoted() { http.Get(fmt.Sprintf("%q/api/orders", base)) } // SPRINTF-OTHER-VERB
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr18")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr18-go-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("CONCAT", "list_orders"),
    ("FOLDED-CONST", "list_orders"),           # declared before the constant it is built from
    ("SPRINTF", "list_orders"),
    ("POST", "create_order"),
    ("OTHER-PACKAGE-CONCAT", "list_orders"),
    ("OTHER-PACKAGE-CONST", "list_orders"),
    ("OTHER-PACKAGE-SPRINTF", "create_order"),
    ("REQUEST", "create_order"),
])
def test_a_url_of_constants_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["VARIABLE", "OTHER-PACKAGE-VARIABLE", "SHADOWED", "SPRINTF-UNKNOWN-ARG"])
def test_a_variable_or_unknown_piece_never_joins(calls, marker):
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row


def test_a_sprintf_verb_that_changes_the_text_is_not_read(calls):
    row = _at(calls, "SPRINTF-OTHER-VERB")
    assert row["status"] == "UNRESOLVED" and row["reason"] != "partial_key", row
