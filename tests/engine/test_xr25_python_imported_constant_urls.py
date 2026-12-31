# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Python clients: a URL built from a constant of another module joins (REMEDIATION_PLAN Phase 7,
step 6: "Open: ... constants of another Python module").

    # client/config.py                      # client/app.py
    BASE = "http://localhost:8000"          from client.config import BASE
                                            from .config import ORDERS as LIST
                                            requests.get(f"{BASE}/api/orders")     requests.get(LIST)

test_xr17 made a module's own string constants join. A constant imported by name from another module of the
repository (absolute or relative import, also under a source root such as `src/`) now joins too. A name the
importing module rebinds, a module two files could be, and a name that is not a constant there stay unknown.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "src/client/app.py"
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
    "src/client/requirements.txt": "requests==2.32.3\n",
    "src/client/__init__.py": "",
    "src/client/config.py": """\
import os

BASE = "http://localhost:8000"
ORDERS = BASE + "/api/orders"
FROM_ENV = os.environ.get("ORDERS_URL", "http://localhost:8000")
CHANGED = "http://localhost:8000"
CHANGED = "http://localhost:9000"
""",
    CLIENT: """\
import requests

from client.config import BASE, CHANGED, FROM_ENV
from .config import ORDERS as LIST
from client.config import BASE as REBOUND


def absolute():
    return requests.get(f"{BASE}/api/orders")  # ABSOLUTE-IMPORT


def relative():
    return requests.post(LIST)  # RELATIVE-IMPORT-ALIAS


def not_constant():
    return requests.get(f"{FROM_ENV}/api/orders")  # NOT-A-CONSTANT


def changed():
    return requests.get(CHANGED + "/api/orders")  # BOUND-TWICE-THERE


def rebound():
    return requests.get(f"{REBOUND}/api/orders")  # REBOUND-HERE


REBOUND = "http://elsewhere"
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr25")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr25-python-imported-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _hits(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("# " + marker))
    return [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]


@pytest.mark.parametrize("marker, handler", [
    ("ABSOLUTE-IMPORT", "list_orders"),
    ("RELATIVE-IMPORT-ALIAS", "create_order"),
])
def test_an_imported_constant_joins(calls, marker, handler):
    hits = _hits(calls, marker)
    assert len(hits) == 1, hits
    row = hits[0]
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["NOT-A-CONSTANT", "BOUND-TWICE-THERE", "REBOUND-HERE"])
def test_a_name_that_is_not_one_constant_never_joins(calls, marker):
    assert not [c for c in _hits(calls, marker) if c["status"] == "EXACT"], _hits(calls, marker)
