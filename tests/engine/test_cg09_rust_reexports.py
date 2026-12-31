# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M6 (measured by tests/accuracy, ripgrep): engine patch 0127.

A crate root re-exports what its submodules declare (`pub use crate::glob::{Glob, make};`) and importers name the
item through the root (`use core_lib::Glob;`). The Rust call graph found the re-exporting module, not the item,
so `Glob::new(..)`, every method on a `&Glob` parameter and every builder chain that starts there were
UNRESOLVED (`rust_use_target_type_method_missing`). On BurntSushi/ripgrep: resolved 3,903 -> 4,873 call sites.
A chain link that returns another type (`Builder::build(&self) -> Searcher`) now continues on its declared
return type.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[workspace]\nmembers = ["crates/core", "crates/app"]\nresolver = "2"\n',
    "crates/core/Cargo.toml": '[package]\nname = "core-lib"\nversion = "0.1.0"\nedition = "2021"\n',
    "crates/core/src/lib.rs": "mod glob;\n\npub use crate::glob::{make, Glob, Wrapper};\n",
    "crates/core/src/glob.rs":
        "pub struct Glob;\n\n"
        "impl Glob {\n"
        "    pub fn new() -> Glob {\n        Glob\n    }\n\n"
        "    pub fn matcher(&self) -> Matcher {\n        Matcher\n    }\n"
        "}\n\n"
        "pub struct Matcher;\n\n"
        "impl Matcher {\n    pub fn is_match(&self) -> bool {\n        true\n    }\n}\n\n"
        "pub struct Wrapper<'a> {\n    pub inner: &'a str,\n}\n\n"
        "impl<'a> Wrapper<'a> {\n    pub fn len(&self) -> usize {\n        self.inner.len()\n    }\n}\n\n"
        "pub fn make() -> Glob {\n    Glob::new()\n}\n",
    "crates/app/Cargo.toml":
        '[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ncore-lib = { path = "../core" }\n',
    "crates/app/src/lib.rs":
        "use core_lib::{make, Glob, Wrapper};\n\n"
        "pub fn assoc() -> Glob {\n    Glob::new()\n}\n\n"
        "pub fn free() -> Glob {\n    make()\n}\n\n"
        "pub fn param(g: &Glob) -> bool {\n    g.matcher().is_match()\n}\n\n"
        "pub fn chain() -> bool {\n    Glob::new().matcher().is_match()\n}\n\n"
        "pub fn generic(w: &Wrapper<'_>) -> usize {\n    w.len()\n}\n\n"
        "pub fn external(v: &mut Vec<u8>) {\n    v.push(1);\n}\n",
}


@pytest.fixture(scope="module")
def edges(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-reexports"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg09-rust-reexports")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = {}
    for e in bundle["call_graph"]["edges"]:
        if e["caller_file"] == "crates/app/src/lib.rs":
            out.setdefault(e["caller_symbol"].split("#", 1)[1], set()).add(e["callee_symbol"])
    return out


GLOB = "crates/core/src/glob.rs#"


def test_assoc_fn_of_a_reexported_type(edges):
    assert edges["assoc"] == {GLOB + "Glob.new"}


def test_reexported_free_function(edges):
    assert edges["free"] == {GLOB + "make"}


def test_method_on_a_parameter_of_a_reexported_type_and_the_chain_after_it(edges):
    # g: &Glob -> Glob.matcher; its declared return type Matcher -> Matcher.is_match
    assert edges["param"] == {GLOB + "Glob.matcher", GLOB + "Matcher.is_match"}


def test_builder_chain_starting_at_a_reexported_type(edges):
    assert edges["chain"] == {GLOB + "Glob.new", GLOB + "Glob.matcher", GLOB + "Matcher.is_match"}


def test_generic_impl_of_a_reexported_type(edges):
    (callee,) = edges["generic"]
    assert callee.startswith(GLOB + "Wrapper") and callee.endswith(".len"), callee


def test_a_std_receiver_gets_no_edge(edges):
    assert "external" not in edges
