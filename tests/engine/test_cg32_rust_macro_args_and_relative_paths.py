# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, audit gap G2 (measured on BurntSushi/ripgrep): Rust calls inside macro arguments, and
`self::` / `super::` paths.

    println!("{}", helper());     the call of `helper` was in NO count (about 1,870 such sites in ripgrep)
    assert_eq!(helper(), 1);
    self::helper()                reported EXTERNAL although the target is in this crate
    super::helper()
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs":
        "pub mod inner;\n\n"
        "pub fn helper() -> i32 { 1 }\n\n"
        "pub struct Thing;\n"
        "impl Thing {\n"
        "    pub fn new() -> Thing { Thing }\n"
        "    pub fn size(&self) -> i32 { 2 }\n"
        "}\n\n"
        "pub fn top() -> i32 {\n"
        "    self::helper() // P-self\n"
        "}\n\n"
        "pub fn macros(t: &Thing) -> Vec<i32> {\n"
        '    println!("{}", helper()); // M-println\n'
        "    assert_eq!(helper(), 1); // M-assert-eq\n"
        '    let s = format!("{} {}", helper(), t.size()); // M-format-two\n'
        "    let _ = s;\n"
        "    let _b = matches!(helper(), 1 | 2); // M-matches-first-argument\n"
        "    let _v = vec![helper(); 2]; // M-vec-repeat\n"
        "    vec![helper()] // M-vec\n"
        "}\n\n"
        "macro_rules! own {\n"
        "    ($x:expr) => { $x };\n"
        "}\n\n"
        "pub fn other_macro() -> i32 {\n"
        "    own!(helper()) // N-unknown-macro\n"
        "}\n",
    "src/inner.rs":
        "pub mod deep;\n\n"
        "pub fn sibling() -> i32 { 2 }\n\n"
        "pub fn up() -> i32 {\n"
        "    super::helper() // P-super\n"
        "}\n\n"
        "pub fn same() -> i32 {\n"
        "    self::sibling() // P-self-in-module\n"
        "}\n\n"
        "pub fn down() -> i32 {\n"
        "    self::deep::leaf() // P-self-then-module\n"
        "}\n",
    "src/inner/deep.rs":
        "pub fn leaf() -> i32 { 3 }\n\n"
        "pub fn up2() -> i32 {\n"
        "    super::sibling() // P-super-nested\n"
        "}\n\n"
        "pub fn up3() -> i32 {\n"
        "    super::super::helper() // P-super-super\n"
        "}\n\n"
        "pub fn too_far() -> i32 {\n"
        "    super::super::super::helper() // N-above-the-crate-root\n"
        "}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def at(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("rust-macros-paths")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg32-rust-macros-paths")
    calls = json.loads(next(work.rglob("call_graph_rust.json")).read_text())["calls"]

    def find(marker):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        return [r for r in calls if r.get("caller_file") == f and r.get("line") == line]
    return find


@pytest.mark.parametrize("marker", ["M-println", "M-assert-eq", "M-matches-first-argument", "M-vec-repeat", "M-vec"])
def test_a_call_inside_a_known_macro_is_recorded_and_resolved(at, marker):
    rows = [r for r in at(marker) if str(r.get("callee_name") or "").endswith("helper")]
    assert len(rows) == 1, at(marker)
    assert rows[0]["status"] == "RESOLVED_INTERNAL" and rows[0]["callee_symbol"] == "src/lib.rs#helper", rows[0]
    assert rows[0]["caller_symbol"].startswith("src/lib.rs#macros")


def test_every_argument_of_the_macro_is_read(at):
    rows = at("M-format-two")
    assert sorted(str(r.get("callee_name")) for r in rows) == ["helper", "size"], rows
    size = next(r for r in rows if r["callee_name"] == "size")
    assert size["status"] == "RESOLVED_INTERNAL" and size["callee_symbol"] == "src/lib.rs#Thing.size", size


def test_an_unknown_macro_is_not_read_as_expressions(at):
    assert at("N-unknown-macro") == []


@pytest.mark.parametrize("marker,symbol", [
    ("P-self", "src/lib.rs#helper"), ("P-super", "src/lib.rs#helper"), ("P-self-in-module", "src/inner.rs#sibling"),
    ("P-self-then-module", "src/inner/deep.rs#leaf"), ("P-super-nested", "src/inner.rs#sibling"),
    ("P-super-super", "src/lib.rs#helper"),
])
def test_a_relative_path_is_resolved_in_the_crate(at, marker, symbol):
    rows = at(marker)
    assert len(rows) == 1, rows
    assert rows[0]["status"] == "RESOLVED_INTERNAL" and rows[0]["callee_symbol"] == symbol, rows[0]


def test_super_above_the_crate_root_is_not_guessed(at):
    rows = at("N-above-the-crate-root")
    assert len(rows) == 1 and rows[0]["status"] != "RESOLVED_INTERNAL", rows
