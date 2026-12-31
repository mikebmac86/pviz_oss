# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, PHP clients not covered before (REMEDIATION_PLAN Phase 7, step 5, "Not covered: PHP: the `base_uri`
option, PSR-18 `sendRequest`, curl").

    $this->http = new Client(['base_uri' => 'http://localhost:8000']); $this->http->get('/api/orders');
    $client->sendRequest(new Request('POST', 'http://localhost:8000/api/orders'));
    $ch = curl_init('http://localhost:8000/api/orders'); curl_setopt($ch, CURLOPT_CUSTOMREQUEST, 'POST');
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
""",
    "composer.json": '{"require": {"guzzlehttp/guzzle": "^7.8", "nyholm/psr7": "^1.8"}}\n',
    CLIENT: """\
<?php
namespace App\\Services;

use GuzzleHttp\\Client;
use GuzzleHttp\\Psr7\\Request;
use Psr\\Http\\Client\\ClientInterface;
use Psr\\Http\\Message\\RequestFactoryInterface;

class Orders
{
    private Client $http;

    public function __construct(private ClientInterface $psr, private RequestFactoryInterface $factory)
    {
        $this->http = new Client(['base_uri' => 'http://localhost:8000']);
    }

    public function list() { return $this->http->get('/api/orders'); } // GUZZLE-BASE-URI

    public function local()
    {
        $c = new Client(['base_uri' => 'http://localhost:8000/']);
        return $c->post('api/orders'); // GUZZLE-LOCAL-BASE-URI
    }

    public function psr7() { return $this->psr->sendRequest(new Request('POST', 'http://localhost:8000/api/orders')); } // PSR7-REQUEST

    public function psr17() { return $this->psr->sendRequest($this->factory->createRequest('GET', 'http://localhost:8000/api/orders')); } // PSR17-FACTORY

    public function curlGet()
    {
        $ch = curl_init('http://localhost:8000/api/orders'); // CURL-GET
        return curl_exec($ch);
    }

    public function curlPost()
    {
        $ch = curl_init(); // CURL-POST
        curl_setopt($ch, CURLOPT_URL, 'http://localhost:8000/api/orders');
        curl_setopt($ch, CURLOPT_POST, true);
        return curl_exec($ch);
    }
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr30")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr30-php-more-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


@pytest.mark.parametrize("marker, handler", [
    ("GUZZLE-BASE-URI", "list_orders"),
    ("GUZZLE-LOCAL-BASE-URI", "create_order"),
    ("PSR7-REQUEST", "create_order"),
    ("PSR17-FACTORY", "list_orders"),
    ("CURL-GET", "list_orders"),
    ("CURL-POST", "create_order"),
])
def test_the_client_joins(calls, marker, handler):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line and c["status"] == "EXACT"]
    assert len(hits) == 1, (marker, [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line])
    assert hits[0]["server"]["file"] == SERVER and hits[0]["server"]["handler"].rsplit("#", 1)[-1] == handler, hits[0]
