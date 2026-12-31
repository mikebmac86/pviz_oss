# SPDX-License-Identifier: AGPL-3.0-only
"""Rust (measured on tokio-rs/tokio):

1. A file that IMPORTS a type and writes a trait impl for it (`use tokio::sync::Notify; impl AssertSend for Notify {}`)
   made `Notify` a same-file impl owner without `new`: `Notify::new()` stopped there
   (`rust_assoc_fn_not_found_in_same_file_impl`, 155 tokio call sites). A type the file does not DECLARE now falls
   through to its import when the file's own impls lack the method.
2. `let l = TcpListener::bind(a).await?; l.accept()` / `File::open(p)?.read()`: the local / chain link strips `?`
   with `.await`, so the link's declared `io::Result<TcpListener>` was the receiver type and `accept` was looked up on
   `Result`. A method `Result` / `Option` do not have is the unwrapped value's.
3. A generic impl's method returning `Self` (`impl<T> JoinSet<T> { fn new() -> Self }`, owner spelled `JoinSet < T >`):
   the return-type reader accepted plain owner names only, so `let set = JoinSet::new(); set.len()` stayed UNRESOLVED.
4. `let n = Arc::new(Notify::new()); n.notified()` (also `Rc` / `Box`): the pointer derefs to the inner value, so its
   methods are the inner type's -- except the pointer's own trait methods (`n.clone()` clones the `Arc`).
5. A type whose impls are spelled differently (`impl<'a> ReadBuf<'a>` beside `impl fmt::Debug for ReadBuf<'_>`):
   the impl key was found only when ONE generic spelling existed; now the one whose impl has the method.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[package]\nname = "shadow"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod sync;\npub mod net;\nmod set;\nmod buf;\npub mod use_it;\n\npub use set::JoinSet;\npub use buf::ReadBuf;\n",
    "src/set.rs": (
        "pub struct JoinSet<T> {\n    v: Vec<T>,\n}\n\n"
        "fn empty<T>() -> Vec<T> {\n    Vec::new()\n}\n\n"
        "impl<T> JoinSet<T> {\n    pub fn new() -> Self {\n        let v = empty();\n        Self::from_vec(v)\n    }\n\n"
        "    fn from_vec(v: Vec<T>) -> Self {\n        JoinSet { v }\n    }\n\n"
        "    pub fn len(&self) -> usize {\n        self.v.len()\n    }\n}\n"
    ),
    "src/buf.rs": (
        "pub struct ReadBuf<'a> {\n    b: &'a mut [u8],\n}\n\n"
        "impl<'a> ReadBuf<'a> {\n    pub fn new(b: &'a mut [u8]) -> ReadBuf<'a> {\n        ReadBuf { b }\n    }\n\n"
        "    pub fn remaining(&self) -> usize {\n        self.b.len()\n    }\n}\n\n"
        "impl std::fmt::Debug for ReadBuf<'_> {\n    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {\n        Ok(())\n    }\n}\n"
    ),
    "src/sync.rs": (
        "pub struct Notify;\n\nimpl Notify {\n    pub fn new() -> Notify {\n        Notify\n    }\n\n"
        "    pub fn notified(&self) -> bool {\n        true\n    }\n}\n"
    ),
    "src/net.rs": (
        "pub struct Listener;\n\nimpl Listener {\n"
        "    pub async fn bind(_a: &str) -> std::io::Result<Listener> {\n        Ok(Listener)\n    }\n\n"
        "    pub fn accept(&self) -> u8 {\n        1\n    }\n}\n"
    ),
    "src/use_it.rs": (
        "use crate::net::Listener;\nuse crate::JoinSet;\nuse crate::ReadBuf;\nuse crate::sync::Notify;\n\n"
        "pub fn two_spellings(dst: &mut ReadBuf<'_>) -> usize {\n    dst.remaining()\n}\n\n"
        "trait AssertSend {}\n\nimpl AssertSend for Notify {}\n\n"
        "pub fn shadowed() -> bool {\n    let n = Notify::new();\n    n.notified()\n}\n\n"
        "pub fn through_arc() -> bool {\n    let n = std::sync::Arc::new(Notify::new());\n    let m = n.clone();\n    n.notified() && m.notified()\n}\n\n"
        "pub async fn try_link() -> std::io::Result<u8> {\n"
        "    let l = Listener::bind(\"x\").await?;\n    let r = Listener::bind(\"y\").await;\n"
        "    let _ok = r.is_ok();\n    Ok(l.accept())\n}\n\n"
        "pub fn generic_self() -> usize {\n    let mut set = JoinSet::new();\n    let mut n = 0;\n    for _ in 0..2 {\n        n += set.len();\n    }\n    let _typed: JoinSet<u8> = JoinSet::new();\n    let other = JoinSet::<u8>::new();\n    set.len() + other.len()\n}\n"
    ),
}


@pytest.fixture(scope="module")
def edges(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-shadow"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg87-rust-shadow")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = {}
    for e in bundle["call_graph"]["edges"]:
        if e["caller_file"] == "src/use_it.rs":
            out.setdefault(e["caller_symbol"].split("#", 1)[1], set()).add(e["callee_symbol"])
    return out


def test_a_trait_impl_for_an_imported_type_does_not_hide_its_inherent_methods(edges):
    assert edges["shadowed"] == {"src/sync.rs#Notify.new", "src/sync.rs#Notify.notified"}


def test_a_try_stripped_link_continues_on_the_ok_type_but_a_result_method_stays_on_result(edges):
    # `l.accept()` is Listener's; `r.is_ok()` is Result's (no edge)
    assert edges["try_link"] == {"src/net.rs#Listener.bind", "src/net.rs#Listener.accept"}


def test_a_generic_impls_self_returning_constructor_types_the_local(edges):
    # `impl<T> JoinSet<T> { fn new() -> Self }`: the owner is spelled `JoinSet < T >`
    assert edges["generic_self"] == {"src/set.rs#JoinSet < T >.new", "src/set.rs#JoinSet < T >.len"}

def test_the_return_type_reader_accepts_a_generic_impl_owner():
    """Directly: `impl<T> JoinSet<T> { fn new() -> Self }` is keyed `JoinSet < T >`; its declared value type is
    `Self` of that owner, and a chain link through it returns the owner itself (both were None before)."""
    from types import SimpleNamespace as NS
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.rust import rust_call_graph as g
    impl = NS(target="JoinSet < T >", generics="< T >", methods_rich=[
        NS(name="new", return_type="Self", generics=None), NS(name="len", return_type="usize", generics=None)])
    parsed = NS(structs=[], enums=[], traits=[], type_aliases=[], impls=[impl], functions=[])
    idx = g._RustTypedIndex({"set.rs": parsed}, {"set.rs"})
    assert idx.declared_value_type("set.rs", "set.rs#JoinSet < T >.new", unwrap=False) == ("Self", "JoinSet < T >")
    assert g._chain_return_owner(idx, "set.rs", "set.rs#JoinSet < T >.new") == "JoinSet < T >"

def test_a_local_holding_arc_new_of_a_call_uses_the_inner_types_methods(edges):
    # `Arc::new(Notify::new())`, then `n.clone()` (the Arc's own method: no edge) keeps the binding
    assert edges["through_arc"] == {"src/sync.rs#Notify.new", "src/sync.rs#Notify.notified"}

def test_a_type_with_an_inherent_and_a_trait_impl_spelled_differently(edges):
    # `impl<'a> ReadBuf<'a>` beside `impl Debug for ReadBuf<'_>`: the spelling whose impl has `remaining`
    assert edges["two_spellings"] == {"src/buf.rs#ReadBuf < 'a >.remaining"}
