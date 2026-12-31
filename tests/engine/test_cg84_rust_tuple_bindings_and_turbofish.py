# SPDX-License-Identifier: AGPL-3.0-only
"""Rust (measured on tokio-rs/tokio, a website demo): tuple bindings from a constructor function, and turbofish calls.

1. `let (tx, mut rx) = mpsc::channel(8);` -- each plain name of a tuple pattern holds element i of the tuple the
   callee's DECLARED return type names (`-> (Sender<T>, Receiver<T>)`); `tx.send(..)` resolves on `Sender`. Before,
   a tuple pattern dropped its names (patch 0147).
2. `mpsc::channel::<i32>(8)` / `Vec::<u8>::new()`: a turbofish names the same item as the path without it; the call
   was reported EXTERNAL (`rust_external_or_std_qualified_call`).
3. `Builder::new().build().unwrap().send(..)` / `let tx = ...build().unwrap(); tx.send(..)`: a chain link through
   `.unwrap()` / `.expect(..)` continues on the first argument of the link's declared `Result<T, _>` / `Option<T>`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[package]\nname = "chan"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod mpsc;\n\npub fn helper<T>() -> u8 {\n    1\n}\n",
    "src/mpsc.rs": (
        "pub struct Sender<T> {\n    v: Vec<T>,\n}\n\n"
        "pub struct Receiver<T> {\n    v: Vec<T>,\n}\n\n"
        "impl<T> Sender<T> {\n    pub fn send(&self, _t: T) -> bool {\n        true\n    }\n}\n\n"
        "impl<T> Receiver<T> {\n    pub fn recv(&mut self) -> Option<T> {\n        None\n    }\n}\n\n"
        "pub fn channel<T>(_n: usize) -> (Sender<T>, Receiver<T>) {\n"
        "    (Sender { v: Vec::new() }, Receiver { v: Vec::new() })\n}\n\n"
        "pub fn pair() -> Result<(Sender<u8>, u8), ()> {\n    Ok((channel(1).0, 2))\n}\n\n"
        "pub struct Builder;\n\nimpl Builder {\n    pub fn new() -> Builder {\n        Builder\n    }\n\n"
        "    pub fn build(&self) -> Result<Sender<u8>, ()> {\n        Ok(channel(1).0)\n    }\n}\n"
    ),
    "src/use_it.rs": (
        "use crate::mpsc;\n\n"
        "pub fn plain() {\n    let (tx, mut rx) = mpsc::channel(8);\n    tx.send(1u8);\n    rx.recv();\n}\n\n"
        "pub fn turbofish() {\n    let (tx, _rx) = mpsc::channel::<u8>(8);\n    tx.send(1);\n    crate::helper::<u8>();\n}\n\n"
        "pub fn unwrapped() -> Result<(), ()> {\n    let (tx, n) = mpsc::pair()?;\n    tx.send(n);\n    Ok(())\n}\n\n"
        "pub fn unwrapped_chain() {\n    let tx = mpsc::Builder::new().build().unwrap();\n    tx.send(1);\n    mpsc::Builder::new().build().expect(\"x\").send(2);\n}\n\n"
        "pub fn not_a_call(t: (mpsc::Sender<u8>, u8)) {\n    let (tx, _n) = t;\n    tx.send(1);\n}\n"
    ),
}


@pytest.fixture(scope="module")
def edges(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-tuples"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg84-rust-tuples")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = {}
    for e in bundle["call_graph"]["edges"]:
        if e["caller_file"] == "src/use_it.rs":
            out.setdefault(e["caller_symbol"].split("#", 1)[1], set()).add(e["callee_symbol"])
    return out


M = "src/mpsc.rs#"


def test_each_name_of_a_tuple_pattern_holds_its_element(edges):
    assert edges["plain"] == {M + "channel", M + "Sender < T >.send", M + "Receiver < T >.recv"}


def test_a_turbofish_call_resolves_like_the_plain_path(edges):
    assert edges["turbofish"] == {M + "channel", M + "Sender < T >.send", "src/lib.rs#helper"}


def test_a_tuple_inside_an_unwrapped_result(edges):
    assert edges["unwrapped"] == {M + "pair", M + "Sender < T >.send"}


def test_a_chain_and_a_local_through_unwrap_continue_on_the_ok_type(edges):
    # `-> Result<Sender<u8>, ()>`, then `.unwrap()` / `.expect(..)`: the next method is Sender's
    assert edges["unwrapped_chain"] == {M + "Builder.new", M + "Builder.build", M + "Sender < T >.send"}
