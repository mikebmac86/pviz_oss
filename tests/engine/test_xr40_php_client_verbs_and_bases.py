# SPDX-License-Identifier: AGPL-3.0-only
"""PHP clients: curl's method follows its options, and Guzzle's base_uri is resolved as RFC 3986 does (review of
2026-12-03).

- curl sends a GET only when no option says otherwise: CURLOPT_POSTFIELDS implies POST, CURLOPT_PUT a PUT,
  CURLOPT_NOBODY a HEAD; with curl_setopt_array the method is not stated unless the array's text names it. All of
  these used to link as GET.
- Guzzle: an absolute path replaces the base's path (`/orders` under `http://h/api/` is `/orders`), and a base without
  a trailing slash loses its last segment for a relative path. The two were concatenated.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "app/Services/Orders.php"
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


@app.put("/api/orders")
def replace_orders():
    return {}


@app.get("/orders")
def root_orders():
    return []


@app.get("/api/v1/orders")
def v1_orders():
    return []
""",
    "composer.json": '{"require": {"guzzlehttp/guzzle": "^7.8"}}\n',
    CLIENT: """\
<?php
namespace App\\Services;

use GuzzleHttp\\Client;

class Orders
{
    public function postFields($body)
    {
        $ch = curl_init('http://localhost:8000/api/orders'); // CURL-POSTFIELDS
        curl_setopt($ch, CURLOPT_POSTFIELDS, $body);
        return curl_exec($ch);
    }

    public function optionArray()
    {
        $ch = curl_init('http://localhost:8000/api/orders'); // CURL-ARRAY-POST
        curl_setopt_array($ch, [CURLOPT_POST => true, CURLOPT_RETURNTRANSFER => true]);
        return curl_exec($ch);
    }

    public function customInArray()
    {
        $ch = curl_init('http://localhost:8000/api/orders'); // CURL-ARRAY-CUSTOM
        curl_setopt_array($ch, [CURLOPT_CUSTOMREQUEST => 'PUT', CURLOPT_POSTFIELDS => '{}']);
        return curl_exec($ch);
    }

    public function optionsInAVariable($opts)
    {
        $ch = curl_init('http://localhost:8000/api/orders'); // CURL-ARRAY-UNREADABLE
        curl_setopt_array($ch, $opts);
        return curl_exec($ch);
    }

    public function plainGet()
    {
        $ch = curl_init('http://localhost:8000/api/orders'); // CURL-GET
        curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
        return curl_exec($ch);
    }

    public function absolutePath()
    {
        $c = new Client(['base_uri' => 'http://localhost:8000/api/']);
        return $c->get('/orders'); // GUZZLE-ABSOLUTE-PATH
    }

    public function relativePath()
    {
        $c = new Client(['base_uri' => 'http://localhost:8000/api/']);
        return $c->get('orders'); // GUZZLE-RELATIVE-PATH
    }

    public function noTrailingSlash()
    {
        $c = new Client(['base_uri' => 'http://localhost:8000/api/v1']);
        return $c->get('orders'); // GUZZLE-NO-TRAILING-SLASH
    }
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr40")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr40-php-verbs-and-bases")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _row(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    rows = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(rows) == 1, (marker, rows)
    return rows[0]


@pytest.mark.parametrize("marker, handler", [
    ("CURL-POSTFIELDS", "create_order"), ("CURL-GET", "list_orders"),
    ("GUZZLE-ABSOLUTE-PATH", "root_orders"), ("GUZZLE-RELATIVE-PATH", "list_orders"),
    ("GUZZLE-NO-TRAILING-SLASH", "list_orders"),
])
def test_the_request_reaches_the_handler_of_its_method_and_path(calls, marker, handler):
    row = _row(calls, marker)
    assert row["status"] == "EXACT" and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["CURL-ARRAY-POST", "CURL-ARRAY-CUSTOM", "CURL-ARRAY-UNREADABLE"])
def test_options_given_as_an_array_never_link_as_a_get(calls, marker):
    """The helper passes an array argument without its text, so the method of such a handle is not stated: the site
    is reported with the routes of its path, not linked to the GET handler."""
    row = _row(calls, marker)
    assert row["status"] != "EXACT" and row["attributes"]["method"] == "*", row
