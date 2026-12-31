# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Go resty clients (REMEDIATION_PLAN Phase 7, step 5: "Go resty (its chains need the types of the
dependency, which the Go helper does not load)").

    client := resty.New()
    client.R().SetHeader("Accept", "json").Get(url)      r := client.R(); r.Post(url)      s.http.R().Get("/x")

The Go helper does not load resty's types, so every call after `resty.New()` is unresolved and none was a
client site. goextract's receiver-binding chains already say where the receiver comes from: a resty constructor
(by an import of resty) or a field of a repository struct declared `*resty.Client`, then `R()` and setters. A
verb (`Get`, `Post`, ..) or `Execute(method, url)` on such a request is a client site. The client's base URL is
not followed, so a relative URL is partial; a same-named method of a type that is not resty's is no site.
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
    "goc/go.mod": "module example.com/goc\n\ngo 1.22\n\nrequire github.com/go-resty/resty/v2 v2.16.5\n",
    "goc/fake/fake.go": """\
package fake

type Client struct{}
type Request struct{}

func New() *Client { return &Client{} }
func (c *Client) R() *Request { return &Request{} }
func (r *Request) Get(url string) error { return nil }
""",
    CLIENT: """\
package client

import (
	"net/http"

	"example.com/goc/fake"
	"github.com/go-resty/resty/v2"
)

const base = "http://localhost:8000"

type Svc struct{ http *resty.Client }

func New() *Svc { return &Svc{http: resty.New().SetBaseURL(base)} }

func Local() {
	client := resty.New()
	client.R().SetHeader("Accept", "json").Get("http://localhost:8000/api/orders") // CHAIN
	r := client.R()
	r.SetBody(map[string]string{}).Post(base + "/api/orders") // REQUEST-VARIABLE
	resty.New().R().Get("http://localhost:8000/api/orders") // INLINE
	client.R().Execute(http.MethodPost, "http://localhost:8000/api/orders") // EXECUTE
	resty.NewWithClient(&http.Client{}).SetTimeout(5).R().Get(base + "/api/orders") // SETTERS-ON-CLIENT
}

func (s *Svc) List() { s.http.R().Get("/api/orders") } // FIELD-RELATIVE

func Unknown(verb string) {
	resty.New().R().Execute(verb, "http://localhost:8000/api/orders") // EXECUTE-UNKNOWN-METHOD
}

func NotResty() {
	fake.New().R().Get("http://localhost:8000/api/orders") // NOT-RESTY
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr26")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr26-go-resty")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _hits(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    return [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]


@pytest.mark.parametrize("marker, handler", [
    ("CHAIN", "list_orders"),
    ("REQUEST-VARIABLE", "create_order"),
    ("INLINE", "list_orders"),
    ("EXECUTE", "create_order"),
    ("SETTERS-ON-CLIENT", "list_orders"),
])
def test_a_resty_request_joins(calls, marker, handler):
    hits = _hits(calls, marker)
    assert len(hits) == 1, (marker, hits)
    row = hits[0]
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["FIELD-RELATIVE", "EXECUTE-UNKNOWN-METHOD"])
def test_a_relative_url_or_an_unknown_method_never_joins(calls, marker):
    hits = _hits(calls, marker)
    assert len(hits) == 1, (marker, hits)
    assert hits[0]["status"] == "UNRESOLVED", hits[0]


def test_a_lookalike_client_is_no_site(calls):
    assert not _hits(calls, "NOT-RESTY")
