# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L4 for Go: `x := new(T)` gives x the exact static type *T (as `&T{}` does), so `x.M()` is typed.
`buf := new(bytes.Buffer); buf.String()` (cobra's tests, 81 open calls) reaches the standard library; `r := new(Runner); r.Run()`
reaches the repository's method. A function of the repository named `new` (shadowing the builtin) is not the builtin.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

GO = (
    "package main\n\nimport \"bytes\"\n\n"
    "type Runner struct{}\n\n"
    "func (r *Runner) Run() string { return \"\" }\n\n"
    "func use() {\n"
    "\tbuf := new(bytes.Buffer)\n"
    "\t_ = buf.String() // E-buffer\n"
    "\tr := new(Runner)\n"
    "\t_ = r.Run() // R-runner\n"
    "}\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "goapp"
    repo.mkdir()
    for rel, text in {"go.mod": "module example.com/app\n\ngo 1.21\n", "main.go": GO}.items():
        p = repo / rel
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg98-go")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _find(rows, marker, callee):
    line = next(i for i, ln in enumerate(GO.splitlines(), 1) if marker in ln)
    hits = [r for r in rows if r.get("line") == line and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
    assert len(hits) == 1, (marker, callee, [r for r in rows if r.get("line") == line])
    return hits[0]


def test_a_method_on_new_of_a_standard_library_type_is_external(rows):
    assert _find(rows, "E-buffer", "String")["status"] == "EXTERNAL"


def test_a_method_on_new_of_a_repository_type_resolves(rows):
    assert _find(rows, "R-runner", "Run")["status"] == "RESOLVED_INTERNAL"
