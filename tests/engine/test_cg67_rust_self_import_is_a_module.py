# SPDX-License-Identifier: AGPL-3.0-only
"""Rust: `use crate::lines::{self, LineStep};` binds the MODULE `lines`, not an item.

The alias table of the Rust call graph holds items (a function or a type). When the module of a `{self}` import
was put into it under its own name, `lines::preceding(..)` was read as a method of a type called `lines`, which
has none: the call became UNRESOLVED (`rust_use_target_type_method_missing`) where the module path rule resolved
it before. ripgrep lost 13 resolved calls that way.

The module alias is kept in a table of its own, which the framework adapters read (`middleware::from_fn` after
`use axum::middleware::{self}`, tests/engine/test_fw17); the call graph resolves `lines::preceding` as it did.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

CORE = "src/core.rs"
FILES = {
    "Cargo.toml": '[package]\nname = "searcher"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "mod core;\nmod lines;\n\npub use crate::core::run;\n",
    "src/lines.rs": """\
pub struct LineStep {
    pub pos: usize,
}

pub fn preceding(bytes: &[u8], pos: usize) -> usize {
    locate(bytes, pos)
}

pub fn locate(bytes: &[u8], pos: usize) -> usize {
    bytes.len().min(pos)
}
""",
    CORE: """\
use crate::lines::{self, LineStep};

pub fn run(bytes: &[u8]) -> usize {
    let step = LineStep { pos: 3 };
    let before = lines::preceding(bytes, step.pos); // MODULE-THROUGH-SELF
    lines::locate(bytes, before) // MODULE-THROUGH-SELF-AGAIN
}
""",
}


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg67")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg67-rust-self-import")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]


def _line(marker):
    return next(i for i, ln in enumerate(FILES[CORE].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.mark.parametrize("marker,name", [("MODULE-THROUGH-SELF", "preceding"), ("MODULE-THROUGH-SELF-AGAIN", "locate")])
def test_a_function_called_through_a_self_imported_module_resolves(graph, marker, name):
    edges = [e for e in graph["edges"] if e["caller_file"] == CORE and _line(marker) in e["lines"]]
    assert len(edges) == 1 and name in edges[0]["callee_symbol"] and "lines" in edges[0]["callee_symbol"], edges


def test_the_module_is_not_taken_for_a_type_with_a_missing_method(graph):
    rows = [r for s in ("unresolved", "ambiguous", "external") for r in graph["diagnostics"][s]
            if r["caller_file"] == CORE and r.get("callee_name") in ("preceding", "locate")]
    assert rows == []
