# SPDX-License-Identifier: AGPL-3.0-only
"""2026-12-12 (owner decision): a Rust `mod child;` declaration is not a dependency of the parent on the child.

It used to be one: a parent that declares a child, and a child that uses an item of the crate root or its parent, formed
a cycle, so most of a crate's modules were one cycle group (tokio: 365 modules, 43 without the declarations). A pair with
nothing but the declaration is still an edge (reason `rust_mod_declaration`, for navigation) but `structural: false`: left out
of cycle detection, coupling and the importer counts. A pair that is also used stays structural. Uses are found the way
Rust 2018 writes them: `use child::item;` and `pub use child::item;` name a module declared in the importing module.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": (
        "mod a_reexport;\nmod b_use;\nmod c_self;\nmod d_only;\nmod e_none;\n\n"
        "pub use a_reexport::fa;\nuse b_use::fb;\nuse self::c_self::fc;\n\n"
        "pub fn root_fn() {\n    fb();\n    fc();\n}\n"
    ),
    "src/a_reexport.rs": "pub fn fa() {}\n",
    "src/b_use.rs": "pub fn fb() {}\n",
    "src/c_self.rs": "pub fn fc() {}\n",
    # uses the root's item: with the declaration counted, lib.rs <-> d_only would be a cycle
    "src/d_only.rs": "use crate::root_fn;\n\npub fn run() {\n    root_fn();\n}\n",
    "src/e_none.rs": "pub fn nothing() {}\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-mods"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg123-rust-mods")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _edge(bundle, src, dst):
    hits = [e for e in bundle["edges"] if e["src"] == src and e["dst"] == dst and e["kind"] == "rust:dep:internal"]
    assert len(hits) == 1, (src, dst, hits)
    return hits[0]


def test_a_declaration_alone_is_an_edge_that_is_not_structural(bundle):
    for child in ("d_only", "e_none"):
        e = _edge(bundle, "src/lib.rs", f"src/{child}.rs")
        assert (e["reason"], e.get("structural")) == ("rust_mod_declaration", False), e


def test_a_pair_that_is_also_used_stays_structural(bundle):
    # `pub use a_reexport::fa;` and `use b_use::fb;` are uniform paths: relative to the module that declares the child;
    # `use self::c_self::fc;` is the explicit spelling. All three are real uses of the child.
    for child in ("a_reexport", "b_use", "c_self"):
        e = _edge(bundle, "src/lib.rs", f"src/{child}.rs")
        assert e.get("structural") is not False, (child, e)


def test_the_declaration_does_not_close_a_cycle(bundle):
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from i_o.export_llm_json.builders_rules import structural_graph
    g = structural_graph(bundle["nodes"], bundle["edges"])
    # d_only uses the root, the root only declares it: one direction only, so no cycle
    assert "src/lib.rs" in g["src/d_only.rs"] and "src/d_only.rs" not in g["src/lib.rs"], g
