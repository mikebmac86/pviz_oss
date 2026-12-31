# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, PHP: Guzzle, Laravel `Http` and Symfony HttpClient calls meet the routes that serve them
(REMEDIATION_PLAN Phase 7, step 5).

A PHP client is proven by the class of its receiver as the PHP helper typed it: a parameter or property type,
a `new` in the same function, the class of a static call, or the class a call chain starts on
(`Http::withToken($t)->post($url)`). The URL is the helper's reading of the argument: a literal, an
interpolated string or a concatenation, with a marker for each piece that is not a literal.

A relative URL depends on the client's configured base and never joins as exact.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROUTES = "routes/api.php"
CLIENT = "app/Services/OrderClient.php"
LOOKALIKE = "app/Services/Lookalike.php"
FILES = {
    "composer.json": json.dumps({"require": {"laravel/framework": "^11.0", "guzzlehttp/guzzle": "^7.8",
                                             "symfony/http-client": "^7.0"},
                                 "autoload": {"psr-4": {"App\\": "app/"}}}) + "\n",
    "app/Http/OrderController.php": """\
<?php
namespace App\\Http;

class OrderController
{
    public function index() { return []; }
    public function show($id) { return $id; }
    public function store() { return 'ok'; }
    public function destroy($id) { return null; }
}
""",
    ROUTES: """\
<?php
use App\\Http\\OrderController;
use Illuminate\\Support\\Facades\\Route;

Route::get('/api/orders', [OrderController::class, 'index']);
Route::get('/api/orders/{id}', [OrderController::class, 'show']);
Route::post('/api/orders', [OrderController::class, 'store']);
Route::delete('/api/orders/{id}', [OrderController::class, 'destroy']);
""",
    CLIENT: """\
<?php
namespace App\\Services;

use GuzzleHttp\\Client;
use Illuminate\\Support\\Facades\\Http;
use Symfony\\Contracts\\HttpClient\\HttpClientInterface;

class OrderClient
{
    public function __construct(private Client $guzzle, private HttpClientInterface $symfony, private string $host) {}

    public function guzzleList() {
        return $this->guzzle->get('http://localhost:8000/api/orders'); // GUZZLE-GET
    }

    public function guzzleRequest() {
        return $this->guzzle->request('POST', 'http://localhost:8000/api/orders'); // GUZZLE-REQUEST
    }

    public function guzzleAsync() {
        return $this->guzzle->deleteAsync('http://localhost:8000/api/orders/7'); // GUZZLE-ASYNC
    }

    public function guzzleLocal() {
        $c = new Client();
        return $c->get('http://localhost:8000/api/orders'); // GUZZLE-LOCAL-NEW
    }

    public function guzzleParam(Client $other, string $verb) {
        return $other->request($verb, 'http://localhost:8000/api/orders'); // GUZZLE-METHOD-UNKNOWN
    }

    public function guzzleRelative() {
        return $this->guzzle->get('/api/orders'); // GUZZLE-RELATIVE
    }

    public function facade() {
        return Http::get('http://localhost:8000/api/orders'); // HTTP-FACADE
    }

    public function facadeChain(string $token) {
        return Http::withToken($token)->acceptJson()->post('http://localhost:8000/api/orders'); // HTTP-CHAIN
    }

    public function facadeSegment(int $id) {
        return Http::get("http://localhost:8000/api/orders/{$id}"); // HTTP-INTERPOLATED-SEGMENT
    }

    public function facadeHost() {
        return Http::get($this->host . '/api/orders'); // HTTP-HOST-UNKNOWN
    }

    public function facadeElsewhere() {
        return Http::get('https://api.github.com/orgs/acme'); // HTTP-EXTERNAL
    }

    public function facadeDynamic(string $url) {
        return Http::get($url); // HTTP-PARAMETER
    }

    public function symfony() {
        return $this->symfony->request('GET', 'http://localhost:8000/api/orders/7'); // SYMFONY-REQUEST
    }
}
""",
    # a class of the repository with the same method names is not a client
    "app/Services/Courier.php": """\
<?php
namespace App\\Services;

class Courier
{
    public function get(string $url) { return $url; }
}
""",
    LOOKALIKE: """\
<?php
namespace App\\Services;

class Lookalike
{
    public function __construct(private Courier $courier) {}

    public function own() {
        return $this->courier->get('http://localhost:8000/api/orders'); // OWN-CLASS
    }

    public function untyped($anything) {
        return $anything->get('http://localhost:8000/api/orders'); // UNTYPED-RECEIVER
    }
}
""",
}


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr04")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr04-php-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker, rel=CLIENT):
    hits = [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == _line(rel, marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


def _handler(row):
    assert row["status"] == "EXACT", row
    return row["server"]["handler"].rsplit("::", 1)[-1].rsplit(".", 1)[-1]


@pytest.mark.parametrize("marker,handler", [
    ("GUZZLE-GET", "index"),         # the client is a promoted constructor property
    ("GUZZLE-REQUEST", "store"),     # request('POST', url)
    ("GUZZLE-ASYNC", "destroy"),     # deleteAsync
    ("GUZZLE-LOCAL-NEW", "index"),   # $c = new Client()
    ("HTTP-FACADE", "index"),
    ("HTTP-CHAIN", "store"),         # the chain starts on the facade
    ("SYMFONY-REQUEST", "show"),
])
def test_a_client_call_joins_the_route_that_serves_it(calls, marker, handler):
    row = _at(calls, marker)
    assert _handler(row) == handler, row
    assert row["server"]["file"] == ROUTES and row["client"]["language"] == "php"


def test_the_caller_is_the_method_that_makes_the_call(calls):
    sym = _at(calls, "GUZZLE-GET")["client"]["caller_symbol"]
    assert sym.startswith(f"{CLIENT}#") and sym.endswith("guzzleList"), sym


def test_an_unknown_method_is_not_a_get(calls):
    row = _at(calls, "GUZZLE-METHOD-UNKNOWN")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert row["attributes"]["method"] == "*" and row["attributes"]["method_status"] == "UNRESOLVED"


def test_a_relative_url_or_an_unknown_host_never_joins_as_exact(calls):
    for marker in ("GUZZLE-RELATIVE", "HTTP-HOST-UNKNOWN"):
        row = _at(calls, marker)
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
        assert row["attributes"]["base"] == "dynamic" and row["attributes"]["path"].endswith("/api/orders")


def test_an_interpolated_segment_lists_the_route_and_does_not_join(calls):
    row = _at(calls, "HTTP-INTERPOLATED-SEGMENT")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert len(row["pattern_candidates"]) == 1


def test_a_url_of_another_host_is_external_and_a_parameter_is_dynamic(calls):
    row = _at(calls, "HTTP-EXTERNAL")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "external_url"), row
    row = _at(calls, "HTTP-PARAMETER")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "dynamic_expression"), row


def test_a_repository_class_or_an_untyped_receiver_is_not_a_client(calls):
    assert not [c for c in calls if c["client"]["file"] == LOOKALIKE]
