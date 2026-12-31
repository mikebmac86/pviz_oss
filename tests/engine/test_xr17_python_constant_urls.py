# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Python clients: a URL built from string constants of the module joins (REMEDIATION_PLAN Phase 7,
"a base that is a constant ... Open: the same for the other languages").

    BASE = "http://localhost:8000"
    ORDERS = "/api/orders"
    requests.get(f"{BASE}/api/orders")      requests.post(BASE + ORDERS)      httpx.Client(base_url=BASE)

The Python client adapter read only literals: an f-string field or a `+` made the key partial or unknown, so the
most common way to write a service URL never joined. A module-level `NAME = "text"` that is the name's only binding
in the module now reads as its text: as a bare name, an f-string field `{NAME}` (no conversion, no format spec) and
an operand of `+`. A parameter or local of the same name shadows it, and a name bound twice is not a constant.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "client/app.py"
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
    "client/requirements.txt": "requests==2.32.3\nhttpx==0.27.0\n",
    CLIENT: """\
import httpx
import requests

BASE = "http://localhost:8000"
ORDERS = "/api/orders"
LATER = "/api/orders"
LATER = "/api/other"


def fstring():
    return requests.get(f"{BASE}/api/orders")  # FSTRING


def concat():
    return requests.post(BASE + ORDERS)  # CONCAT


def client_base():
    with httpx.Client(base_url=BASE) as c:
        return c.get(ORDERS)  # CLIENT-BASE


def shadowed(BASE):
    return requests.get(f"{BASE}/api/orders")  # SHADOWED


def rebound():
    return requests.get(BASE + LATER)  # REBOUND
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr17")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr17-python-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("# " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("FSTRING", "list_orders"),
    ("CONCAT", "create_order"),
    ("CLIENT-BASE", "list_orders"),
])
def test_a_url_of_module_constants_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["SHADOWED", "REBOUND"])
def test_a_shadowed_or_rebound_name_is_not_a_constant(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("# " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert not [c for c in hits if c["status"] == "EXACT"], hits
