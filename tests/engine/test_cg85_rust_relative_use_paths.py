# SPDX-License-Identifier: AGPL-3.0-only
"""Rust (measured on tokio-rs/tokio): `use super::..` / `use self::..` name items relative to the module the `use` is
written in. The alias table kept the path as written, and module lookups do not read `self` / `super`, so every
type imported that way was unreachable -- from a field (`self.semaphore.acquire()` with `use super::Semaphore`), a
parameter or an assoc call (`Semaphore::new()`). Such paths are now rewritten to the absolute module path when the
file's symbols are collected, using the `use`'s own inline-module scope (a `use super::X` inside `mod tests {..}`
names the FILE's module, not its parent). A path `module::Type::f` (`tokio::runtime::Runtime::block_on`,
`crate::runtime::Builder::new_multi_thread()`) resolves the module, the type it declares or re-exports, then `f`.
An item a repository module re-exports FROM std (`pub use std::time::Duration;`) is std's (EXTERNAL
`rust_reexported_std_item`); `use a::{self as b}` names the module `a`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[package]\nname = "rel"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod sync;\npub mod qual;\npub mod time;\npub mod reexp;\n",
    "src/time.rs": "pub use std::time::Duration;\n\npub fn sleep(_d: Duration) {}\n",
    "src/reexp.rs": (
        "use crate::time::Duration;\nuse crate::time::{self as t};\n\n"
        "pub fn std_reexport() {\n    let _d = Duration::from_secs(1);\n}\n\n"
        "pub fn self_alias() {\n    t::sleep(Duration::from_millis(1));\n}\n"
    ),
    "src/qual.rs": "pub fn qualified() -> bool {\n    crate::sync::Semaphore::new().acquire()\n}\n",
    "src/sync/mod.rs": "mod semaphore;\nmod once;\n\npub use self::semaphore::Semaphore;\n",
    "src/sync/semaphore.rs": (
        "pub struct Semaphore;\n\n"
        "impl Semaphore {\n    pub fn new() -> Semaphore {\n        Semaphore\n    }\n\n"
        "    pub fn acquire(&self) -> bool {\n        true\n    }\n}\n"
    ),
    "src/sync/once.rs": (
        "use super::Semaphore;\n\n"
        "pub struct Once {\n    semaphore: Semaphore,\n}\n\n"
        "impl Once {\n"
        "    pub fn new() -> Once {\n        Once { semaphore: Semaphore::new() }\n    }\n\n"
        "    pub fn get(&self) -> bool {\n        self.semaphore.acquire()\n    }\n}\n\n"
        "pub struct Local;\n\nimpl Local {\n    pub fn make() -> Local {\n        Local\n    }\n}\n\n"
        "#[cfg(test)]\nmod tests {\n    use super::Local;\n\n"
        "    fn inline() -> Local {\n        Local::make()\n    }\n}\n"
    ),
}


_STD: set = set()


@pytest.fixture(scope="module")
def std_rows(edges):
    return _STD


@pytest.fixture(scope="module")
def edges(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-relative-use"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg85-rust-relative-use")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    _STD.update(r["callee_name"] for r in bundle["call_graph"]["diagnostics"]["external"]
                if r["caller_file"] == "src/reexp.rs" and r["reason"] == "rust_reexported_std_item")
    out = {}
    for e in bundle["call_graph"]["edges"]:
        if e["caller_file"] in ("src/sync/once.rs", "src/qual.rs", "src/reexp.rs"):
            out.setdefault(e["caller_symbol"].split("#", 1)[1], set()).add(e["callee_symbol"])
    return out


S = "src/sync/semaphore.rs#Semaphore."


def test_an_assoc_call_on_a_type_imported_through_super(edges):
    assert edges["Once.new"] == {S + "new"}


def test_a_method_on_a_field_typed_with_a_super_import(edges):
    assert edges["Once.get"] == {S + "acquire"}


def test_super_inside_an_inline_module_is_the_files_module(edges):
    assert {"src/sync/once.rs#Local.make"} in [v for k, v in edges.items() if k.endswith("inline")], edges

def test_a_module_qualified_type_path_and_the_chain_after_it(edges):
    # `crate::sync::Semaphore::new()`: module `crate::sync`, the type it re-exports, its assoc fn; then the method
    assert edges["qualified"] == {S + "new", S + "acquire"}

def test_a_type_a_repository_module_reexports_from_std_is_std(edges, std_rows):
    # `use crate::time::Duration;` with `pub use std::time::Duration;` in `crate::time`
    assert "std_reexport" not in edges
    assert std_rows == {"Duration::from_secs", "Duration::from_millis"}


def test_a_self_as_alias_names_the_module(edges):
    # `use crate::time::{self as t}; root::time::sleep(..)`
    assert edges["self_alias"] == {"src/time.rs#sleep"}
