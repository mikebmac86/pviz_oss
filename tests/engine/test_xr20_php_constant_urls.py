# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, PHP clients: a URL built from constants joins (REMEDIATION_PLAN Phase 7, step 6: "a base that is a
constant ... Open: the other languages").

    private const BASE = 'http://localhost:8000';
    $this->guzzle->get(self::BASE . '/api/orders');    $this->guzzle->get(Urls::ORDERS);    ->get(ORDERS)

The PHP helper wrote every piece of a URL that is not a literal as `{?}`. It now writes a constant as a token (a
class constant fully qualified, `self::` / `parent::` resolved to their class; a bare name as its namespaced
name, then the global one) and lists the file's constants (class constants, namespace `const`, `define`); the
adapter reads a token through them. `static::` may name a subclass's constant, so it stays unknown; so does a
constant declared twice.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "app/Services/OrderClient.php"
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
    "composer.json": '{"require": {"guzzlehttp/guzzle": "^7.8"}}\n',
    "app/Services/Urls.php": """\
<?php
namespace App\\Services;

final class Urls
{
    public const HOST = 'http://localhost:8000';
    public const ORDERS = self::HOST . '/api/orders';
}
""",
    "app/Services/BaseClient.php": """\
<?php
namespace App\\Services;

abstract class BaseClient
{
    protected const ROOT = 'http://localhost:8000';
}
""",
    "bootstrap/constants.php": """\
<?php
define('ORDERS_URL', 'http://localhost:8000/api/orders');
define('TWICE', 'http://localhost:8000');
define('TWICE', 'http://localhost:9000');
""",
    CLIENT: """\
<?php
namespace App\\Services;

use GuzzleHttp\\Client;

const ORDERS = 'http://localhost:8000/api/orders';

class OrderClient extends BaseClient
{
    private const BASE = 'http://localhost:8000';
    private const LIST = self::BASE . '/api/orders';

    public function __construct(private Client $guzzle, private string $host) {}

    public function selfConcat() { return $this->guzzle->get(self::BASE . '/api/orders'); } // SELF-CONCAT
    public function chained() { return $this->guzzle->get(self::LIST); } // CONSTANT-OF-CONSTANT
    public function otherClass() { return $this->guzzle->get(Urls::ORDERS); } // OTHER-CLASS
    public function namespaced() { return $this->guzzle->post(ORDERS); } // NAMESPACE-CONST
    public function global() { return $this->guzzle->post(ORDERS_URL); } // DEFINE
    public function parent() { return $this->guzzle->get(parent::ROOT . '/api/orders'); } // PARENT
    public function request() { return $this->guzzle->request('POST', self::LIST); } // REQUEST

    public function late() { return $this->guzzle->get(static::BASE . '/api/orders'); } // STATIC
    public function twice() { return $this->guzzle->get(TWICE . '/api/orders'); } // DECLARED-TWICE
    public function host() { return $this->guzzle->get($this->host . '/api/orders'); } // PROPERTY
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr20")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr20-php-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("SELF-CONCAT", "list_orders"),
    ("CONSTANT-OF-CONSTANT", "list_orders"),
    ("OTHER-CLASS", "list_orders"),
    ("NAMESPACE-CONST", "create_order"),
    ("DEFINE", "create_order"),             # the namespaced name is not declared: PHP falls back to the global one
    ("PARENT", "list_orders"),
    ("REQUEST", "create_order"),
])
def test_a_url_of_constants_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["STATIC", "DECLARED-TWICE", "PROPERTY"])
def test_a_name_that_is_not_one_constant_never_joins(calls, marker):
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
