# SPDX-License-Identifier: AGPL-3.0-only
"""Rust (measured on tokio-rs/tokio, a website demo): items declared inside item-forwarding macros, re-exports reached
through a module path or a module `use`.

1. tokio declares most of its API inside feature-gating macros:
       macro_rules! cfg_rt { ($($item:item)*) => { $( #[cfg(feature = "rt")] $item )* } }
       cfg_rt! { pub fn spawn(..) {..}  pub mod task; }
   The parser (rustparser_cli, syn) saw an opaque token stream: none of those items, mods, `use`s or impl
   methods existed. An item-position macro whose brace body parses COMPLETELY as items (or impl items, inside an
   `impl`) is now read as those items. A DSL body (`lazy_static!`, `bitflags!`) does not parse and is left alone.
2. `tokio::spawn(..)` where the crate root only re-exports it (`pub use task::spawn;`): the module-qualified path
   now follows re-exports like an imported name does.
3. `use tokio::task; task::spawn(..)`: a `use` alias naming a MODULE was read as a type `task` (and its method
   `spawn`); it now resolves as a function of that module.
4. Re-export walks resolve `pub use self::a::X;` / `pub use spawn::spawn;` (a bare path in a submodule: its child
   module first, Rust 2018 uniform paths) relative to the module they are written in.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[workspace]\nmembers = ["rt", "app"]\nresolver = "2"\n',
    "rt/Cargo.toml": '[package]\nname = "rt"\nversion = "0.1.0"\nedition = "2021"\n',
    "rt/src/lib.rs": (
        "#[macro_use]\nmod macros;\n\n"
        "cfg_rt! {\n    pub mod task;\n    pub use task::spawn;\n}\n\n"
        "lazy_static! {\n    static ref NOT_ITEMS: u8 = 1;\n}\n"
    ),
    "rt/src/macros.rs": (
        "macro_rules! cfg_rt {\n    ($($item:item)*) => {\n        $( #[cfg(feature = \"rt\")] $item )*\n    }\n}\n"
    ),
    "rt/src/task/mod.rs": (
        "mod spawn;\nmod local;\n\n"
        "cfg_rt! {\n    pub use spawn::spawn;\n    pub use self::local::LocalSet;\n}\n"
    ),
    "rt/src/task/spawn.rs": "cfg_rt! {\n    pub fn spawn() -> u8 {\n        1\n    }\n}\n",
    "rt/src/task/local.rs": (
        "pub struct LocalSet;\n\n"
        "impl LocalSet {\n"
        "    cfg_rt! {\n        pub fn new() -> LocalSet {\n            LocalSet\n        }\n    }\n\n"
        "    pub fn run(&self) -> u8 {\n        2\n    }\n"
        "}\n"
    ),
    "app/Cargo.toml":
        '[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nrt = { path = "../rt" }\n',
    "app/src/lib.rs": (
        "use rt::task;\nuse rt::task::LocalSet;\n\n"
        "pub fn crate_path() -> u8 {\n    rt::spawn()\n}\n\n"
        "pub fn module_use() -> u8 {\n    task::spawn()\n}\n\n"
        "pub fn reexported_type() -> u8 {\n    let set = LocalSet::new();\n    set.run()\n}\n"
    ),
}


@pytest.fixture(scope="module")
def edges(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-item-macros"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg83-rust-item-macros")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = {}
    for e in bundle["call_graph"]["edges"]:
        if e["caller_file"] == "app/src/lib.rs":
            out.setdefault(e["caller_symbol"].split("#", 1)[1], set()).add(e["callee_symbol"])
    return out


def test_a_crate_path_call_follows_the_root_reexport_into_a_macro_wrapped_fn(edges):
    assert edges["crate_path"] == {"rt/src/task/spawn.rs#spawn"}


def test_a_module_use_alias_calls_a_function_of_that_module(edges):
    assert edges["module_use"] == {"rt/src/task/spawn.rs#spawn"}


def test_an_impl_method_inside_a_macro_and_a_self_reexport(edges):
    assert edges["reexported_type"] == {"rt/src/task/local.rs#LocalSet.new", "rt/src/task/local.rs#LocalSet.run"}
