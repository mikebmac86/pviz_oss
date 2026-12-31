# SPDX-License-Identifier: AGPL-3.0-only
"""Rust (measured on tokio-rs/tokio and BurntSushi/ripgrep): a local holding what a std call made -- `let v =
Vec::new(); v.push(x)`, `let h = std::thread::spawn(..); h.join()`, `use std::sync::mpsc; let (tx, rx) =
mpsc::channel(); rx.recv()` -- calls std's method. These stayed UNRESOLVED because the repository also declares
methods named `push` / `join` / `recv`. Now EXTERNAL (`rust_external_value_method_call`) when the producer is PROVEN
std's (written `std::` / `core::` / `alloc::`, a `use` of such a path, or a prelude type the repository does not
declare), unless a trait of the repository declares the method (it may be implemented for the std type). A `use` of a
local module that does not resolve (`use support::mpsc;`) proves nothing. A CONST / STATIC receiver of the file
(`static TICK: Pack`, `const SHERLOCK: &str`) is typed by its declaration.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[package]\nname = "stdv"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod own;\npub mod use_it;\npub mod ctx;\npub mod consts;\npub mod traits;\n",
    "src/traits.rs": (
        "pub trait Sized2 {\n    fn size(&self) -> usize;\n}\n\n"
        "pub struct Mine;\n\nimpl Sized2 for Mine {\n    fn size(&self) -> usize {\n        0\n    }\n}\n\n"
        "pub trait Measure {\n    fn measure(&self) -> usize;\n}\n\n"
        "impl Measure for [u8] {\n    fn measure(&self) -> usize {\n        self.len()\n    }\n}\n\n"
        "pub fn traits(buf: &[u8], v: Vec<u8>) -> usize {\n    buf.size() + buf.measure() + v.size()\n}\n"
    ),
    "src/consts.rs": (
        "pub struct Pack;\n\nimpl Pack {\n    pub const fn new() -> Pack {\n        Pack\n    }\n\n    pub fn unpack(&self, v: usize) -> usize {\n        v\n    }\n}\n\n"
        "static TICK: Pack = Pack::new();\nconst SHERLOCK: &'static str = \"x\";\n\n"
        "pub fn use_consts() -> usize {\n    TICK.unpack(1) + SHERLOCK.len()\n}\n"
    ),
    "src/ctx.rs": (
        "use std::task::Context;\n\n"
        "pub struct Waker;\n\nimpl Waker {\n    pub fn waker(&self) {}\n\n    pub fn len(&self) -> usize {\n        0\n    }\n}\n\n"
        "pub fn poll(cx: &mut Context<'_>) {\n    cx.waker(); // E-std-context\n}\n\n"
        "pub fn slice(buf: &[u8]) -> usize {\n    buf.len() // E-slice\n}\n"
    ),
    "src/own.rs": (
        "pub struct Context;\n\npub struct Bag;\n\nimpl Bag {\n    pub fn push(&mut self, _x: u8) {}\n    pub fn join(&self) {}\n"
        "    pub fn recv(&self) {}\n}\n\n"
        "pub trait Describe {\n    fn describe(&self) -> String;\n}\n\n"
        "impl Describe for Vec<u8> {\n    fn describe(&self) -> String {\n        String::new()\n    }\n}\n"
    ),
    "src/use_it.rs": (
        "use std::sync::mpsc;\nuse support::queue;\nuse crate::own::Describe;\n\n"
        "pub fn std_values() {\n"
        "    let mut v = Vec::new();\n    v.push(1u8); // E-prelude\n"
        "    let h = std::thread::spawn(|| ());\n    h.join().unwrap(); // E-std-path\n"
        "    let (_tx, rx) = mpsc::channel::<u8>();\n    rx.recv().unwrap(); // E-std-use\n"
        "    v.describe(); // N-repo-trait\n"
        "    let q = queue::make();\n    q.push(1); // N-local-module\n"
        "    let mut w = vec![];\n    w.push(2u8); // E-vec-macro\n"
        "}\n"
    ),
}


_ROWS: list = []


@pytest.fixture(scope="module")
def find(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-std-values"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg88-rust-std-values")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    cg = bundle["call_graph"]
    rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    rows += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    _ROWS.extend(rows)
    lines = RUST["src/use_it.rs"].splitlines()

    def _find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in rows if r.get("caller_file") == "src/use_it.rs" and r.get("line") == line
                and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return _find


@pytest.mark.parametrize("marker,callee", [("E-prelude", "push"), ("E-std-path", "join"), ("E-std-use", "recv"),
                                           ("E-vec-macro", "push")])
def test_a_method_on_a_value_a_std_call_made_is_std(find, marker, callee):
    assert find(marker, callee)["status"] == "EXTERNAL"  # `vec![]` types the local `Vec` (a typed receiver)


@pytest.mark.parametrize("marker,callee", [("N-repo-trait", "describe"), ("N-local-module", "push")])
def test_a_repository_trait_method_or_an_unproven_producer_is_not_called_std(find, marker, callee):
    assert find(marker, callee)["reason"] != "rust_external_value_method_call"


def test_a_param_typed_with_a_std_type_the_repository_also_names(find):
    # `cx: &mut Context<'_>` with `use std::task::Context;`, though the repository declares a `Context` of its own
    rows = [r for r in _ROWS if r.get("caller_file") == "src/ctx.rs" and r.get("callee_name") == "waker"]
    assert len(rows) == 1 and rows[0]["status"] == "EXTERNAL", rows

def test_a_slice_param_calls_std(find):
    # `buf: &[u8]`, then `buf.len()` -- the repository's own `len` does not make it UNRESOLVED
    rows = [r for r in _ROWS if r.get("caller_file") == "src/ctx.rs" and r.get("callee_name") == "len"]
    assert len(rows) == 1 and rows[0]["status"] == "EXTERNAL", rows

def test_a_const_or_static_receiver_is_typed_by_its_declaration(find):
    # `static TICK: Pack` -> Pack.unpack; `const SHERLOCK: &'static str` -> std's `len`
    line = next(i for i, ln in enumerate(RUST["src/consts.rs"].splitlines(), 1) if "TICK.unpack" in ln)
    rows = [r for r in _ROWS if r.get("caller_file") == "src/consts.rs" and r.get("line") == line]
    got = {(r["status"], str(r.get("callee_symbol") or r.get("callee_name"))) for r in rows}
    assert ("RESOLVED_INTERNAL", "src/consts.rs#Pack.unpack") in got, rows
    assert any(st == "EXTERNAL" and name.endswith("len") for st, name in got), rows

def test_a_repository_trait_counts_only_where_it_is_implemented(find):
    # `Sized2` is implemented for `Mine` only: `buf.size()` / `v.size()` on a slice / Vec are std's (EXTERNAL);
    # `Measure` is implemented for `[u8]`: `buf.measure()` is not called std's
    line = next(i for i, ln in enumerate(RUST["src/traits.rs"].splitlines(), 1) if "buf.size()" in ln)
    rows = {r["callee_name"]: r for r in _ROWS if r.get("caller_file") == "src/traits.rs" and r.get("line") == line
            and r.get("callee_name")}
    assert rows["size"]["status"] == "EXTERNAL", rows
    assert rows["measure"]["status"] != "EXTERNAL", rows
