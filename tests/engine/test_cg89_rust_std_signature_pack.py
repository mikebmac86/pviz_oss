# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul phase 1 (L2 + L4), measured on tokio-rs/tokio and BurntSushi/ripgrep: the image carries a
signature pack of Rust's own standard library (core / alloc / std of the image's toolchain, read by the engine's
parser at image build time; analyzer/rust/std_pack.py), and a value flowing through std calls keeps its type.

  * a std method on a value of known std type is EXTERNAL `rust_std_method_call`, with its declared result type:
    `self.shared.inner.lock().unwrap().run()` -> `Mutex::lock` -> `LockResult<MutexGuard<Inner>>` -> `unwrap` ->
    `MutexGuard<Inner>` -> derefs to `Inner` -> `Inner::run` (RESOLVED_INTERNAL `rust_std_deref_receiver_call`);
  * a `self` field path is typed through structs of any file and std pointers (`shared: Arc<Shared>`), an indexed
    std collection by its element (`self.shared.items[0]`), a literal / range receiver as `str` / `Range`.

Before, every one of these stayed UNRESOLVED (the repository also declares `run` / `map` / `lock` / `len`).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[package]\nname = "stdpack"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod model;\npub mod use_it;\n",
    "src/model.rs": (
        "pub struct Inner {\n    pub n: usize,\n}\n\n"
        "impl Inner {\n    pub fn run(&self) -> usize {\n        self.n\n    }\n"
        "    pub fn map(&self) {}\n    pub fn len(&self) -> usize {\n        0\n    }\n    pub fn lock(&self) {}\n"
        "    pub fn count(&self) -> usize {\n        0\n    }\n    pub fn clone2(&self) {}\n    pub fn as_ref(&self) {}\n}\n\n"
        "pub struct Shared {\n    pub inner: std::sync::Mutex<Inner>,\n    pub cell: std::cell::RefCell<Inner>,\n"
        "    pub items: Vec<Inner>,\n}\n\n"
        "pub struct Handle {\n    pub shared: std::sync::Arc<Shared>,\n}\n"
    ),
    "src/use_it.rs": (
        "use std::sync::Arc;\nuse crate::model::{Handle, Inner};\n\n"
        "impl Handle {\n    pub fn go(&self) -> usize {\n"
        "        let a = self.shared.inner.lock().unwrap().run(); // R-guard\n"
        "        let b = self.shared.cell.borrow().run(); // R-refcell\n"
        "        let c = self.shared.items[0].run(); // R-index\n"
        "        let d = self.shared.items.len(); // E-vec-len\n"
        "        a + b + c + d\n    }\n}\n\n"
        "pub fn chains(v: Vec<Inner>) -> usize {\n"
        "    let n = v.iter().map(|i| i.n); // E-iter-map\n"
        "    n.count()\n}\n\n"
        "pub fn arc_clone(a: Arc<Inner>) -> usize {\n"
        "    a.clone().run() // R-arc-clone\n}\n\n"
        "pub fn each(items: &[Inner], by_name: std::collections::HashMap<String, Inner>) -> usize {\n"
        "    let mut t = 0;\n"
        "    for it in items {\n        t += it.run(); // R-for-slice\n    }\n"
        "    for (_k, v) in by_name {\n        t += v.run(); // R-for-map\n    }\n    t\n}\n\n"
        "pub fn generic<P: AsRef<str>>(p: P) -> usize {\n"
        "    p.as_ref().len() // E-bound\n}\n\n"
        "pub fn literals() -> usize {\n"
        "    let s = \"42\".len(); // E-str\n"
        "    let r = (0..3).map(|x| x); // E-range\n"
        "    s + r.count()\n}\n"
    ),
}

_ROWS: list = []


@pytest.fixture(scope="module")
def find(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-std-pack"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg89-rust-std-pack")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    rows += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    _ROWS.extend(rows)
    lines = RUST["src/use_it.rs"].splitlines()

    def _find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in rows if r.get("caller_file") == "src/use_it.rs" and r.get("line") == line
                and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
        assert len(hits) == 1, (marker, callee, [r for r in rows if r.get("line") == line])
        return hits[0]
    return _find


@pytest.mark.parametrize("marker", ["R-guard", "R-refcell", "R-index", "R-arc-clone", "R-for-slice", "R-for-map"])
def test_a_value_through_std_calls_reaches_the_repository_type(find, marker):
    row = find(marker, "run")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"] == "src/model.rs#Inner.run", row


@pytest.mark.parametrize("marker,callee", [("R-guard", "lock"), ("R-guard", "unwrap"), ("E-iter-map", "map"),
                                           ("E-vec-len", "len"), ("E-str", "len"), ("E-range", "map")])
def test_a_std_method_on_a_known_std_value_is_external(find, marker, callee):
    assert find(marker, callee)["status"] == "EXTERNAL"


def test_a_method_of_a_std_trait_bound_on_a_generic_parameter_is_std(find):
    # `P: AsRef<str>`; the repository declares `as_ref` too (on `Inner`), which cannot apply to a `P`
    row = find("E-bound", "as_ref")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "rust_std_bound_method_call"), row


def test_the_image_carries_the_std_pack():
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.rust.std_pack import load_pack, parse_type, render
    pack = load_pack()
    assert pack is not None, "the Rust std signature pack is missing from the image"

    def ret(written, method):
        ty = parse_type(written)
        ty = (pack.std_id(ty[0]) or ty[0], ty[1], ty[2])
        got = pack.method(ty, method)
        return render(got[1]) if got and got[1] else None

    assert ret("Option<Foo>", "unwrap") == "Foo"
    assert ret("Vec<Foo>", "first") == "core::option::Option<Foo>"
    assert ret("std::sync::Mutex<Foo>", "lock").endswith("LockResult<std::sync::mutex::MutexGuard<Foo>>")
